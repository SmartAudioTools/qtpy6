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
    monkeypatch.setattr(defilement, "_qt_decale", lambda: False)  # le décalage Python, celui que ce test éprouve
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


def _zone_navigateur(monkeypatch, contenu):
    """Une ZoneDefilante qui se croit dans le navigateur, relais neutralisé, ``_salir`` relevé."""
    monkeypatch.setattr(defilement, "navigateur", lambda: True)
    monkeypatch.setattr(defilement, "ACTIF", True)
    monkeypatch.setattr(defilement._Relais, "installer", classmethod(lambda cls: None))
    salis = []
    monkeypatch.setattr(defilement, "_salir", lambda widget, rect: salis.append(widget))
    zone = defilement.ZoneDefilante()
    zone.setWidget(contenu)
    zone.resize(200, 200)
    zone.show()
    return zone, salis


def test_contenu_opaque_au_sens_de_qt(app):
    """La règle de ``QWidgetPrivate::updateIsOpaque``, lue sur le widget réel ([CAD-2])."""
    from qtpy6.QtCore import Qt
    from qtpy6.QtWidgets import QGraphicsOpacityEffect, QWidget

    w = QWidget(objectName="contenu")
    assert not defilement.opaque(w)  # fond par la seule feuille de style : Qt ne le compte pas
    w.setStyleSheet("QWidget#contenu { background: #fafafa; }")
    w.ensurePolished()
    assert not defilement.opaque(w)
    w.setAutoFillBackground(True)
    assert defilement.opaque(w)  # le pinceau du rôle de fond, posé par la feuille de style, est opaque
    w.setStyleSheet("QWidget#contenu { background: #f0f0f0; }")
    w.ensurePolished()
    assert not defilement.opaque(w)  # mais le polissage suivant retire autoFillBackground : d'où _Opacifieur
    w.setAutoFillBackground(True)
    w.setStyleSheet("QWidget#contenu { background: rgba(250, 250, 250, 128); }")
    w.ensurePolished()
    assert not defilement.opaque(w)  # translucide
    v = QWidget()
    v.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
    assert defilement.opaque(v)
    effet = QGraphicsOpacityEffect()
    v.setGraphicsEffect(effet)
    assert not defilement.opaque(v)


def test_contenu_opaque_laisse_qt_decaler(app, monkeypatch):
    """Contenu opaque et Qt qui sait décaler : aucun décalage Python, aucune bande salie (les deux mécanismes cumulés
    donnaient 557 659 pixels faux le 10/11/2026) ; contenu non opaque : le décalage Python ([CAD-2])."""
    from qtpy6.QtWidgets import QLabel

    monkeypatch.setattr(defilement, "_qt_decale", lambda: True)
    contenu = QLabel("\n".join(map(str, range(200))))  # QScrollArea.setWidget lui pose autoFillBackground : opaque
    zone, salis = _zone_navigateur(monkeypatch, contenu)
    app.processEvents()
    salis.clear()
    zone.verticalScrollBar().setValue(20)
    assert zone._dy == 0 and not salis
    zone.close()
    contenu = QLabel("\n".join(map(str, range(200))))
    zone, salis = _zone_navigateur(monkeypatch, contenu)
    contenu.setAutoFillBackground(False)
    app.processEvents()
    zone.verticalScrollBar().setValue(20)
    assert zone._dy == -20 and salis
    zone._poser(0)
    zone.close()


def test_qt_sans_decalage_garde_le_decalage_python(app, monkeypatch):
    """Un Qt qui ne décale pas (le Pyodide-Qt de PyQt6) : contenu opaque ou non, le décalage Python ([CAD-2])."""
    from qtpy6.QtWidgets import QLabel

    monkeypatch.setattr(defilement, "_qt_decale", lambda: False)
    contenu = QLabel("\n".join(map(str, range(200))))
    zone, salis = _zone_navigateur(monkeypatch, contenu)
    app.processEvents()
    zone.verticalScrollBar().setValue(20)
    assert defilement.opaque(contenu) and zone._dy == -20 and salis
    zone._poser(0)
    zone.close()


def test_le_qt_qui_decale_est_celui_qui_est_servi():
    """``_qt_decale`` suit les Qt servis (qtpy6/web/versions.json) : Pyodide-PySide6 de qtpy6 0.29.3.7 ou plus porte
    qtbase-wasm-defilement (le scroll() du backing store) ; le Pyodide-Qt de PyQt6 (JarrettSJohnson) ne l'a pas.
    Une version épinglée qui change fait échouer ce test : revoir ``_qt_decale`` ([CAD-2])."""
    import json
    import re
    from pathlib import Path

    versions = json.loads((Path(defilement.__file__).parent / "versions.json").read_text())
    pyside = re.search(r"pyodide-pyside6-(\d+)\.(\d+)\.(\d+)\.(\d+)\.zip$", versions["pyodide_pyside6"]["archive"])
    assert pyside and tuple(map(int, pyside.groups())) >= (0, 29, 3, 7)
    assert "JarrettSJohnson/pyodide-with-pyqt6/releases/download/v0.29.3.0/" in versions["pyodide_qt"]["archive"]


