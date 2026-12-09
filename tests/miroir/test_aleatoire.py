"""Suite au hasard (§ 5 du plan) : deux copies locales et un support témoin, des milliers d'opérations, coupures,
réponses perdues, redémarrages et cache vidé ; à la fin, aucun fichier perdu et tout converge.

Graine fixée et rejouable : MIROIR_GRAINES="1,2,3" MIROIR_OPS=3000 pytest tests/test_aleatoire.py
Chaque graine paire joue un support insensible à la casse (comme Dropbox, OneDrive).
Chaque graine joue aussi le support Dropbox, branché au faux Dropbox HTTP (MIROIR_SUPPORTS="memoire,dropbox").
"""
from __future__ import annotations

import asyncio
import os
import random
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from faux_dropbox import FauxDropbox, Reseau, brancher, cle_d_essai
from qtpy6.miroir.support import Support
from qtpy6.miroir.support_dropbox import SupportDropbox
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.miroir.synchroniseur import EN_ATTENTE, Synchroniseur
from outils import arbre

GRAINES = [int(g) for g in os.environ.get("MIROIR_GRAINES", "1,2,3,4").split(",")]
N_OPS = int(os.environ.get("MIROIR_OPS", "3000"))
SUPPORTS = os.environ.get("MIROIR_SUPPORTS", "memoire,dropbox").split(",")
RACINE = "/Essais W1284"
HORS_RACINE = {"/Autre/secret.txt": b"hors racine", "/Essais W1284 bis/a.txt": b"meme prefixe"}
NOMS = ["a.txt", "A.txt", "b.txt", "dos/c.txt", "dos/C.txt", "dos/sous/e.txt", "f.md"]
ALPHABET_QT = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
PARTIEL = b"PARTIEL:"


@dataclass
class EcritureLente:
    """Un enregistrement sûr (QSaveFile) en cours : temporaire ouvert, fichier final pas encore remplacé."""
    final: str
    temp: str
    jeton: bytes
    remplace: bytes | None          # contenu du fichier final quand l'application l'a ouvert


@dataclass
class Appareil:
    nom: str
    cache: Path
    support: Support
    horloge: object
    reseau: SupportMemoire | Reseau          # coupe, p_coupure_avant, p_coupure_apres
    sync: Synchroniseur = field(init=False)
    tache: asyncio.Task[bool] | None = None
    lentes: dict[str, EcritureLente] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.cache.mkdir(parents=True, exist_ok=True)
        self.sync = Synchroniseur(self.cache, self.support, horloge=self.horloge)  # type: ignore[arg-type]

    def contenu(self, chemin: str) -> bytes | None:
        p = self.cache / chemin
        return p.read_bytes() if p.is_file() else None

    async def arreter(self) -> None:
        if self.tache is not None and not self.tache.done():
            self.tache.cancel()
        if self.tache is not None:
            await asyncio.gather(self.tache, return_exceptions=True)
        self.tache = None


