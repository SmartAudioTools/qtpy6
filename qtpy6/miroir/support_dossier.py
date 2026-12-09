"""Support témoin « dossier local » : un dossier du disque joue le nuage.

Révisions et curseur sont simulés honnêtement : tenus dans `<racine>/.support/etat.json`, et une modification faite
DANS le dossier par un autre programme (hors du support) est vue à l'opération suivante (taille, date, puis empreinte),
elle change la révision et paraît dans les changements, comme sur un vrai service. La corbeille est
`<racine>/.support/corbeille/` ; rien n'est jamais effacé.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .chemins import normaliser, sous
from .support import Changement, Conflit, Coupure, Entree, Introuvable, Support

META = ".support"


class SupportDossier(Support):
    sensible_casse = True

    def __init__(self, racine: str | Path) -> None:
        self.racine = Path(racine)
        self.racine.mkdir(parents=True, exist_ok=True)
        self.coupe = False
        self._meta = self.racine / META
        self._meta.mkdir(exist_ok=True)
        fichier = self._meta / "etat.json"
        etat: dict[str, Any] = json.loads(fichier.read_text()) if fichier.exists() else {}
        self._seq: int = etat.get("seq", 0)
        self._fichiers: dict[str, list[Any]] = etat.get("fichiers", {})   # chemin -> [rév, taille, mtime_ns, sha]
        self._changements: list[list[Any]] = etat.get("changements", [])  # [seq, chemin, rév | None]

    # ---------------------------------------------------------------- état
    def _enregistrer(self) -> None:
        voisin = self._meta / "etat.json.nouveau"
        voisin.write_text(json.dumps({"seq": self._seq, "fichiers": self._fichiers, "changements": self._changements}))
        os.replace(voisin, self._meta / "etat.json")

    def _noter(self, chemin: str, revision: str | None) -> None:
        self._seq += 1
        self._changements.append([self._seq, chemin, revision])

    def _nouvelle_revision(self) -> str:
        return f"d{self._seq + 1}"

    def _empreinte(self, p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _rafraichir(self) -> None:
        """Voit ce qu'un autre programme a changé dans le dossier."""
        if self.coupe:
            raise Coupure("support coupé")
        vus: set[str] = set()
        change = False
        for racine, dossiers, fichiers in os.walk(self.racine):
            if Path(racine) == self.racine:
                dossiers[:] = [d for d in dossiers if d != META]
            for nom in fichiers:
                p = Path(racine, nom)
                chemin = p.relative_to(self.racine).as_posix()
                vus.add(chemin)
                st = p.stat()
                connu = self._fichiers.get(chemin)
                if connu and connu[1] == st.st_size and connu[2] == st.st_mtime_ns:
                    continue
                sha = self._empreinte(p)
                if connu and connu[3] == sha:
                    connu[1], connu[2] = st.st_size, st.st_mtime_ns
                    change = True
                    continue
                rev = self._nouvelle_revision()
                self._fichiers[chemin] = [rev, st.st_size, st.st_mtime_ns, sha]
                self._noter(chemin, rev)
                change = True
        for chemin in [c for c in self._fichiers if c not in vus]:
            del self._fichiers[chemin]
            self._noter(chemin, None)
            change = True
        if change:
            self._enregistrer()

    def _entree(self, chemin: str) -> Entree | None:
        connu = self._fichiers.get(chemin)
        return Entree(chemin, connu[0], connu[1]) if connu else None

    def _poser(self, chemin: str, donnees: bytes) -> Entree:
        cible = self.racine / chemin
        cible.parent.mkdir(parents=True, exist_ok=True)
        voisin = self._meta / "ecriture.nouveau"
        voisin.write_bytes(donnees)
        os.replace(voisin, cible)
        st = cible.stat()
        rev = self._nouvelle_revision()
        self._fichiers[chemin] = [rev, st.st_size, st.st_mtime_ns, hashlib.sha256(donnees).hexdigest()]
        self._noter(chemin, rev)
        return Entree(chemin, rev, st.st_size)

    def _verifier(self, chemin: str, revision_attendue: str | None) -> None:
        actuelle = self._entree(chemin)
        if (actuelle.revision if actuelle else None) != revision_attendue:
            raise Conflit(chemin, actuelle)

    # ---------------------------------------------------------------- contrat
    async def info(self, chemin: str) -> Entree | None:
        self._rafraichir()
        return self._entree(normaliser(chemin))

    async def lister(self, dossier: str = "", recursif: bool = False) -> list[Entree]:
        self._rafraichir()
        dossier = normaliser(dossier)
        resultat: dict[str, Entree] = {}
        for chemin in sorted(self._fichiers):
            if not sous(chemin, dossier):
                continue
            reste = chemin[len(dossier) + 1:] if dossier else chemin
            if recursif or "/" not in reste:
                e = self._entree(chemin)
                assert e is not None
                resultat[chemin] = e
            else:
                nom = (dossier + "/" if dossier else "") + reste.split("/")[0]
                resultat.setdefault(nom, Entree(nom, "", 0, dossier=True))
        return list(resultat.values())

    async def lire(self, chemin: str) -> tuple[bytes, Entree]:
        self._rafraichir()
        chemin = normaliser(chemin)
        e = self._entree(chemin)
        if e is None:
            raise Introuvable(chemin)
        return (self.racine / chemin).read_bytes(), e

    async def ecrire(self, chemin: str, donnees: bytes, revision_attendue: str | None) -> Entree:
        self._rafraichir()
        chemin = normaliser(chemin)
        self._verifier(chemin, revision_attendue)
        e = self._poser(chemin, donnees)
        self._enregistrer()
        return e

    async def deplacer(self, source: str, cible: str, revision_attendue: str) -> Entree:
        self._rafraichir()
        source, cible = normaliser(source), normaliser(cible)
        self._verifier(source, revision_attendue)
        if cible in self._fichiers:
            raise Conflit(cible, self._entree(cible))
        (self.racine / cible).parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.racine / source, self.racine / cible)
        connu = self._fichiers.pop(source)
        self._noter(source, None)
        rev = self._nouvelle_revision()
        st = (self.racine / cible).stat()
        self._fichiers[cible] = [rev, st.st_size, st.st_mtime_ns, connu[3]]
        self._noter(cible, rev)
        self._enregistrer()
        return Entree(cible, rev, st.st_size)

    async def mettre_a_la_corbeille(self, chemin: str, revision_attendue: str) -> None:
        self._rafraichir()
        chemin = normaliser(chemin)
        self._verifier(chemin, revision_attendue)
        place = self._meta / "corbeille" / str(self._seq + 1) / chemin
        place.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.racine / chemin, place)
        del self._fichiers[chemin]
        self._noter(chemin, None)
        self._enregistrer()

    async def curseur(self) -> str:
        self._rafraichir()
        return str(self._seq)

    async def changements(self, curseur: str) -> tuple[list[Changement], str]:
        self._rafraichir()
        depuis = int(curseur)
        chemins: dict[str, None] = {}
        for seq, chemin, _ in self._changements:
            if seq > depuis:
                chemins.pop(chemin, None)
                chemins[chemin] = None
        return [Changement(c, self._entree(c)) for c in chemins], str(self._seq)