def test_un_decalage_en_attente_ne_se_perd_pas_au_passage_a_qt(app, monkeypatch):
    """Un pas Python dont le décalage attend encore, puis le contenu devient opaque : le viewport entier est repeint,
    sinon Qt décalerait des pixels jamais décalés par Python ([CAD-2])."""
    from qtpy6.QtWidgets import QLabel

    decale = [False]
    monkeypatch.setattr(defilement, "_qt_decale", lambda: decale[0])
    contenu = QLabel("\n".join(map(str, range(200))))
    zone, salis = _zone_navigateur(monkeypatch, contenu)
    app.processEvents()
    zone.verticalScrollBar().setValue(20)
    assert zone._dy == -20
    decale[0] = True
    salis.clear()
    zone.verticalScrollBar().setValue(40)
    assert zone._dy == 0 and zone.viewport() in salis
    zone.close()


def _zone_stylee(feuille, nom="contenu"):
    """Une ZoneDefilante dont le contenu (un QWidget nu, comme celui de SmartTeacher) reçoit la feuille de style."""
    from qtpy6.QtWidgets import QWidget

    contenu = QWidget(objectName=nom)
    contenu.setStyleSheet(feuille)
    contenu.setMinimumHeight(600)
    zone = defilement.ZoneDefilante()
    zone.setWidget(contenu)
    zone.setWidgetResizable(True)
    zone.resize(200, 200)
    zone.show()
    contenu.ensurePolished()
    return zone, contenu


def _couleur(contenu):
    from qtpy6.QtGui import QColor

    return QColor(contenu.grab().toImage().pixel(10, 10)).name()


def test_zone_opacifie_un_contenu_a_fond_style_opaque(app):
    """Fond uni opaque posé par la feuille de style : ``ZoneDefilante`` déclare le contenu opaque au sens de Qt et peint
    son fond (Qt ne le peint plus pour un widget opaque) ; fond translucide, image seule ou aucun fond : rien ne change
    ([CAD-2])."""
    from qtpy6.QtCore import Qt

    zone, contenu = _zone_stylee("QWidget#contenu { background: #12ab34; }")
    app.processEvents()
    assert contenu.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent) and defilement.opaque(contenu)
    assert _couleur(contenu) == "#12ab34"
    zone.close()
    for feuille in ("QWidget#contenu { background: rgba(18, 171, 52, 128); }", "QWidget#contenu { color: red; }",
                    "QWidget#contenu { background-image: url(:/rien.png); }"):
        zone, contenu = _zone_stylee(feuille)
        app.processEvents()
        assert not contenu.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent), feuille
        zone.close()


def test_fond_qui_change_apres_coup(app):
    """Le fond relu à chaque changement : feuille de style reposée sur le contenu ou sur un ancêtre (thème), couleur
    nouvelle peinte (jamais le fond d'avant), fond devenu translucide : l'attribut retiré ; ``takeWidget`` le retire ;
    un ``WA_OpaquePaintEvent`` posé par l'application reste le sien (la feuille de style, elle, le retire
    d'un fond translucide : ``QStyleSheetStyle::polish``) ([CAD-2])."""
    from qtpy6.QtCore import Qt

    opaque = Qt.WidgetAttribute.WA_OpaquePaintEvent
    zone, contenu = _zone_stylee("QWidget#contenu { background: #12ab34; }")
    app.processEvents()
    contenu.setStyleSheet("QWidget#contenu { background: #345678; }")
    app.processEvents()
    assert contenu.testAttribute(opaque) and _couleur(contenu) == "#345678"
    contenu.setStyleSheet("QWidget#contenu { background: rgba(0, 0, 0, 0); }")
    app.processEvents()
    assert not contenu.testAttribute(opaque)
    contenu.setStyleSheet("")
    zone.setStyleSheet("QWidget#contenu { background: #abcdef; }")  # le thème : la feuille d'un ancêtre change
    app.processEvents()
    assert contenu.testAttribute(opaque) and _couleur(contenu) == "#abcdef"
    zone.setStyleSheet("QWidget#contenu { background: #fedcba; }")
    app.processEvents()
    assert _couleur(contenu) == "#fedcba"
    zone.takeWidget()
    assert not contenu.testAttribute(opaque)
    zone.close()
    zone, contenu = _zone_stylee("QWidget#contenu { background: #12ab34; }")
    app.processEvents()
    zone.takeWidget()
    contenu.setAttribute(opaque)  # l'application le pose elle-même
    zone.setWidget(contenu)
    contenu.setStyleSheet("QWidget#contenu { background: #345678; }")
    app.processEvents()
    assert contenu.testAttribute(opaque) and contenu not in zone._opacifieur.contenus  # ni pris ni repeint ici
    zone.close()


def test_contenu_opacifie_laisse_qt_decaler(app, monkeypatch):
    """Dans le navigateur, le contenu à fond stylé opaque que la zone a opacifié est décalé par Qt seul : ni décalage
    Python, ni bande salie ; son fond devenu translucide, le décalage Python reprend ([CAD-2])."""
    from qtpy6.QtWidgets import QWidget

    monkeypatch.setattr(defilement, "_qt_decale", lambda: True)
    contenu = QWidget(objectName="contenu")
    contenu.setStyleSheet("QWidget#contenu { background: #fafafa; }")
    contenu.resize(200, 600)
    zone, salis = _zone_navigateur(monkeypatch, contenu)
    app.processEvents()
    salis.clear()
    zone.verticalScrollBar().setValue(20)
    assert zone._dy == 0 and not salis
    contenu.setStyleSheet("QWidget#contenu { background: rgba(250, 250, 250, 128); }")
    app.processEvents()
    zone.verticalScrollBar().setValue(40)
    assert zone._dy == -20 and salis
    zone._poser(0)
    zone.close()
