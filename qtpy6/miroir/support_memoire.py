"""Support témoin en mémoire : un « nuage » partagé (`EspaceMemoire`) et des vues par appareil (`SupportMemoire`).

La vue simule le réseau : coupure franche (`coupe`), coupure au hasard avant l'opération (rien n'est fait) ou après
(fait, mais la réponse se perd), lenteur (la main est rendue à la boucle entre la demande et la réponse, ce qui
entrelace les appareils). L'espace peut être insensible à la casse, comme Dropbox et OneDrive.
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

from .chemins import cle, normaliser, sous
from .support import Changement, Conflit, Coupure, CurseurPerime, Entree, Introuvable, Support


@dataclass
class _Fichier:
    chemin: str
    donnees: bytes
    revision: str


class EspaceMemoire:
    """L'état du nuage, partagé par toutes les vues."""

    def __init__(self, sensible_casse: bool = True) -> None:
        self.sensible_casse = sensible_casse
        self._fichiers: dict[str, _Fichier] = {}
        self.corbeille: list[tuple[str, bytes, str]] = []         # (chemin, contenu, révision), jamais vidée
        self.seq = 0                                               # numéro du dernier changement
        self._journal: list[tuple[int, str, Entree | None]] = []
        self.oublie_avant = 0                                      # changements plus anciens : CurseurPerime
        self.noms_ecrits: set[str] = set()                         # pour les tests : tout nom jamais écrit
        self.contenus_ecrits: set[bytes] = set()                   # pour les tests : tout contenu jamais écrit

    # ---------------------------------------------------------------- aides
    def _cle(self, chemin: str) -> str:
        return cle(chemin, self.sensible_casse)

    def _entree(self, f: _Fichier) -> Entree:
        return Entree(f.chemin, f.revision, len(f.donnees))

    def _noter(self, chemin: str, entree: Entree | None) -> None:
        self.seq += 1
        self._journal.append((self.seq, chemin, entree))

    def _revision(self) -> str:
        return f"m{self.seq + 1}"

    def contenus(self) -> dict[str, bytes]:
        """Pour les tests : chemin (casse d'origine) → contenu des fichiers vivants."""
        return {f.chemin: f.donnees for f in self._fichiers.values()}

    # ---------------------------------------------------------------- opérations (synchrones, atomiques)
    def info(self, chemin: str) -> Entree | None:
        f = self._fichiers.get(self._cle(chemin))
        return self._entree(f) if f else None

    def lister(self, dossier: str, recursif: bool) -> list[Entree]:
        dossier = normaliser(dossier)
        cle_dossier = self._cle(dossier) if dossier else ""
        resultat: dict[str, Entree] = {}
        for k, f in sorted(self._fichiers.items()):
            if not sous(k, cle_dossier):
                continue
            if recursif:
                resultat[k] = self._entree(f)
                continue
            reste = f.chemin[len(dossier) + 1:] if dossier else f.chemin
            if "/" in reste:
                nom = (dossier + "/" if dossier else "") + reste.split("/")[0]
                resultat.setdefault(self._cle(nom), Entree(nom, "", 0, dossier=True))
            else:
                resultat[k] = self._entree(f)
        return list(resultat.values())

    def lire(self, chemin: str) -> tuple[bytes, Entree]:
        f = self._fichiers.get(self._cle(chemin))
        if f is None:
            raise Introuvable(chemin)
        return f.donnees, self._entree(f)

    def ecrire(self, chemin: str, donnees: bytes, revision_attendue: str | None) -> Entree:
        chemin = normaliser(chemin)
        k = self._cle(chemin)
        f = self._fichiers.get(k)
        if (f.revision if f else None) != revision_attendue:
            raise Conflit(chemin, self._entree(f) if f else None)
        nom = f.chemin if f else chemin                            # un écrasement garde la casse d'origine
        nouveau = _Fichier(nom, bytes(donnees), self._revision())
        self._fichiers[k] = nouveau
        self.noms_ecrits.add(nom)
        self.contenus_ecrits.add(nouveau.donnees)
        entree = self._entree(nouveau)
        self._noter(nom, entree)
        return entree

    def deplacer(self, source: str, cible: str, revision_attendue: str) -> Entree:
        source, cible = normaliser(source), normaliser(cible)
        ks, kc = self._cle(source), self._cle(cible)
        f = self._fichiers.get(ks)
        if f is None or f.revision != revision_attendue:
            raise Conflit(source, self._entree(f) if f else None)
        if kc != ks and kc in self._fichiers:
            raise Conflit(cible, self._entree(self._fichiers[kc]))
        del self._fichiers[ks]
        nouveau = _Fichier(cible, f.donnees, self._revision())
        self._fichiers[kc] = nouveau
        self.noms_ecrits.add(cible)
        self._noter(f.chemin, None)
        entree = self._entree(nouveau)
        self._noter(cible, entree)
        return entree

    def mettre_a_la_corbeille(self, chemin: str, revision_attendue: str) -> None:
        k = self._cle(chemin)
        f = self._fichiers.get(k)
        if f is None or f.revision != revision_attendue:
            raise Conflit(chemin, self._entree(f) if f else None)
        del self._fichiers[k]
        self.corbeille.append((f.chemin, f.donnees, f.revision))
        self._noter(f.chemin, None)

    def changements(self, curseur: str) -> tuple[list[Changement], str]:
        depuis = int(curseur)
        if depuis < self.oublie_avant:
            raise CurseurPerime(curseur)
        derniers: dict[str, Changement] = {}
        for seq, chemin, entree in self._journal:
            if seq > depuis:
                derniers.pop(self._cle(chemin), None)
                derniers[self._cle(chemin)] = Changement(chemin, entree)
        return list(derniers.values()), str(self.seq)


