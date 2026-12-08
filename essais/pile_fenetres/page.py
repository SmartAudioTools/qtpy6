"""Essai page (W1322, SmartTeacher [L-99]) : la pile des fenêtres de premier plan dans le navigateur. Une fenêtre
principale (le portail), puis une fenêtre fille de premier plan (``QMainWindow(principale)`` avec ``Qt.WindowType.Window``,
le lecteur d'une copie), puis sa fermeture ; puis une seconde fenêtre sans parent. Sur le bureau, chacune s'ouvre
par-dessus et la principale revient à sa fermeture. Ce que la page relève à chaque étape : la fenêtre sous le milieu de
la principale (``QApplication.topLevelAt``), la géométrie, le cadre (``frameGeometry`` contre ``geometry`` : une barre de
titre dessinée par Qt-WASM l'agrandirait) et l'état plein écran de chacune ; avec ``--pilote``, des touches RÉELLES
tapées par la sonde (« taper ») doivent arriver au champ de la fenêtre du dessus ; la principale ne doit être ni
détruite ni redimensionnée au retour. Verdict « VERDICT pile : OK/ECHEC <détail> », état « essai_fini ».

    $P -m qtpy6.web.construire page.py <site> --pyodide ./pyodide-qt/ --titre pile
    $P -m qtpy6.web.sonde <site>/index.html capture.png --racine <site> --delai 120 --etat essai_fini --pilote [--chromium]
"""

import sys
import time
import traceback

from qtpy6 import QtCore, QtGui, QtWidgets
from qtpy6.web import application

WEB = sys.platform == "emscripten"  # instrumentation : l'état de la page pour la sonde
if WEB:
    import js
T0 = time.monotonic()
ERREURS = []
ECARTS = []
RACCOURCIS = []


def note(texte):
    print(f"[{time.monotonic() - T0:6.2f}] {texte}", flush=True)


def crochet(type_, valeur, pile):
    ERREURS.append(f"{type_.__name__}: {valeur}")
    note("EXCEPTION d'un slot :\n" + "".join(traceback.format_exception(type_, valeur, pile)))


sys.excepthook = crochet
app = application()
CHAMPS = {}
TOUCHES = []
if WEB:
    from pyodide.ffi import create_proxy

    js.window.addEventListener("keydown", create_proxy(lambda e: TOUCHES.append(f"{e.key}>{e.target.tagName}.{e.target.className}")), True)


def fenetre(nom, parent=None):
    f = QtWidgets.QMainWindow(parent)
    if parent is not None:
        f.setWindowFlag(QtCore.Qt.WindowType.Window)
    f.setObjectName(nom)
    f.setWindowTitle(nom)
    corps = QtWidgets.QWidget()
    pile = QtWidgets.QVBoxLayout(corps)
    etiquette = QtWidgets.QLabel(nom)
    etiquette.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    corps.setStyleSheet("font-size: 40px; background: %s" % ("#cde" if parent is None else "#edc"))
    pile.addWidget(etiquette)
    CHAMPS[nom] = QtWidgets.QLineEdit()
    CHAMPS[nom].setObjectName("champ_" + nom)
    raccourci = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+F"), f)  # contexte fenêtre (défaut) : la fenêtre active seule
    raccourci.activated.connect(lambda: RACCOURCIS.append(nom))
    pile.addWidget(CHAMPS[nom])
    f.setCentralWidget(corps)
    f.resize(400, 300)
    return f


principale = fenetre("principale")
fille = seconde = None
GEOMETRIE = []


def releve(etape, attendue):
    dessus = app.topLevelAt(principale.geometry().center())
    nom = dessus.objectName() if dessus is not None else None
    details = []
    for f in (principale, fille, seconde):
        if f is not None and f.isVisible():
            g, c = f.geometry(), f.frameGeometry()
            details.append(f"{f.objectName()} plein={f.isFullScreen()} {g.x()},{g.y()} {g.width()}x{g.height()} "
                           f"cadre {c.width() - g.width()}x{c.height() - g.height()}")
            if WEB and c != g:
                ECARTS.append(f"{etape} : {f.objectName()} encadrée")
    if nom != attendue:
        ECARTS.append(f"{etape} : au milieu {nom}, attendu {attendue}")
    if GEOMETRIE and principale.geometry() != GEOMETRIE[0]:
        ECARTS.append(f"{etape} : principale redimensionnée {principale.geometry()}")
    note(f"{etape} : au milieu {nom} ; active {app.activeWindow() and app.activeWindow().objectName()} ; "
         + " ; ".join(details))


def activite(nom, suite):
    """W1284 : juste après ``show()``, la fenêtre est-elle active pour Qt (``isActiveWindow``, ``focusWidget``,
    ``focusWindow``), et un raccourci Ctrl+F de contexte fenêtre lui arrive-t-il, AVANT tout clic ?"""
    f = {"fille": fille, "seconde": seconde}[nom]
    fenetre_focus = QtGui.QGuiApplication.focusWindow()
    note(f"{nom} activité : isActiveWindow {f.isActiveWindow()} ; focusWidget "
         f"{app.focusWidget() and app.focusWidget().objectName()!r} ; focusWindow {fenetre_focus and fenetre_focus.title()!r}")
    if not f.isActiveWindow():
        ECARTS.append(f"{nom} pas active après show")
    if not WEB:
        suite()
        return
    js.window.touche = "f"

    def vu():
        note(f"raccourci Ctrl+F : reçu par {RACCOURCIS}")
        if RACCOURCIS[-1:] != [nom]:
            ECARTS.append(f"raccourci Ctrl+F de {nom} : reçu par {RACCOURCIS}")
        suite()
    geste("raccourci", lambda: QtCore.QTimer.singleShot(500, vu))


