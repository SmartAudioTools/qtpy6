"""Support Dropbox, mode « clé d'application » : le dossier d'application du propriétaire (le professeur), fermé sur
une racine (« /Essais W1284 », le dossier d'un élève…), sans compte pour l'utilisateur (décision 4 du plan, § 13).

Le client est ``qtpy6.miroir.dropbox.Client`` (celui dont hérite aussi le lecteur de SmartTeacher) : clé donnée par
l'appelant, jeton renouvelé, transport sur QtNetwork (même code en natif et dans la page), en-tête Dropbox-API-Arg échappé. Ce module n'en
ajoute que la traduction du contrat de ``Support`` en routes de l'API v2 :
  - écrire : files/upload, mode ``add`` (création) ou ``update`` sur la révision, ``strict_conflict`` : sans lui,
    Dropbox écrit une mise à jour dont la cible a été effacée et accepte un contenu identique sur une révision
    périmée ; avec lui, tout écart de révision est un refus, et rien n'est écrasé ;
  - corbeille : files/delete_v2 avec ``parent_rev`` (refusé si le fichier a changé ; Dropbox le garde 30 jours) ;
  - déplacer : files/move_v2 après lecture de la révision (move_v2 n'en prend pas) ;
  - curseur : list_folder/get_latest_cursor récursif, puis list_folder/continue ; ``reset`` → CurseurPerime ;
  - réseau absent, réponse perdue, 429 ou 5xx → Coupure ; chemin absent → Introuvable (ou None pour info).
Dropbox ne distingue pas la casse (``sensible_casse = False``) ; les entrées portent la casse du service
(``path_display``), relative à la racine.
"""
from __future__ import annotations

import json
from typing import Any

from .chemins import normaliser
from .dropbox import Client
from .support import Changement, Conflit, Coupure, CurseurPerime, Entree, ErreurSupport, Introuvable, Support

class _Refus(Exception):
    """Une réponse 409 : ``resume`` est l'error_summary de Dropbox (« path/not_found/.. »)."""

    def __init__(self, resume: str) -> None:
        super().__init__(resume)
        self.resume = resume


