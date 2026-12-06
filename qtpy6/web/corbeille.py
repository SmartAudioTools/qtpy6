"""``QFile.moveToTrash`` dans le navigateur : Qt-WASM n'a pas de corbeille (``moveToTrash`` y rend False, le fichier
reste ; ``supportsMoveToTrash`` False). Celle-ci est celle d'un bureau Linux, la corbeille de freedesktop.org que Qt
emploie sous Unix : ``Trash/files/<nom>`` et sa fiche ``Trash/info/<nom>.trashinfo`` (chemin d'origine, date), sous
les données de l'utilisateur (``GenericDataLocation``). Avec un dossier persistant (``application(persistant=...)``,
devenu la maison de l'utilisateur), elle survit au rechargement de la page, et un explorateur de fichiers qui suit la
même norme la relit. Un nom déjà pris dans la corbeille y prend le suffixe de Qt (``nom-0001``).

Écart à Qt, voulu : un fichier hors du système de fichiers de la maison (un dossier non monté, ``/tmp``) y est
déplacé quand même, par copie puis suppression ; Qt sous Linux le mettrait dans la corbeille de son propre disque
(``.Trash-<uid>`` à sa racine), ce qui, dans la page, serait un dossier en mémoire, perdu au rechargement."""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import time
from typing import Any
from urllib.parse import quote


def deplacer(chemin: str) -> str | None:
    """Met ``chemin`` (fichier ou dossier) à la corbeille ; rend son chemin dans la corbeille, ou None (absent, refus)."""
    from qtpy6.QtCore import QStandardPaths  # noqa: PLC0415

    source = os.path.abspath(os.fspath(chemin))
    if not os.path.lexists(source) or source == "/":
        return None
    corbeille = os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation), "Trash")
    try:
        for sous in ("files", "info"):
            os.makedirs(os.path.join(corbeille, sous), mode=0o700, exist_ok=True)
        fiche, cible = _reserver(corbeille, source)
    except OSError:
        return None
    try:
        try:
            os.rename(source, cible)
        except OSError as erreur:
            if erreur.errno != errno.EXDEV:
                raise
            shutil.move(source, cible)  # d'un système de fichiers à un autre : copie puis suppression
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(fiche)
        return None
    return cible


def _reserver(corbeille: str, source: str) -> tuple[str, str]:
    """La fiche ``.trashinfo`` écrite et le chemin libre qu'elle réserve dans ``files`` : la fiche est créée en
    exclusif, deux appels ne prennent jamais le même nom ; un nom pris reçoit le suffixe de Qt, ``-0001``, ``-0002``…"""
    nom = os.path.basename(source.rstrip("/"))
    unique, n = nom, 0
    while True:
        if not os.path.lexists(os.path.join(corbeille, "files", unique)):
            fiche = os.path.join(corbeille, "info", unique + ".trashinfo")
            try:
                with open(fiche, "x", encoding="utf-8") as f:
                    f.write(f"[Trash Info]\nPath={quote(source, safe='/')}\n"
                            f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
                return fiche, os.path.join(corbeille, "files", unique)
            except FileExistsError:
                pass
        n += 1
        unique = f"{nom}-{n:04d}"


class _MoveToTrash:
    """``QFile.moveToTrash`` : statique (``QFile.moveToTrash(nom)``, la forme de retour de la liaison : bool sous
    PySide6, ``(ok, chemin dans la corbeille)`` sous PyQt6) et sur un objet (``fichier.moveToTrash()`` : le ferme, et
    son ``fileName()`` devient le chemin dans la corbeille, comme dans Qt)."""

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        if obj is None:
            return _statique
        return lambda: _sur_objet(obj)


def _statique(fileName: str, *_: Any) -> Any:  # noqa: N803 - le nom du paramètre de Qt
    from qtpy6 import PYQT6  # noqa: PLC0415

    cible = deplacer(fileName)
    return (cible is not None, cible or "") if PYQT6 else cible is not None


def _sur_objet(fichier: Any) -> bool:
    if not fichier.fileName():
        return False
    fichier.close()
    cible = deplacer(fichier.fileName())
    if cible is None:
        return False
    fichier.setFileName(cible)
    return True


def doubler() -> None:
    """Pose la corbeille sur le ``QFile`` de la liaison (donc aussi sur ``QSaveFile``, ``QTemporaryFile``), et ses alias
    snake_case de qtpy6."""
    import importlib  # noqa: PLC0415

    from qtpy6 import _binding  # noqa: PLC0415

    qfile = importlib.import_module(f"{_binding.API_NAME}.QtCore").QFile
    qfile.moveToTrash = _MoveToTrash()
    qfile.supportsMoveToTrash = staticmethod(lambda: True)
    qfile.move_to_trash = _binding._Alias(qfile.__dict__["moveToTrash"], "move_to_trash")
    qfile.supports_move_to_trash = _binding._Alias(qfile.__dict__["supportsMoveToTrash"], "supports_move_to_trash")