class SupportMemoire(Support):
    """Une vue de l'espace depuis un appareil, avec son propre réseau simulé."""

    def __init__(self, espace: EspaceMemoire | None = None, *, coupe: bool = False, graine: int = 0,
                 p_coupure_avant: float = 0.0, p_coupure_apres: float = 0.0, pas_max: int = 0) -> None:
        self.espace = espace if espace is not None else EspaceMemoire()
        self.coupe = coupe
        self.p_coupure_avant = p_coupure_avant
        self.p_coupure_apres = p_coupure_apres
        self.pas_max = pas_max
        self._rng = random.Random(graine)

    @property
    def sensible_casse(self) -> bool:  # type: ignore[override]
        return self.espace.sensible_casse

    async def _attendre(self) -> None:
        if self.pas_max:
            for _ in range(self._rng.randint(1, self.pas_max)):
                await asyncio.sleep(0)

    async def _aller(self) -> None:
        await self._attendre()
        if self.coupe or (self.p_coupure_avant and self._rng.random() < self.p_coupure_avant):
            raise Coupure("réseau absent")

    async def _retour(self) -> None:
        if self.p_coupure_apres and self._rng.random() < self.p_coupure_apres:
            raise Coupure("réponse perdue")
        await self._attendre()
        if self.coupe:
            raise Coupure("réponse perdue (coupure pendant l'attente)")

    async def info(self, chemin: str) -> Entree | None:
        await self._aller()
        r = self.espace.info(chemin)
        await self._retour()
        return r

    async def lister(self, dossier: str = "", recursif: bool = False) -> list[Entree]:
        await self._aller()
        r = self.espace.lister(dossier, recursif)
        await self._retour()
        return r

    async def lire(self, chemin: str) -> tuple[bytes, Entree]:
        await self._aller()
        r = self.espace.lire(chemin)
        await self._retour()
        return r

    async def ecrire(self, chemin: str, donnees: bytes, revision_attendue: str | None) -> Entree:
        await self._aller()
        r = self.espace.ecrire(chemin, donnees, revision_attendue)
        await self._retour()
        return r

    async def deplacer(self, source: str, cible: str, revision_attendue: str) -> Entree:
        await self._aller()
        r = self.espace.deplacer(source, cible, revision_attendue)
        await self._retour()
        return r

    async def mettre_a_la_corbeille(self, chemin: str, revision_attendue: str) -> None:
        await self._aller()
        self.espace.mettre_a_la_corbeille(chemin, revision_attendue)
        await self._retour()

    async def curseur(self) -> str:
        await self._aller()
        r = str(self.espace.seq)
        await self._retour()
        return r

    async def changements(self, curseur: str) -> tuple[list[Changement], str]:
        await self._aller()
        r = self.espace.changements(curseur)
        await self._retour()
        return r
