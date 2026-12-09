"""La boîte de fichiers dessinée par Qt, la même au bureau et dans le navigateur ([CAD-7], étape 7 du plan) : à gauche
« Cet ordinateur » et chaque nuage déclaré (``application(lecteurs=…)``), au centre le dossier, en bas le nom et le
filtre. Elle rend toujours un chemin LOCAL : un fichier d'un nuage est rapatrié dans le cache de son lecteur avant
d'être rendu ; un fichier enregistré dans un nuage est écrit dans ce cache, et son ``Miroir`` l'envoie à sa fermeture.

Module à part de ``qtpy6.miroir`` : la boîte vit aussi du disque local (``QFileSystemModel``), le miroir n'en sait rien."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from qtpy6.QtCore import QDir, QEventLoop, QModelIndex
from qtpy6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileSystemModel, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QMessageBox, QSplitter, QTreeView, QVBoxLayout, QWidget)

from qtpy6.miroir.modele import ModeleNuage
from qtpy6.miroir.qt import Miroir, en_fond
from qtpy6.miroir.support import Support

OUVRIR, OUVRIR_PLUSIEURS, ENREGISTRER, DOSSIER = "ouvrir", "ouvrir_plusieurs", "enregistrer", "dossier"
CACHES = ".lecteurs"            # sous le dossier persistant : un cache par lecteur


class Lecteur:
    """Un nuage dans la boîte : son contenu pour la vue (``modele``) et le miroir partiel de son cache."""

    def __init__(self, nom: str, support: Support, cache: str | os.PathLike[str], parent: Any = None) -> None:
        self.nom = nom
        self.cache = Path(cache)
        self.miroir = Miroir(self.cache, support, partiel=True, parent=parent)
        self.modele = ModeleNuage(support, parent)

    def local(self, chemin: str) -> str:
        return str(self.cache / chemin)


LECTEURS: list[Lecteur] = []    # posés par application(lecteurs=…) ; vide : la boîte du système, rien ne change


def _attendre(coroutine: Any) -> Any:
    """Une coroutine menée à son terme sous une boucle d'événements locale (la boîte est modale et synchrone)."""
    tache = en_fond(coroutine)
    boucle = QEventLoop()
    tache.add_done_callback(lambda _t: boucle.quit())
    if not tache.done():
        boucle.exec()
    return tache.result()


def motifs(filtre: str) -> list[str]:
    """« Textes (*.txt *.md) » → ["*.txt", "*.md"] ; sans parenthèses, tout."""
    trouve = re.search(r"\(([^)]*)\)", filtre)
    return trouve.group(1).split() if trouve else ["*"]


