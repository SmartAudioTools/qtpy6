"""Essai page (W1544, SmartTeacher [CAD-1], doublure de plein écran) : l'état et le cadre que Qt-WASM donne à chaque
sorte de fenêtre, selon le chemin qui la montre. Règle attendue (Superviseur, 11/12/2026 14:05) : une Qt.Window de
premier plan, avec ou sans parent, montrée par ``show()`` (Python ou C++ par ``invokeMethod``) est maximisée sans cadre,
``isFullScreen()`` faux (le navigateur ne l'est pas) ; ``setVisible(True)`` et ``showNormal()`` donnent une fenêtre
flottante à sa taille, avec cadre ; dialogue, outil, popup, menu, liste de QComboBox, infobulle gardent leur taille.
Verdict « VERDICT plein_ecran : OK/ECHEC <écarts> », état « essai_fini ».

    $P -m qtpy6.web.construire page.py <site> --pyodide ./pyodide-qt/ --titre plein_ecran
    $P -m qtpy6.web.sonde <site>/index.html capture.png --racine <site> --delai 120 --etat essai_fini
"""

import sys

from qtpy6 import QtCore, QtWidgets
from qtpy6.web import application

WEB = sys.platform == "emscripten"
if WEB:
    import js
app = application()
Qt = QtCore.Qt
ECARTS = []
GARDES = []


def fenetre(nom, parent=None):
    f = QtWidgets.QMainWindow(parent)
    if parent is not None:
        f.setWindowFlag(Qt.WindowType.Window)
    f.setObjectName(nom)
    f.setCentralWidget(QtWidgets.QLabel(nom))
    f.resize(400, 300)
    GARDES.append(f)
    return f


def etat(f):
    cadre = f.frameGeometry() != f.geometry()
    return (f"{f.objectName() or type(f).__name__}: max={f.isMaximized()} plein={f.isFullScreen()} cadre={cadre} "
            f"taille={f.width()}x{f.height()}")


def verifier(f, couvre):
    """couvre : la fenêtre occupe la page (maximisée, sans cadre) ; sinon flottante à sa taille."""
    ecran = app.primaryScreen().availableGeometry()
    texte = etat(f)
    print("ETAT", texte, flush=True)
    if f.isFullScreen():
        ECARTS.append("plein écran menteur " + texte)
    if couvre and not (f.isMaximized() and f.frameGeometry() == f.geometry() and f.width() >= ecran.width() - 2):
        ECARTS.append("ne couvre pas la page " + texte)
    if not couvre and (f.isMaximized() or f.width() >= ecran.width() - 2):
        ECARTS.append("couvre la page à tort " + texte)


principale = fenetre("principale")
copie = fenetre("copie", principale)  # la fenêtre d'une copie du lecteur ([L-99])
par_cpp = fenetre("par_cpp")
par_visible = fenetre("par_visible")
detache = fenetre("detache")
dialogue = QtWidgets.QDialog(principale)
dialogue.setObjectName("dialogue")
dialogue.resize(300, 200)
outil = QtWidgets.QWidget(principale, Qt.WindowType.Tool)
outil.setObjectName("outil")
outil.resize(200, 150)
popup = QtWidgets.QWidget(principale, Qt.WindowType.Popup)
popup.setObjectName("popup")
popup.resize(150, 100)
menu = QtWidgets.QMenu(principale)
menu.setObjectName("menu")
menu.addAction("un")
choix = QtWidgets.QComboBox(principale.centralWidget())
choix.addItems(["a", "b", "c"])

ETAPES = [
    (lambda: principale.show(), lambda: verifier(principale, True)),
    (lambda: copie.show(), lambda: verifier(copie, True)),
    (lambda: QtCore.QMetaObject.invokeMethod(par_cpp, "show"), lambda: verifier(par_cpp, True)),
    (lambda: par_visible.setVisible(True), lambda: verifier(par_visible, False)),
    (lambda: detache.show(), lambda: verifier(detache, True)),
    (lambda: detache.showNormal(), lambda: verifier(detache, False)),
    (lambda: (detache.close(), dialogue.show()), lambda: verifier(dialogue, False)),
    (lambda: (dialogue.close(), outil.show()), lambda: verifier(outil, False)),
    (lambda: (outil.close(), popup.show()), lambda: verifier(popup, False)),
    (lambda: (popup.close(), menu.popup(principale.geometry().center())), lambda: verifier(menu, False)),
    (lambda: (menu.close(), choix.showPopup()), lambda: verifier(choix.view().window(), False)),
]
# Une seconde fenêtre flottante par setVisible doit AUSSI avoir son cadre (état vrai, comme showNormal)
ETAPES.insert(4, (lambda: None, lambda: None if par_visible.frameGeometry() != par_visible.geometry()
                  else ECARTS.append("setVisible sans cadre " + etat(par_visible))))


def suivante(i=0):
    if i > 0:
        try:
            ETAPES[i - 1][1]()
        except Exception as e:  # noqa: BLE001
            ECARTS.append(f"étape {i}: {e!r}")
    if i < len(ETAPES):
        try:
            ETAPES[i][0]()
        except Exception as e:  # noqa: BLE001
            ECARTS.append(f"étape {i + 1}: {e!r}")
        QtCore.QTimer.singleShot(400, lambda: suivante(i + 1))
        return
    print(f"VERDICT plein_ecran : {'ECHEC' if ECARTS else 'OK'} {ECARTS}", flush=True)
    if WEB:
        js.window.etat = "essai_fini"


QtCore.QTimer.singleShot(500, suivante)
app.exec()
