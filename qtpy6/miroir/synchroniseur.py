"""Le synchroniseur : un dossier local (le cache, que l'application lit et écrit seule) tenu en miroir d'un support.

Principe (plan [CAD-7], § 2 et § 5) : l'application ne voit que des fichiers locaux ; on rapatrie avant, on envoie
après fermeture. La file d'écritures est un ENSEMBLE de chemins à réconcilier (`Journal.a_traiter`), enregistré à
chaque changement : elle survit à l'arrêt, et réconcilier un chemin deux fois ne fait rien de plus.

Réconcilier un chemin compare trois états : le fichier local (L), ce que le journal sait de la dernière synchro (J :
révision et empreinte), le support (R). Les quatre règles anti-perte :
  1. une suppression locale ne part que si elle a été VUE : l'application l'a signalée et son intention est au
     journal (`Journal.supprimes`) avant tout envoi ; une absence constatée (au démarrage, au rescan, après une
     purge du cache) n'est jamais une suppression : le fichier est rapatrié, état ABSENT_ICI en attendant ;
     journal absent = première visite : tout est rapatrié ou comparé, rien n'est supprimé ;
  2. on ne détruit jamais : corbeille du support, et corbeille locale `.synchro/corbeille/` quand le support a
     supprimé un fichier que personne n'avait modifié ici ;
  3. un envoi porte la révision lue ; si le support a changé, rien n'est écrasé : la version locale devient
     « nom (conflit du JJ-MM HHhMM) » (envoyée à son tour), celle du support prend le nom ;
  4. seul un fichier fermé part ; les temporaires (déclarés ou reconnus à leur nom) ne partent jamais ; un fichier
     ouvert n'est ni envoyé ni remplacé.
Toute modification du cache est revérifiée juste avant d'être faite, sans `await` entre la vérification et l'acte :
dans une seule boucle (Pyodide, ou Qt en natif), l'application ne peut pas écrire entre les deux.

Python pur : ni sqlite3, ni fcntl, ni os.link (absents du web, CONFORMITE.md) ; os.replace seulement.
"""
from __future__ import annotations

import os
import stat
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .chemins import cle, normaliser, sous
from .journal import DOSSIER, EtatConnu, Journal, empreinte
from .support import Conflit, Coupure, CurseurPerime, Entree, Introuvable, Support
from .temporaires import est_temporaire, nom_de_conflit

A_JOUR = "à jour"
EN_ATTENTE = "en attente d'envoi"
EN_CONFLIT = "en conflit"
IGNORE = "ignoré"
INCONNU = "inconnu"
ABSENT_ICI = "absent ici, présent dans le nuage"   # absence constatée, aucune suppression vue

PASSES_MAX = 6      # tours sur la file dans un même appel (une copie de conflit ajoute un tour)
ILLISIBLE = "illisible"     # empreinte d'un fichier présent mais illisible : n'égale aucune empreinte sha256


class Illisible(OSError):
    """Un fichier du cache existe mais ne se lit pas : ni supprimé, ni écrasé, reporté au tour suivant."""