class Partie:
    def __init__(self, graine: int, dossier: Path, genre: str = "memoire", sans_signal: float = 0.0) -> None:
        self.rng = random.Random(graine)
        self.sans_signal = sans_signal      # part des gestes que l'application ne signale pas (observer() les constate)
        self.dossier = dossier
        self.genre = genre
        self.espace: EspaceMemoire | FauxDropbox = EspaceMemoire(sensible_casse=(graine % 2 == 1))
        self.instant = datetime(2026, 12, 6, 20, 0)
        self.compteur = 0
        self.vides = 0
        self.hors_session = 0
        # contenu -> "vivante" | "remplacee" (l'application l'a vue puis écrasée ou supprimée) | "excusee"
        self.versions: dict[bytes, str] = {}
        self.appareils = []
        if genre == "dropbox":
            faux = self.espace = FauxDropbox(RACINE)
            for chemin, donnees in HORS_RACINE.items():
                faux.poser(chemin, donnees)
        for i, n in enumerate(("A", "B")):
            if genre == "dropbox":
                reseau = faux.reseaux[n] = Reseau(graine=graine * 10 + i, p_coupure_avant=0.03, p_coupure_apres=0.03,
                                                  pas_max=3)
                self.appareils.append(Appareil(n, dossier / n, SupportDropbox(cle_d_essai(n), RACINE), self.horloge,
                                               reseau))
            else:
                support = SupportMemoire(self.espace, graine=graine * 10 + i, p_coupure_avant=0.03,
                                         p_coupure_apres=0.03, pas_max=3)
                self.appareils.append(Appareil(n, dossier / n, support, self.horloge, support))
        self.joues: dict[str, int] = {}

    def horloge(self) -> datetime:
        return self.instant

    def jeton(self, appareil: Appareil) -> bytes:
        self.compteur += 1
        jeton = f"{appareil.nom}{self.compteur}".encode()
        self.versions[jeton] = "vivante"
        return jeton

    def remplacer(self, contenu: bytes | None) -> None:
        if contenu is not None and contenu in self.versions:
            self.versions[contenu] = "remplacee"

    def visibles(self, ap: Appareil) -> dict[str, bytes]:
        """Les fichiers que l'application voit : sans les temporaires, reconnus ou déclarés."""
        return arbre(ap.cache, ignorer=lambda c: c in ap.sync.journal.temporaires)

    def occupe(self, appareil: Appareil, chemin: str) -> bool:
        return chemin in appareil.lentes

    # ---------------------------------------------------------------- gestes de l'application
    def muet(self) -> bool:
        """Ce geste n'est pas signalé : une application ordinaire, que seul observer() voit faire."""
        return self.sans_signal > 0 and self.rng.random() < self.sans_signal

    def ecrire(self, ap: Appareil) -> None:
        chemin = self.rng.choice(NOMS)
        if self.occupe(ap, chemin):
            return
        p = ap.cache / chemin
        p.parent.mkdir(parents=True, exist_ok=True)
        muet = self.muet()
        if not muet:
            ap.sync.signaler_ouverture(chemin)
        self.remplacer(ap.contenu(chemin))
        p.write_bytes(self.jeton(ap))
        if not muet:
            ap.sync.signaler_fermeture(chemin)

    def commencer_lente(self, ap: Appareil) -> None:
        chemin = self.rng.choice(NOMS)
        if self.occupe(ap, chemin):
            return
        temp = chemin + "." + "".join(self.rng.choice(ALPHABET_QT) for _ in range(6))
        ap.sync.signaler_ouverture(chemin)
        ap.sync.signaler_temporaire(temp)
        (ap.cache / temp).parent.mkdir(parents=True, exist_ok=True)
        jeton = f"{ap.nom}L{self.compteur + 1}".encode()
        self.compteur += 1
        (ap.cache / temp).write_bytes(PARTIEL + jeton[:2])
        ap.lentes[chemin] = EcritureLente(chemin, temp, jeton, ap.contenu(chemin))

    def finir_lente(self, ap: Appareil) -> None:
        if not ap.lentes:
            return
        chemin = self.rng.choice(sorted(ap.lentes))
        lente = ap.lentes.pop(chemin)
        (ap.cache / lente.temp).write_bytes(lente.jeton)
        ap.sync.signaler_fermeture(lente.temp)
        self.versions[lente.jeton] = "vivante"
        self.remplacer(lente.remplace)
        os.replace(ap.cache / lente.temp, ap.cache / chemin)
        ap.sync.signaler_renommage(lente.temp, chemin)
        ap.sync.signaler_fermeture(chemin)

    def supprimer(self, ap: Appareil) -> None:
        presents = sorted(self.visibles(ap))
        presents = [c for c in presents if not self.occupe(ap, c)]
        if not presents:
            return
        chemin = self.rng.choice(presents)
        self.remplacer(ap.contenu(chemin))
        (ap.cache / chemin).unlink()
        if not self.muet():
            ap.sync.signaler_suppression(chemin)

    def renommer(self, ap: Appareil) -> None:
        presents = [c for c in sorted(self.visibles(ap)) if not self.occupe(ap, c)]
        if not presents:
            return
        ancien = self.rng.choice(presents)
        nouveau = self.rng.choice(NOMS)
        if nouveau == ancien or (ap.cache / nouveau).exists() or self.occupe(ap, nouveau):
            return
        (ap.cache / nouveau).parent.mkdir(parents=True, exist_ok=True)
        os.rename(ap.cache / ancien, ap.cache / nouveau)
        if not self.muet():
            ap.sync.signaler_renommage(ancien, nouveau)

    def observer(self, ap: Appareil) -> None:
        ap.sync.observer()

    # ---------------------------------------------------------------- réseau, arrêts, cache vidé
    def lancer_passe(self, ap: Appareil) -> None:
        if ap.tache is None or ap.tache.done():
            ap.tache = asyncio.get_running_loop().create_task(ap.sync.synchroniser())

    def basculer_reseau(self, ap: Appareil) -> None:
        ap.reseau.coupe = not ap.reseau.coupe

    async def redemarrer(self, ap: Appareil) -> None:
        await ap.arreter()
        ap.lentes.clear()                              # l'application meurt : ses temporaires restent sur le disque
        ap.sync = Synchroniseur(ap.cache, ap.support, horloge=self.horloge)

    def en_surete(self, ap: Appareil) -> set[bytes]:
        """Versions vivantes sur le support ou dans un AUTRE cache (la corbeille distante ne compte pas)."""
        connus = set(self.espace.contenus().values())
        for autre in self.appareils:
            if autre is not ap:
                connus |= set(arbre(autre.cache).values())
        return connus

    async def supprimer_hors_session(self, ap: Appareil) -> None:
        """Un fichier disparaît sans que l'application l'ait signalé (plantage entre l'unlink et le signal, ou geste
        fait application fermée), puis redémarrage. Ce n'est pas une suppression VUE (règle 1) : rien ne part, le
        fichier revient ; la version reste « vivante ». Seule une version que rien d'autre ne tenait est excusée."""
        presents = [c for c in sorted(self.visibles(ap)) if not self.occupe(ap, c)]
        if not presents:
            return
        await ap.arreter()
        chemin = self.rng.choice(presents)
        contenu = ap.contenu(chemin)
        if contenu not in self.en_surete(ap) and self.versions.get(contenu) == "vivante":
            self.versions[contenu] = "excusee"         # jamais envoyée, effacée hors de l'application
        (ap.cache / chemin).unlink()
        self.hors_session += 1
        await self.redemarrer(ap)

    async def vider_cache(self, ap: Appareil) -> None:
        await ap.arreter()
        ap.lentes.clear()
        # en sûreté = vivante sur le support ou dans l'autre cache ; la corbeille distante ne compte pas (une version
        # vivante peut y être passée par un renommage envoyé en corbeille + création)
        connus = self.en_surete(ap)
        for contenu in self.visibles(ap).values():
            if contenu not in connus and self.versions.get(contenu) == "vivante":
                self.versions[contenu] = "excusee"     # jamais envoyée : perdue avec le navigateur (§ 7)
        self.vides += 1
        os.rename(ap.cache, self.dossier / f"vide_{ap.nom}_{self.vides}")
        ap.cache.mkdir()
        ap.sync = Synchroniseur(ap.cache, ap.support, horloge=self.horloge)

    # ---------------------------------------------------------------- partie
    async def jouer(self, n_ops: int) -> None:
        actions = {
            "ecrire": 20, "commencer_lente": 4, "finir_lente": 5, "supprimer": 6, "renommer": 6,
            "lancer_passe": 30, "laisser_tourner": 25, "basculer_reseau": 3, "redemarrer": 1, "vider_cache": 0.3,
            "supprimer_hors_session": 1,
        }
        if self.sans_signal > 0:
            actions["observer"] = 15
        noms, poids = list(actions), list(actions.values())
        for _ in range(n_ops):
            self.instant += timedelta(seconds=self.rng.randint(0, 40))
            action = self.rng.choices(noms, poids)[0]
            self.joues[action] = self.joues.get(action, 0) + 1
            ap = self.rng.choice(self.appareils)
            if action == "laisser_tourner":
                for _ in range(self.rng.randint(1, 30)):
                    await asyncio.sleep(0)
            elif action in ("redemarrer", "vider_cache", "supprimer_hors_session"):
                await getattr(self, action)(ap)
            else:
                getattr(self, action)(ap)
        await self.finir()

    async def finir(self) -> None:
        for ap in self.appareils:
            while ap.lentes:
                self.finir_lente(ap)
            await ap.arreter()
            ap.reseau.coupe = False
            ap.reseau.p_coupure_avant = ap.reseau.p_coupure_apres = 0.0
            ap.sync.observer()
        for _ in range(40):
            avant = self.espace.seq
            resultats = [await ap.sync.synchroniser() for ap in self.appareils]
            if all(resultats) and self.espace.seq == avant:
                return
        raise AssertionError("pas de convergence en 40 tours")

    def verifier(self) -> None:
        distant = self.espace.contenus()
        for ap in self.appareils:
            local = self.visibles(ap)
            assert local == distant, f"{ap.nom} ne converge pas : {sorted(set(local) ^ set(distant))}"
            assert not [c for c in local if ap.sync.etat(c) == EN_ATTENTE]
        vivants = set(distant.values())
        perdues = sorted(v for v, etat in self.versions.items() if etat == "vivante" and v not in vivants)
        assert not perdues, f"versions perdues : {perdues[:10]}"
        temporaires = [n for n in self.espace.noms_ecrits if any(n.startswith(c + ".") and len(n) == len(c) + 7
                                                                 for c in NOMS)]
        assert not temporaires, f"temporaires envoyés : {temporaires}"
        assert not [d for d in self.espace.contenus_ecrits if d.startswith(PARTIEL)], "contenu partiel envoyé"
        if isinstance(self.espace, FauxDropbox):
            hors = {c: d for c, d in self.espace.tout().items() if not c.lower().startswith(RACINE.lower() + "/")}
            assert hors == HORS_RACINE, f"hors de la racine touché : {hors}"


