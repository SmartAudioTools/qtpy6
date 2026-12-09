"""Chemins d'un support : relatifs, séparés par « / », sans « / » initial ; clé de comparaison selon la casse."""
from __future__ import annotations


def normaliser(chemin: str) -> str:
    """« /dos//a.txt » → « dos/a.txt » ; refuse « .. » (on ne sort jamais de la racine)."""
    morceaux = [m for m in chemin.replace("\\", "/").split("/") if m not in ("", ".")]
    if ".." in morceaux:
        raise ValueError(f"chemin hors de la racine : {chemin!r}")
    return "/".join(morceaux)


def cle(chemin: str, sensible_casse: bool) -> str:
    """Ce qui identifie un fichier sur le support : le chemin, ou sa forme sans casse (Dropbox, OneDrive)."""
    chemin = normaliser(chemin)
    return chemin if sensible_casse else chemin.casefold()


def parent(chemin: str) -> str:
    chemin = normaliser(chemin)
    return chemin.rpartition("/")[0]


def sous(chemin: str, dossier: str) -> bool:
    """`chemin` est-il sous `dossier` (« » = racine) ?"""
    return dossier == "" or chemin.startswith(dossier + "/")