class Synchroniseur:
    def __init__(self, cache: str | Path, support: Support,
                 horloge: Callable[[], datetime] | None = None, partiel: bool = False) -> None:
        self.cache = Path(cache)
        self.support = support
        # partiel : seuls les fichiers du cache et ceux demandés (``suivre``) sont tenus à jour, jamais toute la racine
        # (la boîte de fichiers sur tout un Dropbox) ; le reste du contrat est le même
        self.partiel = partiel
        self.horloge: Callable[[], datetime] = horloge or datetime.now
        self.journal = Journal.charger(self.cache)
        self.ouverts: set[str] = set()
        self._en_cours = False
        self._n_corbeille = 0
        self._signaux: dict[str, int] = {}     # chemin -> nombre de signaux de l'application reçus
        self._rescanner()
        self._enregistrer()
        self._vus: dict[str, tuple[int, ...] | None] | None = None   # observer() : vu ici dans cette session -> os.stat
        self._vus_a = 0                                                # heure (ns) de ce relevé
        self.observer()                                                  # la première prend l'état, sans signal

    # ---------------------------------------------------------------- cache local
    @property
    def corbeille_locale(self) -> Path:
        return self.cache / DOSSIER / "corbeille"

    def _chemin(self, chemin: str) -> Path:
        return self.cache / chemin

    def _lire_local(self, chemin: str) -> bytes | None:
        """Le contenu local ; None si le fichier est ABSENT. Présent mais illisible (droit refusé, verrou) : lève
        `Illisible`. Le confondre avec « absent » ferait partir une fausse suppression ou écraser le local."""
        p = self._chemin(chemin)
        try:
            if not stat.S_ISREG(os.stat(p).st_mode):
                return None
            return p.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            raise Illisible(chemin) from e

    def _present(self, chemin: str) -> bool:
        """Le fichier existe ici, lisible ou non."""
        try:
            return stat.S_ISREG(os.stat(self._chemin(chemin)).st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError:
            return True                                   # dossier parent illisible : rien ne dit qu'il est absent

    def _nom_exact_present(self, chemin: str) -> bool:
        """Présent sous CE nom, casse comprise (un cache insensible à la casse ouvre « A.txt » pour « a.txt »)."""
        if not self._present(chemin):
            return False
        try:
            return self._chemin(chemin).name in os.listdir(self._chemin(chemin).parent)
        except OSError:
            return True

    def _empreinte_locale(self, chemin: str) -> str | None:
        """L'empreinte locale ; None si absent ; ILLISIBLE (égale à aucune empreinte) si présent mais illisible."""
        try:
            d = self._lire_local(chemin)
        except Illisible:
            return ILLISIBLE
        return None if d is None else empreinte(d)

    def _ignore(self, chemin: str) -> bool:
        return (chemin == DOSSIER or chemin.startswith(DOSSIER + "/") or chemin in self.journal.temporaires
                or est_temporaire(chemin))

    def _fichiers_locaux(self) -> list[str]:
        resultat: list[str] = []
        for racine, dossiers, fichiers in os.walk(self.cache):
            if Path(racine) == self.cache:
                dossiers[:] = [d for d in dossiers if d != DOSSIER]
            for nom in fichiers:
                resultat.append(Path(racine, nom).relative_to(self.cache).as_posix())
        return sorted(resultat)

    def _poser_local(self, chemin: str, donnees: bytes) -> None:
        cible = self._chemin(chemin)
        cible.parent.mkdir(parents=True, exist_ok=True)
        voisin = self.cache / DOSSIER / "rapatriement.nouveau"
        voisin.parent.mkdir(parents=True, exist_ok=True)
        with open(voisin, "wb") as f:
            f.write(donnees)
            f.flush()
            os.fsync(f.fileno())
        os.replace(voisin, cible)

    def _mettre_a_la_corbeille_locale(self, chemin: str, attendue: str) -> bool:
        """Déplace le fichier local dans `.synchro/corbeille/` s'il n'a pas changé (règle 2 : jamais effacé)."""
        if chemin in self.ouverts or self._empreinte_locale(chemin) != attendue:
            return False
        while True:
            self._n_corbeille += 1
            place = self.corbeille_locale / f"{self.horloge():%Y%m%d-%H%M%S}-{self._n_corbeille}" / chemin
            if not place.exists():
                break
        place.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self._chemin(chemin), place)
        return True

    def _rescanner(self) -> None:
        """Au démarrage : ce qui a changé dans le cache pendant l'arrêt entre dans la file."""
        j = self.journal
        for chemin in self._fichiers_locaux():
            if self._ignore(chemin):
                continue
            connu = j.fichiers.get(chemin)
            if connu is None or connu.empreinte != self._empreinte_locale(chemin):
                j.a_traiter.add(chemin)
        for ancien, porteur in list(j.renommes.items()):
            connu = j.fichiers.get(ancien)
            if connu is None or self._porteur_parti(porteur):
                continue
            if not self._nom_exact_present(porteur) or self._empreinte_locale(porteur) != connu.empreinte:
                # renommage vu, mais le contenu a quitté son nouveau nom pendant l'arrêt, sans être vu ni être parti :
                # il n'existe plus que sous l'ancien nom, sur le support
                self._contenu_renomme_perdu(ancien)
        for chemin in list(j.fichiers):
            if not self._present(chemin):
                if chemin in j.supprimes:
                    j.a_traiter.add(chemin)   # suppression vue avant l'arrêt : elle partira
                else:
                    self._constater_absence(chemin)   # disparu sans être vu : rapatrié

    def _constater_absence(self, chemin: str) -> None:
        """Un fichier connu manque ici sans qu'aucune suppression ait été vue (purge du cache, plantage entre l'unlink
        et le signal, geste fait application fermée) : ce n'est pas une suppression. Il n'est plus « connu ici » :
        il sera rapatrié, et une écriture qui le recrée d'ici là est comparée au support (conflit au besoin) au lieu
        d'écraser une version qu'elle n'a jamais vue."""
        j = self.journal
        connu = j.fichiers.pop(chemin, None)
        if connu is not None:
            j.absents[chemin] = connu
        j.a_traiter.add(chemin)

    def _enregistrer(self) -> None:
        j = self.journal
        for copie in [c for c in j.conflits if not self._present(c) and c not in j.fichiers]:
            del j.conflits[copie]
        j.enregistrer()

    # ---------------------------------------------------------------- ce que l'application signale
    def _signal(self, *chemins: str) -> None:
        for chemin in chemins:
            self._signaux[chemin] = self._signaux.get(chemin, 0) + 1

    def suivre(self, chemin: str) -> None:
        """Mode partiel : ``chemin``, un fichier du support, est tenu à jour désormais ; la passe suivante le rapatrie."""
        self.journal.a_traiter.add(normaliser(chemin))
        self._enregistrer()

    def signaler_ouverture(self, chemin: str) -> None:
        """Un fichier est ouvert en écriture : il ne part pas, et rien ne le remplace, avant sa fermeture."""
        self.ouverts.add(normaliser(chemin))

    def signaler_fermeture(self, chemin: str) -> None:
        chemin = normaliser(chemin)
        self._signal(chemin)
        self.ouverts.discard(chemin)
        self.journal.supprimes.pop(chemin, None)  # recréé : l'intention de suppression ne vaut plus
        if not self._ignore(chemin):
            self.journal.a_traiter.add(chemin)
            self._enregistrer()

    def signaler_temporaire(self, chemin: str) -> None:
        """Déclare un temporaire (celui d'un QSaveFile) : jamais envoyé, même après un plantage."""
        chemin = normaliser(chemin)
        self.journal.temporaires.add(chemin)
        self.journal.a_traiter.discard(chemin)
        self._enregistrer()

    def signaler_renommage(self, ancien: str, nouveau: str) -> None:
        ancien, nouveau = normaliser(ancien), normaliser(nouveau)
        self._signal(ancien, nouveau)
        j = self.journal
        if ancien in self.ouverts:                # ouvert puis renommé : reste ouvert sous son nouveau nom
            self.ouverts.discard(ancien)
            self.ouverts.add(nouveau)
        if ancien in j.temporaires:
            j.temporaires.discard(ancien)     # renommage final d'un enregistrement sûr : seul le nom final compte
        elif not self._ignore(ancien):
            if ancien in j.fichiers:
                j.supprimes[ancien] = self._heure()   # l'ancien nom a été VU disparaître
                if not self._ignore(nouveau):
                    j.deplacements.append((ancien, nouveau))
            j.a_traiter.add(ancien)
        self._suivre(ancien, None if self._ignore(nouveau) else nouveau)
        if ancien in j.supprimes and not self._ignore(nouveau):
            j.renommes[ancien] = nouveau
        j.supprimes.pop(nouveau, None)      # recréé (renommes, s'il y est, attend que son porteur soit parti)
        if not self._ignore(nouveau):
            j.a_traiter.add(nouveau)
        self._enregistrer()

    def signaler_suppression(self, chemin: str) -> None:
        chemin = normaliser(chemin)
        self._signal(chemin)
        self.ouverts.discard(chemin)
        if chemin in self.journal.temporaires:
            self.journal.temporaires.discard(chemin)
        elif not self._ignore(chemin):
            self.journal.supprimes[chemin] = self._heure()   # l'intention, enregistrée AVANT toute action
            self.journal.renommes.pop(chemin, None)
            self._suivre(chemin, None)                       # contenu renommé jusqu'ici, puis VU supprimé
            self.journal.a_traiter.add(chemin)
        self._enregistrer()

    def _oublier(self, chemin: str) -> None:
        """L'intention de suppression notée sur ce chemin ne vaut plus (recréé, parti, ou modifié là-bas)."""
        self.journal.supprimes.pop(chemin, None)
        self.journal.renommes.pop(chemin, None)

    def _contenu_renomme_perdu(self, ancien: str) -> None:
        """Le contenu renommé depuis `ancien` a disparu de son nouveau nom sans être vu ni être parti : il n'existe
        plus que sur le support, sous `ancien`. Ni suppression ni écrasement : absent ici, il est rapatrié ; recréé
        ici, il n'est plus « connu », et la version locale sera comparée à celle du support (conflit au besoin)."""
        j = self.journal
        self._oublier(ancien)
        j.deplacements = [d for d in j.deplacements if d[0] != ancien]
        if self._present(ancien):
            j.fichiers.pop(ancien, None)
        else:
            self._constater_absence(ancien)
        j.a_traiter.add(ancien)

    def _suivre(self, ancien: str, nouveau: str | None) -> None:
        """Le contenu porté par `ancien` passe à `nouveau` ; None : il a été vu quitter la synchronisation."""
        j = self.journal
        for k, v in list(j.renommes.items()):
            if v == ancien:
                if nouveau is None:
                    del j.renommes[k]                     # intention simple : la suppression a été vue
                elif nouveau == k:
                    del j.renommes[k]                     # revenu sous son nom : plus rien n'attend un porteur
                else:
                    j.renommes[k] = nouveau

    def _heure(self) -> str:
        return self.horloge().isoformat(timespec="seconds")

    # ---------------------------------------------------------------- état visible
    def observer(self) -> None:
        """Constate ce que l'application a fait au cache depuis la dernière observation, sans qu'elle l'ait signalé (Qt
        surveille le dossier et appelle ceci, ``qt.Miroir``), et le traduit en signaux :
          - un fichier nouveau, ou dont le contenu n'est plus celui du journal → fermé (il partira) ;
          - un fichier au journal, présent ici depuis le démarrage, et disparu → supprimé (règle 1 : la suppression a
            été vue se faire), ou renommé si son contenu est apparu sous un autre nom (neuf, ou à la place d'un connu).
        Le journal tranche : ce que le synchroniseur a lui-même posé (rapatriement, corbeille locale) lui est conforme ou
        en est sorti, et ne produit aucun signal ; on peut donc observer à tout moment, pendant une synchronisation
        comprise. Un fichier absent dès le démarrage n'a jamais été vu : il reste rapatrié (ABSENT_ICI). Un fichier dont
        taille, dates (modification, changement d'état) et inode n'ont pas bougé n'est pas relu, s'il était déjà plus
        vieux de deux secondes au relevé précédent : un renommage par-dessus un fichier de même taille et de même date
        change l'inode, une réécriture de même taille dans le même tic d'horloge tombe dans ces deux secondes (la
        règle des fichiers « racy » de git)."""
        j, maintenant = self.journal, time.time_ns()
        presents: dict[str, tuple[int, ...] | None] = {}
        fiable = self._vus_a - 2_000_000_000                           # plus vieux que ça au relevé précédent : sûr
        nouveaux: dict[str, str | None] = {}
        for brut in self._fichiers_locaux():
            chemin = normaliser(brut)
            if self._ignore(chemin):
                continue
            try:
                etat = os.stat(self._chemin(chemin))
                presents[chemin] = (etat.st_size, etat.st_mtime_ns, etat.st_ctime_ns, etat.st_ino)
            except OSError:
                presents[chemin] = None
            if self._vus is None or chemin in self.ouverts or (
                    presents[chemin] is not None and self._vus.get(chemin) == presents[chemin]
                    and max(presents[chemin][1:3]) < fiable):
                continue
            connu, actuelle = j.fichiers.get(chemin), self._empreinte_locale(chemin)
            if connu is None or connu.empreinte != actuelle:
                nouveaux[chemin] = actuelle
        if self._vus is None:
            self._vus, self._vus_a = presents, maintenant
            return
        # au journal et absent : le démarrage a déjà sorti du journal ce qui manquait (_constater_absence) ; ce qui manque
        # depuis a donc été présent ici dans cette session (vu, ou posé par le synchroniseur), et l'application l'a ôté
        disparus = [c for c in j.fichiers if c not in presents and c not in j.supprimes and not self._present(c)]
        for ancien in disparus:
            # son contenu apparu ailleurs, sous un nom neuf ou à la place d'un nom connu : c'est un renommage, que
            # signaler_renommage suit jusqu'à ce que le nouveau nom soit parti (un « supprimé + écrit » perdrait le contenu
            # si le nouveau nom disparaissait avant son envoi)
            porteur = next((n for n, e in nouveaux.items() if e == j.fichiers[ancien].empreinte), None)
            if porteur is None:
                self.signaler_suppression(ancien)
            else:
                self.signaler_renommage(ancien, porteur)
                nouveaux.pop(porteur)
        for chemin in nouveaux:
            self.signaler_fermeture(chemin)
        self._vus, self._vus_a = presents, maintenant

    def etat(self, chemin: str) -> str:
        chemin = normaliser(chemin)
        j = self.journal
        if self._ignore(chemin):
            return IGNORE
        copies = [c for c, origine in j.conflits.items() if self._present(c)
                  and chemin in (c, origine)]
        if copies:
            return EN_CONFLIT
        h = self._empreinte_locale(chemin)
        connu = j.fichiers.get(chemin)
        if chemin in self.ouverts:
            return EN_ATTENTE
        if h is None:
            if chemin in j.absents:
                return ABSENT_ICI
            return EN_ATTENTE if connu is not None else INCONNU
        if connu is not None and connu.empreinte == h:
            return A_JOUR
        return EN_ATTENTE

    def etats(self) -> dict[str, str]:
        chemins = set(self._fichiers_locaux()) | set(self.journal.fichiers) | set(self.journal.absents)
        return {c: self.etat(c) for c in sorted(chemins)}

    # ---------------------------------------------------------------- synchronisation
    async def synchroniser(self) -> bool:
        """Une passe : changements du support, déplacements, puis la file. True si plus rien n'attend.

        Une coupure arrête la passe sans rien perdre : tout est dans le journal, la passe suivante reprend."""
        if self._en_cours:
            return False
        self._en_cours = True
        try:
            await self._tirer()
            await self._deplacer()
            for _ in range(PASSES_MAX):
                # les envois avant les suppressions : un renommage qui retombe en « corbeille + création » ne met
                # l'ancien nom à la corbeille qu'une fois le nouveau parti, copie de conflit qu'il a pu faire naître
                # comprise ; tant que des envois nouveaux apparaissent, ils repassent d'abord
                envois = self._envois_en_attente()
                for chemin in envois:
                    if chemin in self.journal.a_traiter:
                        await self._reconcilier(chemin)
                reste = self._envois_en_attente()
                if reste and reste != envois:
                    continue
                autres = sorted(self.journal.a_traiter - self.ouverts - set(reste))
                if not envois and not autres:
                    break
                for chemin in autres:
                    if chemin in self.journal.a_traiter:
                        await self._reconcilier(chemin)
            return not self.journal.a_traiter
        except Coupure:
            return False
        finally:
            self._en_cours = False
            self._enregistrer()

    async def _tirer(self) -> None:
        j = self.journal
        if j.curseur is None:
            # première visite (ou curseur périmé) : curseur PRIS AVANT la liste, pour ne rien manquer entre les deux
            curseur = await self.support.curseur()
            if not self.partiel:
                entrees = await self.support.lister("", recursif=True)
                j.a_traiter.update(e.chemin for e in entrees if not self._ignore(e.chemin))
            j.a_traiter.update(j.fichiers)
            j.curseur = curseur
            self._enregistrer()
            return
        try:
            changements, suivant = await self.support.changements(j.curseur)
        except CurseurPerime:
            j.curseur = None
            await self._tirer()
            return
        sensible = self.support.sensible_casse
        suivis = {cle(c, sensible) for c in (*j.fichiers, *j.a_traiter)} if self.partiel else None
        for ch in changements:
            connu = j.fichiers.get(ch.chemin)
            if ch.entree is not None and connu is not None and connu.revision == ch.entree.revision:
                continue                                  # l'écho de notre propre envoi
            if not self._ignore(ch.chemin) and (suivis is None or cle(ch.chemin, sensible) in suivis):
                j.a_traiter.add(ch.chemin)
            if not sensible:                              # le même fichier, connu ici sous une autre casse
                k = cle(ch.chemin, False)
                j.a_traiter.update(c for c in j.fichiers if cle(c, False) == k and c != ch.chemin)
            if ch.entree is None:                         # un dossier effacé n'est signalé qu'une fois (Dropbox)
                k = cle(ch.chemin, sensible)
                j.a_traiter.update(c for c in j.fichiers if sous(cle(c, sensible), k))
        j.curseur = suivant                               # curseur et file enregistrés ensemble
        self._enregistrer()

    def _envois_en_attente(self) -> list[str]:
        return sorted(c for c in self.journal.a_traiter - self.ouverts if self._present(c))

    async def _deplacer(self) -> None:
        """Renommages locaux : tentés en déplacement sur le support ; sinon, la file fera corbeille + création."""
        j = self.journal
        while j.deplacements:
            # retiré de la file seulement une fois tenté : une coupure réseau le laisse pour la passe suivante (sinon
            # l'ancien nom, noté supprimé, partirait seul à la corbeille)
            ancien, nouveau = j.deplacements[0]
            j.a_traiter.update((ancien, nouveau))
            connu = j.fichiers.get(ancien)
            h = self._empreinte_locale(nouveau)
            # nouveau absent (disparu sans être vu, ou réécrit depuis zéro et encore ouvert) : le renommage a été vu,
            # il part ; le contenu déplacé sera rapatrié, ou comparé à l'écriture en cours (conflit au besoin)
            if (connu is None or nouveau in j.fichiers or (nouveau in self.ouverts and h is not None)
                    or self._nom_exact_present(ancien) or h not in (connu.empreinte, None)):
                j.deplacements.pop(0)
                self._enregistrer()
                continue
            try:
                entree = await self.support.deplacer(ancien, nouveau, connu.revision)
            except (Conflit, Introuvable):
                j.deplacements.pop(0)
                self._enregistrer()
                continue
            j.deplacements.pop(0)
            if j.fichiers.get(ancien) is connu:
                del j.fichiers[ancien]
            self._oublier(ancien)
            if entree.chemin == nouveau and nouveau not in j.fichiers:
                h = self._empreinte_locale(nouveau)
                if h == connu.empreinte:
                    j.fichiers[nouveau] = EtatConnu(entree.revision, connu.empreinte)
                elif h is None and nouveau not in j.supprimes:
                    j.absents[nouveau] = EtatConnu(entree.revision, connu.empreinte)   # disparu sans être vu
            self._enregistrer()

    def _fini(self, chemin: str, signaux: int | None = None) -> None:
        """Retire de la file si le local et le journal concordent ET si l'application n'a rien signalé sur ce chemin
        pendant la réconciliation (sinon il reste, et sera repris : une écriture puis une suppression faites pendant
        une attente réseau laissent « absent ici, inconnu du journal », ce qui ne prouve pas que le support est vu)."""
        h = self._empreinte_locale(chemin)
        connu = self.journal.fichiers.get(chemin)
        tranquille = signaux is None or self._signaux.get(chemin, 0) == signaux
        if chemin in self.journal.absents and h is None:
            tranquille = False                            # pas encore rapatrié
        if tranquille and ((h is None and connu is None) or (connu is not None and h == connu.empreinte)):
            self.journal.a_traiter.discard(chemin)
        self._enregistrer()

    async def _reconcilier(self, chemin: str) -> None:
        j = self.journal
        if self._ignore(chemin):
            j.a_traiter.discard(chemin)
            return
        if chemin in self.ouverts:
            return
        signaux = self._signaux.get(chemin, 0)
        distant = await self.support.info(chemin)
        if chemin in self.ouverts:
            return
        if distant is not None and distant.chemin != chemin:
            await self._variante_de_casse(chemin, distant)
            return
        try:
            donnees = self._lire_local(chemin)
        except Illisible:
            return                                        # ni supprimé ni écrasé : repris au tour suivant
        h = None if donnees is None else empreinte(donnees)
        if chemin in j.renommes and self._porteur_parti(j.renommes[chemin]):
            del j.renommes[chemin]                        # le contenu renommé est parti sous son nouveau nom
        connu = j.fichiers.get(chemin)
        if h is not None:
            j.supprimes.pop(chemin, None)             # présent ici : recréé, l'intention ne vaut plus
            j.absents.pop(chemin, None)

        if h is not None and connu is not None and h == connu.empreinte:          # inchangé ici
            if distant is None:                           # supprimé là-bas, personne n'y a touché ici
                if self._mettre_a_la_corbeille_locale(chemin, h):
                    del j.fichiers[chemin]
            elif distant.revision != connu.revision:
                await self._rapatrier(chemin, attendue=h)
        elif h is None and connu is not None:                                     # absent ici
            if distant is None:
                del j.fichiers[chemin]
                self._oublier(chemin)
            elif chemin not in j.supprimes:               # absence constatée, aucune suppression vue : rapatrié
                self._constater_absence(chemin)
                await self._rapatrier(chemin, attendue=None)
            elif chemin in j.renommes and not self._porteur_parti(j.renommes[chemin]):
                if self._nom_exact_present(j.renommes[chemin]):
                    return                                # renommé : l'ancien nom attend que le nouveau soit parti
                self._contenu_renomme_perdu(chemin)       # le nouveau nom a disparu sans être vu : rapatrié
                await self._rapatrier(chemin, attendue=None)
            elif distant.revision == connu.revision:      # suppression vue : elle part, à la corbeille
                try:
                    await self.support.mettre_a_la_corbeille(chemin, connu.revision)
                except (Conflit, Introuvable):
                    return                                # changé là-bas entre-temps : repris au tour suivant
                if j.fichiers.get(chemin) is connu:
                    del j.fichiers[chemin]
                self._oublier(chemin)
            else:                                         # modifié là-bas : la modification l'emporte
                self._oublier(chemin)
                await self._rapatrier(chemin, attendue=None)
        elif h is None and connu is None:                                         # inconnu ici
            self._oublier(chemin)
            if distant is None:
                j.absents.pop(chemin, None)  # plus rien à rapatrier
            else:
                await self._rapatrier(chemin, attendue=None)
        else:                                                                      # nouveau ou modifié ici
            assert donnees is not None and h is not None
            porteur = j.renommes.get(chemin)
            if (porteur is not None and distant is not None and connu is not None
                    and distant.revision == connu.revision):
                # nom réutilisé alors que son ancien contenu, renommé, n'est encore que là-bas sous ce nom
                if self._nom_exact_present(porteur):
                    return                                # il attend que le porteur soit parti
                self._contenu_renomme_perdu(chemin)       # porteur disparu sans être vu : conflit, pas écrasement
                connu = None
            if distant is None or (connu is not None and distant.revision == connu.revision):
                attendue = None if distant is None else distant.revision
                try:
                    entree = await self.support.ecrire(chemin, donnees, attendue)
                except Conflit:
                    return                                # le support a bougé : réévalué au tour suivant
                if entree.chemin == chemin:
                    j.fichiers[chemin] = EtatConnu(entree.revision, h)   # l'empreinte de ce qui est PARTI
            else:
                await self._comparer_ou_conflit(chemin, h)
        self._fini(chemin, signaux)

    async def _rapatrier(self, chemin: str, attendue: str | None) -> None:
        try:
            donnees, entree = await self.support.lire(chemin)
        except Introuvable:
            return
        if (entree.chemin != chemin or chemin in self.ouverts or chemin in self.journal.supprimes
                or self._empreinte_locale(chemin) != attendue):
            return                                        # l'application a écrit ou supprimé entre-temps
        j = self.journal
        if chemin not in j.fichiers and chemin not in j.absents:
            for ancien, porteur in list(j.renommes.items()):
                if porteur == chemin:                     # porteur jamais parti, disparu sans être vu
                    self._oublier(ancien)
                    j.a_traiter.add(ancien)
        self._poser_local(chemin, donnees)
        j.fichiers[chemin] = EtatConnu(entree.revision, empreinte(donnees))
        j.absents.pop(chemin, None)

    def _porteur_parti(self, porteur: str) -> bool:
        """Le contenu renommé est sur le support sous son nouveau nom : envoyé, et présent ici tel qu'envoyé. Un porteur
        absent ne prouve rien : son entrée au journal peut être celle du contenu qu'il a remplacé (renommage sur un nom
        connu), et sa suppression vue a déjà défait le lien (`_suivre`) ; seule une absence NON vue arrive ici."""
        connu = self.journal.fichiers.get(porteur)
        return connu is not None and self._empreinte_locale(porteur) == connu.empreinte

    async def _comparer_ou_conflit(self, chemin: str, h: str) -> None:
        """Le support a une version que ce cache n'a jamais vue, et le local a changé : même contenu ou conflit."""
        try:
            donnees, entree = await self.support.lire(chemin)
        except Introuvable:
            return
        if entree.chemin != chemin or chemin in self.ouverts or self._empreinte_locale(chemin) != h:
            return
        j = self.journal
        if empreinte(donnees) == h:                       # même contenu (ou notre envoi dont la réponse s'est perdue)
            j.fichiers[chemin] = EtatConnu(entree.revision, h)
            return
        copie = self._garder_en_copie(chemin)
        j.conflits[copie] = chemin
        self._poser_local(chemin, donnees)
        j.fichiers[chemin] = EtatConnu(entree.revision, empreinte(donnees))

    def _garder_en_copie(self, chemin: str) -> str:
        """Renomme la version locale en copie de conflit, qui entre dans la file (synchrone : rien ne s'intercale)."""
        j = self.journal
        sensible = self.support.sensible_casse
        # un nom est pris s'il l'est ici OU s'il le serait sur le support (insensible à la casse : « A » = « a »)
        pris = {cle(c, sensible) for c in (*self._fichiers_locaux(), *j.fichiers, *j.a_traiter)}
        copie = nom_de_conflit(chemin, self.horloge(), lambda c: cle(c, sensible) in pris)
        self._chemin(copie).parent.mkdir(parents=True, exist_ok=True)
        os.replace(self._chemin(chemin), self._chemin(copie))
        self._suivre(chemin, copie)
        j.fichiers.pop(chemin, None)
        j.a_traiter.add(copie)
        return copie

    async def _variante_de_casse(self, chemin: str, distant: Entree) -> None:
        """Support insensible à la casse : `chemin` y désigne un fichier nommé autrement (« Notes.txt »)."""
        j = self.journal
        j.a_traiter.add(distant.chemin)
        h = self._empreinte_locale(chemin)
        if h == ILLISIBLE:
            return                                        # ni renommé ni remplacé : repris au tour suivant
        connu = j.fichiers.get(chemin)
        connu_distant = j.fichiers.get(distant.chemin) or j.absents.get(distant.chemin)
        if (h is not None and connu is None and chemin not in self.ouverts and connu_distant is not None
                and connu_distant.empreinte == h and connu_distant.revision == distant.revision
                and not self._nom_exact_present(distant.chemin)):
            # renommage de casse fait ici (« Notes.txt » → « notes.txt »), signalé ou vu au redémarrage : même
            # contenu que la version connue, l'ancien nom n'existe plus ici ; il part en déplacement
            try:
                entree = await self.support.deplacer(distant.chemin, chemin, connu_distant.revision)
            except (Conflit, Introuvable):
                return                                    # le support a bougé : repris au tour suivant
            if j.fichiers.get(distant.chemin) is connu_distant:
                del j.fichiers[distant.chemin]
            if j.absents.get(distant.chemin) is connu_distant:
                del j.absents[distant.chemin]
            self._oublier(distant.chemin)
            if entree.chemin == chemin and chemin not in j.fichiers and self._empreinte_locale(chemin) == h:
                j.fichiers[chemin] = EtatConnu(entree.revision, h)
            self._fini(distant.chemin)
            self._fini(chemin)
            return
        if h is not None and chemin not in self.ouverts:
            if connu is not None and connu.empreinte == h:
                # copie inchangée d'une version connue du support : le fichier y porte un autre nom, il revient
                # sous ce nom ; l'ancienne copie va à la corbeille locale (rien n'est effacé)
                self._mettre_a_la_corbeille_locale(chemin, h)
            else:
                j.conflits[self._garder_en_copie(chemin)] = distant.chemin
        if not self._present(chemin):
            j.fichiers.pop(chemin, None)
            j.absents.pop(chemin, None)                   # le support n'a plus ce nom : rien n'est « absent ici »
        self._fini(chemin)
