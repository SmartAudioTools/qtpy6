"""Le contenu d'un nuage pour une vue Qt (la boîte de fichiers) : un ``QAbstractItemModel`` qui liste dossier par
dossier, à la demande (``Support.lister`` non récursif, en tâche de fond), sans rien écrire sur le disque.

Colonnes : nom, taille. Le chemin d'un élément (``chemin(index)``) est celui du support, relatif à sa racine."""
from __future__ import annotations

import asyncio
from typing import Any

from qtpy6.QtCore import QAbstractItemModel, QModelIndex, QPersistentModelIndex, Qt, Signal

from .qt import en_fond
from .support import ErreurSupport, Support

_Index = QModelIndex | QPersistentModelIndex


class _Noeud:
    __slots__ = ("chemin", "dossier", "taille", "parent", "enfants", "charge", "en_cours")

    def __init__(self, chemin: str, dossier: bool, taille: int, parent: _Noeud | None) -> None:
        self.chemin, self.dossier, self.taille, self.parent = chemin, dossier, taille, parent
        self.enfants: list[_Noeud] = []
        self.charge = not dossier            # un fichier n'a rien à charger
        self.en_cours = False

    @property
    def nom(self) -> str:
        return self.chemin.rsplit("/", 1)[-1]


class ModeleNuage(QAbstractItemModel):
    """``erreur(dossier, message)`` : une liste qui a échoué (réseau, droits) ; le dossier se relit à la demande."""

    erreur = Signal(str, str)
    charge = Signal(str)                     # un dossier vient d'être listé (``""`` : la racine)

    def __init__(self, support: Support, parent: Any = None) -> None:
        super().__init__(parent)
        self.support = support
        self._racine = _Noeud("", True, 0, None)
        self._taches: set[asyncio.Future[Any]] = set()

    # ------------------------------------------------------------------ structure
    def _noeud(self, index: _Index) -> _Noeud:
        return index.internalPointer() if index.isValid() else self._racine  # type: ignore[no-any-return]

    def index(self, ligne: int, colonne: int, parent: _Index = QModelIndex()) -> QModelIndex:
        n = self._noeud(parent)
        if 0 <= ligne < len(n.enfants) and 0 <= colonne < 2:
            return self.createIndex(ligne, colonne, n.enfants[ligne])
        return QModelIndex()

    def parent(self, index: _Index = QModelIndex()) -> QModelIndex:  # type: ignore[override]
        if not index.isValid():
            return QModelIndex()
        p = self._noeud(index).parent
        if p is None or p is self._racine or p.parent is None:
            return QModelIndex()
        return self.createIndex(p.parent.enfants.index(p), 0, p)

    def rowCount(self, parent: _Index = QModelIndex()) -> int:
        if parent.isValid() and parent.column() != 0:
            return 0
        return len(self._noeud(parent).enfants)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:
        return 2

    def hasChildren(self, parent: _Index = QModelIndex()) -> bool:
        n = self._noeud(parent)
        return n.dossier and (not n.charge or bool(n.enfants))

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        n = self._noeud(index)
        if role == Qt.ItemDataRole.DisplayRole:
            if index.column() == 0:
                return n.nom
            return "" if n.dossier else _taille(n.taille)
        if role == Qt.ItemDataRole.UserRole:
            return n.chemin
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Nom", "Taille")[section] if 0 <= section < 2 else None
        return None

    # ------------------------------------------------------------------ chargement à la demande
    def canFetchMore(self, parent: _Index) -> bool:
        n = self._noeud(parent)
        return n.dossier and not n.charge and not n.en_cours

    def fetchMore(self, parent: _Index) -> None:
        n = self._noeud(parent)
        if not self.canFetchMore(parent):
            return
        n.en_cours = True
        tache = en_fond(self._lister(n))
        self._taches.add(tache)
        tache.add_done_callback(self._taches.discard)

    async def _lister(self, n: _Noeud) -> None:
        try:
            entrees = await self.support.lister(n.chemin)
        except (ErreurSupport, OSError) as e:
            n.en_cours = False
            self.erreur.emit(n.chemin, str(e) or type(e).__name__)
            return
        entrees = sorted(entrees, key=lambda e: (not e.dossier, e.chemin.lower()))
        n.en_cours, n.charge = False, True
        if entrees:
            parent = self._index_de(n)
            self.beginInsertRows(parent, 0, len(entrees) - 1)
            n.enfants = [_Noeud(e.chemin, e.dossier, e.taille, n) for e in entrees]
            self.endInsertRows()
        self.charge.emit(n.chemin)

    def _index_de(self, n: _Noeud) -> QModelIndex:
        if n is self._racine or n.parent is None:
            return QModelIndex()
        return self.createIndex(n.parent.enfants.index(n), 0, n)

    def recharger(self, index: _Index = QModelIndex()) -> None:
        """Relit un dossier (après un enregistrement, ou sur demande)."""
        n = self._noeud(index)
        if not n.dossier or n.en_cours:
            return
        if n.enfants:
            self.beginRemoveRows(self._index_de(n), 0, len(n.enfants) - 1)
            n.enfants = []
            self.endRemoveRows()
        n.charge = False
        self.fetchMore(self._index_de(n))

    # ------------------------------------------------------------------ pour la boîte
    def chemin(self, index: _Index) -> str:
        return self._noeud(index).chemin

    def est_dossier(self, index: _Index) -> bool:
        return self._noeud(index).dossier

    def occupe(self) -> bool:
        return bool(self._taches)


def _taille(octets: int) -> str:
    for unite in ("o", "Ko", "Mo", "Go"):
        if octets < 1024 or unite == "Go":
            return f"{octets} {unite}" if unite == "o" else f"{octets:.1f} {unite}".replace(".", ",")
        octets /= 1024  # type: ignore[assignment]
    return ""
