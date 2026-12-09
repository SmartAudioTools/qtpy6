"""Noms des fichiers temporaires (jamais envoyés) et des copies de conflit."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

# QSaveFile et QTemporaryFile : « nom.XXXXXX », six caractères tirés de [A-Za-z0-9]. Pour ne pas prendre un vrai nom
# (« sauvegarde.backup ») pour un temporaire, on exige au moins deux classes parmi minuscule, majuscule, chiffre :
# un temporaire Qt d'une seule classe (environ 1,1 % des tirages) n'est reconnu que s'il a été DÉCLARÉ
# (`Synchroniseur.signaler_temporaire`, ce que fera la doublure de QSaveFile). Ce que la règle attrape à tort : un vrai
# fichier dont l'extension finale fait six caractères mêlant deux classes (« notes.Vers2b ») ; il reste visible,
# état « ignoré ».
_QT = re.compile(r"^.+\.([A-Za-z0-9]{6})$")
_AUTRES = (
    re.compile(r"\.tmp$", re.I), re.compile(r"~$"), re.compile(r"(^|/)~\$"), re.compile(r"(^|/)\.~lock\..*#$"),
    re.compile(r"(^|/)\.#"), re.compile(r"\.part$", re.I), re.compile(r"\.crdownload$", re.I),
)
_CONFLIT = re.compile(r"^(?P<base>.*?) \(conflit du \d\d-\d\d \d\dh\d\d(?: \d+)?\)$")


def est_temporaire(chemin: str) -> bool:
    nom = chemin.rpartition("/")[2]
    m = _QT.match(nom)
    if m:
        suffixe = m.group(1)
        classes = sum((any(c.islower() for c in suffixe), any(c.isupper() for c in suffixe),
                       any(c.isdigit() for c in suffixe)))
        if classes >= 2:
            return True
    return any(r.search(chemin) for r in _AUTRES)


def nom_de_conflit(chemin: str, quand: datetime, existe: Callable[[str], bool]) -> str:
    """« dos/a.txt » → « dos/a (conflit du JJ-MM HHhMM).txt », numéroté si le nom est pris (`existe`)."""
    dossier, _, nom = chemin.rpartition("/")
    base, point, ext = nom.rpartition(".")
    if not point or not base:
        base, ext = nom, ""
    m = _CONFLIT.match(base)
    if m:
        base = m.group("base")
    marque = quand.strftime("%d-%m %Hh%M")
    n = 1
    while True:
        etiquette = f" (conflit du {marque}{'' if n == 1 else f' {n}'})"
        candidat = base + etiquette + (f".{ext}" if ext else "")
        complet = f"{dossier}/{candidat}" if dossier else candidat
        if not existe(complet):
            return complet
        n += 1