class SupportDropbox(Support):
    """Le dossier ``racine`` du dossier d'application dont ``cle`` est la clé (celle que l'appelant tient, jamais écrite)."""

    sensible_casse = False

    def __init__(self, cle: str, racine: str) -> None:
        self.client = Client(cle)     # la clé n'est gardée qu'en mémoire, par le client
        r = normaliser(racine)
        self._racine = "/" + r if r else ""             # « » : tout le dossier d'application

    def __repr__(self) -> str:                          # jamais la clé ni le jeton
        return f"SupportDropbox({self._racine or '/'!r})"

    # ---------------------------------------------------------------- chemins
    def _absolu(self, chemin: str, dossier: bool = False) -> str:
        """Chemin Dropbox sous la racine ; « .. » refusé par normaliser, « » refusé pour un fichier."""
        relatif = normaliser(chemin)
        if not relatif and not dossier:
            raise ValueError(f"chemin vide : {chemin!r}")
        return self._racine + "/" + relatif if relatif else self._racine

    def _relatif(self, meta: dict[str, Any]) -> str | None:
        """Chemin relatif à la racine, casse du service ; None hors de la racine (ou la racine elle-même)."""
        affiche = meta.get("path_display") or meta["path_lower"]
        if not self._racine:
            return affiche[1:] or None
        if affiche[:len(self._racine) + 1].lower() != self._racine.lower() + "/":
            return None
        return affiche[len(self._racine) + 1:] or None

    def _entree(self, meta: dict[str, Any]) -> Entree | None:
        chemin = self._relatif(meta)
        if chemin is None:
            return None
        if meta.get(".tag") == "folder":  # files/upload rend un FileMetadata sans « .tag » (essai réel du 07/12)
            return Entree(chemin, "", 0, dossier=True)
        return Entree(chemin, meta["rev"], int(meta.get("size", 0)))

    # ---------------------------------------------------------------- requêtes
    async def _route(self, route: str, arg: dict[str, Any], corps: bytes | None = None) -> tuple[Any, bytes]:
        """Un appel de l'API v2 : (résultat JSON, octets du corps). 409 → _Refus ; réseau, 429, 5xx → Coupure."""
        try:
            r = await self.client.route(route, arg, corps)
        except PermissionError as erreur:
            raise ErreurSupport(str(erreur)) from None
        except OSError:
            raise Coupure("Dropbox injoignable ou réponse perdue") from None
        if 200 <= r.statut < 300:
            if route == "files/download":
                return r.resultat(), r.octets
            return r.json(), r.octets
        if r.statut == 409:
            try:
                resume = r.json().get("error_summary", "")
            except ValueError:
                resume = r.texte()
            raise _Refus(resume)
        if r.statut == 429 or r.statut >= 500:
            raise Coupure(f"Dropbox {route} : {r.statut}")  # rien n'est à conclure, comme un réseau absent
        raise ErreurSupport(f"Dropbox {route} : {r.statut} {r.texte()[:200]}")  # 401 deux fois compris

    async def _pages(self, premiere: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        page, entrees = premiere, list(premiere["entries"])
        while page.get("has_more"):
            page, _ = await self._route("files/list_folder/continue", {"cursor": page["cursor"]})
            entrees += page["entries"]
        return entrees, page["cursor"]

    # ---------------------------------------------------------------- contrat
    async def info(self, chemin: str) -> Entree | None:
        try:
            meta, _ = await self._route("files/get_metadata", {"path": self._absolu(chemin)})
        except _Refus as refus:
            if "not_found" in refus.resume:
                return None
            raise ErreurSupport(refus.resume) from None
        return self._entree(meta)

    async def lister(self, dossier: str = "", recursif: bool = False) -> list[Entree]:
        try:
            premiere, _ = await self._route("files/list_folder", {"path": self._absolu(dossier, True),
                                                                   "recursive": recursif})
        except _Refus as refus:
            if "not_found" in refus.resume:
                return []                                # dossier (ou racine) pas encore créé
            raise ErreurSupport(refus.resume) from None
        entrees = [self._entree(m) for m in (await self._pages(premiere))[0] if m[".tag"] in ("file", "folder")]
        return [e for e in entrees if e is not None and not (recursif and e.dossier)]

    async def lire(self, chemin: str) -> tuple[bytes, Entree]:
        try:
            meta, octets = await self._route("files/download", {"path": self._absolu(chemin)})
        except _Refus as refus:
            if "not_found" in refus.resume or "not_file" in refus.resume:
                raise Introuvable(chemin) from None
            raise ErreurSupport(refus.resume) from None
        entree = self._entree(meta)
        assert entree is not None
        return octets, entree

    async def ecrire(self, chemin: str, donnees: bytes, revision_attendue: str | None) -> Entree:
        mode: Any = "add" if revision_attendue is None else {".tag": "update", "update": revision_attendue}
        try:
            meta, _ = await self._route("files/upload", {"path": self._absolu(chemin), "mode": mode,
                                                         "autorename": False, "mute": True, "strict_conflict": True},
                                        bytes(donnees))
        except _Refus as refus:
            if "conflict" in refus.resume:
                raise Conflit(normaliser(chemin), await self.info(chemin)) from None
            raise ErreurSupport(refus.resume) from None
        entree = self._entree(meta)
        assert entree is not None
        return entree

    async def deplacer(self, source: str, cible: str, revision_attendue: str) -> Entree:
        de, vers = self._absolu(source), self._absolu(cible)
        actuelle = await self.info(source)
        if actuelle is None or actuelle.dossier or actuelle.revision != revision_attendue:
            raise Conflit(normaliser(source), actuelle)
        try:
            if de != vers and de.lower() == vers.lower():
                # casse seule : move_v2 la refuse (« to/conflict », essai réel du 07/12) ; deux déplacements par un nom
                # de passage dans le même dossier, sans autre effet qu'un instant sous ce nom si le réseau coupe
                passage = f"{de}.casse-{revision_attendue[:8]}"
                await self._route("files/move_v2", {"from_path": de, "to_path": passage, "autorename": False})
                de = passage
            resultat, _ = await self._route("files/move_v2", {"from_path": de, "to_path": vers, "autorename": False})
        except _Refus as refus:
            if refus.resume.startswith("from_lookup"):
                raise Conflit(normaliser(source), await self.info(source)) from None
            if refus.resume.startswith("to/"):
                raise Conflit(normaliser(cible), await self.info(cible)) from None
            raise ErreurSupport(refus.resume) from None
        entree = self._entree(resultat["metadata"])
        assert entree is not None
        return entree

    async def mettre_a_la_corbeille(self, chemin: str, revision_attendue: str) -> None:
        try:
            await self._route("files/delete_v2", {"path": self._absolu(chemin), "parent_rev": revision_attendue})
        except _Refus:
            # parent_rev différent, fichier absent ou devenu dossier : rien n'est effacé
            raise Conflit(normaliser(chemin), await self.info(chemin)) from None

    async def curseur(self) -> str:
        arg = {"path": self._racine, "recursive": True, "include_deleted": True}
        try:
            resultat, _ = await self._route("files/list_folder/get_latest_cursor", arg)
        except _Refus as refus:
            if "not_found" not in refus.resume:
                raise ErreurSupport(refus.resume) from None
            try:                                         # racine pas encore créée : on la crée, vide
                await self._route("files/create_folder_v2", {"path": self._racine, "autorename": False})
            except _Refus as deja:
                if "conflict" not in deja.resume:
                    raise ErreurSupport(deja.resume) from None
            resultat, _ = await self._route("files/list_folder/get_latest_cursor", arg)
        return resultat["cursor"]

    async def changements(self, curseur: str) -> tuple[list[Changement], str]:
        try:
            premiere, _ = await self._route("files/list_folder/continue", {"cursor": curseur})
            entrees, suivant = await self._pages(premiere)
        except _Refus as refus:
            # reset : Dropbox ne sait plus ; not_found : la racine a disparu depuis. Tout relister.
            raise CurseurPerime(refus.resume) from None
        derniers: dict[str, Changement] = {}
        for meta in entrees:
            chemin = self._relatif(meta)
            if chemin is None or meta[".tag"] == "folder":
                continue                                 # un dossier créé n'est pas un fichier changé
            cle = chemin.casefold()
            derniers.pop(cle, None)
            derniers[cle] = Changement(chemin, self._entree(meta) if meta[".tag"] == "file" else None)
        return list(derniers.values()), suivant
