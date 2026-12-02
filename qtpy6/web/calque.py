"""Un élément HTML de la page calé sur un widget (``Calque``) : la base des doublures dont le contenu est dessiné par le
navigateur au-dessus du canevas de Qt, ``QPdfView`` (``pdf``) et ``QWebEngineView`` (``moteur_web``)."""

from __future__ import annotations

from qtpy6.QtCore import QPoint, QRect, QTimer
from qtpy6.QtGui import QRegion
from qtpy6.QtWidgets import QApplication, QWidget


class Calque(QWidget):
    """Appelle ``_placer(x, y, largeur, hauteur, visible, decoupe)`` (coordonnées de la page ; ``decoupe`` : le
    ``clip-path`` qui laisse voir les widgets posés dessus, ``_decoupe``) à chaque changement de place.
    L'élément n'est visible que quand le widget se voit, est activé (un widget désactivé cache son élément : un rideau
    posé par ``setEnabled(False)`` le couvre) et qu'aucune boîte modale d'une autre fenêtre ni menu n'est ouvert, que Qt
    dessinerait dessous."""

    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self._place = None
        # Le filet : ce qu'aucun événement du widget ne signale (un ancêtre qui bouge, une boîte modale, un menu)
        self._minuterie = QTimer(self, interval=100, timeout=self._synchroniser)
        self._minuterie.start()

    def _placer(self, x: float, y: float, largeur: int, hauteur: int, visible: bool, decoupe: str) -> None:
        raise NotImplementedError

    def _synchroniser(self) -> None:
        import js  # noqa: PLC0415

        modale = QApplication.activeModalWidget()
        visible = (self.isVisible() and self.isEnabled() and QApplication.activePopupWidget() is None
                   and modale in (None, self.window()))
        coin = self.mapToGlobal(QPoint(0, 0)) - self.screen().geometry().topLeft()
        boite = js.window.qtpy6Conteneur.getBoundingClientRect()
        place = (coin.x() + boite.left, coin.y() + boite.top, self.width(), self.height(), visible, self._decoupe())
        if place != self._place:
            self._place = place
            self._placer(*place)

    def _decoupe(self) -> str:
        """Le ``clip-path`` CSS de l'élément : percé là où un widget posé au-dessus du calque le recouvre, pour que ce
        widget, que Qt dessine sur le canevas DESSOUS l'élément, se voie et se clique comme en natif (un bouton en
        surimpression sur un PDF : la maison et les triangles du diaporama de SmartTeacher, ``tableau_eleves.Cours``).
        Au-dessus : les frères venus après le calque ou l'un de ses ancêtres dans la liste des enfants de leur parent
        (l'ordre d'empilement de Qt, que ``raise_`` change), dans la même fenêtre. Chaîne vide : rien ne le recouvre."""
        cadre = QRegion(self.rect())
        reste = QRegion(cadre)
        enfant, parent = self, self.parentWidget()
        while parent is not None and not enfant.isWindow():
            freres = parent.children()
            for frere in freres[freres.index(enfant) + 1:]:
                if isinstance(frere, QWidget) and frere.isVisible() and not frere.isWindow():
                    reste -= QRegion(QRect(self.mapFrom(parent, frere.pos()), frere.size()))
            enfant, parent = parent, parent.parentWidget()
        if reste == cadre:
            return ""
        # ce qui reste visible en rectangles disjoints : deux widgets qui se chevauchent ne rebouchent pas leur trou
        return 'path("' + " ".join(f"M{r.x()} {r.y()}h{r.width()}v{r.height()}h{-r.width()}z" for r in reste) + '")'

    def showEvent(self, evenement):
        super().showEvent(evenement)
        self._synchroniser()

    def hideEvent(self, evenement):
        super().hideEvent(evenement)
        self._synchroniser()

    def resizeEvent(self, evenement):
        super().resizeEvent(evenement)
        self._synchroniser()

    def changeEvent(self, evenement):
        super().changeEvent(evenement)
        self._synchroniser()