def familles(suite):
    """W1284 : un dialogue non modal (``show``), un menu (``popup``), une infobulle et une fenêtre ``Qt.Tool`` restent à
    leur taille, flottants : jamais maximisés ni plein écran."""
    dialogue = QtWidgets.QDialog(principale)
    dialogue.resize(300, 200)
    menu = QtWidgets.QMenu(principale)
    menu.addAction("une action")
    outil = QtWidgets.QWidget(principale, QtCore.Qt.WindowType.Tool)
    outil.resize(250, 150)
    dialogue.show()
    menu.popup(principale.geometry().center())
    outil.show()
    QtWidgets.QToolTip.showText(principale.geometry().center(), "infobulle", principale)

    def relever():
        bulles = [w for w in app.topLevelWidgets() if w.inherits("QTipLabel") and w.isVisible()]
        for nom, w in (("dialogue", dialogue), ("menu", menu), ("outil", outil)) + tuple(("infobulle", b) for b in bulles):
            g = w.geometry()
            note(f"famille {nom} : état {w.windowState().name} {g.width()}x{g.height()} visible {w.isVisible()}")
            if w.windowState() & (QtCore.Qt.WindowState.WindowMaximized | QtCore.Qt.WindowState.WindowFullScreen):
                ECARTS.append(f"{nom} {w.windowState().name}")
        menu.close(); dialogue.close(); outil.close(); QtWidgets.QToolTip.hideText()
        suite()
    QtCore.QTimer.singleShot(1500, relever)


def taper(texte, nom, suite):
    """La sonde tape ``texte`` au clavier réel (``--pilote``) ; il doit arriver au champ de ``nom``. Hors navigateur,
    le champ de la fenêtre active reçoit les touches par QTest."""
    if not WEB:  # dans la page, le vrai clic donne le focus, comme la souris de l élève
        CHAMPS[nom].setFocus()

    def verifier():
        recu = CHAMPS[nom].text()
        if WEB:
            note(f"touches DOM vues {list(TOUCHES)}")
        note(f"touches « {texte} » : champ de {nom} = « {recu} »")
        if recu != texte:
            ECARTS.append(f"touches à {nom} : reçu « {recu} »")
        suite()

    if WEB:  # un vrai clic dans le champ (le focus du navigateur), puis les touches
        centre = CHAMPS[nom].mapToGlobal(CHAMPS[nom].rect().center())
        js.window.clic = js.Array.of(centre.x(), centre.y())
        js.window.texte = texte
        def dom():
            e = js.document.activeElement
            r = getattr(e, "shadowRoot", None) if e else None
            o = r.activeElement if r else None
            return f"DOM {e and e.tagName} {getattr(e, 'className', '')!r} ombre {o and o.tagName} {getattr(o, 'className', '')!r}"
        geste("cliquer", lambda: (note(f"après le clic : {dom()} ; focus {app.focusWidget() and app.focusWidget().objectName()!r}, "
                                       f"champ de {nom} {app.focusWidget() is CHAMPS[nom]}"),
                                  geste("taper", lambda: QtCore.QTimer.singleShot(800, verifier))))
    else:
        from qtpy6.QtTest import QTest  # noqa: PLC0415

        QTest.keyClicks(CHAMPS[nom], texte)  # offscreen : aucune fenêtre réactivée
        verifier()


def geste(nom, suite):
    """Demande à la sonde (``--pilote``) le geste réel ``nom`` et poursuit quand elle répond ``<nom>_fait``."""
    js.window.etat = nom

    def attendre():
        if str(js.window.etat) == nom + "_fait":
            suite()
        else:
            QtCore.QTimer.singleShot(100, attendre)
    QtCore.QTimer.singleShot(100, attendre)


def etape1():
    principale.show()
    QtCore.QTimer.singleShot(1500, etape2)


def etape2():
    global fille
    GEOMETRIE.append(principale.geometry())
    releve("principale seule", "principale")
    fille = fenetre("fille", principale)
    fille.show()
    QtCore.QTimer.singleShot(1500, lambda: (releve("fille ouverte", "fille"),
                                            activite("fille", lambda: taper("abc", "fille", etape3))))


def etape3():
    fille.close()
    QtCore.QTimer.singleShot(1500, lambda: (releve("fille fermée", "principale"), taper("xyz", "principale", etape4)))


def etape4():
    global seconde
    seconde = fenetre("seconde")  # une seconde fenêtre principale sans parent
    seconde.show()
    QtCore.QTimer.singleShot(1500, etape5)


def etape5():
    releve("seconde sans parent ouverte", "seconde")
    activite("seconde", lambda: (seconde.close(), QtCore.QTimer.singleShot(1500, lambda: familles(fin))))


def fin():
    releve("seconde fermée", "principale")
    try:
        principale.objectName()
    except RuntimeError:  # l'objet C++ détruit sous l'enveloppe Python
        ECARTS.append("principale détruite")
    ok = not ERREURS and not ECARTS
    note(f"VERDICT pile : {'OK' if ok else 'ECHEC'} écarts {ECARTS}, erreurs {ERREURS[:3]}")
    if WEB:
        js.window.etat = "essai_fini"
    app.quit()


QtCore.QTimer.singleShot(0, etape1)
app.exec()