class BoiteFichiers(QDialog):
    def __init__(self, parent: QWidget | None, titre: str, dossier: str, filtres: str, mode: str,
                 lecteurs: list[Lecteur] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(titre or {DOSSIER: "Choisir un dossier", ENREGISTRER: "Enregistrer"}.get(mode, "Ouvrir"))
        self.mode = mode
        self.lecteurs = LECTEURS if lecteurs is None else lecteurs
        self.choisis: list[str] = []
        self.filtre_choisi = ""

        self.lieux = QListWidget()
        self.lieux.addItem("Cet ordinateur")
        for lecteur in self.lecteurs:
            self.lieux.addItem(lecteur.nom)
        self.vue = QTreeView()
        self.vue.setSelectionMode(QTreeView.SelectionMode.ExtendedSelection if mode == OUVRIR_PLUSIEURS
                                  else QTreeView.SelectionMode.SingleSelection)
        self.disque = QFileSystemModel(self)
        self.disque.setRootPath(QDir.rootPath())
        self.disque.setNameFilterDisables(False)
        if mode == DOSSIER:
            self.disque.setFilter(QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot)
        self.nom = QLineEdit()
        self.filtres = QComboBox()
        self.filtres.addItems([f for f in (filtres or "").split(";;") if f] or ["Tous les fichiers (*)"])
        self.filtres.currentTextChanged.connect(self._filtrer)
        boutons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        boutons.accepted.connect(self._valider)
        boutons.rejected.connect(self.reject)

        separe = QSplitter()
        separe.addWidget(self.lieux)
        separe.addWidget(self.vue)
        separe.setStretchFactor(1, 1)
        bas = QHBoxLayout()
        bas.addWidget(QLabel("Nom :"))
        bas.addWidget(self.nom, 1)
        bas.addWidget(self.filtres)
        tout = QVBoxLayout(self)
        tout.addWidget(separe, 1)
        tout.addLayout(bas)
        tout.addWidget(boutons)
        self.resize(760, 480)

        self.vue.clicked.connect(self._clic)
        self.vue.doubleClicked.connect(self._double_clic)
        self.lieux.currentRowChanged.connect(self._lieu)
        self._dossier_local = dossier and os.path.isdir(dossier) and dossier or os.getcwd()
        if dossier and not os.path.isdir(dossier):
            self.nom.setText(os.path.basename(dossier))
            self._dossier_local = os.path.dirname(dossier) or os.getcwd()
        self.lieux.setCurrentRow(0)
        self._filtrer(self.filtres.currentText())

    # ------------------------------------------------------------------ lieux et navigation
    def lecteur(self) -> Lecteur | None:
        i = self.lieux.currentRow()
        return self.lecteurs[i - 1] if i > 0 else None

    def _lieu(self, _ligne: int) -> None:
        lecteur = self.lecteur()
        if lecteur is None:
            self.vue.setModel(self.disque)
            self.vue.setRootIndex(self.disque.index(self._dossier_local))
        else:
            self.vue.setModel(lecteur.modele)
            self.vue.setRootIndex(QModelIndex())
            if lecteur.modele.canFetchMore(QModelIndex()):
                lecteur.modele.fetchMore(QModelIndex())

    def _filtrer(self, filtre: str) -> None:
        self.disque.setNameFilters(motifs(filtre) if self.mode != DOSSIER else [])

    def _est_dossier(self, index: QModelIndex) -> bool:
        lecteur = self.lecteur()
        return lecteur.modele.est_dossier(index) if lecteur else self.disque.isDir(index)

    def _clic(self, index: QModelIndex) -> None:
        index = index.siblingAtColumn(0)
        if not self._est_dossier(index) or self.mode == DOSSIER:
            self.nom.setText(index.data())

    def _double_clic(self, index: QModelIndex) -> None:
        index = index.siblingAtColumn(0)
        if self._est_dossier(index) and self.mode != DOSSIER:
            self.vue.setRootIndex(index)
            lecteur = self.lecteur()
            if lecteur is None:
                self._dossier_local = self.disque.filePath(index)
            self.nom.clear()
        else:
            self._valider()

    def _dossier_courant(self) -> str:
        """Le dossier affiché : chemin local, ou chemin du nuage (« » : sa racine)."""
        lecteur = self.lecteur()
        racine = self.vue.rootIndex()
        return lecteur.modele.chemin(racine) if lecteur else self.disque.filePath(racine)

    # ------------------------------------------------------------------ validation
    def _noms(self) -> list[str]:
        if self.mode == OUVRIR_PLUSIEURS:
            choisis = [i.data() for i in self.vue.selectionModel().selectedRows(0)]
            if choisis:
                return choisis
        return [self.nom.text().strip()] if self.nom.text().strip() else []

    def _valider(self) -> None:
        noms = self._noms()
        dossier = self._dossier_courant()
        lecteur = self.lecteur()
        if self.mode == DOSSIER and not noms:
            noms = [""]
        if not noms:
            return
        chemins = [f"{dossier}/{n}".strip("/") if lecteur else os.path.join(dossier, n) for n in noms]
        if self.mode == ENREGISTRER:
            chemins = [self._extension(chemins[0])]
        if lecteur is None:
            self.choisis = chemins
        else:
            self.choisis = [self._depuis_le_nuage(lecteur, c) for c in chemins]
            if None in self.choisis:
                self.choisis = []
                return
        self.filtre_choisi = self.filtres.currentText()
        self.accept()

    def _extension(self, chemin: str) -> str:
        """Enregistrer sans extension : celle du filtre choisi, comme la boîte de Qt."""
        premier = motifs(self.filtres.currentText())[0]
        if "." not in os.path.basename(chemin) and premier.startswith("*.") and "*" not in premier[2:]:
            return chemin + premier[1:]
        return chemin

    def _depuis_le_nuage(self, lecteur: Lecteur, chemin: str) -> str | None:
        """Le chemin local du fichier du nuage : rapatrié (s'il a changé là-bas, même déjà présent) pour l'ouvrir,
        dossier du cache créé pour l'enregistrer (le miroir l'envoie à sa fermeture)."""
        local = lecteur.local(chemin)
        if self.mode == ENREGISTRER:
            Path(local).parent.mkdir(parents=True, exist_ok=True)
            return local
        if self.mode == DOSSIER:
            Path(local).mkdir(parents=True, exist_ok=True)
            return local
        a_jour = _attendre(lecteur.miroir.rapatrier(chemin))
        if not os.path.exists(local):
            QMessageBox.warning(self, "Nuage injoignable",
                                f"« {chemin} » n'a pas pu être rapatrié de {lecteur.nom} : réseau ou droits.")
            return None
        if not a_jour:
            QMessageBox.information(self, "Copie locale",
                                    f"{lecteur.nom} ne répond pas : « {chemin} » s'ouvre dans sa dernière version "
                                    "rapatriée ici.")
        return local


# ---------------------------------------------------------------------- les quatre fonctions de QFileDialog
def _boite(parent: Any, titre: str, dossier: str, filtre: str, mode: str) -> BoiteFichiers:
    boite = BoiteFichiers(parent, titre, dossier, filtre, mode)
    boite.exec()
    return boite


def getOpenFileName(parent: Any = None, caption: str = "", dir: str = "", filter: str = "",  # noqa: A002
                    selectedFilter: str = "", options: Any = None) -> tuple[str, str]:
    b = _boite(parent, caption, dir, filter, OUVRIR)
    return (b.choisis[0], b.filtre_choisi) if b.choisis else ("", "")


def getOpenFileNames(parent: Any = None, caption: str = "", dir: str = "", filter: str = "",  # noqa: A002
                     selectedFilter: str = "", options: Any = None) -> tuple[list[str], str]:
    b = _boite(parent, caption, dir, filter, OUVRIR_PLUSIEURS)
    return (b.choisis, b.filtre_choisi) if b.choisis else ([], "")


def getSaveFileName(parent: Any = None, caption: str = "", dir: str = "", filter: str = "",  # noqa: A002
                    selectedFilter: str = "", options: Any = None) -> tuple[str, str]:
    b = _boite(parent, caption, dir, filter, ENREGISTRER)
    return (b.choisis[0], b.filtre_choisi) if b.choisis else ("", "")


def getExistingDirectory(parent: Any = None, caption: str = "", dir: str = "",  # noqa: A002
                         options: Any = None) -> str:
    b = _boite(parent, caption, dir, "", DOSSIER)
    return b.choisis[0] if b.choisis else ""



# ---------------------------------------------------------------------- branchement (application(lecteurs=…))
def en_attente(lecteur: Lecteur) -> list[str]:
    """Les fichiers de ce lecteur pas encore partis (ou pas encore rapatriés) : la file du journal de son cache."""
    lecteur.miroir.sync.observer()
    return sorted(lecteur.miroir.sync.journal.a_traiter)


def signaler_en_attente(moment: str) -> str:
    """Un message si un fichier enregistré dans un nuage n'y est pas encore : jamais un « enregistré » qui ne reste
    qu'ici sans que l'utilisateur le sache. Rend le texte montré (« » : rien n'attend)."""
    lignes = []
    for lecteur in LECTEURS:
        reste = en_attente(lecteur)
        if reste:
            lignes.append(f"{lecteur.nom} : " + ", ".join(reste[:5]) + (" …" if len(reste) > 5 else ""))
    if not lignes:
        return ""
    suite = ("ils partiront au prochain lancement" if moment == "à la fermeture"
             else "leur envoi reprend maintenant")
    texte = f"Fichiers pas encore dans le nuage ({moment}) : {suite}.\n\n" + "\n".join(lignes)
    QMessageBox.warning(None, "Envoi au nuage en attente", texte)
    return texte


_ORIGINAUX: dict[str, Any] = {}


def installer() -> None:
    """La boîte dessinée par Qt à la place de celle du système, sous les noms statiques de QFileDialog."""
    from qtpy6.QtWidgets import QFileDialog  # noqa: PLC0415

    for nom, fonction in (("getOpenFileName", getOpenFileName), ("getOpenFileNames", getOpenFileNames),
                          ("getSaveFileName", getSaveFileName), ("getExistingDirectory", getExistingDirectory)):
        _ORIGINAUX.setdefault(nom, getattr(QFileDialog, nom))
        setattr(QFileDialog, nom, staticmethod(fonction))