@pytest.mark.parametrize("genre", SUPPORTS)
@pytest.mark.parametrize("graine", GRAINES)
def test_suite_au_hasard(graine: int, genre: str, tmp_path: Path) -> None:
    partie = Partie(graine, tmp_path, genre)
    with brancher(partie.espace) if isinstance(partie.espace, FauxDropbox) else nullcontext():
        asyncio.run(partie.jouer(N_OPS))
        partie.verifier()
    vivantes = sum(1 for e in partie.versions.values() if e == "vivante")
    print(f"\n{genre}, graine {graine} : {N_OPS} opérations, casse {'sensible' if partie.espace.sensible_casse else 'insensible'},"
          f" {len(partie.versions)} versions dont {vivantes} vivantes, {partie.vides} caches vidés, "
          f"{partie.hors_session} suppressions hors session, "
          f"{len(partie.espace.corbeille)} à la corbeille distante ; {partie.joues}")


@pytest.mark.parametrize("genre", SUPPORTS)
@pytest.mark.parametrize("graine", GRAINES)
def test_suite_au_hasard_sans_signal(graine: int, genre: str, tmp_path: Path) -> None:
    """La même partie, la moitié des gestes non signalés : observer() les rattrape sans rien perdre ([CAD-7], étape 2)."""
    partie = Partie(graine, tmp_path, genre, sans_signal=0.5)
    with brancher(partie.espace) if isinstance(partie.espace, FauxDropbox) else nullcontext():
        asyncio.run(partie.jouer(N_OPS))
        partie.verifier()
    print(f"\n{genre} sans signal, graine {graine} : {partie.joues}")
