"""``qtpy6.web.defilement`` : le décalage de lignes, qui remplace le ``scroll()`` que Qt-WASM n'a pas, se vérifie en natif
sur une image à motif ; la ZoneDefilante, elle, n'est en natif qu'une QScrollArea ordinaire (le raccourci ne vaut que dans
le navigateur, mesuré par ``python -m qtpy6.web.sonde`` sur le lecteur QCM de SmartTeacher)."""

from qtpy6.QtGui import QImage
from qtpy6.QtWidgets import QLabel

from qtpy6.web import defilement


def motif(largeur=6, hauteur=10):
    image = QImage(largeur, hauteur, QImage.Format.Format_ARGB32)
    for y in range(hauteur):
        for x in range(largeur):
            image.setPixel(x, y, 0xFF000000 | (y << 8) | x)  # chaque pixel dit sa ligne et sa colonne
    return image


def ligne(image, y):
    return [image.pixel(x, y) & 0xFFFF for x in range(image.width())]


def test_decaler_vers_le_bas():
    image, origine = motif(), motif()
    defilement.decaler_lignes(image, 1, 2, 4, 6, 2)  # le rectangle x 1..4, y 2..7, descendu de 2 lignes
    for y in range(10):
        attendu = ligne(origine, y)
        if 4 <= y <= 7:
            attendu[1:5] = ligne(origine, y - 2)[1:5]
        assert ligne(image, y) == attendu, y


def test_decaler_vers_le_haut():
    image, origine = motif(), motif()
    defilement.decaler_lignes(image, 0, 3, 6, 5, -3)  # y 3..7 remonté de 3 : y 3, 4 reçoivent y 6, 7 ; y 5..7 inchangées
    for y in range(10):
        attendu = ligne(origine, y + 3) if y in (3, 4) else ligne(origine, y)
        assert ligne(image, y) == attendu, y


def test_zone_ordinaire_en_natif(app):
    zone = defilement.ZoneDefilante()
    zone.setWidget(QLabel("\n".join(map(str, range(200)))))
    zone.resize(100, 100)
    zone.show()
    app.processEvents()
    zone.verticalScrollBar().setValue(50)
    app.processEvents()
    assert zone._dy == 0 and zone.widget().pos().y() == -50
    assert defilement._Relais.seul is None  # ni amorcé à l'affichage ni posé au pas : le filtre d'application ralentit le natif


def test_salir_un_enfant_dont_update_n_a_pas_d_argument(app):
    from qtpy6.QtCore import QRect
    from qtpy6.QtWidgets import QWidget

    class Toile(QWidget):  # comme la toile d'arbre de SmartTeacher : update() redéfini sans argument
        def update(self):
            super().update()

    parent = QWidget()
    parent.resize(100, 100)
    toile = Toile(parent)
    toile.setGeometry(0, 0, 50, 50)
    parent.show()
    defilement._salir(parent, QRect(0, 0, 100, 100))  # levait TypeError
    parent.close()


def test_ce_qui_flotte_sur_le_viewport_est_repeint(app, monkeypatch):
    """Un enfant du viewport autre que le contenu (la barre de boutons qui suit l'éditeur de SmartTeacher) ne défile
    pas, mais ses pixels sont décalés avec les lignes : sa place et celle où son image tombe sont à repeindre ([SE-23],
    08/12/2026, barre absente ou répétée dans le navigateur)."""
    from qtpy6.QtCore import QRect
    from qtpy6.QtWidgets import QWidget

    monkeypatch.setattr(defilement, "navigateur", lambda: True)
    monkeypatch.setattr(defilement, "ACTIF", True)
    monkeypatch.setattr(defilement._Relais, "installer", classmethod(lambda cls: None))
    salis = []
    monkeypatch.setattr(defilement, "_salir", lambda widget, rect: salis.append((widget, QRect(rect))))
    zone = defilement.ZoneDefilante()
    zone.setWidget(QLabel("\n".join(map(str, range(200)))))
    zone.resize(200, 200)
    barre = QWidget(zone.viewport())
    barre.setGeometry(100, 0, 60, 30)
    zone.show()
    barre.show()
    app.processEvents()
    zone.verticalScrollBar().setValue(20)
    vue = zone.viewport()
    assert (vue, QRect(100, 0, 60, 30)) in salis
    assert (vue, QRect(100, -20, 60, 30)) in salis or (vue, QRect(100, 20, 60, 30)) in salis
    zone._poser(0)
    zone.close()


def test_repeindre_traverse_un_enfant_opaque(app):
    """``viewport().update()`` ne repeint pas la vue sous un enfant opaque (Qt retranche de la région ses enfants
    opaques) ; ``repeindre()`` la repeint entière, enfant opaque ou non (la barre qui suit l'éditeur de SmartTeacher)."""
    from qtpy6.QtCore import QEvent, QObject, QPoint
    from qtpy6.QtGui import QRegion

    from qtpy6.QtCore import Qt
    from qtpy6.QtWidgets import QWidget

    for opaque in (True, False):
        contenu = QWidget()
        contenu.setMinimumHeight(600)
        contenu.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, opaque)
        zone = defilement.ZoneDefilante()
        zone.setWidget(contenu)
        zone.setWidgetResizable(True)
        zone.resize(200, 200)
        zone.show()
        vue = zone.viewport()
        app.processEvents()

        def peint_par(repeint):
            peint = []

            class Espion(QObject):
                def eventFilter(self, objet, evenement):
                    if evenement.type() == QEvent.Type.Paint:
                        peint.append(evenement.region().translated(objet.mapTo(vue, QPoint(0, 0))))
                    return False

            espion = Espion()
            for widget in (vue, contenu):
                widget.installEventFilter(espion)
            repeint()
            app.processEvents()
            for widget in (vue, contenu):
                widget.removeEventFilter(espion)
            total = QRegion()
            for region in peint:
                total = total.united(region)
            return total.intersected(vue.rect()) == QRegion(vue.rect())

        assert peint_par(zone.repeindre), opaque
        if opaque:
            assert not peint_par(vue.update), "Qt repeint sous l'enfant opaque : repeindre() n'aurait plus de raison"
        zone.close()
