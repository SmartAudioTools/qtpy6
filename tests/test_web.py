"""Hors navigateur, qtpy6.web s'importe et se tient tranquille : rien ne touche à ``js``, QProcess est celui de Qt, la
feuille tactile ne remplace rien, les dispositions se replient. Les doublures du navigateur se vérifient ici en forçant
``sys.platform`` dans un interpréteur neuf ; ce que le navigateur fait vraiment se mesure avec ``python -m qtpy6.web.sonde``
sur ``exemple/`` (web.md)."""

import asyncio
import io
import json
import os
import subprocess
import sys
import textwrap
import time
import zipfile
from pathlib import Path

import pytest
from qtpy6 import QtCore, QtGui, QtTest, QtWidgets

import qtpy6
from qtpy6 import web
from qtpy6.web import assembler, dispositions, stockage, tactile, travailleur

RACINE = Path(__file__).resolve().parents[1]
POLICE_FIXE = Path("/usr/share/fonts/liberation/LiberationMono-Regular.ttf")


def test_inerte_en_natif():
    assert not web.navigateur()
    assert "js" not in sys.modules or sys.platform == "emscripten"
    assert QtCore.QProcess is not travailleur.ProcessusWeb
    assert not hasattr(QtGui, "_application_families")  # systemFont est celui de Qt
    assert not tactile.detecte()


def test_application_offscreen(app):
    assert QtWidgets.QApplication.instance() is app
    assert web.application() is app  # idempotente


def test_ramasser_libere_les_cycles_d_une_boucle_sans_evenements(app):
    """Une boucle de lot qui ne rend jamais la main à Qt ne voit jamais passer la minuterie de ``_ramasser`` : sans
    ``ramasser()``, ses cycles restent (13,8 Go sur 1206 sujets dans ``exporter_eleve.py --deposes-en-retard`` de
    SmartTeacher, 26/12/2026) ; avec un appel par tour, le dernier cycle de chaque tour est libéré."""
    import gc
    import weakref

    class Noeud:
        pass

    web.application()  # comme SmartTeacher : coupe le ramasse-miettes, ce qui rend ramasser() nécessaire
    assert not gc.isenabled()
    survivants = []
    for _tour in range(30):
        cycle = [Noeud() for _ in range(2 * gc.get_threshold()[0])]  # de quoi dépasser le seuil de la génération 0
        for a, b in zip(cycle, cycle[1:] + cycle[:1]):
            a.voisin = b
        survivants.append(weakref.ref(cycle[0]))
        del cycle, a, b
        web.ramasser()
    gc.collect()  # le test se rend propre ; la vérification porte sur l'état d'avant
    assert sum(r() is None for r in survivants) == len(survivants)
    import qtpy6
    assert qtpy6.ramasser is web.ramasser  # ce que les applications importent : `from qtpy6 import ramasser`


def test_application_persistant_en_natif(app, tmp_path):
    """Le dossier qui survit d'un lancement à l'autre : en natif, un dossier du disque, créé au besoin ; rien d'autre."""
    dossier = tmp_path / "eleve" / "fichiers"
    maison = os.environ.get("HOME")
    assert web.application(persistant=dossier) is app
    assert os.environ.get("HOME") == maison  # la maison ne devient le dossier persistant que dans le navigateur
    assert dossier.is_dir()
    assert web.application(persistant=dossier) is app  # redonné : rien ne change
    assert not stockage._montes


def test_application_persistant_dans_le_navigateur():
    """Dans le navigateur, le même réglage monte le dossier dans IndexedDB (``stockage.monter``), une fois."""
    sortie = en_navigateur("""
        import types
        montages = []
        fs = types.SimpleNamespace(filesystems=types.SimpleNamespace(IDBFS="idbfs"),
                                   mount=lambda type_, options, chemin: montages.append((options.autoPersist, chemin)),
                                   syncfs=lambda peupler, rappel: rappel())
        sys.modules["pyodide_js"] = types.SimpleNamespace(FS=fs)
        sys.modules["js"] = types.SimpleNamespace(document=types.SimpleNamespace(addEventListener=lambda *a: None, hidden=False, hasFocus=lambda: True), location=types.SimpleNamespace(search=""),
                                                  window=types.SimpleNamespace(addEventListener=lambda *a: None),
                                                  setInterval=lambda *a: 0, Function=types.SimpleNamespace(new=lambda *a: lambda *b: types.SimpleNamespace(attendre=lambda f: None, poser=lambda *c: False)),
                                                  Object=types.SimpleNamespace(new=types.SimpleNamespace), navigator=types.SimpleNamespace())
        sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=lambda f: f, create_once_callable=lambda f: f)
        # stockage._IDBFS_JS : la restauration du seul montage (éprouvée avec le vrai IDBFS dans test_stockage.py)
        sys.modules["pyodide.code"] = types.SimpleNamespace(run_js=lambda source: lambda FS: types.SimpleNamespace(
            restaurer=lambda chemin, rappel: rappel()))
        from qtpy6.web import application, bloquant
        import qtpy6.web; qtpy6.web._session_de_l_onglet = lambda: None  # sessionStorage : sonde de SmartTeacher
        bloquant._suspendre = lambda brancher: brancher(lambda e=None: None)
        application(persistant="/tmp/eleve")
        application(persistant="/tmp/eleve")
        print(montages)
    """)
    assert sortie.splitlines()[-1] == "[(True, '/tmp/eleve')]"  # après la ligne de taille du montage


# Une page doublée qui garde ses écouteurs (``ecouteurs[nom]``) et dont l'état se pose (``page.hidden``, ``page.focus``,
# ``navigateur.onLine``) : la vie de la page que les doublures rendent en signaux de Qt (``_etat_de_la_page``,
# ``reseau_web.QNetworkInformation``).
_PAGE_VIVANTE = """
    import types
    ecouteurs = {}
    ecouter = lambda nom, f, *a: ecouteurs.setdefault(nom, []).append(f)
    page = types.SimpleNamespace(addEventListener=ecouter, hidden=False, focus=True)
    page.hasFocus = lambda: page.focus
    navigateur, adresse = types.SimpleNamespace(onLine=True), types.SimpleNamespace(search="?essai=3&plein")
    sys.modules["js"] = types.SimpleNamespace(document=page, window=types.SimpleNamespace(addEventListener=ecouter),
                                              navigator=navigateur, location=adresse, setInterval=lambda *a: 0,
                                              Function=types.SimpleNamespace(new=lambda *a: lambda *b: types.SimpleNamespace(attendre=lambda f: None, poser=lambda *c: False)),
                                              Object=types.SimpleNamespace(new=types.SimpleNamespace))
    sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=lambda f: f, create_once_callable=lambda f: f)
    def evenement(nom, **champs):
        e = types.SimpleNamespace(empeche=False, returnValue=None, **champs)
        e.preventDefault = lambda: setattr(e, "empeche", True)
        for f in ecouteurs.get(nom, []):
            f(e)
        return e
    from qtpy6.web import application, bloquant
    import qtpy6.web; qtpy6.web._session_de_l_onglet = lambda: None  # sessionStorage : sonde de SmartTeacher
    bloquant._pyodide_plus_tard = lambda tache: tache()  # sans boucle de page ici, un slot reporté passe aussitôt
    app = application()
"""


def test_etat_de_l_application_suit_la_page():
    """Qt-WASM n'émet pas ``applicationStateChanged`` : la page cachée, sans le focus, revenue, puis quittée le donne,
    une fois par changement, et ``applicationState()`` le relit ; ``aboutToQuit`` part au départ pour de bon seulement."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent("""
        from qtpy6.QtGui import QGuiApplication
        vus = []
        app.applicationStateChanged.connect(lambda s: vus.append(s.name))
        app.aboutToQuit.connect(lambda: vus.append("aboutToQuit"))
        print(QGuiApplication.applicationState().name)
        page.hidden = True; evenement("visibilitychange"); evenement("visibilitychange")
        page.hidden, page.focus = False, False; evenement("visibilitychange")
        page.focus = True; evenement("focus")
        evenement("pagehide", persisted=True)
        evenement("pageshow")
        evenement("pagehide", persisted=False)
        print(vus, QGuiApplication.applicationState().name)
    """))
    assert sortie.splitlines()[-2:] == [
        "ApplicationActive",
        "['ApplicationHidden', 'ApplicationInactive', 'ApplicationActive', 'ApplicationSuspended', 'ApplicationActive', "
        "'ApplicationSuspended', 'aboutToQuit'] ApplicationSuspended"]


# Le plein écran de la page doublé : ``accorder`` dit si le navigateur accorde la demande (geste de l'utilisateur ou non) ;
# ``fullscreenchange`` part comme dans le navigateur, après coup (à la tâche suivante, ici dans ``etat``).
_PLEIN_ECRAN = """
    from qtpy6.QtCore import QEvent, QObject, Qt
    from qtpy6.QtWidgets import QMainWindow
    page.fullscreenElement, accorder, demandes, a_venir = None, [True], [], []
    promesse = types.SimpleNamespace(catch=lambda f: None)
    def demander():
        demandes.append("entrer")
        if accorder[0]:
            page.fullscreenElement = page.documentElement
            a_venir.append("fullscreenchange")
        return promesse
    def quitter():
        demandes.append("sortir")
        page.fullscreenElement = None
        a_venir.append("fullscreenchange")
        return promesse
    page.documentElement, page.exitFullscreen = types.SimpleNamespace(requestFullscreen=demander), quitter
    navigateur.keyboard = types.SimpleNamespace(lock=lambda: (demandes.append("lock"), promesse)[1],
                                                unlock=lambda: demandes.append("unlock"))
    changes = []
    class Espion(QObject):
        def eventFilter(self, o, e):
            if e.type() == QEvent.Type.WindowStateChange:
                changes.append(o.windowState().name)
            return False
    f = QMainWindow(); espion = Espion(); f.installEventFilter(espion)
    def tour():
        app.processEvents()
        while a_venir:
            evenement(a_venir.pop(0))
        app.processEvents(); app.processEvents()
    def etat(nom, ensemble=False):  # ensemble : l'écho de la plateforme hors écran peut rejouer un état posé à la main
        tour()
        print(nom, f.windowState().name, bool(f.windowFlags() & Qt.WindowType.FramelessWindowHint),
              sorted(set(changes)) if ensemble else changes, demandes)
        changes.clear(); demandes.clear()
"""


def test_plein_ecran_de_la_fenetre_principale_suit_le_navigateur():
    """La première QMainWindow sans parent est sans cadre et maximisée ; ``showFullScreen`` ne la met en plein écran
    qu'une fois le navigateur passé en plein écran ; une sortie par le navigateur (Échap) la rend maximisée par UN seul
    ``WindowStateChange`` ; ``showNormal`` sort du plein écran des deux côtés et la laisse maximisée ; un état normal
    ou un plein écran posé sans le navigateur revient à maximisée (W1284, 08/12/2026)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        f.show(); etat("montrée")
        f.showFullScreen(); etat("plein")
        page.fullscreenElement = None; evenement("fullscreenchange"); etat("échap")
        f.showFullScreen(); etat("replein")
        f.showNormal(); etat("normale")
        f.setWindowState(Qt.WindowState.WindowNoState); etat("état normal", True)
        f.setWindowState(Qt.WindowState.WindowFullScreen); etat("état plein", True)
    """))
    assert sortie.splitlines()[-7:] == [
        "montrée WindowMaximized True ['WindowMaximized'] []",
        "plein WindowFullScreen True ['WindowFullScreen'] ['entrer', 'lock']",
        "échap WindowMaximized True ['WindowMaximized'] ['unlock']",
        "replein WindowFullScreen True ['WindowFullScreen'] ['entrer', 'lock']",
        "normale WindowMaximized True ['WindowMaximized'] ['sortir', 'unlock']",
        "état normal WindowMaximized True ['WindowMaximized', 'WindowNoState'] []",
        "état plein WindowMaximized True ['WindowFullScreen', 'WindowMaximized'] []"]


def test_plein_ecran_refuse_ne_passe_jamais_la_fenetre_en_plein_ecran():
    """Hors d'un geste de l'utilisateur, le navigateur refuse le plein écran sans bruit : la fenêtre n'a jamais été
    plein écran, aucun ``WindowStateChange`` ; montrée par ``showFullScreen`` seul, elle apparaît maximisée."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        accorder[0] = False
        f.showFullScreen(); etat("refusé")
        f.showFullScreen(); print(f.isFullScreen()); etat("refusé encore")
    """))
    assert sortie.splitlines()[-3:] == [
        "refusé WindowMaximized True ['WindowMaximized'] ['entrer', 'lock']",
        "False",
        "refusé encore WindowMaximized True [] ['entrer', 'lock']"]


def test_fenetre_secondaire_suit_l_intention_de_l_application():
    """Une fenêtre de premier plan montrée par ``show`` couvre la page comme Qt-WASM le fait (il la met d'office en plein
    écran), mais maximisée sans cadre, posés avant l'affichage, sans que le navigateur soit en plein écran ;
    ``showMaximized`` lui fait occuper la page, sans cadre ; ``showNormal`` lui rend cadre et taille ; ``showFullScreen``
    accordé puis Échap : maximisée, sans cadre, le navigateur quitté une fois pour toutes les fenêtres (W1284)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        f.show(); etat("principale")
        g = QMainWindow(); g.installEventFilter(espion)
        def etat_g(nom):
            tour()
            print(nom, g.windowState().name, bool(g.windowFlags() & Qt.WindowType.FramelessWindowHint), changes, demandes)
            changes.clear(); demandes.clear()
        g.show(); etat_g("montrée")
        g.showMaximized(); etat_g("page")
        g.showNormal(); etat_g("normale")
        g.showFullScreen(); etat_g("plein")
        page.fullscreenElement = None; evenement("fullscreenchange"); etat_g("échap")
        print(f.windowState().name)
        h = QMainWindow(); h.setWindowState(Qt.WindowState.WindowFullScreen)  # le plein écran d'office de Qt-WASM
        h.show(); tour()
        print("d'office", h.windowState().name, bool(h.windowFlags() & Qt.WindowType.FramelessWindowHint), demandes)
    """))
    assert sortie.splitlines()[-7:] == [
        "montrée WindowMaximized True ['WindowMaximized'] []",
        "page WindowMaximized True [] []",
        "normale WindowNoState False ['WindowNoState'] []",
        "plein WindowFullScreen True ['WindowMaximized', 'WindowFullScreen'] ['entrer', 'lock']",
        "échap WindowMaximized True ['WindowMaximized'] ['unlock']",
        "WindowMaximized",
        "d'office WindowMaximized True []"]


def test_fenetre_detruite_ne_reste_pas_dans_la_page():
    """SmartTeacher [L-124] (journaux d'élèves des 11/12 et 16/12/2026) : le lecteur, fenêtre de premier plan qui occupait
    la page, est détruit au retour à l'accueil (``deleteLater``) pendant que l'application garde sa référence Python ;
    ``showMaximized`` de l'accueil puis la sortie du plein écran par le navigateur parcouraient les fenêtres de la page et
    levaient « Internal C++ object (…) already deleted ». Une fenêtre détruite quitte la page."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        f.show(); etat("accueil")
        f.showFullScreen(); etat("accueil plein")
        from qtpy6.QtCore import QCoreApplication
        g = QMainWindow(); g.showFullScreen(); etat("lecteur")
        g.deleteLater(); QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        try:  # g garde son enveloppe Python, son objet C++ est détruit
            g.isVisible()
        except RuntimeError as e:
            print("détruite", "already deleted" in str(e))
        f.showMaximized(); etat("accueil maximisée")
        f.showFullScreen(); etat("accueil replein")
        page.fullscreenElement = None; evenement("fullscreenchange"); etat("échap")
    """))
    assert sortie.splitlines()[-4:] == [
        "détruite True",
        "accueil maximisée WindowMaximized True ['WindowMaximized'] ['sortir', 'unlock']",
        "accueil replein WindowFullScreen True ['WindowFullScreen'] ['entrer', 'lock']",
        "échap WindowMaximized True ['WindowMaximized'] ['unlock']"]


def test_fenetre_ramassee_quitte_la_page_sans_erreur():
    """SmartTeacher [L-127] (sonde W1713, 29/12/2026) : une fenêtre de la page dont l'application lâche la dernière
    référence Python meurt par son enveloppe : le ramasse-miettes efface d'abord les références faibles (la page l'a déjà
    oubliée), puis le destructeur C++ émet ``destroyed`` ; l'oubli recevait alors ``None`` et levait « cannot create weak
    reference to 'NoneType' object » dans le rappel."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        import gc, sys
        erreurs = []
        sys.excepthook = lambda t, v, tb: erreurs.append(repr(v))
        f.show()  # la principale ; la fenêtre lâchée est une autre
        g = QMainWindow(); g.show(); tour()
        del g; tour(); gc.collect(); tour()
        print("erreurs", erreurs)
    """))
    assert sortie.splitlines()[-1] == "erreurs []"


def test_dialogue_menu_et_outil_restent_a_leur_taille():
    """Le plein écran d'office de Qt-WASM ne devient « couvrir la page » que pour une fenêtre de premier plan
    (``Qt.Window``) : un dialogue non modal montré par ``show()``, un menu, une fenêtre ``Qt.Tool`` restent à leur
    taille, avec leur cadre, même mis en plein écran avant d'être montrés (W1284)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent(_PLEIN_ECRAN) + textwrap.dedent("""
        from qtpy6.QtWidgets import QDialog, QMenu, QWidget
        f.show(); tour()
        familles = (("dialogue", QDialog(f)), ("menu", QMenu(f)), ("outil", QWidget(f, Qt.WindowType.Tool)))
        for nom, w in familles:
            w.show(); tour()
            print(nom, w.windowState().name, bool(w.windowFlags() & Qt.WindowType.FramelessWindowHint))
            w.close()
        for nom, w in familles:
            w.setWindowState(Qt.WindowState.WindowFullScreen)  # le plein écran d'office de Qt-WASM
            w.show(); tour()
            print(nom, "d'office", w.windowState().name, bool(w.windowFlags() & Qt.WindowType.FramelessWindowHint))
            w.close()
    """))
    assert sortie.splitlines()[-6:] == [
        "dialogue WindowNoState False", "menu WindowNoState False", "outil WindowNoState False",
        "dialogue d'office WindowFullScreen False", "menu d'office WindowFullScreen False",
        "outil d'office WindowFullScreen False"]


def test_la_page_qui_part_appelle_ses_slots_sur_place():
    """Un slot reporté à la tâche suivante (``_relayer``) ne passe jamais quand la page part : après ``pagehide``, aucune
    tâche n'est promise. Dès ``pagehide`` et jusqu'à ``pageshow``, les slots passent donc sur place, ceux d'``aboutToQuit``
    comme ceux qu'un écouteur de l'application émet ensuite (le pont de SmartTeacher : ``enregistrer`` puis ``ranger`` sur
    ``enregistree``, la réponse perdue à la fermeture de l'onglet sans cela, sonde ``fermer_onglet``, W1284)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent("""
        from qtpy6.QtCore import QObject, Signal
        reportes = []
        bloquant._pyodide_plus_tard = reportes.append  # la page part : la tâche suivante ne viendra pas
        class Lecteur(QObject):
            enregistree = Signal()
        lecteur, vus = Lecteur(), []
        lecteur.enregistree.connect(lambda: vus.append("rangée"))
        app.aboutToQuit.connect(lambda: (vus.append("aboutToQuit"), lecteur.enregistree.emit()))
        ecouter("pagehide", lambda e: lecteur.enregistree.emit())  # posé après qtpy6, comme le pont
        lecteur.enregistree.emit()
        print(vus, len(reportes))
        reportes.clear()
        evenement("pagehide", persisted=False)
        print(vus, len(reportes))
        evenement("pageshow")
        lecteur.enregistree.emit()
        print(len(reportes))
    """))
    assert sortie.splitlines()[-3:] == ["[] 1", "['aboutToQuit', 'rangée', 'rangée'] 0", "1"]


def test_fermer_l_onglet_passe_par_close_event():
    """Avant la fermeture de l'onglet, chaque fenêtre visible reçoit ``closeEvent`` ; une seule qui l'ignore fait demander
    « Quitter la page ? » (``preventDefault``), comme un éditeur qui refuse sa fermeture sur un bureau. Les slots d'un
    signal émis dans ``closeEvent`` passent sur place : Chromium peut décharger la page sans autre tâche (SmartTeacher,
    ``enregistree`` du lecteur, la réponse perdue, sonde ``fermer_onglet`` sous QtWebEngine, W1284) ; après, ils sont
    de nouveau reportés (l'élève a pu rester)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent("""
        from qtpy6.QtCore import Signal
        from qtpy6.QtWidgets import QWidget
        reportes = []
        bloquant._pyodide_plus_tard = reportes.append  # la page part : la tâche suivante ne viendra peut-être pas
        class Fenetre(QWidget):
            garder = False
            enregistree = Signal()
            def closeEvent(self, e):
                print("closeEvent")
                self.enregistree.emit()
                e.ignore() if self.garder else e.accept()
        f = Fenetre(); f.show()
        f.enregistree.connect(lambda: print("rangée"))
        cachee = Fenetre(); cachee.garder = True
        print(evenement("beforeunload").empeche)
        f.garder = True
        print(evenement("beforeunload").empeche, f.isVisible())
        f.enregistree.emit()
        print(len(reportes))
    """))
    assert sortie.splitlines()[-7:] == ["closeEvent", "rangée", "False", "closeEvent", "rangée", "True True", "1"]


def test_information_reseau_suit_la_page():
    """``QNetworkInformation`` sans backend dans Qt-WASM : ``navigator.onLine`` et ``online``/``offline``, même code qu'en
    natif (``loadDefaultBackend``, ``instance``, ``reachabilityChanged``)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent("""
        from qtpy6.QtNetwork import QNetworkInformation
        print(QNetworkInformation.instance(), QNetworkInformation.loadDefaultBackend())
        info = QNetworkInformation.instance()
        vus = []
        info.reachabilityChanged.connect(lambda r: vus.append(r.name))
        navigateur.onLine = False; evenement("offline"); evenement("offline")
        navigateur.onLine = True; evenement("online")
        print(vus, info.reachability().name, info is QNetworkInformation.instance())
    """))
    assert sortie.splitlines()[-2:] == ["None True", "['Disconnected', 'Online'] Online True"]


def test_adresse_de_la_page_en_arguments_et_relance():
    """``?essai=3&plein`` arrive dans ``QCoreApplication.arguments()`` comme ``--essai=3 --plein`` sur un bureau ;
    ``QProcess.startDetached`` de l'application elle-même rouvre la page à l'adresse de ses options, d'un autre
    programme il échoue (un navigateur ne lance rien de détaché)."""
    sortie = en_navigateur(textwrap.dedent(_PAGE_VIVANTE) + textwrap.dedent("""
        from qtpy6.QtCore import QProcess
        print(app.arguments()[1:])
        print(QProcess.startDetached("autre", ["--essai=4"]), adresse.search)
        print(QProcess.startDetached(app.applicationFilePath(), ["script.py", "--essai=4", "--section=Réseaux sociaux", "--plein"]), adresse.search)
    """))
    assert sortie.splitlines()[-3:] == ["['--essai=3', '--plein']", "(False, 0) ?essai=3&plein",
                                        "(True, 0) ?essai=4&section=R%C3%A9seaux+sociaux&plein="]


# La page doublée (inerte) et un dossier persistant ``P`` monté par ``application`` ; ``H`` : la maison volatile de
# Pyodide (/home/pyodide), sans variable XDG, comme dans le navigateur. Le montage lui-même est éprouvé au-dessus.
_PAGE_PERSISTANTE = """
    import json, os, types
    H, P = sys.argv[1], sys.argv[2]
    os.environ["HOME"] = H
    for v in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        os.environ.pop(v, None)
    sys.modules["js"] = types.SimpleNamespace(document=types.SimpleNamespace(addEventListener=lambda *a: None, hidden=False, hasFocus=lambda: True), location=types.SimpleNamespace(search=""),
                                                  window=types.SimpleNamespace(addEventListener=lambda *a: None),
                                              setInterval=lambda *a: 0, Function=types.SimpleNamespace(new=lambda *a: lambda *b: types.SimpleNamespace(attendre=lambda f: None, poser=lambda *c: False)),
                                              Object=types.SimpleNamespace(new=types.SimpleNamespace), navigator=types.SimpleNamespace())
    sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=lambda f: f, create_once_callable=lambda f: f)
    from qtpy6.web import application, stockage
    import qtpy6.web; qtpy6.web._session_de_l_onglet = lambda: None  # sessionStorage : sonde de SmartTeacher
    stockage.monter = lambda dossier, disque=False: (os.makedirs(dossier, exist_ok=True), stockage._montes.add(str(dossier)))
    application(persistant=P)
"""


def en_navigateur_persistant(code, tmp_path, avant=""):
    """``code`` après ``application(persistant=...)`` dans un navigateur simulé ; ``avant`` : ce que l'application a fait
    avant cet appel (une variable d'environnement posée)."""
    maison, dossier = tmp_path / "home" / "pyodide", tmp_path / "persist"
    maison.mkdir(parents=True)
    page = textwrap.dedent(_PAGE_PERSISTANTE).replace("application(persistant=P)\n", textwrap.dedent(avant) + "application(persistant=P)\n")
    return en_navigateur(page + textwrap.dedent(code), str(maison), str(dossier)), str(maison), str(dossier)


def test_emplacements_standard_dans_le_dossier_persistant(tmp_path):
    """Dans le navigateur, ce qui survit à un redémarrage sur un bureau (maison, documents, données, réglages, état)
    survit au rechargement : les emplacements standard de Qt tombent dans le dossier ``persistant`` ; le cache, le
    temporaire et le dossier d'exécution restent volatils, comme leur sens Qt (CONFORMITE.md de [CAD-7], W1284)."""
    sortie, maison, dossier = en_navigateur_persistant("""
        from qtpy6.QtCore import QStandardPaths as S
        print(json.dumps({l.name: S.writableLocation(l) for l in S.StandardLocation}))
    """, tmp_path)
    emplacements = json.loads(sortie.splitlines()[-1])
    volatils = {"CacheLocation", "GenericCacheLocation", "TempLocation", "RuntimeLocation"}
    persistants = {"DesktopLocation", "DocumentsLocation", "DownloadLocation", "HomeLocation", "AppDataLocation",
                   "AppLocalDataLocation", "GenericDataLocation", "GenericConfigLocation", "AppConfigLocation",
                   "ConfigLocation", "MusicLocation", "PicturesLocation", "MoviesLocation", "ApplicationsLocation",
                   "FontsLocation", "StateLocation", "GenericStateLocation", "PublicShareLocation", "TemplatesLocation"}
    for nom in persistants & set(emplacements):
        assert emplacements[nom] == dossier or emplacements[nom].startswith(dossier + "/"), (nom, emplacements[nom])
    for nom in volatils:
        assert not emplacements[nom].startswith(dossier), (nom, emplacements[nom])
    assert emplacements["CacheLocation"].startswith(maison + "/.cache")  # le cache reste celui de la maison volatile
    assert emplacements["HomeLocation"] == dossier


def test_reglages_ini_de_l_utilisateur_dans_le_dossier_persistant(tmp_path):
    """``QSettings(IniFormat, UserScope, …)`` range son fichier sous les réglages de l'utilisateur : persistants."""
    sortie, _, dossier = en_navigateur_persistant("""
        from qtpy6.QtCore import QSettings
        s = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Org", "Appli")
        s.setValue("n", 7)
        s.sync()
        print(s.fileName(), os.path.exists(s.fileName()))
    """, tmp_path)
    assert sortie.splitlines()[-1] == f"{dossier}/.config/Org/Appli.ini True"


def test_corbeille_dans_le_navigateur(tmp_path):
    """Qt-WASM n'a pas de corbeille (``QFile.moveToTrash`` rendait False, le fichier restait) : celle de freedesktop.org,
    sous les données de l'utilisateur, donc dans le dossier persistant ; un nom déjà pris y prend un suffixe, la fiche
    ``.trashinfo`` dit d'où il vient. La forme du retour est celle de la liaison (PyQt6 : ``(ok, chemin)``)."""
    sortie, _, dossier = en_navigateur_persistant("""
        from qtpy6 import PYQT6
        from qtpy6.QtCore import QFile
        print("supporte", QFile.supportsMoveToTrash())
        for i in range(2):
            with open(f"{P}/a b.txt", "w") as f:
                f.write(f"v{i}")
            r = QFile.moveToTrash(f"{P}/a b.txt")
            print("statique", r if PYQT6 else (r, None), os.path.exists(f"{P}/a b.txt"))
        with open(f"{P}/c.txt", "w") as f:
            f.write("c")
        q = QFile(f"{P}/c.txt")
        print("instance", q.moveToTrash(), q.fileName())
        print("absent", QFile.move_to_trash(f"{P}/rien"))
    """, tmp_path)
    corbeille = f"{dossier}/.local/share/Trash"
    lignes = sortie.splitlines()[-5:]
    assert lignes[0] == "supporte True"
    assert lignes[1] in (f"statique (True, '{corbeille}/files/a b.txt') False", "statique (True, None) False")
    assert lignes[2] in (f"statique (True, '{corbeille}/files/a b.txt-0001') False", "statique (True, None) False")
    assert lignes[3] == f"instance True {corbeille}/files/c.txt"
    assert lignes[4] in ("absent False", "absent (False, '')")
    assert Path(corbeille, "files/a b.txt").read_text() == "v0"
    assert Path(corbeille, "files/a b.txt-0001").read_text() == "v1"
    fiche = Path(corbeille, "info/a b.txt-0001.trashinfo").read_text().splitlines()
    assert fiche[:2] == ["[Trash Info]", f"Path={dossier}/a%20b.txt"]
    assert fiche[2].startswith("DeletionDate=") and len(fiche[2]) == len("DeletionDate=2026-12-06T22:00:00")


def test_caches_hors_du_dossier_persistant(tmp_path):
    """Le dossier persistant devenu la maison est relu EN ENTIER en mémoire à chaque visite : aucun cache n'y tombe par
    défaut. ``~/.cache`` (XDG : fontconfig, pip, jedi, parso), matplotlib (hors Linux, il prend ``~/.matplotlib`` pour
    son cache de polices : sys.platform vaut emscripten) et le bytecode d'un module rangé dans le dossier persistant
    (un script d'élève importé) restent dans la maison volatile de Pyodide."""
    pytest.importorskip("matplotlib")
    sortie, maison, dossier = en_navigateur_persistant("""
        import importlib, matplotlib
        open(f"{P}/script_eleve.py", "w").write("X = 1\\n")
        sys.path.insert(0, P)
        importlib.import_module("script_eleve")
        lieux = {"XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME"), "matplotlib": matplotlib.get_cachedir(),
                 "pycache_prefix": sys.pycache_prefix}
        print(json.dumps(lieux))
        print(json.dumps([os.path.join(r, n) for r, ds, fs in os.walk(P) for n in ds + fs]))
    """, tmp_path)
    *_, lieux, arbre = sortie.splitlines()
    for nom, lieu in json.loads(lieux).items():
        assert lieu and lieu.startswith(maison + "/.cache"), (nom, lieu)
    assert json.loads(arbre) == [f"{dossier}/script_eleve.py"]  # ni __pycache__ ni .matplotlib dans le dossier


def test_caches_choisis_par_l_application_respectes(tmp_path):
    """Une variable de cache que l'application a posée avant ``application(persistant=...)`` n'est pas remplacée."""
    sortie, maison, dossier = en_navigateur_persistant("""
        print(os.environ["XDG_CACHE_HOME"], os.environ["MPLCONFIGDIR"])
    """, tmp_path, avant="""
        os.environ["XDG_CACHE_HOME"], os.environ["MPLCONFIGDIR"] = "/choix/cache", "/choix/mpl"
    """)
    assert sortie.splitlines()[-1] == "/choix/cache /choix/mpl"


def test_tactile_detecte_en_natif(app, monkeypatch):
    """Un écran tactile parmi les périphériques de Qt : détecté ; une souris et un pavé tactile : non (sans écran branché ici,
    les périphériques sont simulés)."""
    D = QtGui.QInputDevice.DeviceType
    appareils = lambda *types: [type("Appareil", (), {"type": lambda _, t=t: t})() for t in types]  # noqa: E731
    monkeypatch.setattr(QtGui.QInputDevice, "devices", lambda: appareils(D.Mouse, D.TouchPad))
    assert not tactile.detecte()
    monkeypatch.setattr(QtGui.QInputDevice, "devices", lambda: appareils(D.Mouse, D.TouchScreen))
    assert tactile.detecte()


def test_feuille_tactile_concatenee(app):
    app.set_style_sheet("QLabel { color: red; }")
    try:
        assert tactile.marge() == 2
        tactile.activer(app, cible=44)
        assert tactile.ACTIF and app.style_sheet().startswith("QLabel { color: red; }")
        assert "min-height: 44px" in app.style_sheet()
        assert tactile.marge() == (44 - 26) // 2
    finally:
        tactile.ACTIF = False
        app.set_style_sheet("")


def _zone_longue():
    zone = QtWidgets.QScrollArea()
    page = QtWidgets.QWidget()
    page.setFixedSize(200, 3000)
    zone.setWidget(page)
    zone.resize(220, 300)
    return zone, zone.verticalScrollBar()


def _attendre(app, condition, secondes=5):
    fin = time.monotonic() + secondes
    while not condition() and time.monotonic() < fin:
        app.processEvents()
        time.sleep(0.005)
    return condition()


def test_defiler_au_doigt_inchange_en_natif(app):
    """Hors navigateur, rien sans ``activer`` ; avec, la saisie de QScroller seule, sans le relais des images."""
    zone, _ = _zone_longue()
    tactile.defiler_au_doigt(zone)
    assert not QtWidgets.QScroller.hasScroller(zone.viewport())
    tactile.ACTIF = True
    try:
        tactile.defiler_au_doigt(zone)
    finally:
        tactile.ACTIF = False
    assert QtWidgets.QScroller.hasScroller(zone.viewport())
    assert not [o for o in zone.children() if isinstance(o, tactile._Inertie)]


def test_inertie_part_a_la_vitesse_du_doigt_et_reste_dans_la_plage(app):
    zone, barre = _zone_longue()
    relais = tactile._Inertie(zone)
    barre.setValue(100)
    assert relais.courir(0, 400, 1000)
    (course,) = relais.courses
    assert (course.startValue(), course.endValue(), course.duration()) == (100, 400, 600)  # 2 x 300 px / 1000 px/s
    pente = course.easingCurve().valueForProgress(0.001) * 300 / (0.001 * 600)  # px/ms au départ
    assert abs(pente - 1) < 0.01
    assert _attendre(app, lambda: barre.value() == 400)
    assert relais.courir(0, 10**6, 1000) and relais.courses[0].endValue() == barre.maximum()  # bornée : pas de rebond
    relais.arreter()
    assert not relais.courir(0, barre.value(), 1000) and not relais.courir(0, 0, 0)  # rien à courir


def test_inertie_arretee_par_le_doigt_la_plage_ou_la_destruction(app):
    zone, barre = _zone_longue()
    case = QtWidgets.QCheckBox("case", zone.widget())
    zone.show()
    QtWidgets.QScroller.grabGesture(zone.viewport(), QtWidgets.QScroller.ScrollerGestureType.TouchGesture)
    relais = tactile._Inertie(zone)
    relais.courir(0, 2000, 1000)
    assert _attendre(app, lambda: barre.value() > 50)
    doigt = QtTest.QTest.createTouchDevice()  # le doigt reposé, un vrai toucher : QScroller passe en Pressed
    QtTest.QTest.touchEvent(zone.viewport(), doigt).press(0, QtCore.QPoint(100, 150)).commit()
    assert not relais.courses
    # la souris que le navigateur tire du même doigt : avalée, ce n'est pas un clic
    QtTest.QTest.mouseClick(case, QtCore.Qt.MouseButton.LeftButton, pos=case.rect().center())
    QtTest.QTest.touchEvent(zone.viewport(), doigt).release(0, QtCore.QPoint(100, 150)).commit()
    assert not case.isChecked()
    QtTest.QTest.mouseClick(case, QtCore.Qt.MouseButton.LeftButton, pos=case.rect().center())
    assert case.isChecked()  # au repos, le clic suivant passe
    barre = zone.verticalScrollBar()  # l'enveloppe python d'avant le toucher n'est plus valide
    arret = barre.value()
    _attendre(app, lambda: False, 0.1)
    assert barre.value() == arret
    relais.courir(0, 2000, 1000)
    assert relais.courses[0].startValue() == arret  # repart d'où la page est
    barre.setRange(0, 1500)  # la page change de longueur
    assert not relais.courses
    relais.courir(0, 1400, 1000)
    detruites = []
    relais.courses[0].destroyed.connect(lambda: detruites.append(1))
    zone.deleteLater()
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)  # processEvents ne détruit rien hors d'une boucle
    assert _attendre(app, lambda: detruites)  # pas de course orpheline


def test_toucher_apres_une_course_finie_est_un_clic(app):
    zone, barre = _zone_longue()
    case = QtWidgets.QCheckBox("case", zone.widget())
    zone.show()
    QtWidgets.QScroller.grabGesture(zone.viewport(), QtWidgets.QScroller.ScrollerGestureType.TouchGesture)
    relais = tactile._Inertie(zone)
    relais.courir(0, 200, 2000)
    assert _attendre(app, lambda: barre.value() == 200)  # la course finit d'elle-même
    doigt = QtTest.QTest.createTouchDevice()
    QtTest.QTest.touchEvent(zone.viewport(), doigt).press(0, QtCore.QPoint(100, 150)).commit()
    QtTest.QTest.mouseClick(case, QtCore.Qt.MouseButton.LeftButton, pos=case.rect().center())
    QtTest.QTest.touchEvent(zone.viewport(), doigt).release(0, QtCore.QPoint(100, 150)).commit()
    assert case.isChecked()  # page au repos : le toucher est un clic


def test_toucher_ou_glisse(app):
    class Case(QtWidgets.QWidget):  # agit au clic, et au doigt au lever d'un toucher seulement
        def __init__(self):
            super().__init__()
            self.toucher, self.clics = tactile.Toucher(), 0
            self.resize(200, 200)

        def mousePressEvent(self, evenement):
            if not self.toucher.appui(evenement):
                self.clics += 1

        def mouseMoveEvent(self, evenement):
            self.toucher.bouge(evenement)

        def mouseReleaseEvent(self, evenement):
            self.clics += self.toucher.leve(evenement)

    case = Case()
    case.show()
    doigt, fenetre = QtTest.QTest.createTouchDevice(), case.windowHandle()

    def geste(*points):
        QtTest.QTest.touchEvent(fenetre, doigt).press(0, QtCore.QPoint(*points[0])).commit()
        for point in points[1:]:
            QtTest.QTest.touchEvent(fenetre, doigt).move(0, QtCore.QPoint(*point)).commit()
        QtTest.QTest.touchEvent(fenetre, doigt).release(0, QtCore.QPoint(*points[-1])).commit()

    tactile.ACTIF = True
    try:
        geste((100, 100), (102, 101))
        assert case.clics == 1  # un toucher, même tremblé sous le seuil
        geste((100, 40), (100, 100), (100, 160))
        assert case.clics == 1  # un glissé ne clique pas, même revenu près du départ
        geste((100, 100), (100, 130), (100, 101))
        assert case.clics == 1
        case.toucher.point = QtCore.QPointF(case.mapToGlobal(QtCore.QPoint(5, 5)))  # un toucher annulé, jamais relâché
        case.toucher.appui(QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonPress, QtCore.QPointF(5, 5), QtCore.QPointF(5, 5),
                                             QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.LeftButton,
                                             QtCore.Qt.KeyboardModifier.NoModifier))
        assert case.toucher.point is None  # l'appui suivant l'oublie, et la souris réelle n'arme rien
        QtTest.QTest.mouseRelease(case, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
        assert case.clics == 1  # un relâchement sans appui noté n'est pas un toucher
        QtTest.QTest.mouseClick(case, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(5, 5))
        assert case.clics == 2  # la souris agit à l'appui, comme avant
    finally:
        tactile.ACTIF = False
    geste((100, 40), (100, 160))
    assert case.clics == 3  # sans ACTIF, le doigt est une souris : appui immédiat


def test_rangee_se_replie(app):
    zone = QtWidgets.QWidget()
    rangee = dispositions.Rangee(6)
    zone.set_layout(rangee)
    for i in range(6):
        rangee.add_widget(QtWidgets.QPushButton("Bouton %d" % i))
    assert rangee.heightForWidth(200) > rangee.heightForWidth(1000)  # étroite : plusieurs lignes (camelCase : le
    # snake_case de PySide6 appelle ici la méthode de base, qui rend -1)
    boutons = zone.find_children(QtWidgets.QPushButton)
    fixe = boutons[0].sizeHint().width()
    for b in boutons[1:]:
        b.set_size_policy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    rangee.setGeometry(QtCore.QRect(0, 0, 1000, 100))
    largeurs = [b.geometry().width() for b in boutons]
    assert largeurs[0] == fixe and len(set(largeurs[1:-1])) == 1, largeurs  # parts égales, le reste au dernier
    assert boutons[-1].geometry().right() == 999, "les extensibles n'occupent pas toute la ligne"


def test_rangee_ressort_et_espacement(app):
    """Qt tient tout QSpacerItem pour vide : la rangée ne doit pas les sauter pour autant."""
    zone = QtWidgets.QWidget()
    rangee = dispositions.Rangee(6)
    zone.set_layout(rangee)
    a, b, c = (QtWidgets.QPushButton(t) for t in "abc")
    rangee.add_widget(a)
    rangee.addStretch()
    rangee.add_widget(b)
    rangee.addSpacing(20)
    rangee.add_widget(c)
    rangee.setGeometry(QtCore.QRect(0, 0, 1000, 100))
    assert a.geometry().x() == 0 and c.geometry().right() == 999, "le ressort ne pousse pas la suite à droite"
    assert c.geometry().x() - b.geometry().right() - 1 == 6 + 20 + 6, "l'espacement fixe est ignoré"


def test_rangee_recalcule_apres_changement(app):
    """La hauteur par largeur est gardée en cache : un item caché ou qui s'élargit doit la faire recalculer."""
    zone = QtWidgets.QWidget()
    rangee = dispositions.Rangee(6)
    zone.set_layout(rangee)
    boutons = [QtWidgets.QPushButton("B") for _ in range(4)]
    for b in boutons:
        rangee.add_widget(b)
    une_ligne = rangee.heightForWidth(400)
    for b in boutons:
        b.set_text("Un bouton bien plus large")
    assert rangee.heightForWidth(400) > une_ligne, "le texte élargi ne replie pas la rangée : cache périmé"
    for b in boutons[1:]:
        b.hide()
    assert rangee.heightForWidth(400) == une_ligne, "les boutons cachés comptent encore : cache périmé"

def test_rangee_elargir(app):
    """``elargir`` : les extensibles gardent leur largeur et reçoivent chacun la même part de la place libre (celle
    qu'un ressort entre deux leur aurait laissée entre eux) ; un item non extensible garde la sienne."""
    zone = QtWidgets.QWidget()
    rangee = dispositions.Rangee(6, elargir=True)
    zone.set_layout(rangee)
    boutons = [QtWidgets.QPushButton(t) for t in ("A", "Un bouton large", "B")]
    for b in boutons:
        b.set_size_policy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        rangee.add_widget(b)
    fixe = QtWidgets.QLabel("fixe")
    rangee.add_widget(fixe)
    rangee.setGeometry(QtCore.QRect(0, 0, 1000, 100))
    ajouts = [b.geometry().width() - b.sizeHint().width() for b in boutons]
    assert max(ajouts) - min(ajouts) <= 1 and min(ajouts) > 100, ajouts
    assert fixe.geometry().width() == fixe.sizeHint().width() and fixe.geometry().right() == 999


def test_versions_json():
    v = json.loads((RACINE / "qtpy6" / "web" / "versions.json").read_text())
    assert {"pyodide_qt", "pyodide"} <= set(v) and v["pyodide_qt"]["abi"].startswith("cp")


def test_assembler(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    zip_ = tmp_path / "app.zip"
    assembler.assembler(zip_, fichiers={"a.py": tmp_path / "a.py"}, paquets=("qtpy6",), pyc=False)
    noms = zipfile.ZipFile(zip_).namelist()
    assert "a.py" in noms and "qtpy6/web/js/travailleur.js" in noms and "qtpy6/web/versions.json" in noms
    assert "qtpy6/web/js/pdfjs/pdf.min.mjs" in noms and "qtpy6/web/js/pdfjs/pdf.worker.min.mjs" in noms
    assert not any("__pycache__" in n for n in noms)
    # par défaut, les .pyc quand cet interpréteur a la version de Python de Pyodide-Qt, et eux seuls
    assembler.assembler(zip_, fichiers={"a.py": tmp_path / "a.py"})
    meme = f"{sys.version_info.major}.{sys.version_info.minor}" == json.loads((RACINE / "qtpy6/web/versions.json").read_text())["pyodide_qt"]["python"]
    assert (f"__pycache__/a.{sys.implementation.cache_tag}.pyc" in zipfile.ZipFile(zip_).namelist()) == meme



def test_construire_avec_une_roue(tmp_path):
    from qtpy6.web.construire import construire
    (tmp_path / "app").mkdir()
    (tmp_path / "app/app.py").write_text("x = 1\n")
    roue = tmp_path / "ext-1.0-cp313-cp313-pyemscripten_2025_0_wasm32.whl"
    roue.write_bytes(b"PK")
    construire(tmp_path / "app/app.py", tmp_path / "site", roues=[roue])
    page = (tmp_path / "site/index.html").read_text()
    assert f'roues: ["./{roue.name}"],' in page and (tmp_path / "site" / roue.name).read_bytes() == b"PK"
    construire(tmp_path / "app/app.py", tmp_path / "site2")
    assert "roues: []," in (tmp_path / "site2/index.html").read_text()

def test_stockage_hors_navigateur(monkeypatch, tmp_path):
    monkeypatch.setattr(stockage, "DOSSIER", str(tmp_path))  # en natif : le magasin du bureau (tests/test_stockage_natif.py)
    assert stockage.lire("cle") is None


def en_navigateur(code, *args):
    """``code`` dans un interpréteur neuf où ``sys.platform`` est celui de Pyodide AVANT l'import de qtpy6 : ce que voient
    les doublures de QtCore et QtGui (le reste de Qt est celui de la machine). Rend la sortie."""
    entete = "import sys\nsys.platform = 'emscripten'\n"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_API=qtpy6.API,  # la liaison des tests, dans le sous-processus aussi
               PYTHONPATH=os.pathsep.join(filter(None, [str(RACINE), os.environ.get("PYTHONPATH")])))
    r = subprocess.run([sys.executable, "-c", entete + textwrap.dedent(code), *args], env=env, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_qprocess_doublé_dans_le_navigateur():
    sortie = en_navigateur("""
        from qtpy6.QtCore import QProcess
        from qtpy6.web.travailleur import ProcessusWeb
        print(QProcess is ProcessusWeb, hasattr(QProcess, "read_all_standard_output"))
    """)
    assert sortie == "True True"  # et le snake_case de qtpy6 lui est donné comme au vrai


def test_pdf_doublé_dans_le_navigateur():
    sortie = en_navigateur("""
        from qtpy6.QtPdf import QPdfDocument
        from qtpy6.QtPdfWidgets import QPdfView
        print(QPdfDocument.__module__, QPdfView.__module__, hasattr(QPdfView, "set_document"), "js" in sys.modules)
    """)
    assert sortie == "qtpy6.web.pdf qtpy6.web.pdf True False"  # js n'est chargé qu'à la première vue


def test_pdf_navigateur_et_clavier_de_la_doublure():
    """La doublure de ``QPdfView`` (``pdf_vue.js`` remplacé par un faux) : ``pageNavigator()`` lit et règle la page de la
    vue ; une touche pressée dans le ``<div>`` (``_touche``) part à Qt comme au QPdfView natif qui a le focus, et n'est
    « prise » (le navigateur ne défile pas) que si un raccourci de la fenêtre l'a déclenchée."""
    sortie = en_navigateur("""
        import types
        from qtpy6.QtCore import QPointF, Qt
        from qtpy6.QtGui import QKeySequence, QShortcut
        from qtpy6.QtWidgets import QApplication, QWidget
        app = QApplication([])
        ffi = types.ModuleType("pyodide.ffi")  # après QtCore, dont la pompe tournerait sur ce faux js
        ffi.create_proxy = ffi.to_js = lambda x: x
        sys.modules.update({"pyodide": types.ModuleType("pyodide"), "pyodide.ffi": ffi, "js": types.SimpleNamespace(
            window=types.SimpleNamespace(qtpy6Conteneur=types.SimpleNamespace(
                getBoundingClientRect=lambda: types.SimpleNamespace(left=0, top=0))))})

        class Vue:  # pdf_vue.js
            page, alle = 2, None
            def __getattr__(self, nom):
                return lambda *_: None
            def rappelClavier(self, touche):
                self.touche = touche
            def pageCourante(self):
                return self.page
            def allerPage(self, n, y):
                self.alle = (n, y)

        from qtpy6.web import pdf
        pdf._JS = types.SimpleNamespace(vue=Vue)
        fenetre, vus = QWidget(), []
        vue = pdf.QPdfView(fenetre)
        QShortcut(QKeySequence(Qt.Key.Key_Right), fenetre, lambda: vus.append("droite"))
        fenetre.show()
        fenetre.activateWindow()
        app.processEvents()
        navigateur = vue.pageNavigator()
        navigateur.jump(3, QPointF(0, 12), navigateur.currentZoom())
        print(navigateur.currentPage(), vue._vue.alle, vue._vue.touche is not None)
        print(vue._touche("ArrowRight", False, False, False, False), vus, vue.hasFocus())
        print(vue._touche("ArrowLeft", False, False, False, False), vue._touche("é", False, False, False, False), vus)
    """)
    assert sortie.splitlines() == ["2 (3, 12.0) True", "True ['droite'] True", "False False ['droite']"], sortie


def test_moteur_web_doublé_dans_le_navigateur():
    sortie = en_navigateur("""
        from qtpy6.QtWebEngineWidgets import QWebEngineView
        from qtpy6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        print(QWebEngineView.__module__, QWebEnginePage.__module__, QWebEnginePage.FindBackward is
              QWebEnginePage.FindFlag.FindBackward, QWebEngineSettings.FontFamily.FixedFont.name, "js" in sys.modules)
    """)
    assert sortie == "qtpy6.web.moteur_web qtpy6.web.moteur_web True FixedFont False"  # js : à la première page


def test_calque_perce_sous_les_widgets_poses_dessus(app):
    """L'élément d'un calque (la vue PDF, la page web) est au-dessus du canevas de Qt : ``Calque._decoupe`` le perce
    là où un widget posé au-dessus de lui le recouvre (frère venu après lui ou après un ancêtre, ``raise_``), pour que
    ce widget se voie et se clique (SmartTeacher, W1174 : la maison et les triangles du diaporama, invisibles sur le
    PDF dans le navigateur) ; rien pour un widget dessous, caché, ou hors du calque."""
    from qtpy6.web.calque import Calque

    class Essai(Calque):
        def _synchroniser(self):  # sans navigateur : pas de js
            pass

    fenetre = QtWidgets.QWidget()
    fenetre.resize(400, 300)
    dessous = QtWidgets.QPushButton("dessous", fenetre)
    dessous.setGeometry(10, 10, 30, 20)
    boite = QtWidgets.QWidget(fenetre)
    boite.setGeometry(0, 50, 400, 250)
    calque = Essai(boite)
    calque.setGeometry(0, 0, 400, 250)
    fenetre.show()
    assert calque._decoupe() == "", "rien dessus"
    dessus = QtWidgets.QPushButton("dessus", fenetre)  # frère de l'ancêtre, venu après lui
    dessus.setGeometry(8, 58, 36, 32)
    cache = QtWidgets.QPushButton("caché", fenetre)
    cache.setGeometry(100, 100, 30, 20)
    dehors = QtWidgets.QPushButton("dehors", fenetre)
    dehors.setGeometry(100, 10, 30, 20)  # au-dessus dans l'empilement, mais hors du calque
    dessus.show(); dehors.show()
    perce = 'path("M0 0h400v8h-400z M0 8h8v32h-8z M44 8h356v32h-356z M0 40h400v210h-400z")'  # le cadre moins le bouton « dessus », en rectangles disjoints
    assert calque._decoupe() == perce
    dessous.move(10, 60)
    dessous.raise_()  # remonté : posé dessus à son tour
    assert calque._decoupe() == perce, "dans le trou de « dessus » : un chevauchement ne rebouche rien"
    fenetre.close()


def test_pdf_selection_en_natif(app, tmp_path):
    """Le QPdfView de qtpy6 sélectionne au glisser et copie par Ctrl+C, même en partant de la marge (le point est
    accroché à la ligne la plus proche : QPdfDocument.getSelection ne sélectionne rien entre deux points hors texte)."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView
    from qtpy6.QtTest import QTest

    chemin = str(tmp_path / "cours.pdf")
    ecrivain = QtGui.QPdfWriter(chemin)
    peintre = QtGui.QPainter(ecrivain)
    peintre.setFont(QtGui.QFont("DejaVu Sans", 14))
    for i, ligne in enumerate(("Premiere ligne du cours", "Deuxieme ligne du cours")):
        peintre.drawText(600, 1200 + 600 * i, ligne)
    peintre.end()
    document = QPdfDocument(None)
    document.load(chemin)
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(400, 600)
    vue.show()
    page = vue._pages()[0]
    Bouton = QtCore.Qt.MouseButton
    QTest.mousePress(vue.viewport(), Bouton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier, page.topLeft() + QtCore.QPoint(2, 2))
    QTest.mouseMove(vue.viewport(), page.topLeft() + QtCore.QPoint(page.width() - 2, page.height() // 3))
    QTest.mouseRelease(vue.viewport(), Bouton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier, page.topLeft() + QtCore.QPoint(page.width() - 2, page.height() // 3))
    QTest.keyClick(vue, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert QtWidgets.QApplication.clipboard().text().split() == "Premiere ligne du cours Deuxieme ligne du cours".split()
    vue.close()


def test_pdf_masques_en_natif(app, tmp_path):
    """``setMasks`` : la zone masquée se peint en pavés de ``MASK_BLOCK`` points de la page, unis, à tout zoom (un fort
    zoom n'affine pas les pavés), et son texte ne se sélectionne plus ; le reste de la page reste intact."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView
    from qtpy6.QtTest import QTest

    chemin = str(tmp_path / "cours.pdf")
    ecrivain = QtGui.QPdfWriter(chemin)
    peintre = QtGui.QPainter(ecrivain)
    peintre.setFont(QtGui.QFont("DejaVu Sans", 14))
    for i, ligne in enumerate(("Premiere ligne du cours", "Deuxieme ligne du cours")):
        peintre.drawText(600, 1200 + 600 * i, ligne)
    peintre.end()
    document = QPdfDocument(None)
    document.load(chemin)
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    lignes = vue._text_lines(0)
    masque = lignes[0].adjusted(-6, -6, 6, 6)  # la première ligne, en points
    vue.setMasks({0: [masque]})
    assert vue.masks() == {0: [masque]}
    Bouton, Aucun = QtCore.Qt.MouseButton, QtCore.Qt.KeyboardModifier.NoModifier

    for largeur in (400, 1200):  # deux zooms
        vue.resize(largeur, 600)
        vue.show()
        fin = time.monotonic() + 10  # QPdfView rend ses pages en arrière-plan : la deuxième ligne, non masquée, se dessine
        while time.monotonic() < fin:
            app.processEvents()
            page = vue._pages()[0]
            echelle = page.width() / document.pagePointSize(0).width()
            image = vue.viewport().grab().toImage()
            y = page.top() + round(lignes[1].center().y() * echelle)
            if min(image.pixelColor(x, y).lightness() for x in range(page.left(), page.right())) < 128:
                break
        cote = QPdfView.MASK_BLOCK * echelle
        x0, y0 = page.left() + masque.left() * echelle, page.top() + masque.top() * echelle
        for colonne in range(int(masque.width() // QPdfView.MASK_BLOCK)):  # chaque pavé entier est uni
            for rangee in range(int(masque.height() // QPdfView.MASK_BLOCK)):
                couleurs = {image.pixel(round(x0 + (colonne + fx) * cote), round(y0 + (rangee + fy) * cote))
                            for fx in (0.3, 0.5, 0.7) for fy in (0.3, 0.5, 0.7)}
                assert len(couleurs) == 1, (largeur, colonne, rangee, couleurs)
        assert min(image.pixelColor(x, y).lightness() for x in range(page.left(), page.right())) < 128  # le reste est dessiné
        debut = page.topLeft() + QtCore.QPoint(2, 2)  # du haut de la page au bas de la deuxième ligne : touche le masque
        bout = page.topLeft() + QtCore.QPoint(page.width() - 2, round(lignes[1].bottom() * echelle))
        QtWidgets.QApplication.clipboard().setText("rien")
        QTest.mousePress(vue.viewport(), Bouton.LeftButton, Aucun, debut)
        QTest.mouseMove(vue.viewport(), bout)
        QTest.mouseRelease(vue.viewport(), Bouton.LeftButton, Aucun, bout)
        QTest.keyClick(vue, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
        assert "Premiere" not in QtWidgets.QApplication.clipboard().text()
    vue.setMasks({})  # sans masque, la même sélection copie la première ligne
    QTest.mousePress(vue.viewport(), Bouton.LeftButton, Aucun, debut)
    QTest.mouseMove(vue.viewport(), bout)
    QTest.mouseRelease(vue.viewport(), Bouton.LeftButton, Aucun, bout)
    QTest.keyClick(vue, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert "Premiere" in QtWidgets.QApplication.clipboard().text()
    vue.close()


_MASQUES_PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script type="module">
const source = await (await fetch("js/pdf_vue.js")).text();
const { ouvrir, vue } = eval(source)(new URL("js/pdfjs/pdf.min.mjs", location).href,
                                     new URL("js/pdfjs/pdf.worker.min.mjs", location).href);
const octets = new Uint8Array(await (await fetch("cours.pdf")).arrayBuffer());
window.mesurer = async (largeur, masques, pave) => {
  const v = vue();
  v.placer(0, 0, largeur, 900, true);
  v.masquer(masques);
  await v.afficher(ouvrir(octets.slice()));  // pdf.js cède le tampon à son worker
  let fin;
  while (!(fin = v.div.querySelector(".page .endOfContent"))) await new Promise(r => setTimeout(r, 50));
  const cadre = v.div.querySelector(".page"), canevas = cadre.querySelector("canvas");
  const e = Number(cadre.style.getPropertyValue("--scale-factor")) * (window.devicePixelRatio || 1);
  const ctx = canevas.getContext("2d"), [, x, y, l, h] = masques[0], defauts = [];
  for (let c = 0; c < Math.floor(l / pave); c++) for (let r = 0; r < Math.floor(h / pave); r++) {
    const couleurs = new Set();
    for (const fx of [0.3, 0.5, 0.7]) for (const fy of [0.3, 0.5, 0.7])
      couleurs.add(ctx.getImageData(Math.round((x + (c + fx) * pave) * e), Math.round((y + (r + fy) * pave) * e), 1, 1).data.join());
    if (couleurs.size !== 1) defauts.push([c, r, [...couleurs]]);
  }
  const texte = cadre.querySelector(".textLayer").textContent;
  v.detruire();
  return { defauts, texte };
};
window.pret = true;
</script>"""


FIREFOX = Path("/usr/bin/geckodriver").exists()
MOTEURS = [pytest.param("firefox", marks=pytest.mark.skipif(not FIREFOX, reason="Firefox et geckodriver requis")),
           "chromium"]  # Blink de QtWebEngine, piloté par la sonde (``sonde.Blink``)


def ouvrir(moteur, url):
    """La page dans Firefox (Selenium) ou dans Blink : les deux répondent à ``execute_script`` (une promesse rendue est
    attendue) et ``quit``."""
    if moteur == "chromium":
        from qtpy6.web.sonde import Blink

        return Blink(url, 1000, 900)
    from selenium import webdriver

    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    navigateur = webdriver.Firefox(options=options)
    navigateur.set_script_timeout(30)
    navigateur.get(url)
    return navigateur


@pytest.mark.parametrize("moteur", MOTEURS)
def test_pdf_masques_dans_le_navigateur(app, tmp_path, moteur):
    """``setMasks`` dans le navigateur (``pdf_vue.js`` seul, ~5 s) : la zone se peint en pavés unis de
    ``PAVE`` points à deux zooms, et son texte quitte la couche de texte (ni sélection, ni copie, ni recherche)."""
    import functools
    import http.server
    import threading

    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView

    ecrivain = QtGui.QPdfWriter(str(tmp_path / "cours.pdf"))
    peintre = QtGui.QPainter(ecrivain)
    peintre.setFont(QtGui.QFont("DejaVu Sans", 14))
    for i, ligne in enumerate(("Premiere ligne du cours", "Deuxieme ligne du cours")):
        peintre.drawText(600, 1200 + 600 * i, ligne)
    peintre.end()
    document = QPdfDocument(None)
    document.load(str(tmp_path / "cours.pdf"))
    vue = QPdfView(None)
    vue.setDocument(document)
    masque = vue._text_lines(0)[0].adjusted(-6, -6, 6, 6)  # la première ligne, en points
    (tmp_path / "js").symlink_to(RACINE / "qtpy6" / "web" / "js")
    (tmp_path / "index.html").write_text(_MASQUES_PAGE, encoding="utf-8")

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory=str(tmp_path)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    navigateur = ouvrir(moteur, f"http://127.0.0.1:{serveur.server_port}/index.html")
    mesurer = "return mesurer({}, {}, {}).catch(e => ({{ erreur: String(e) }}))".format
    try:
        debut = time.time()
        while not navigateur.execute_script("return window.pret") and time.time() - debut < 30:
            time.sleep(0.1)
        zone = [0, masque.x(), masque.y(), masque.width(), masque.height()]
        for largeur in (400, 1200):  # deux zooms
            r = navigateur.execute_script(mesurer(largeur, json.dumps([zone]), QPdfView.MASK_BLOCK))
            assert "erreur" not in r, r
            assert r["defauts"] == [], (largeur, r["defauts"])
            assert "Premiere" not in r["texte"] and "Deuxieme" in r["texte"], r["texte"]
        r = navigateur.execute_script(mesurer(400, [[1, 0, 0, 10, 10]], QPdfView.MASK_BLOCK))  # un masque sur une autre page
        assert "Premiere" in r["texte"], r["texte"]
    finally:
        navigateur.quit()
        serveur.shutdown()


_URL_PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script type="module">
const source = await (await fetch("js/pdf_vue.js")).text();
const { ouvrir, vue } = eval(source)(new URL("js/pdfjs/pdf.min.mjs", location).href,
                                     new URL("js/pdfjs/pdf.worker.min.mjs", location).href);
const octets = new Uint8Array(await (await fetch("copie.pdf")).arrayBuffer());
window.essayer = async () => {
  const v = vue(), clics = [];
  v.placer(0, 0, 600, 900, true);
  v.adresses(["appli"], url => `<b>${url}</b>`, url => clics.push(url));
  await v.afficher(ouvrir(octets.slice()));
  let liens;
  for (let i = 0; i < 200 && !(liens = v.div.querySelectorAll(".page .liens a")).length; i++) await new Promise(r => setTimeout(r, 50));
  const lien = liens[0], { left, top } = lien.getBoundingClientRect();
  lien.dispatchEvent(new MouseEvent("mouseenter", { clientX: left + 2, clientY: top + 2 }));
  const bulle = document.querySelector(".qtpy6-pdf-bulle")?.innerHTML;
  lien.dispatchEvent(new MouseEvent("mouseleave"));
  const cachee = !document.querySelector(".qtpy6-pdf-bulle");
  lien.click();
  const n = liens.length;
  v.detruire();
  return { n, bulle, cachee, clics };
};
window.pret = true;
</script>"""


@pytest.mark.parametrize("moteur", MOTEURS)
def test_pdf_liens_vers_une_url_dans_le_navigateur(app, tmp_path, moteur):
    """``setUrlLinks`` dans le navigateur (``pdf_vue.js`` seul) : le lien vers un schéma choisi est cliquable et montre
    son infobulle au survol, que pdf.js range en ``unsafeUrl`` ; celui vers https reste ignoré."""
    import functools
    import http.server
    import threading

    texte = QtGui.QTextDocument()
    texte.set_html('<p><a href="appli://question/q1">0,5 / 1</a></p><p><a href="https://example.org">dehors</a></p>')
    ecrivain = QtGui.QPdfWriter(str(tmp_path / "copie.pdf"))
    texte.print_(ecrivain) if hasattr(texte, "print_") else texte.print(ecrivain)
    (tmp_path / "js").symlink_to(RACINE / "qtpy6" / "web" / "js")
    (tmp_path / "index.html").write_text(_URL_PAGE, encoding="utf-8")

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory=str(tmp_path)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    navigateur = ouvrir(moteur, f"http://127.0.0.1:{serveur.server_port}/index.html")
    try:
        debut = time.time()
        while not navigateur.execute_script("return window.pret") and time.time() - debut < 30:
            time.sleep(0.1)
        r = navigateur.execute_script("return essayer().catch(e => ({ erreur: String(e) }))")
        assert r == {"n": 1, "bulle": "<b>appli://question/q1</b>", "cachee": True, "clics": ["appli://question/q1"]}, r
    finally:
        navigateur.quit()
        serveur.shutdown()


_PAGES_PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script type="module">
const source = await (await fetch("js/pdf_vue.js")).text();
const { ouvrir, vue } = eval(source)(new URL("js/pdfjs/pdf.min.mjs", location).href,
                                     new URL("js/pdfjs/pdf.worker.min.mjs", location).href);
const octets = new Uint8Array(await (await fetch("pages.pdf")).arrayBuffer());
window.essayer = async () => {
  const v = vue(), recues = [];
  v.placer(0, 0, 600, 400, true);
  v.marges = [0, 0, 0, 0];
  v.rappelClavier((touche, ctrl) => (recues.push(ctrl ? `Ctrl+${touche}` : touche), touche === "ArrowRight"));
  await v.afficher(ouvrir(octets.slice()));
  // Firefox : la barre de défilement apparue rétrécit la vue, qui se remet en page (page 3 posée après afficher)
  const attendre = ms => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < 100 && v.div.children.length < 4; i++) await attendre(50);
  await attendre(200);
  const pages = [v.pageCourante()];
  for (const n of [2, 1, 3]) {
    v.allerPage(n, 0);
    pages.push(v.pageCourante());
  }
  v.div.scrollTop = v.div.children[1].offsetTop + 10;  // un peu sous le haut de la deuxième page
  pages.push(v.pageCourante());
  v.placer(0, 0, 600, 1500, true);  // plus haute que deux pages : la dernière ne peut plus monter en haut
  await attendre(300);
  v.allerPage(3, 0);  // currentPage() de Qt rend pourtant la page sautée
  pages.push(v.pageCourante());
  const presser = (key, ctrlKey = false) => {
    const e = new KeyboardEvent("keydown", { key, ctrlKey, bubbles: true, cancelable: true });
    v.div.dispatchEvent(e);
    return e.defaultPrevented;
  };
  const prises = [presser("ArrowRight"), presser("ArrowDown"), presser("c", true), presser("x", true)];
  v.detruire();
  return { pages, prises, recues };
};
window.pret = true;
</script>"""


@pytest.mark.parametrize("moteur", MOTEURS)
def test_pdf_pages_et_clavier_dans_le_navigateur(app, tmp_path, moteur):
    """``pdf_vue.js`` seul : ``allerPage`` (``pageNavigator().jump``) met la page en haut de la vue, ``pageCourante``
    (``currentPage``) suit le défilement ; une touche pressée dans le ``<div>`` part au rappel de Qt (``rappelClavier``),
    sauf Ctrl+C (la copie reste au navigateur), et seule celle que Qt prend perd son effet dans la page."""
    import functools
    import http.server
    import threading

    ecrivain = QtGui.QPdfWriter(str(tmp_path / "pages.pdf"))
    peintre = QtGui.QPainter(ecrivain)
    for i in range(4):
        if i:
            ecrivain.newPage()
        peintre.drawText(600, 1200, f"Page {i}")
    peintre.end()
    (tmp_path / "js").symlink_to(RACINE / "qtpy6" / "web" / "js")
    (tmp_path / "index.html").write_text(_PAGES_PAGE, encoding="utf-8")

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory=str(tmp_path)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    navigateur = ouvrir(moteur, f"http://127.0.0.1:{serveur.server_port}/index.html")
    try:
        debut = time.time()
        while not navigateur.execute_script("return window.pret") and time.time() - debut < 30:
            time.sleep(0.1)
        r = navigateur.execute_script("return essayer().catch(e => ({ erreur: String(e) }))")
        assert r == {"pages": [0, 2, 1, 3, 1, 3], "prises": [True, False, False, False],
                     "recues": ["ArrowRight", "ArrowDown", "Ctrl+x"]}, r
    finally:
        navigateur.quit()
        serveur.shutdown()


def test_pdf_limite_de_pages_en_natif(app, tmp_path):
    """``setPageLimit`` : la barre de défilement s'arrête au bas de la dernière page montrée, et quand les pages
    montrées finissent plus haut que la vue, la suite est recouverte du fond."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView

    chemin = str(tmp_path / "cours.pdf")
    ecrivain = QtGui.QPdfWriter(chemin)
    peintre = QtGui.QPainter(ecrivain)
    for i in range(4):
        if i:
            ecrivain.newPage()
        peintre.fillRect(0, 0, 9000, 13000, QtGui.QColor("red"))  # des pages rouges : un pixel rouge est une page vue
    peintre.end()
    document = QPdfDocument(None)
    document.load(chemin)
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setPageMode(QPdfView.PageMode.MultiPage)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(300, 400)
    vue.show()
    app.processEvents()
    barre = vue.verticalScrollBar()
    toutes = barre.maximum()
    vue.setPageLimit(2)
    app.processEvents()
    assert 0 < barre.maximum() < toutes
    barre.setValue(barre.maximum())
    assert vue._pages()[1].bottom() + 1 + vue.documentMargins().bottom() == vue.viewport().height()
    vue.resize(300, 390)  # Qt refait la mise en page, et la plage de la barre : elle reste bornée
    app.processEvents()
    barre.setValue(barre.maximum())
    assert vue._pages()[1].bottom() + 1 + vue.documentMargins().bottom() == vue.viewport().height()
    vue.setPageLimit(1)
    vue.resize(300, 1000)  # la première page finit plus haut que la vue : la deuxième, dessous, est recouverte
    app.processEvents()
    bas, attente = vue._pages()[0].bottom(), QtCore.QDeadlineTimer(10000)
    while not attente.hasExpired():  # les pages se dessinent dans un fil à part : on attend la première
        app.processEvents()
        image = vue.viewport().grab().toImage()
        rouges = [y for y in range(image.height()) if image.pixelColor(150, y).red() > 200 and image.pixelColor(150, y).green() < 80]
        if rouges:
            break
    assert rouges and max(rouges) <= bas  # la première page est dessinée, la suivante recouverte
    vue.setPageLimit(None)
    app.processEvents()
    assert barre.maximum() == 0 or barre.maximum() >= toutes - 1
    vue.close()


def _pdf_a_chercher(chemin):
    """Trois pages : « Boucle for » deux fois sur la première (la seconde à masquer), une fois sur chacune des suivantes."""
    ecrivain = QtGui.QPdfWriter(str(chemin))
    peintre = QtGui.QPainter(ecrivain)
    peintre.setFont(QtGui.QFont("DejaVu Sans", 14))
    for page in range(3):
        if page:
            ecrivain.newPage()
        peintre.drawText(600, 1200, f"Page {page} : la boucle  FOR repete")
        if page == 0:
            peintre.drawText(600, 6000, "Reponse cachee : une Boucle for")
    peintre.end()


def test_pdf_recherche_en_natif(app, tmp_path):
    """``setSearchText`` : casse ignorée, blancs quelconques ; aucun résultat dans un masque (``setMasks``) ni au-delà de
    ``setPageLimit``, le compte non plus ; ``setCurrentSearchResultIndex`` fait défiler jusqu'au résultat et le
    surligne ; Ctrl+F dans la vue émet ``findRequested``."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView
    from qtpy6.QtTest import QTest

    _pdf_a_chercher(tmp_path / "cours.pdf")
    document = QPdfDocument(None)
    document.load(str(tmp_path / "cours.pdf"))
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setPageMode(QPdfView.PageMode.MultiPage)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(400, 300)
    vue.show()
    app.processEvents()
    comptes = []
    vue.searchResultCountChanged.connect(comptes.append)
    vue.setSearchText("boucle for")
    assert comptes[-1] == vue.searchResultCount() == 4 and vue.currentSearchResultIndex() == -1
    cachee = [boites for page, boites in vue._results if page == 0][1][0]
    vue.setMasks({0: [cachee.adjusted(-4, -4, 4, 4)]})
    assert comptes[-1] == vue.searchResultCount() == 3, "un résultat dans un masque est compté"
    vue.setPageLimit(2)
    assert comptes[-1] == vue.searchResultCount() == 2, "un résultat au-delà de la limite de pages est compté"
    assert [page for page, _ in vue._results] == [0, 1]
    vue.setCurrentSearchResultIndex(1)
    app.processEvents()
    page, boites = vue._results[1]
    haut = vue._pages()[page].top() + boites[0].top() * vue._pages()[page].width() / document.pagePointSize(page).width()
    assert vue.currentSearchResultIndex() == 1 and 0 <= haut < vue.viewport().height(), haut
    image = vue.viewport().grab().toImage()
    pixel = image.pixelColor(vue._pages()[page].left() + 2 + round(boites[0].left() * vue._pages()[page].width()
                             / document.pagePointSize(page).width()), round(haut) + 3)
    assert pixel.red() > 200 and pixel.blue() < 150, f"résultat courant non surligné : {pixel.name()}"
    demandes = []
    vue.findRequested.connect(lambda: demandes.append(1))
    QTest.keyClick(vue, QtCore.Qt.Key.Key_F, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert demandes == [1]
    vue.setSearchText("")
    assert vue.searchResultCount() == 0 and comptes[-1] == 0
    vue.close()


_RECHERCHE_PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script type="module">
const source = await (await fetch("js/pdf_vue.js")).text();
const { ouvrir, vue } = eval(source)(new URL("js/pdfjs/pdf.min.mjs", location).href,
                                     new URL("js/pdfjs/pdf.worker.min.mjs", location).href);
const octets = new Uint8Array(await (await fetch("cours.pdf")).arrayBuffer());
window.chercher = async (masques, limite) => {
  const v = vue(), comptes = [];
  let demandes = 0;
  v.placer(0, 0, 400, 300, true);
  v.rappelsRecherche(n => comptes.push(n), () => demandes++);
  v.masquer(masques);
  v.limiter(limite);
  await v.afficher(ouvrir(octets.slice()));
  await v.rechercher("boucle for");
  const trouves = v.trouves;
  v.allerA(1);
  const courants = [...v.div.children].map(c => c.querySelectorAll(".trouves .courant").length);
  const defile = v.div.scrollTop;
  v.div.dispatchEvent(new KeyboardEvent("keydown", { key: "f", ctrlKey: true, bubbles: true, cancelable: true }));
  await v.rechercher("");
  const vides = v.div.querySelectorAll(".trouves").length;
  v.detruire();
  return { comptes, trouves, courants, defile, demandes, vides };
};
window.pret = true;
</script>"""


@pytest.mark.parametrize("moteur", MOTEURS)
def test_pdf_recherche_dans_le_navigateur(app, tmp_path, moteur):
    """La recherche de ``pdf_vue.js`` (doublure de ``setSearchText``) : mêmes résultats qu'en natif, aux mêmes endroits à
    quelques points près, aucun dans un masque ni au-delà de la limite (compte compris) ; ``allerA`` fait défiler et
    marque le courant ; Ctrl+F dans la vue appelle le rappel au lieu de la recherche du navigateur."""
    import functools
    import http.server
    import threading

    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView

    _pdf_a_chercher(tmp_path / "cours.pdf")
    document = QPdfDocument(None)
    document.load(str(tmp_path / "cours.pdf"))
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setSearchText("boucle for")
    masque = [boites for page, boites in vue._results if page == 0][1][0].adjusted(-4, -4, 4, 4)
    vue.setMasks({0: [masque]})
    vue.setPageLimit(2)
    natifs = vue._results
    (tmp_path / "js").symlink_to(RACINE / "qtpy6" / "web" / "js")
    (tmp_path / "index.html").write_text(_RECHERCHE_PAGE, encoding="utf-8")

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory=str(tmp_path)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    navigateur = ouvrir(moteur, f"http://127.0.0.1:{serveur.server_port}/index.html")
    try:
        debut = time.time()
        while not navigateur.execute_script("return window.pret") and time.time() - debut < 30:
            time.sleep(0.1)
        zone = [0, masque.x(), masque.y(), masque.width(), masque.height()]
        r = navigateur.execute_script(f"return chercher({json.dumps([zone])}, 2).catch(e => ({{ erreur: String(e) }}))")
        assert "erreur" not in r, r
        assert r["comptes"][-2:] == [2, 0], r["comptes"]
        assert [page for page, _ in r["trouves"]] == [page for page, _ in natifs] == [0, 1], (r["trouves"], natifs)
        for (_, web), (_, natif) in zip(r["trouves"], natifs):
            gauche, droite = min(x for x, _, _, _ in web), max(x + l for x, _, l, _ in web)
            assert len(natif) == 1 and abs(gauche - natif[0].left()) < 5 and abs(droite - natif[0].right()) < 8, (web, natif)
            assert all(y < natif[0].center().y() < y + h for _, y, _, h in web), (web, natif)
        assert r["courants"] == [0, 1] and r["defile"] > 0, r
        assert r["demandes"] == 1 and r["vides"] == 0, r
    finally:
        navigateur.quit()
        serveur.shutdown()


def test_pdf_zones_surlignees_en_natif(app, tmp_path):
    """``setHighlights`` : la zone se peint en jaune translucide sur sa page (le texte reste lisible dessous), rien hors
    d'elle ; ``highlights()`` la rend ; {} l'efface."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView

    _pdf_a_chercher(tmp_path / "cours.pdf")
    document = QPdfDocument(None)
    document.load(str(tmp_path / "cours.pdf"))
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setPageMode(QPdfView.PageMode.MultiPage)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(400, 300)
    vue.show()
    app.processEvents()
    zone = QtCore.QRectF(20, 20, 200, 60)
    vue.setHighlights({0: [zone]})
    assert vue.highlights() == {0: [zone]}
    app.processEvents()
    page = vue._pages()[0]
    echelle = page.width() / document.pagePointSize(0).width()
    image = vue.viewport().grab().toImage()
    dedans = image.pixelColor(round(page.left() + 30 * echelle), round(page.top() + 30 * echelle))
    dehors = image.pixelColor(round(page.left() + 30 * echelle), round(page.top() + 100 * echelle))
    assert dedans.red() > 200 and dedans.green() > 200 and dedans.blue() < 200, f"zone non surlignée : {dedans.name()}"
    assert dehors.blue() > 240, f"surlignage hors de la zone : {dehors.name()}"
    vue.setHighlights({})
    app.processEvents()
    assert vue.highlights() == {} and vue.viewport().grab().toImage().pixelColor(
        round(page.left() + 30 * echelle), round(page.top() + 30 * echelle)).blue() > 240
    vue.close()


_SURLIGNAGE_PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0"><script type="module">
const source = await (await fetch("js/pdf_vue.js")).text();
const { ouvrir, vue } = eval(source)(new URL("js/pdfjs/pdf.min.mjs", location).href,
                                     new URL("js/pdfjs/pdf.worker.min.mjs", location).href);
const octets = new Uint8Array(await (await fetch("cours.pdf")).arrayBuffer());
window.surligner = async zones => {
  const v = vue();
  v.placer(0, 0, 400, 300, true);
  v.marquer(zones);
  await v.afficher(ouvrir(octets.slice()));
  const mesure = () => [...v.div.children].map(c => [...c.querySelectorAll(".marques div")].map(
    d => [d.offsetLeft, d.offsetTop, d.offsetWidth, d.offsetHeight].map(n => n / c.qtpy6.echelle)));
  const avant = mesure();
  v.marquer([]);
  const apres = mesure();
  v.detruire();
  return { avant, apres };
};
window.pret = true;
</script>"""


@pytest.mark.parametrize("moteur", MOTEURS)
def test_pdf_zones_surlignees_dans_le_navigateur(app, tmp_path, moteur):
    """``setHighlights`` dans le navigateur (``pdf_vue.js``, ``marquer``) : la zone se pose sur sa page, à sa place en
    points, à tout zoom ; une liste vide l'efface."""
    import functools
    import http.server
    import threading

    _pdf_a_chercher(tmp_path / "cours.pdf")
    (tmp_path / "js").symlink_to(RACINE / "qtpy6" / "web" / "js")
    (tmp_path / "index.html").write_text(_SURLIGNAGE_PAGE, encoding="utf-8")

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory=str(tmp_path)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    navigateur = ouvrir(moteur, f"http://127.0.0.1:{serveur.server_port}/index.html")
    try:
        debut = time.time()
        while not navigateur.execute_script("return window.pret") and time.time() - debut < 30:
            time.sleep(0.1)
        r = navigateur.execute_script("return surligner([[1, 20, 20, 200, 60]]).catch(e => ({ erreur: String(e) }))")
        assert "erreur" not in r, r
        assert [len(p) for p in r["avant"]] == [0, 1] + [0] * (len(r["avant"]) - 2), r["avant"]
        assert all(abs(a - b) < 1.5 for a, b in zip(r["avant"][1][0], (20, 20, 200, 60))), r["avant"]
        assert all(not p for p in r["apres"]), r["apres"]
    finally:
        navigateur.quit()
        serveur.shutdown()


def test_pdf_lien_seul_sur_sa_ligne(app, tmp_path):
    """Un lien interne seul sur sa ligne se suit d'un clic n'importe où sur la ligne (un sommaire), pas seulement sur
    son texte ; deux liens sur une même ligne gardent chacun le leur."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView

    chemin = str(tmp_path / "sommaire.pdf")
    texte = QtGui.QTextDocument()
    texte.set_html('<p><a href="#c">Court</a></p><p><a href="#c">Un</a> et <a href="#c">deux</a></p>'
                   + "<p>x</p>" * 80 + '<p><a name="c">Cible</a></p>' + "<p>x</p>" * 80)
    texte.print_(QtGui.QPdfWriter(chemin)) if hasattr(texte, "print_") else texte.print(QtGui.QPdfWriter(chemin))
    document = QPdfDocument(None)
    document.load(chemin)
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setPageMode(QPdfView.PageMode.MultiPage)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(400, 500)
    vue.show()
    app.processEvents()
    page = vue._pages()[0]
    echelle = page.width() / document.pagePointSize(0).width()
    largeur = document.pagePointSize(0).width()
    liens = [r for _, r, _ in vue._link_areas(0)]
    assert len(liens) == 3, liens
    court, un, deux = sorted(liens, key=lambda r: (r.top(), r.left()))

    def lien(x, rectangle):
        return vue._link(page.topLeft() + QtCore.QPoint(round(x * echelle), round(rectangle.center().y() * echelle)))

    assert lien(court.center().x(), court) is not None, "le texte du lien n'est plus cliquable"
    assert lien(largeur - court.left() - 2, court) is not None, "le bout de la ligne d'un lien seul n'est pas cliquable"
    assert lien(largeur - un.left() - 2, deux) is None, "deux liens sur une ligne : le bout de la ligne est devenu cliquable"
    assert lien(un.center().x(), un) is not None and lien(deux.center().x(), deux) is not None
    cible = lien(court.center().x(), court)
    vue._follow(cible)
    haut = vue._pages()[cible.page()].top() + cible.location().y() * echelle  # la destination, dans la vue
    assert abs(haut - QPdfView.LINK_MARGIN * echelle) <= 1, f"la destination est à {haut} px du haut de la vue"
    vue.verticalScrollBar().setValue(0)

    def plus_sombre():  # le pixel le plus sombre du texte de « Court »
        image = vue.viewport().grab().toImage()
        return min(image.pixelColor(page.left() + round(x * echelle), page.top() + round(court.center().y() * echelle)).lightness()
                   for x in range(round(court.left()), round(court.right())))

    fin = time.monotonic() + 10  # QPdfView rend ses pages en arrière-plan
    while (avant := plus_sombre()) > 250 and time.monotonic() < fin:
        app.processEvents()
    vue.setPageLimit(1)  # la cible est plus loin : le lien ne se suit plus, et un voile blanc l'éclaircit
    app.processEvents()
    assert {page for _, _, page in vue._link_areas(0)} == {cible.page()} and cible.page() > 0
    assert lien(court.center().x(), court) is None
    assert plus_sombre() > avant + 30, (avant, plus_sombre())
    vue.close()


def test_pdf_liens_vers_une_url_en_natif(app, tmp_path):
    """``setUrlLinks`` : un lien vers une URL d'un schéma choisi se clique (``urlActivated``, rien ne s'ouvre), sur son
    seul rectangle, et montre l'infobulle donnée au survol ; un autre schéma reste ignoré, comme avant."""
    from qtpy6.QtPdf import QPdfDocument
    from qtpy6.QtPdfWidgets import QPdfView
    from qtpy6.QtTest import QTest

    chemin = str(tmp_path / "copie.pdf")
    texte = QtGui.QTextDocument()
    texte.set_html('<p><a href="appli://question/q%3E1">0,5 / 1</a></p><p><a href="https://example.org">dehors</a></p>')
    texte.print_(QtGui.QPdfWriter(chemin)) if hasattr(texte, "print_") else texte.print(QtGui.QPdfWriter(chemin))
    document = QPdfDocument(None)
    document.load(chemin)
    vue = QPdfView(None)
    vue.setDocument(document)
    vue.setPageMode(QPdfView.PageMode.MultiPage)
    vue.setZoomMode(QPdfView.ZoomMode.FitToWidth)
    vue.resize(400, 500)
    vue.show()
    app.processEvents()
    page = vue._pages()[0]
    echelle = page.width() / document.pagePointSize(0).width()
    aire, propre = sorted(((a, r) for a, r, _ in vue._link_areas(0)), key=lambda x: x[1].top())[0]
    assert aire == propre, "un lien vers une URL garde son rectangle, même seul sur sa ligne"
    point = page.topLeft() + QtCore.QPoint(round(propre.center().x() * echelle), round(propre.center().y() * echelle))
    dehors = sorted((r for _, r, _ in vue._link_areas(0)), key=lambda r: r.top())[1]
    point_dehors = page.topLeft() + QtCore.QPoint(round(dehors.center().x() * echelle), round(dehors.center().y() * echelle))
    assert vue._link(point) is None, "sans setUrlLinks, une URL n'est pas un lien"
    actives, bulles = [], []
    vue.urlActivated.connect(actives.append)
    vue.setUrlLinks(["appli"], lambda url: bulles.append(url) or f"<b>{url}</b>")
    assert vue._link(point) is not None and vue._link(point_dehors) is None
    QTest.mouseMove(vue.viewport(), point)
    QTest.mouseClick(vue.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
    assert actives and actives[0].startswith("appli://question/q"), actives
    assert bulles == actives[:1], ("l'infobulle de l'URL survolée, une fois", bulles)
    QTest.mouseClick(vue.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point_dehors)
    assert len(actives) == 1, "un autre schéma reste ignoré"
    vue.close()


def test_pdf_document_enfant_de_la_vue(tmp_path):
    """Un document enfant de sa vue ne fait plus planter la sortie (Qt 6.10 : ~QPdfView atteint le document déjà
    détruit) ; dans un processus à part, le plantage emportant tout."""
    chemin = tmp_path / "cours.pdf"
    code = f"""
        from qtpy6 import QtGui, QtWidgets
        app = QtWidgets.QApplication([])
        from qtpy6.QtPdf import QPdfDocument
        from qtpy6.QtPdfWidgets import QPdfView
        ecrivain = QtGui.QPdfWriter({str(chemin)!r})
        peintre = QtGui.QPainter(ecrivain)
        peintre.drawText(600, 1200, "Cours")
        peintre.end()
        vue = QPdfView()
        document = QPdfDocument(vue)
        document.load({str(chemin)!r})
        vue.setDocument(document)
        vue.show()
        app.processEvents()
        print(document.pageCount())
    """
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], env=env, capture_output=True, text=True,
                       timeout=60)
    assert (r.returncode, r.stdout.strip()) == (0, "1"), r.stderr


def test_subprocess_run_doublé_dans_le_navigateur():
    sortie = en_navigateur("""
        import subprocess
        from qtpy6 import QtCore
        from qtpy6.web import sous_processus
        for lancer in (subprocess.run, subprocess.check_call):  # check_call passe par call, doublé aussi
            try:
                lancer(["hg", "id"])
            except FileNotFoundError as e:
                print(e.filename, end=" ")
        print(subprocess.run is sous_processus.run)
    """)
    assert sortie == "hg hg True"  # seul Python se lance ; un autre programme est « absent », comme sur un bureau


def test_zipper_chemins_depuis_la_racine_sans_doublon(tmp_path):
    import zipfile  # noqa: PLC0415

    from qtpy6.web.travailleur import _zipper  # noqa: PLC0415

    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.pyc").write_bytes(b"")
    (tmp_path / "sous").mkdir()
    (tmp_path / "vide").mkdir()  # le dossier temporaire que le parent crée pour l'enfant
    (tmp_path / "a.py").write_text("")
    (tmp_path / "sous" / "b.txt").write_text("")
    noms = zipfile.ZipFile(io.BytesIO(_zipper([tmp_path, tmp_path / "sous"]))).namelist()
    racine = os.path.relpath(tmp_path, "/")
    assert sorted(noms) == [f"{racine}/", f"{racine}/a.py", f"{racine}/sous/", f"{racine}/sous/b.txt", f"{racine}/vide/"]


@pytest.mark.skipif(not POLICE_FIXE.exists(), reason="Liberation Mono absente")
def test_police_fixe_dans_le_navigateur():
    sortie = en_navigateur(f"""
        import types
        # application() branche Ctrl+V sur la page (_coller) : js et pyodide.ffi réduits à ce qu'il en touche
        sys.modules["js"] = types.SimpleNamespace(document=types.SimpleNamespace(addEventListener=lambda *a: None, hidden=False, hasFocus=lambda: True), location=types.SimpleNamespace(search=""),
                                                  window=types.SimpleNamespace(addEventListener=lambda *a: None),
                                                  setInterval=lambda *a: 0,  # la pompe de QtCore, inerte ici
                                                  Function=types.SimpleNamespace(new=lambda *a: lambda *b: types.SimpleNamespace(attendre=lambda f: None, poser=lambda *c: False)))  # _dessiner_aussitot
        sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=lambda f: f)
        from qtpy6.QtGui import QFontDatabase
        from qtpy6.web import application
        import qtpy6.web; qtpy6.web._session_de_l_onglet = lambda: None  # sessionStorage : sonde de SmartTeacher
        app = application(defaut=("Noto Sans", 9))  # sans dossier : aucune police chargée
        avant = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
        QFontDatabase.addApplicationFont("/usr/share/fonts/noto/NotoSans-Regular.ttf")  # pas à chasse fixe : sautée
        QFontDatabase.add_application_font({str(POLICE_FIXE)!r})
        police = QFontDatabase.system_font(QFontDatabase.SystemFont.FixedFont)
        print(avant != "Liberation Mono", police.family(), police.point_size())
    """)
    assert sortie == "True Liberation Mono 9"



def test_coller_passe_par_qt():
    """Le collage du navigateur passe par un Ctrl+V de Qt : un filtre d'événements de l'application le voit, et peut
    l'interdire (il insérait le texte directement : SmartTeacher, 02/10/2026)."""
    sortie = en_navigateur("""
        import types
        ecouteurs = {}
        sys.modules["js"] = types.SimpleNamespace(
            document=types.SimpleNamespace(addEventListener=lambda nom, f, *a: ecouteurs.setdefault(nom, f), hidden=False, hasFocus=lambda: True), location=types.SimpleNamespace(search=""),
            window=types.SimpleNamespace(addEventListener=lambda *a: None),
            setInterval=lambda *a: 0, Function=types.SimpleNamespace(new=lambda *a: lambda *b: types.SimpleNamespace(attendre=lambda f: None, poser=lambda *c: False)))
        sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=lambda f: f)
        from qtpy6.QtCore import QEvent, QObject
        from qtpy6.QtGui import QKeySequence
        from qtpy6.QtWidgets import QLineEdit
        from qtpy6.web import application
        import qtpy6.web; qtpy6.web._session_de_l_onglet = lambda: None  # sessionStorage : sonde de SmartTeacher
        app = application()
        champ = QLineEdit()
        champ.show()
        champ.activateWindow()
        champ.setFocus()
        app.processEvents()

        def coller(texte):
            evenement = types.SimpleNamespace(clipboardData=types.SimpleNamespace(getData=lambda _: texte),
                                              preventDefault=lambda: None, stopPropagation=lambda: None)
            ecouteurs["paste"](evenement)
            return champ.text()

        class Garde(QObject):
            def eventFilter(self, objet, evenement):
                return evenement.type() == QEvent.Type.KeyPress and evenement.matches(QKeySequence.StandardKey.Paste)

        print(coller("a"), end=" ")
        garde = Garde()
        app.installEventFilter(garde)
        print(coller("b"))
    """)
    assert sortie == "a a"

# --- Les doublures bloquantes, hors navigateur ------------------------------------------------------------------------
# JSPI n'existe pas ici : les primitives Pyodide de ``bloquant`` sont remplacées par des greenlets, qui suspendent
# une pile d'appels Python et la reprennent plus tard dans le même ordre que JSPI (pas en pile, comme des boucles
# QEventLoop imbriquées). Une entrée « promettante » (le script principal, une tâche asyncio) est un greenlet ; la boucle
# Qt tourne dans le greenlet principal, où rien ne peut suspendre. ``can_run_sync`` y ment comme dans le navigateur :
# True partout dès qu'une pile est suspendue.

SIMULATION = """
    import greenlet, time
    from %s.QtCore import QEventLoop as _Boucle, QCoreApplication as _App, QEvent as _Evt  # la liaison des tests, avant les doublures de qtpy6
    from qtpy6.web import bloquant
    _page, _en_attente, _taches = greenlet.getcurrent(), [], []

    def _entree(f):
        g = greenlet.greenlet(f, parent=_page)
        g.switch()
        return g

    def _pyodide_suspendre(brancher):
        g = greenlet.getcurrent()
        assert g is not _page, "run_sync hors entrée promettante : dans le navigateur, il ne reprendrait jamais"
        fait = []
        def resoudre(v=None):
            if not fait:
                fait.append(v)
                _taches.append(lambda: g.switch(v))
        brancher(resoudre)
        _en_attente.append(g)
        try:
            return _page.switch()
        finally:
            _en_attente.remove(g)

    bloquant._pyodide_peut = lambda: greenlet.getcurrent() is not _page or bool(_en_attente)
    bloquant._pyodide_suspendre = _pyodide_suspendre
    bloquant._pyodide_plus_tard = _taches.append

    def _vivre(fin):  # la page qui vit, comme la pompe du navigateur (_pyodide_pomper) : Qt tourne par processEvents,
        # les deleteLater passent hors de toute pile suspendue, et les tâches asyncio (reprise d'une entrée suspendue,
        # _plus_tard) passent ENTRE deux tours de Qt, jamais depuis un de ses rappels : c'est là que JSPI les reprend
        while not fin():
            _App.processEvents(_Boucle.ProcessEventsFlag.AllEvents, 10)
            if not _en_attente:  # comme la pompe du navigateur (_pyodide_pomper) : les deleteLater, hors de toute boucle exec()
                _App.sendPostedEvents(None, _Evt.Type.DeferredDelete)
            while _taches:
                _entree(_taches.pop(0))
            time.sleep(0.001)

    def tourner(ms=100, jusqua=None):  # la page qui vit, hors de toute entrée promettante ; avec jusqua, ms n'est
        # qu'un plafond : on attend l'effet, pas une durée d'horloge, qu'une machine chargée dépasse
        fin = time.monotonic() + ms / 1000
        _vivre(lambda: time.monotonic() >= fin or (jusqua is not None and jusqua()))
        if jusqua is not None and not jusqua():
            print(f"effet non venu en {ms / 1000:g} s")

    def principal(f):  # le script principal, lancé par runPythonAsync : la page vit jusqu'à ce qu'il rende
        retour = []
        g = _entree(lambda: retour.append(f()))
        _vivre(lambda: g.dead)
        return retour[0]

    from qtpy6.QtWidgets import QApplication
    app = QApplication([])
"""


greenlet_seul = pytest.mark.skipif(not __import__("importlib.util").util.find_spec("greenlet"), reason="greenlet imite JSPI")


def simule(code):
    return en_navigateur(textwrap.dedent(SIMULATION % qtpy6.API_NAME) + textwrap.dedent(code))


@greenlet_seul
def test_slot_reporte_garde_expediteur_et_arguments():
    sortie = simule("""
        from qtpy6.QtCore import QObject, Signal
        class A(QObject):
            s = Signal(int, str)
        class B(QObject):
            def recu(self, n):  # un argument sur deux : PyQt tronque, le relais aussi
                print("recu", n, self.sender() is a)
        a, b = A(), B()
        a.s.connect(b.recu)
        vus = []
        a.s.connect(lambda *args: vus.append(args))
        a.s.emit(1, "x")  # émis hors entrée promettante : reporté
        print("apres emit", vus)
        tourner()
        print(vus)
        a.s.disconnect(b.recu)
        a.s.emit(2, "y")
        tourner()
    """)
    assert sortie.splitlines() == ["apres emit []", "recu 1 True", "[(1, 'x')]"]


@greenlet_seul
def test_slot_direct_garde_expediteur():
    # Émis dans une entrée promettante, le slot est appelé tout de suite : sender() y vaut aussi, sinon un slot partagé par
    # deux boutons (les flèches « question non traitée » de SmartTeacher) ne sait pas lequel a été cliqué.
    sortie = simule("""
        from qtpy6.QtCore import QObject, Signal
        class A(QObject):
            s = Signal()
        class B(QObject):
            def recu(self):
                print("recu", "a1" if self.sender() is a1 else "a2" if self.sender() is a2 else self.sender())
        a1, a2, b = A(), A(), B()
        a1.s.connect(b.recu)
        a2.s.connect(b.recu)
        principal(lambda: (a1.s.emit(), a2.s.emit()))
    """)
    assert sortie.splitlines() == ["recu a1", "recu a2"]


@greenlet_seul
def test_slot_a_qevent_sur_place():
    # Un QEvent en argument (Spyder : sig_key_pressed.emit(event) dans keyPressEvent) ne vit que le temps du dispatch, et
    # l'émetteur lit son accept() juste après l'emit : même hors entrée promettante, le slot s'exécute sur place
    # (``bloquant._relayer``) ; reporté, il lirait un objet détruit et la touche serait traitée deux fois.
    sortie = simule("""
        from qtpy6.QtCore import QObject, Signal, QEvent
        class A(QObject):
            s = Signal(object)
        def recu(e):
            e.accept()
            print("recu", e.type().name)
        a = A()
        a.s.connect(recu)
        e = QEvent(QEvent.Type.User)
        e.ignore()
        a.s.emit(e)  # hors entrée promettante : un argument ordinaire serait reporté
        print("apres emit", e.isAccepted())
        tourner()
    """)
    assert sortie.splitlines() == ["recu User", "apres emit True"]


@greenlet_seul
def test_animation_par_image_survit_au_slot_reporte():
    # Lancée hors entrée promettante, le « Running » de start() atteint _etat après la pause intérieure : l'animation doit
    # quand même aller au bout (la descente vers une question de SmartTeacher restait figée à 0).
    sortie = simule("""
        from qtpy6.QtCore import QPropertyAnimation
        from qtpy6.QtWidgets import QScrollBar
        barre = QScrollBar()
        barre.setRange(0, 1000)
        barre.show()
        a = QPropertyAnimation(barre, b"value", duration=50, startValue=0, endValue=800)
        a.start()
        tourner(400)
        print(barre.value(), a.state().name)
    """)
    assert sortie.strip() == "800 Stopped"


@greenlet_seul
def test_slot_reporte_avant_la_destruction():
    # Un vrai clic sur « Envoyer » d'une fenêtre WA_DeleteOnClose : accepted part hors entrée promettante, son slot est
    # reporté, et la fermeture a déjà demandé la destruction. Comme en natif, le slot passe avant elle et lit encore le
    # texte (les signalements de SmartTeacher, perdus sur RuntimeError, 09/10/2026).
    sortie = simule("""
        from qtpy6.QtCore import Qt
        from qtpy6.QtWidgets import QDialog, QLineEdit
        d = QDialog()
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        texte = QLineEdit(d)
        texte.setText("panne")
        d.accepted.connect(lambda: print("lu", texte.text()))
        d.destroyed.connect(lambda: print("détruite"))
        d.show()
        d.accept()
        print("après accept")
        tourner()
        # le menu d'étiquettes des graphes de SmartTeacher : popup, WA_DeleteOnClose, triggered lit action.data()
        from qtpy6.QtCore import QPoint
        from qtpy6.QtWidgets import QMenu
        menu = QMenu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction("x").setData("donnée")
        menu.triggered.connect(lambda action: print("choisi", action.data()))
        menu.destroyed.connect(lambda: print("menu détruit"))
        menu.popup(QPoint(0, 0))
        menu.actions()[0].trigger()
        menu.close()
        tourner()
    """)
    assert sortie.splitlines() == ["après accept", "lu panne", "détruite", "choisi donnée", "menu détruit"]


@greenlet_seul
def test_un_coup_de_minuterie_est_un_slot():
    sortie = simule("""
        from qtpy6.QtCore import QTimer
        from qtpy6.QtWidgets import QMessageBox
        def question():
            b = QMessageBox(QMessageBox.Icon.Question, "Q", "?", QMessageBox.StandardButton.Yes)
            QTimer.singleShot(30, lambda: b.done(7))
            print("rendu", b.exec())
        QTimer.singleShot(0, question)
        tourner(300)
    """)
    assert sortie.strip() == "rendu 7"


@greenlet_seul
def test_evenement_poste_est_un_slot():
    """Spyder rappelle ses futures par postEvent + customEvent (DispatcherFuture.connect) : le rappel peut suspendre."""
    sortie = simule("""
        from qtpy6.QtCore import QCoreApplication, QEvent, QObject, QTimer
        from qtpy6.QtWidgets import QMessageBox
        class E(QEvent):
            def __init__(self):
                super().__init__(QEvent.Type(QEvent.Type.User + 1))
        class R(QObject):
            def customEvent(self, e):
                b = QMessageBox(QMessageBox.Icon.Question, "Q", "?", QMessageBox.StandardButton.Yes)
                QTimer.singleShot(30, lambda: b.done(7))
                rendus.append(b.exec())
                print("rendu", rendus[-1])
        rendus = []
        r = R()
        QCoreApplication.postEvent(r, E())
        tourner(10000, jusqua=lambda: rendus)
    """)
    assert sortie.strip() == "rendu 7"


@greenlet_seul
def test_relais_comme_une_connexion_native():
    sortie = simule("""
        import gc, weakref
        from qtpy6.QtCore import QObject, QTimer, Qt, Signal
        from qtpy6.QtWidgets import QMenu
        class O(QObject):
            s = Signal()
        class Gros: pass
        # le relais vit tant que la connexion, pas plus : la lambda meurt avec l'expéditeur
        g, n = Gros(), []
        temoin = weakref.ref(g)
        o = O()
        o.s.connect(lambda g=g: n.append(1))
        del g
        gc.collect()
        principal(o.s.emit)
        o.deleteLater(); del o; tourner(); gc.collect()
        print("vivant puis libere", n, temoin() is None)
        # un doublon (UniqueConnection) a le sort que la liaison lui fait en natif : refusé (PyQt6 : TypeError),
        # ou ignoré (PySide6 : une seule connexion, et aucune pour une fonction), pour une méthode comme pour une lambda
        from qtpy6.web import bloquant
        class R(QObject):
            def g(self): n.append(2)
        def doublon(connecter, slot):
            o, n[:] = O(), []
            try:
                for _ in range(2):
                    connecter(o.s, slot, Qt.ConnectionType.UniqueConnection)
            except TypeError as e:
                return str(e)
            o.s.emit(); tourner(10)  # le relais diffère l'appel
            return len(n)
        natif, relaye, r = bloquant._connect_qt[0], type(O().s).connect, R()
        print("doublon comme en natif", [doublon(relaye, s) == doublon(natif, s) for s in (lambda: n.append(1), r.g)],
              repr(doublon(natif, lambda: n.append(1))), repr(doublon(natif, r.g)))
        # un menu qui resert n'empile pas ses connexions
        m = QMenu(); m.addAction("a")
        def ouvrir():
            QTimer.singleShot(30, m.hide); m.exec()
        for _ in range(3):
            principal(ouvrir)
        from qtpy6 import PYQT6
        print("aboutToHide", m.receivers(m.aboutToHide if PYQT6 else "2aboutToHide()"))
    """)
    doublons = {"pyqt6": "'connection is not unique' 'connection is not unique'", "pyside6": "0 1"}[qtpy6.API]
    assert sortie.splitlines() == ["vivant puis libere [1] True", f"doublon comme en natif [True, True] {doublons}", "aboutToHide 0"]


@greenlet_seul
def test_garde_nomme_l_objet_qu_elle_detruit():
    # Deux morts « function signature mismatch » dans garder (16-17/11/2026) sans dire quel objet : la boîte noire le lit
    # dans suspension.detruit, posé avant la destruction et vidé après.
    sortie = simule("""
        from qtpy6.QtCore import Qt
        from qtpy6.QtWidgets import QDialog
        bloquant._pyodide_noter_destruction = lambda texte: print("détruit :", texte)
        d = QDialog()
        d.setObjectName("boite")
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.accepted.connect(lambda: print("lu"))
        d.show()
        d.accept()
        tourner()
    """)
    assert sortie.splitlines() == ["lu", "détruit : QDialog « boite »", "détruit :"]


@greenlet_seul
def test_boites_suspendues_dans_un_slot():
    sortie = simule("""
        from qtpy6.QtCore import QTimer
        from qtpy6.QtWidgets import QDialog, QInputDialog, QMenu, QMessageBox, QPushButton
        B = QMessageBox.StandardButton
        def modale():
            return QApplication.activeModalWidget()
        def clic():
            QTimer.singleShot(30, lambda: modale().button(B.No).click())
            print("question", QMessageBox.question(None, "t", "Continuer ?") == B.No)
            def saisir():
                modale().setTextValue("abc")
                modale().accept()
            QTimer.singleShot(30, saisir)
            print("texte", QInputDialog.getText(None, "t", "Nom"))
            QTimer.singleShot(30, lambda: modale().reject())
            print("entier", QInputDialog.getInt(None, "t", "n", 7))
            d = QDialog()
            QTimer.singleShot(30, lambda: d.done(5))
            print("dialogue", d.exec())
            menu = QMenu()
            un, deux = menu.addAction("un"), menu.addAction("deux")
            def choisir():
                deux.trigger()
                menu.hide()
            QTimer.singleShot(30, choisir)
            print("menu", menu.exec(bouton.pos()) is deux)
        bouton = QPushButton()
        bouton.clicked.connect(clic)
        def main():  # le clic arrive pendant que app.exec() est suspendu : can_run_sync y ment
            QTimer.singleShot(0, bouton.click)
            QTimer.singleShot(1000, app.quit)
            return app.exec()
        principal(main)
        print("hors slot", QDialog().exec())
    """)
    assert sortie.splitlines() == ["question True", "texte ('abc', True)", "entier (7, False)", "dialogue 5",
                                   "menu True", "hors slot 0"]


@greenlet_seul
def test_exec_de_l_application_et_lancer(tmp_path):
    script = tmp_path / "app.py"
    script.write_text(textwrap.dedent("""
        import sys
        from qtpy6.QtCore import QTimer
        from qtpy6.QtWidgets import QApplication, QLabel
        app = QApplication.instance() or QApplication(sys.argv)
        app.aboutToQuit.connect(lambda: print("aboutToQuit"))
        fenetre = QLabel("bonjour")
        fenetre.show()
        QTimer.singleShot(50, lambda: app.exit(3))
        sys.exit(app.exec())
    """))
    sortie = simule(f"""
        from qtpy6.web import lancer
        print("code", principal(lambda: lancer({str(script)!r}, ["-v"], pret=lambda: print("pret"))))
        import sys
        print(sys.argv)
    """)
    assert sortie.splitlines() == ["pret", "aboutToQuit", "code 3", f"[{str(script)!r}, '-v']"]


_SCRIPTS_SANS_APP_EXEC = {
    # QEventLoop().exec() pour boucle principale (essais/fsmodel), fenêtre montrée dans la boucle : la page est
    # prévenue à ce moment, pas avant (TODO Portage, item 25)
    "fenetre_montree_dans_la_boucle": ("""
        boucle = QEventLoop()
        QTimer.singleShot(50, lambda: (print("montrer"), fenetre.show()))
        QTimer.singleShot(100, lambda: (print("quit"), boucle.quit()))
        boucle.exec()
        print("après")
    """, ["montrer", "pret", "quit", "après", "code 0"]),
    # fenêtre montrée avant d'entrer dans la boucle : prévenue à l'entrée
    "fenetre_montree_avant_la_boucle": ("""
        fenetre.show()
        boucle = QEventLoop()
        QTimer.singleShot(50, lambda: (print("quit"), boucle.quit()))
        print("entrer")
        boucle.exec()
    """, ["entrer", "pret", "quit", "code 0"]),
    # attente sans fenêtre avant app.exec(), puis une boucle imbriquée avec fenêtre dans un slot : prévenue une fois,
    # à app.exec(), ni pendant l'attente ni rejouée par la boucle imbriquée
    "attente_avant_et_boucle_imbriquee_apres": ("""
        attente = QEventLoop()
        QTimer.singleShot(50, attente.quit)
        attente.exec()
        print("attente finie")
        def imbriquee():
            boucle = QEventLoop()
            autre = QLabel("autre")
            QTimer.singleShot(0, autre.show)
            QTimer.singleShot(50, boucle.quit)
            boucle.exec()
            print("imbriquée finie")
            app.exit(0)
        fenetre.show()
        QTimer.singleShot(0, imbriquee)
        print("exec")
        app.exec()
    """, ["attente finie", "exec", "pret", "imbriquée finie", "code 0"]),
}


@greenlet_seul
@pytest.mark.parametrize("cas", list(_SCRIPTS_SANS_APP_EXEC))
def test_lancer_previent_la_page_une_fois_a_la_premiere_fenetre(tmp_path, cas):
    """``pret`` de ``lancer`` (le gabarit lève alors son voile sur Qt) : à app.exec(), ou à la première fenêtre montrée
    pendant une attente du script ; une seule fois, jamais pendant une attente sans fenêtre."""
    corps, attendu = _SCRIPTS_SANS_APP_EXEC[cas]
    script = tmp_path / "app.py"
    script.write_text("from qtpy6.QtCore import QEventLoop, QTimer\nfrom qtpy6.QtWidgets import QApplication, QLabel\n"
                      "app = QApplication.instance() or QApplication([])\nfenetre = QLabel('principale')\n"
                      + textwrap.dedent(corps))
    sortie = simule(f"""
        from qtpy6.web import lancer
        print("code", principal(lambda: lancer({str(script)!r}, pret=lambda: print("pret"))))
    """)
    assert sortie.splitlines() == attendu


def test_point_d_entree(tmp_path):
    from qtpy6.web.lanceur import point_d_entree

    def zip_(nom, *fichiers):
        d = tmp_path / nom
        for f in fichiers:
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_text("")
        try:
            script, module = point_d_entree(d, nom)
            return str(script.relative_to(d)), module
        except ValueError as e:
            return str(e).split(" :")[0]

    assert zip_("a", "__main__.py", "p/__main__.py") == ("__main__.py", None)
    assert zip_("b", "p/__init__.py", "p/__main__.py", "outil.py") == ("p/__main__.py", "p")
    assert zip_("c", "depot-main/p/__init__.py", "depot-main/p/__main__.py") == ("depot-main/p/__main__.py", "p")
    assert zip_("d", "jeu/jeu.py", "jeu/images/fond.png") == ("jeu/jeu.py", None)
    assert zip_("e", "e.py", "outils.py") == ("e.py", None)
    assert zip_("f", "seul.py", "LISEZMOI.md") == ("seul.py", None)
    assert zip_("g", "p/__main__.py", "q/__main__.py") == "plusieurs points d'entrée possibles"
    assert zip_("p", "p/__main__.py", "q/__main__.py") == ("p/__main__.py", "p")  # le nom du zip départage
    assert zip_("h", "un.py", "deux.py") == "aucun point d'entrée"


@greenlet_seul
def test_lanceur_zip_de_paquet(tmp_path):
    archive = tmp_path / "depot.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("depot-main/monpaquet/__init__.py", "MESSAGE = 'relatif'\n")
        z.writestr("depot-main/monpaquet/__main__.py", textwrap.dedent("""
            import sys
            from . import MESSAGE
            from qtpy6.QtCore import QTimer
            from qtpy6.QtWidgets import QApplication
            app = QApplication.instance() or QApplication(sys.argv)
            print(__name__, __package__, MESSAGE, sys.argv[1:], sys.argv[0].endswith("monpaquet/__main__.py"))
            QTimer.singleShot(0, app.quit)
            sys.exit(app.exec())
        """))
    sortie = simule(f"""
        from qtpy6.web.lanceur import executer
        print("code", principal(lambda: executer({str(archive)!r}, ["donnees.txt"])))
    """)
    assert sortie.splitlines() == ["point d'entrée : -m monpaquet", "__main__ monpaquet relatif ['donnees.txt'] True",
                                   "code 0"]


@greenlet_seul
def test_fil_detruit_avant_started():
    """Un fil détruit sur ``finished`` (Spyder : ``deleteLater``) avant que ``started``, émis à la tâche suivante, ne
    parte : rien n'est émis, rien ne lève (« Signal source has been deleted » dans Spyder, 12/10/2026)."""
    sortie = simule("""
        import sys
        import shiboken6
        from qtpy6.QtCore import QObject, Signal
        from qtpy6.web import fils
        ns = {"QObject": QObject, "Signal": Signal}
        fils.doubler(ns)
        sys.excepthook = lambda *exc: print("excepthook", exc[1])

        class Rapide(ns["QThread"]):
            def run(self):
                pass

        def main():
            fil = Rapide()
            fil.finished.connect(lambda: shiboken6.delete(fil))
            fil.start()
            ns["QThread"].msleep(30)
        principal(main)
        print("fin")
    """)
    assert sortie.splitlines() == ["fin"]


@greenlet_seul
def test_fils_cooperatifs():
    sortie = simule("""
        from qtpy6.QtCore import QObject, Signal
        from qtpy6.web import fils
        ns = {"QObject": QObject, "Signal": Signal}
        fils.doubler(ns)  # Qt natif a les siens : ceux du navigateur, à part
        QThread, QThreadPool, QRunnable = ns["QThread"], ns["QThreadPool"], ns["QRunnable"]
        QMutex, QMutexLocker, QSemaphore, QWaitCondition = ns["QMutex"], ns["QMutexLocker"], ns["QSemaphore"], ns["QWaitCondition"]
        journal = []

        class Travail(QObject):
            fini = Signal(int)
            def calculer(self):
                for i in range(3):
                    journal.append(f"t{i}")
                    QThread.msleep(20)
                self.fini.emit(42)

        def main():
            fil, travail = QThread(), Travail()
            fil.started.connect(travail.calculer)
            travail.fini.connect(lambda n: (journal.append(f"fini {n}"), fil.quit()))
            fil.start()
            for i in range(3):
                journal.append(f"m{i}")
                QThread.msleep(20)
            print("wait", fil.wait(2000), fil.isFinished())
            pool = QThreadPool.globalInstance()
            for k in range(3):
                pool.start(QRunnable.create(lambda k=k: (QThread.msleep(10), journal.append(f"p{k}"))))
            print("pool", pool.waitForDone(2000), pool.activeThreadCount())
            m, cond, pret = QMutex(), QWaitCondition(), []
            def attendeur():
                with QMutexLocker(m):
                    while not pret:
                        cond.wait(m)
                    journal.append("reveil")
            QThreadPool.globalInstance().start(attendeur)
            QThread.msleep(30)
            with QMutexLocker(m):
                pret.append(1)
                cond.wakeAll()
            QThreadPool.globalInstance().waitForDone(1000)
        principal(main)
        print(journal)
        for bloque in (QSemaphore(0).acquire, QMutexLocker(QMutex()).mutex().lock):  # le verrou, pris deux fois
            try:
                bloque()
            except RuntimeError:
                print("interblocage signalé")
    """)
    lignes = sortie.splitlines()
    assert lignes[:2] == ["wait True True", "pool True 0"]
    journal = eval(lignes[2])  # noqa: S307
    assert journal.index("t1") < journal.index("m2") and journal.index("m1") < journal.index("t2")  # entrelacés
    assert {"fini 42", "p0", "p1", "p2", "reveil"} <= set(journal) and journal[-1] == "reveil"
    assert lignes[3:] == ["interblocage signalé"] * 2


def test_accept_du_selecteur_de_fichiers():
    from qtpy6.web.bloquant import _accept
    assert _accept("Images (*.png *.jpg);;Textes (*.txt)") == ".png,.jpg,.txt"
    assert _accept("Images (*.png);;Tout (*)") == ""
    assert _accept("") == ""
    assert _accept("*.tar.gz") == ".tar.gz"



def test_fichier_choisi_relu_a_chaque_ouverture(tmp_path, monkeypatch):
    """Un fichier choisi ou déposé se relit de sa source à chaque ``open`` en lecture (la version que l'élève vient
    d'enregistrer) ; une source illisible retire la copie (``FileNotFoundError``, l'application redemande) ; une écriture
    de l'application détache la copie de sa source. La relecture JS est remplacée ici par un dictionnaire."""
    import builtins

    from qtpy6.web import fichiers
    disque = {"src": "v1"}

    def relire(chemin, source):
        if disque.get(source) is None:
            return False
        with builtins.open(chemin, "w") as f:
            f.write(disque[source])
        return True
    monkeypatch.setattr(fichiers, "_open", [builtins.open])
    monkeypatch.setattr(fichiers, "_sources", {})
    monkeypatch.setattr(fichiers, "_relire", relire)
    copie = tmp_path / "tp.py"
    copie.write_text("v1")
    fichiers.retenir(copie, "src")
    disque["src"] = "v2"
    with fichiers._ouvrir(copie) as f:
        assert f.read() == "v2"
    disque["src"] = None
    with pytest.raises(FileNotFoundError):
        fichiers._ouvrir(str(copie), "rb")
    assert not copie.exists() and not fichiers._sources
    copie.write_text("x")
    fichiers.retenir(copie, "src")
    with fichiers._ouvrir(copie, "w") as f:
        f.write("de l'application")
    assert not fichiers._sources and copie.read_text() == "de l'application"


@pytest.mark.skipif(not (RACINE / "exemple" / "pyodide-qt").exists(), reason="Pyodide-Qt (hebergement/telecharger.sh) requis")
@pytest.mark.parametrize("moteur", MOTEURS)
def test_boucle_de_qt_ouverte_par_une_minuterie(moteur):
    """Dans le vrai navigateur (sonde, ~20 s) : un ``QTimer`` qui ouvre ``QDrag.exec`` (l'appui long au doigt) voit Qt
    suspendre sa boucle imbriquée dans la tâche où ``bloquant`` reporte le slot. Avant le 05/10/2026, qtSuspendJs n'y
    suspendait pas : refus en boucle, page figée (mesuré : la sonde tuée au bout de 200 s, contre 2 s avec le correctif)."""
    subprocess.run([sys.executable, "exemple/construire.py"], cwd=RACINE, check=True, capture_output=True, timeout=120)
    try:
        r = subprocess.run([sys.executable, "-m", "qtpy6.web.sonde", "--racine", ".", "exemple/index.html?boucle",
                            str(RACINE / "exemple" / f"boucle_{moteur}.png"), "--delai", "60",
                            *(["--chromium"] if moteur == "chromium" else [])],
                           cwd=RACINE, capture_output=True, text=True, timeout=150)
    except subprocess.TimeoutExpired:
        pytest.fail("page figée : Qt ne suspend pas QDrag.exec ouvert par une minuterie")
    ligne = next((l for l in r.stdout.splitlines() if "boucle de Qt" in l), r.stdout[-500:])
    assert r.returncode == 0 and ", refus 0" in ligne and "suspensions 0," not in ligne, ligne


SW = RACINE / "qtpy6" / "web" / "js" / "sw.js"  # le service worker servi à exemple/sw.js (un essai peut en servir un autre)


def visites_du_service_worker(moteur, sw=SW):
    """L'exemple sous ``?auto&sw=…`` (la page enregistre ``sw`` par ``service_worker``, le worker est sur Pyodide-Qt) : visite 1,
    le cache rempli par ``garder``, visite 2 rechargée et servie par lui, visite 3 sous une autre version (en attente,
    son cache rempli ; Firefox : l'onglet fermé, elle s'active et le cache de la première est effacé). Rend, par visite, ce qu'on en dit ; une visite ratée finit par « KO »."""
    import functools
    import http.server
    import threading

    class Gestionnaire(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path.split("?")[0] != "/exemple/sw.js":
                return super().do_GET()
            corps = Path(sw).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

    def attendre(condition, secondes):
        limite = time.time() + secondes
        while time.time() < limite:
            if condition():
                return True
            time.sleep(0.5)
        return False

    def js(code):  # un corps de fonction async, dans les deux moteurs
        return navigateur.execute_script(f"return (async () => {{ {code} }})()")

    def visite(n):
        if not attendre(lambda: js("return window.etat") in ("fini", "erreur"), 180):
            return f"visite {n} : KO, la page n'a pas fini (état {js('return window.etat')!r})"
        journal = js("return window.journal")
        echo = next((l for l in journal if "écho au bout de" in l), "pas d'écho : " + " | ".join(journal[-6:]))
        controlee = js("return !!navigator.serviceWorker.controller")
        ok = controlee and "retour de l'appel 1" in echo and "erreur" not in echo
        return f"visite {n} ({'contrôlée' if controlee else 'PAS contrôlée'}) : {echo}{'' if ok else ' : KO'}"

    def caches():
        return js("const r = {}; for (const k of await caches.keys()) r[k] = (await (await caches.open(k)).keys()).length;"
                  " return r")

    def aller(url):
        js("window.ancienne = true")  # attendre la NOUVELLE page, pas l'état de celle qu'on quitte
        if moteur == "chromium":
            navigateur.cdp("Page.navigate", url=url)
        else:
            navigateur.get(url)
        attendre(lambda: not js("return window.ancienne"), 30)

    subprocess.run([sys.executable, "exemple/construire.py"], cwd=RACINE, check=True, capture_output=True, timeout=120)
    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Gestionnaire, directory=str(RACINE)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{serveur.server_port}/exemple/index.html?auto&sw="
    navigateur = ouvrir(moteur, url + "1")
    dit = []
    try:
        dit.append(visite(1))
        # garder() confie la liste au service worker, qui la range en tâche de fond : attendre que le cache cesse de grandir
        tailles = [-1]
        attendre(lambda: tailles.append(sum(caches().values())) or tailles[-1] == tailles[-2] > 0, 60)
        aller(url + "1")
        dit.append(visite(2) + f" ; cache : {tailles[-1]} entrées")
        # contrôlée dès le chargement, cache vide (purgé par le navigateur, ou effacé à l'activation d'une version) : la page
        # demande ses jumeaux AU service worker, puis le worker le fichier brut. À la visite 1, claim arrive trop tard pour
        # voir les jumeaux de la page : sans cette visite-ci, le sw.js fautif de la rév. 564 passait
        js("for (const k of await caches.keys()) await caches.delete(k)")
        aller(url + "1")
        dit.append(visite("2 bis, cache vide"))
        aller(url + "2")
        dit.append(visite(3))
        # la version 2 attend que plus aucune page ne se serve de la 1 (sw.js : l'évincer en plein chargement coupait ses
        # téléchargements, SmartTeacher W524) ; garder() a rempli SON cache
        attendre(lambda: any("v=2" in k and n > 0 for k, n in caches().items()), 60)
        attente = js("const r = await navigator.serviceWorker.getRegistration(); return [r.active?.scriptURL, r.waiting?.scriptURL]")
        ok = "v=1" in (attente[0] or "") and "v=2" in (attente[1] or "") and any("v=2" in k for k in caches())
        dit.append(f"version 2 en attente, son cache rempli : {attente}" + ("" if ok else " : KO"))
        if moteur == "chromium":
            return dit
        # l'onglet fermé (un autre ouvert d'abord : la session Selenium en garde un), elle s'active et efface le cache de la 1
        ancien = navigateur.current_window_handle
        navigateur.switch_to.new_window("tab")
        navigateur.switch_to.window(ancien)
        navigateur.close()
        navigateur.switch_to.window(navigateur.window_handles[0])
        # une page de la même origine HORS de la portée du service worker (le 404 du serveur, à la racine) : on y attend
        # l'activation, sans qu'une page de /exemple/ ouverte trop tôt ne retienne la 1
        navigateur.get(url.split("/exemple/")[0] + "/hors_portee_w524")
        attendre(lambda: "v=2" in (js("const r = await navigator.serviceWorker.getRegistration('/exemple/');"
                                       " return r?.active?.scriptURL") or ""), 30)
        navigateur.get(url + "2")
        dit.append(visite("3 bis, onglet fermé puis rouvert"))
        attendre(lambda: len(caches()) == 1, 30)
        restes = caches()
        dit.append(f"caches après la version 2 : {restes}" + ("" if len(restes) == 1 and "v=2" in list(restes)[0] else " : KO"))
    finally:
        navigateur.quit()
        serveur.shutdown()
    return dit


@pytest.mark.skipif(not (RACINE / "exemple" / "pyodide-qt").exists(), reason="Pyodide-Qt (hebergement/telecharger.sh) requis")
@pytest.mark.parametrize("moteur", MOTEURS)
def test_service_worker(moteur):
    """Le service worker de qtpy6 (``js/sw.js``, ~10 s par moteur) : le worker d'une page servie par lui démarre, à la
    première visite comme à la suivante (servie par le cache), et une nouvelle version efface le cache de l'ancienne. Blink
    charge les jumeaux .gz, Firefox les .br. Avant le 05/10/2026 (sw.js de SmartTeacher, rév. 546 à 564), le jumeau rangé
    brut était servi au worker pour pyodide.asm.wasm : worker muet, vu seulement en ligne ; ici, la visite « 2 bis »
    échoue avec ce sw.js-là dans les deux moteurs."""
    dit = visites_du_service_worker(moteur)
    assert not any(l.endswith("KO") for l in dit), "\n".join(dit)


def fichier_republie(sw: Path = SW) -> dict[str, str | None]:
    """Un fichier republié à la même adresse (pyside_agrege.so d'un Qt neuf) puis la page redéployée (``?v=2``) : ce que la
    version 2 range dans son cache, et ce que reçoit la page une fois la 2 active. Page minimale, sans Pyodide (~6 s) : elle
    enregistre ``sw`` et confie la liste à la version qui s'installe, comme ``service_worker`` de qtpy6web.js ; le serveur
    sert le fichier avec ETag et max-age=0 (le max-age de 600 s de GitHub Pages, expiré)."""
    import functools
    import http.server
    import threading

    from selenium import webdriver

    etat = {"fichier": "A"}
    page = b"""<!doctype html><meta charset=utf-8><script type=module>
const inscrit = navigator.serviceWorker.register("sw.js?v=" + new URLSearchParams(location.search).get("v"));
window.recu = await (await fetch("fichier.bin")).text();
await inscrit.then(r => (r.installing || r.waiting || r.active)?.postMessage([new URL("fichier.bin", location.href).href]));
window.fini = true;
</script>"""

    class Gestionnaire(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            chemin = self.path.split("?")[0]
            if chemin == "/app/fichier.bin" and self.headers.get("If-None-Match") == f'"{etat["fichier"]}"':
                self.send_response(304)
                self.end_headers()
                return
            corps, type_ = {"/app/sw.js": (Path(sw).read_bytes(), "text/javascript"),
                            "/app/fichier.bin": (etat["fichier"].encode(), "application/octet-stream"),
                            "/app/index.html": (page, "text/html")}.get(chemin, (b"", "text/plain"))
            self.send_response(200 if corps else 404)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "max-age=0")
            if chemin == "/app/fichier.bin":
                self.send_header("ETag", f'"{etat["fichier"]}"')
            self.end_headers()
            self.wfile.write(corps)

    def attendre(condition, secondes):
        limite = time.time() + secondes
        while time.time() < limite:
            if condition():
                return True
            time.sleep(0.2)
        return False

    def cache_v2():
        return navigateur.execute_script(
            "return (async () => { for (const k of await caches.keys()) if (k.endsWith('v=2')) {"
            " const m = await (await caches.open(k)).match(new URL('fichier.bin', location.href).href);"
            " return m ? await m.text() : null; } })()")

    def visite(v):
        navigateur.get(base + v)
        attendre(lambda: navigateur.execute_script("return window.fini"), 30)
        return navigateur.execute_script("return window.recu")

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_port}/app/index.html?v="
    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    navigateur = webdriver.Firefox(options=options)
    try:
        visite("1")
        visite("1")  # contrôlée par la 1, servie par son cache
        etat["fichier"] = "B"
        visite("2")  # servie par la 1 (fichier A de son cache) ; la 2 s'installe et reçoit la liste
        attendre(cache_v2, 15)
        rangé = cache_v2()
        # plus aucune page ne se sert de la 1 : la 2 s'active. L'onglet fermé (le cache de pages de Firefox le garderait
        # client), puis une page de la même origine HORS de la portée (/app/), comme test_service_worker
        ancien = navigateur.current_window_handle
        navigateur.switch_to.new_window("tab")
        navigateur.switch_to.window(ancien)
        navigateur.close()
        navigateur.switch_to.window(navigateur.window_handles[0])
        navigateur.get(base.split("/app/")[0] + "/hors_portee")
        attendre(lambda: "v=2" in (navigateur.execute_script(
            "return (async () => (await navigator.serviceWorker.getRegistration('/app/'))?.active?.scriptURL)()") or ""), 30)
        return {"rangé par la 2": rangé, "reçu, la 2 active": visite("2")}
    finally:
        navigateur.quit()
        serveur.shutdown()


@pytest.mark.skipif(not FIREFOX, reason="Firefox et geckodriver requis")
def test_service_worker_fichier_republie():
    """Un fichier de l'hôte republié à la même adresse (Qt neuf) atteint la page après son redéploiement. Avec « force-cache »
    dans sw.js, la version 2 rangeait l'ancien fichier depuis le cache HTTP (la page, servie par la 1, ne l'avait pas
    retéléchargé) et le servait pour toute sa durée : l'ancien Qt chez l'utilisateur (SmartTeacher W525, 10/11/2026)."""
    dit = fichier_republie()
    assert dit == {"rangé par la 2": "B", "reçu, la 2 active": "B"}, dit


def cache_refuse(sw: Path = SW) -> dict[str, str]:
    """Une page contrôlée par ``sw`` dont le Cache Storage refuse (caches.open rejette, comme la base abîmée d'un profil
    Firefox) : ce que reçoivent son fetch et son import dynamique. Page minimale, sans Pyodide (~6 s)."""
    import http.server
    import threading

    from selenium import webdriver

    refus = b'CacheStorage.prototype.open = () => Promise.reject(new DOMException("base abimee", "UnknownError"));\n'
    page = b"""<!doctype html><meta charset=utf-8><script type=module>
await navigator.serviceWorker.register("sw.js?v=1");
await navigator.serviceWorker.ready;
const dit = {};
try { dit.fetch = await (await fetch("fichier.txt")).text(); } catch (e) { dit.fetch = "ERREUR " + e.message; }
try { dit.import = (await import("./module.mjs")).valeur; } catch (e) { dit.import = "ERREUR " + e.message; }
dit.controle = !!navigator.serviceWorker.controller; window.dit = dit;
</script>"""
    corps = {"/app/sw.js": (refus + Path(sw).read_bytes(), "text/javascript"), "/app/index.html": (page, "text/html"),
             "/app/fichier.txt": (b"contenu", "text/plain"),
             "/app/module.mjs": (b"export const valeur = 'module';", "text/javascript")}

    class Gestionnaire(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            contenu, type_ = corps.get(self.path.split("?")[0], (b"", "text/plain"))
            self.send_response(200 if contenu else 404)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(contenu)))
            self.end_headers()
            self.wfile.write(contenu)

    def visite():
        navigateur.get(base)
        limite = time.time() + 30
        while time.time() < limite and not navigateur.execute_script("return window.dit"):
            time.sleep(0.2)
        return navigateur.execute_script("return window.dit")

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_port}/app/index.html"
    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    navigateur = webdriver.Firefox(options=options)
    try:
        visite()  # enregistre sw (claim : contrôlée dès cette visite-ci)
        return visite() or {"page": "non chargée"}  # avant le correctif, la navigation elle-même échouait
    finally:
        navigateur.quit()
        serveur.shutdown()


@pytest.mark.skipif(not FIREFOX, reason="Firefox et geckodriver requis")
def test_service_worker_cache_refuse():
    """Un Cache Storage qui refuse ne devient pas une erreur réseau : la page reçoit ses fichiers du réseau. Avant le
    26/11/2026, chaque GET d'une page contrôlée échouait (« NetworkError », « error loading dynamically imported module »)
    chez des élèves sous Firefox, pendant que leurs POST passaient (SmartTeacher W1051)."""
    dit = cache_refuse()
    # avant le correctif, la navigation rejetée par sw.js faisait échapper la page au service worker (controle False)
    assert dit == {"controle": True, "fetch": "contenu", "import": "module"}, dit



_GLISSER = """
import functools, http.server, sys, threading, time
from selenium import webdriver
from selenium.webdriver.common.actions import interaction
from selenium.webdriver.common.actions.action_builder import ActionBuilder
from selenium.webdriver.common.actions.pointer_input import PointerInput
from qtpy6.web import sonde
doigt, blink = sys.argv[1] == "doigt", sys.argv[2] == "chromium"
class Silencieux(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass
serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencieux, directory="."))
threading.Thread(target=serveur.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{serveur.server_port}/exemple/index.html?glisse"
if blink:  # la souris seule : la sonde n'a pas d'écran tactile sous Blink
    navigateur = sonde.Blink(url, 1000, 900)
else:
    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    if doigt:  # comme la sonde --tactile
        for pref in ("ui.primaryPointerCapabilities", "ui.allPointerCapabilities"):
            options.set_preference(pref, 1)
        options.set_preference("dom.w3c_touch_events.enabled", 1)
    navigateur = webdriver.Firefox(options=options)
    navigateur.get(url)
try:
    debut = time.time()
    while navigateur.execute_script("return window.etat") not in ("glisse", "erreur") and time.time() - debut < 60:
        time.sleep(0.3)
    (x, y), _, (_, y2), _ = navigateur.execute_script("return window.centres")
    if blink:  # A, la première ligne, descend sous le milieu de C
        sonde.glisser(navigateur, x, y, x, y2 + 5)
    else:
        pointeur = PointerInput(interaction.POINTER_TOUCH if doigt else interaction.POINTER_MOUSE, "p")
        actions = ActionBuilder(navigateur, mouse=pointeur, duration=50)
        actions.pointer_action.move_to_location(int(x), int(y)).pointer_down().pause(0.6 if doigt else 0.1)
        for k in range(1, 11):
            actions.pointer_action.move_to_location(int(x), int(y + (y2 + 5 - y) * k / 10))
        actions.pointer_action.pause(0.3).pointer_up()
        actions.perform()
    time.sleep(1)
    print(navigateur.execute_script("return window.ordre + '|' + (window.saisi || 'souris')"))
finally:
    navigateur.quit()
    serveur.shutdown()
"""


@pytest.mark.skipif(not (RACINE / "exemple" / "pyodide-qt").exists(), reason="Pyodide-Qt (hebergement/telecharger.sh) requis")
@pytest.mark.parametrize("pointeur, moteur", [*(pytest.param(p, *m.values, marks=m.marks) for p in ("souris", "doigt")
                                               for m in MOTEURS[:1]), ("souris", "chromium")])  # pas de doigt sous Blink
def test_glisser_depose(pointeur, moteur):
    """Dans le vrai navigateur (~15 s), un vrai pointeur WebDriver fait glisser A sous C dans une ``QListWidget`` en
    ``InternalMove`` (``exemple/glisse.py``) : le ``startDrag`` de Qt dépose, à la souris comme au doigt, où l'appui
    long ouvre ``QDrag.exec`` depuis une minuterie. Sans le correctif du 05/10/2026 (``qtSuspendJs`` dans les tâches
    ``_plus_tard``), le doigt figeait la page (mesuré : délai dépassé, ordre inchangé) ; la souris, elle, déposait déjà."""
    subprocess.run([sys.executable, "exemple/construire.py"], cwd=RACINE, check=True, capture_output=True, timeout=120)
    try:
        r = subprocess.run([sys.executable, "-c", _GLISSER, pointeur, moteur], cwd=RACINE, capture_output=True, text=True,
                           timeout=150)
    except subprocess.TimeoutExpired:
        pytest.fail("page figée pendant le glisser")
    assert r.returncode == 0, r.stderr[-800:]
    attendu = "BCAD|" + ("appui long" if pointeur == "doigt" else "souris")  # au doigt, c'est bien l'appui long qui saisit
    assert r.stdout.strip().splitlines()[-1] == attendu, r.stdout


def test_appui_long(app):
    """Au doigt, un doigt immobile ``DELAI`` ms saisit ; un glissé commencé avant fait défiler et ne saisit rien ; un
    tremblement sous ``startDragDistance`` ne casse pas la prise ; la souris ne saisit jamais."""
    zone = QtWidgets.QWidget()
    zone.resize(200, 200)
    prises = []
    tactile.AppuiLong(zone, prises.append)
    zone.show()
    QtTest.QTest.qWaitForWindowExposed(zone)
    doigt, fenetre = QtTest.QTest.createTouchDevice(), zone.windowHandle()
    attente = tactile.AppuiLong.DELAI + 150

    def geste(*points, avant=0):
        QtTest.QTest.touchEvent(fenetre, doigt).press(0, QtCore.QPoint(*points[0])).commit()
        QtTest.QTest.qWait(avant)
        for point in points[1:]:
            QtTest.QTest.touchEvent(fenetre, doigt).move(0, QtCore.QPoint(*point)).commit()
        QtTest.QTest.qWait(attente)
        QtTest.QTest.touchEvent(fenetre, doigt).release(0, QtCore.QPoint(*points[-1])).commit()

    tactile.ACTIF = True
    try:
        QtTest.QTest.touchEvent(fenetre, doigt).press(0, QtCore.QPoint(100, 100)).commit()
        QtTest.QTest.qWait(50)  # sans temps écoulé, Qt ne voit pas de double-clic
        QtTest.QTest.touchEvent(fenetre, doigt).release(0, QtCore.QPoint(100, 100)).commit()
        geste((100, 100))  # juste après un toucher : l'appui arrive en double-clic, sans MouseButtonPress
        assert [p.toPoint() for p in prises] == [QtCore.QPoint(100, 100)]  # immobile : saisi
        geste((100, 40), (100, 100), (100, 160))
        assert len(prises) == 1  # glissé tout de suite : la page défile, rien n'est saisi
        geste((100, 100), (100, 160), avant=tactile.AppuiLong.DELAI // 2)
        assert len(prises) == 1  # glissé avant le délai : rien non plus
        seuil = QtWidgets.QApplication.startDragDistance()
        geste((100, 100), (100 + seuil // 2, 100))
        assert len(prises) == 2  # un tremblement sous le seuil saisit quand même
        QtTest.QTest.mousePress(zone, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(50, 50))
        QtTest.QTest.qWait(attente)
        QtTest.QTest.mouseRelease(zone, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(50, 50))
        assert len(prises) == 2  # la souris : rien ne change
    finally:
        tactile.ACTIF = False
    geste((100, 100))
    assert len(prises) == 2  # sans ACTIF (natif), le doigt est une souris




def test_tache_asyncio_peut_suspendre_pendant_une_autre_attente():
    """Une tâche de la boucle asyncio est une entrée promettante, même pendant qu'une autre pile est suspendue (Pyodide
    sort de la tâche suspendue et y rentre à la reprise : ``asyncio.current_task()`` n'y vaut que pendant le pas d'une
    tâche réelle). jupyter_client (``wait_for_ready`` par ``run_sync`` de jupyter_core) y fait des ``poll`` zmq
    bloquants pendant que le script attend son résultat : refusés, ils tournaient à vide et gelaient la page (jalon 8a).
    Hors tâche, la règle est inchangée : un slot appelé par Qt pendant une suspension ne peut pas suspendre."""
    from qtpy6.web import bloquant
    peut, suspendus = bloquant._pyodide_peut, bloquant._suspendus
    bloquant._pyodide_peut, bloquant._suspendus = (lambda: True), 1
    try:
        assert not bloquant._peut_suspendre()

        async def tache():
            return bloquant._peut_suspendre()
        assert asyncio.run(tache())
    finally:
        bloquant._pyodide_peut, bloquant._suspendus = peut, suspendus


def molette_rafale(source: Path = SW.parent / "qtpy6web.js") -> dict:
    """``molette`` de qtpy6web.js (extraite du fichier) sur un conteneur dont la cible est dans une ombre, comme le canevas
    de Qt. Un cran isolé (3 px) : la cible l'a-t-elle reçu avant que ``dispatchEvent`` ne rende la main ? Puis une rafale de
    300 ms, 3 wheel de 3 px toutes les 4 ms (≈ 750/s, la molette haute résolution de Firefox sous Wayland en livrait 658) :
    combien la cible en reçoit par image (``document.timeline.currentTime``), et leur somme."""
    import re

    from selenium import webdriver

    fonction = re.search(r"^function molette\(conteneur\) \{.*?^\}$", source.read_text(), re.S | re.M).group(0)
    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    navigateur = webdriver.Firefox(options=options)
    try:
        navigateur.get("data:text/html;charset=utf-8,<!doctype html><body>")
        return navigateur.execute_async_script(fonction + """
const fin = arguments[arguments.length - 1];
const conteneur = document.body.appendChild(document.createElement("div"));
const cible = conteneur.attachShadow({ mode: "open" }).appendChild(document.createElement("canvas"));
molette(conteneur);
const recus = [];
cible.addEventListener("wheel", e => recus.push([document.timeline.currentTime, e.deltaY]));
const rouler = () => cible.dispatchEvent(new WheelEvent("wheel", { deltaY: 3, deltaMode: 0, bubbles: true, composed: true,
                                                                   cancelable: true }));
const deux_images = suite => requestAnimationFrame(() => requestAnimationFrame(suite));
deux_images(() => {
  rouler();
  const isole_aussitot = recus.length === 1;
  deux_images(() => {
    const isole = recus.splice(0);
    const t0 = performance.now(), envoi = setInterval(() => {
      for (let i = 0; i < 3; i++) rouler();
      if (performance.now() - t0 > 300) { clearInterval(envoi); deux_images(() => deux_images(() => {
        const par_image = {};
        for (const [t] of recus) par_image[t] = (par_image[t] ?? 0) + 1;
        fin({ isole_aussitot, isole_somme: isole.reduce((s, [, d]) => s + d, 0),
              rafale_par_image_max: Math.max(...Object.values(par_image)), rafale_rejeux: recus.length,
              rafale_somme: recus.reduce((s, [, d]) => s + d, 0), rafale_envois: envoyes });
      })); }
      envoyes += 3;
    }, 4);
    let envoyes = 0;
  });
});
""")
    finally:
        navigateur.quit()


@pytest.mark.skipif(not FIREFOX, reason="Firefox et geckodriver requis")
def test_molette_un_roulement_par_image():
    """Des centaines de petits wheel par seconde (Firefox sous Wayland) : Qt n'en reçoit qu'un par image, leur somme. Un par
    wheel saturait le thread de la page, file de 4,8 s, retard et inertie (SmartTeacher W525, 10/11/2026). Un cran isolé,
    lui, passe aussitôt : remis à l'image suivante, Qt ne le peignait qu'à celle d'après, une image de retard de plus qu'un
    défilement du navigateur (SmartTeacher [N-1], W1705, 23/12/2026)."""
    r = molette_rafale()
    assert r["isole_aussitot"] and r["isole_somme"] == 6, r
    assert r["rafale_par_image_max"] == 1 and r["rafale_somme"] == 6 * r["rafale_envois"], r
    assert r["rafale_rejeux"] < r["rafale_envois"] / 5, r


def test_sonde_blink_abandonne_une_page_gelee(monkeypatch):
    """Une page dont le fil principal ne rend plus la main : ``Blink.cdp`` lève ``TimeoutError`` après ``DELAI`` au lieu
    d'attendre sans fin (un rejeu de 2 h figé sans un mot, TODO Lecteur, page morte B1)."""
    pytest.importorskip("websocket")
    from qtpy6.web import sonde

    monkeypatch.setattr(sonde.Blink, "DELAI", 5)
    navigateur = sonde.Blink("data:text/html,<p>gel</p>", 400, 300)
    try:
        assert navigateur.execute_script("return 1") == 1
        navigateur.cdp("Runtime.evaluate", expression="setTimeout(() => { for (;;) {} }, 0)")
        debut = time.time()
        with pytest.raises(TimeoutError, match="ne répond plus"):
            navigateur.execute_script("return 2")
        assert time.time() - debut < 30
    finally:
        navigateur.quit()


def test_sonde_fait_ne_recouvre_pas_le_geste_suivant(monkeypatch):
    """La page reprend pendant le geste (sur l'événement d'un dialogue) et demande déjà le suivant : le « _fait » de la
    sonde ne doit pas l'effacer, sinon chacun attend l'autre jusqu'au délai (jalons 3 et 5 de la faisabilité)."""
    import re
    from qtpy6.web import sonde

    class Page:  # window.etat seul, et les deux formes d'écriture que la sonde envoie
        etat, gestes = "fichier", []

        def execute_script(self, code):
            if code == "return window.etat":
                if self.etat == "cliquer_fait":
                    self.etat = "fini"
                return self.etat
            if m := re.fullmatch(r"if \(window\.etat === '(\w+)'\) window\.etat = '(\w+)'", code):
                if self.etat == m[1]:
                    self.etat = m[2]
            elif m := re.fullmatch(r"window\.etat = '(\w+)'", code):
                self.etat = m[1]
            else:
                raise AssertionError(code)

    def fichier(page):  # la page reprend sur le dialogue et demande aussitôt un clic
        page.gestes.append("fichier")
        page.etat = "cliquer"

    monkeypatch.setitem(sonde.GESTES, "fichier", fichier)
    monkeypatch.setitem(sonde.GESTES, "cliquer", lambda page: page.gestes.append("cliquer"))
    page = Page()
    assert sonde.attendre(page, "fini", time.time() + 2, pilote=True) == "fini"
    assert page.gestes == ["fichier", "cliquer"]


@greenlet_seul
def test_directory_loaded_reporte_comme_en_natif():
    # W570, item 10 du TODO Portage. Qt wasm n'a pas de fil (QT_FEATURE_thread -1) : le QFileInfoGatherer émet
    # directoryLoaded SUR PLACE, dans le fetchMore que la vue appelle en pleine mise en page ; en natif, émis par son fil,
    # il arrive en connexion différée. Le slot de Spyder (resizeColumnToContents) y parcourait des index en construction :
    # index.model() None. Même émis dans une entrée promettante, son slot passe donc après l'émission, comme en natif.
    sortie = simule("""
        from qtpy6.QtWidgets import QFileSystemModel
        m = QFileSystemModel()
        m.directoryLoaded.connect(lambda chemin: print("recu", chemin))
        principal(lambda: (m.directoryLoaded.emit("/x"), print("apres emit")))
        tourner()
    """)
    assert sortie.splitlines() == ["apres emit", "recu /x"]


def test_le_champ_cache_suit_le_texte_de_qt():
    """Le champ caché de Qt-WASM reprend le texte et le curseur de Qt (``poser``), sauf pendant une composition : sinon un
    clavier de téléphone y relit le mot que Qt a effacé et le recompose (« bonjour » vidé, puis « s » : « bonjours » ;
    Samsung S23 sous Chrome, 25/11/2026). Une frappe hors composition après laquelle le champ et Qt diffèrent est
    signalée (``attendre``), pour la boîte noire."""
    from qtpy6.web import _SUIVRE_LE_TEXTE_DE_QT
    from qtpy6.web.sonde import Blink

    navigateur = Blink("about:blank", 400, 300)
    try:
        navigateur.execute_script(f"""
            const el = document.createElement("input");
            el.className = "qt-window-input-element";
            document.body.append(el);
            el.value = "bonjour"; el.focus(); el.setSelectionRange(7, 7);
            window.champ = new Function({json.dumps(_SUIVRE_LE_TEXTE_DE_QT)})();
            window.signale = [];
            champ.attendre((valeur, genre) => signale.push(genre + "=" + valeur));""")
        change = navigateur.execute_script('return champ.poser("", 0, 0)')  # Qt a vidé le champ
        # le clavier reprend le mot collé au curseur, lu dans le champ : sans correctif, « bonjour » ; ici, rien
        valeur, curseur = navigateur.execute_script("return [document.activeElement.value, document.activeElement.selectionStart]")
        prefixe = valeur[:curseur].split(" ")[-1]
        navigateur.cdp("Input.imeSetComposition", text=prefixe + "s", selectionStart=len(prefixe) + 1,
                       selectionEnd=len(prefixe) + 1, replacementStart=curseur - len(prefixe), replacementEnd=curseur)
        pendant = navigateur.execute_script('return champ.poser("x", 1, 1)')  # en composition : le champ n'est pas touché
        navigateur.cdp("Input.insertText", text=prefixe + "s")
        navigateur.cdp("Input.insertText", text="!")  # une frappe hors composition : signalée si Qt diffère
        navigateur.execute_script("return new Promise(r => setTimeout(r, 50))")
        final, signale = navigateur.execute_script("return [document.activeElement.value, signale]")
    finally:
        navigateur.quit()
    assert (change, pendant, final) == (True, False, "s!")
    assert signale and signale[-1] == "insertText=s!", signale  # « s » seul peut l'être aussi, selon Chromium


def test_le_champ_cache_refuse_la_prediction_si_qt_la_refuse():
    """Qt-WASM ignore ``ImhNoPredictiveText`` (il ne lit que ``ImhHiddenText``) : le champ caché porte alors autocomplete,
    autocorrect, autocapitalize à « off » et spellcheck à false (éditeur de code : pas de suggestion de mots, le
    professeur, 25/11/2026), puis les perd pour le widget suivant qui ne la refuse pas."""
    from qtpy6.web import _SUIVRE_LE_TEXTE_DE_QT
    from qtpy6.web.sonde import Blink

    lire = """const el = document.activeElement;
        return ["autocomplete", "autocorrect", "autocapitalize", "spellcheck"].map(n => el.getAttribute(n))"""
    navigateur = Blink("about:blank", 400, 300)
    try:
        navigateur.execute_script(f"""
            const el = document.createElement("input");
            el.className = "qt-window-input-element";
            document.body.append(el);
            el.focus();
            window.champ = new Function({json.dumps(_SUIVRE_LE_TEXTE_DE_QT)})();""")
        navigateur.execute_script("champ.sans_prediction(true)")
        sans = navigateur.execute_script(lire)
        navigateur.execute_script("champ.sans_prediction(false)")
        avec = navigateur.execute_script(lire)
    finally:
        navigateur.quit()
    assert sans == ["off", "off", "off", "false"]
    assert avec == [None, None, None, None]


def test_composition_sans_plage_recoit_celle_du_mot():
    """Clavier Samsung (S23, Chrome Android, 25/11/2026) : il reprend le mot collé au curseur (« print( », reprise sans
    ``input``) puis l'efface en composition (« print », « prin »). Sans plage cible (``getTargetRanges`` vide), Qt-WASM
    calcule le remplacement depuis son propre curseur (``qwasminputcontext.cpp``, ``insertCompositionText``) et
    efface les PREMIÈRES lettres du mot (« print( » devenait « rint( », puis « nt( »). La fenêtre de Qt reçoit donc la plage
    du mot composé, comme Blink la donne sur l'ordinateur ; une plage déjà donnée n'est pas touchée."""
    from qtpy6.web import _VALIDER_LA_COMPOSITION
    from qtpy6.web.sonde import Blink

    types = "['beforeinput','input','compositionstart','compositionupdate','compositionend','keydown','keyup']"
    navigateur = Blink("about:blank", 400, 300)
    try:
        navigateur.execute_script(f"""
            const fenetre = document.createElement("div"), el = document.createElement("input");
            fenetre.className = "qt-window";  // Qt-WASM écoute sur sa fenêtre, parente du champ caché
            el.className = "qt-window-input-element";
            fenetre.append(el);
            document.body.append(fenetre);
            window.plages = [];
            fenetre.addEventListener("beforeinput", e => {{ if (e.inputType === "insertCompositionText")
              plages.push(e.getTargetRanges().map(r => r.startOffset + "-" + r.endOffset).join(",")); }});
            new Function({json.dumps(_VALIDER_LA_COMPOSITION)})();
            el.value = "a print("; el.focus(); el.setSelectionRange(8, 8);
            InputEvent.prototype.getTargetRanges = function () {{ return []; }};  // Chrome Android
            window.cacher = e => e.stopImmediatePropagation();
            for (const t of {types}) window.addEventListener(t, cacher, true);""")
        # la reprise du mot : le navigateur compose « print( » sans qu'aucun événement n'en sorte...
        navigateur.cdp("Input.imeSetComposition", text="print(", selectionStart=6, selectionEnd=6,
                       replacementStart=2, replacementEnd=8)
        navigateur.execute_script(f"""for (const t of {types}) window.removeEventListener(t, cacher, true);
            const el = document.activeElement;  // ...que son compositionstart, qui porte le mot repris
            el.dispatchEvent(new CompositionEvent("compositionstart", {{data: "print(", bubbles: true, composed: true}}));""")
        for mot in ("print", "prin"):
            navigateur.cdp("Input.imeSetComposition", text=mot, selectionStart=len(mot), selectionEnd=len(mot))
        plages = navigateur.execute_script("return plages")
    finally:
        navigateur.quit()
    assert plages == ["2-8", "2-7"]


@pytest.mark.parametrize("touche", ["espace", "entree", "suggestion"])
def test_touche_en_pleine_composition_valide_le_mot(touche):
    """Un clavier de téléphone qui envoie l'espace (``insertText``) ou Entrée (``insertLineBreak``) pendant la
    composition du mot, sans ``compositionend`` avant : la fenêtre de Qt reçoit un ``compositionend`` juste avant, où
    Qt-WASM valide sa pré-édition (sans lui, le mot souligné disparaissait à l'espace : téléphone d'un élève, 24/11/2026),
    puis l'espace en ``input`` sans sa plage, ou Entrée en touche."""
    from qtpy6.web import _VALIDER_LA_COMPOSITION
    from qtpy6.web.sonde import Blink

    navigateur = Blink("about:blank", 400, 300)
    try:
        navigateur.execute_script(f"""
            const fenetre = document.createElement("div"), el = document.createElement("input");
            fenetre.className = "qt-window";  // Qt-WASM écoute sur sa fenêtre (qwasmwindow.cpp), parente du champ caché
            el.className = "qt-window-input-element";
            fenetre.append(el);
            document.body.append(fenetre);
            window.journal = [];
            for (const t of ["compositionend", "beforeinput", "input", "keydown", "keyup"])  // à la remontée, comme Qt
              fenetre.addEventListener(t, e => journal.push(e.type + (e.inputType ? ":" + e.inputType : "") + "="
                                                            + (e.key && !e.isComposing ? e.key : e.data)));
            new Function({json.dumps(_VALIDER_LA_COMPOSITION)})();
            el.focus();""")
        for i in range(1, 8):
            navigateur.cdp("Input.dispatchKeyEvent", type="rawKeyDown", key="Unidentified", windowsVirtualKeyCode=229)
            navigateur.cdp("Input.imeSetComposition", text="bonjour"[:i], selectionStart=i, selectionEnd=i)
        if touche == "suggestion":  # le texte remplace le mot par la plage du beforeinput, que Qt doit recevoir
            navigateur.execute_script("""const el = document.activeElement;
                el.dispatchEvent(new InputEvent("beforeinput", {inputType: "insertText", data: "bonjour ", bubbles: true}));""")
        elif touche == "espace":
            navigateur.cdp("Input.dispatchKeyEvent", type="keyDown", key=" ", code="Space", text=" ", windowsVirtualKeyCode=32)
        else:
            navigateur.cdp("Input.dispatchKeyEvent", type="rawKeyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
            navigateur.cdp("Input.dispatchKeyEvent", type="char", key="Enter", text="\r")
        journal = navigateur.execute_script("return journal")
    finally:
        navigateur.quit()
    # le beforeinput n'atteint pas Qt : sa plage, le mot entier, aurait remplacé le mot validé par l'espace
    attendu = {"espace": ["compositionend=bonjour", "input:insertText= "],
               "entree": ["compositionend=bonjour", "keydown=Enter", "keyup=Enter"],
               "suggestion": ["beforeinput:insertText=bonjour "]}[touche]
    assert journal[-len(attendu):] == attendu, journal


def test_rejet_d_une_promesse_par_une_valeur_qui_n_est_pas_une_erreur():
    """[L-80] SmartTeacher : ``_pyodide._future_helper.set_exception(fut, "…")`` levait « invalid exception object » et
    l'``await`` restait suspendu pour toujours ; il lève désormais un ``RejetJs`` qui nomme la valeur."""
    import asyncio
    import types

    from qtpy6 import web

    aide = types.SimpleNamespace(set_exception=lambda fut, val: fut.set_exception(val))
    web._rejets_tolerants(aide)
    web._rejets_tolerants(aide)  # une fois suffit : pas d'enveloppe sur l'enveloppe

    async def attendre():
        fut = asyncio.get_running_loop().create_future()
        aide.set_exception(fut, "invalid exception object")
        return await fut

    with pytest.raises(web.RejetJs, match="str 'invalid exception object'"):
        asyncio.run(attendre())
    erreur = ValueError("vraie")
    fut = asyncio.new_event_loop().create_future()
    aide.set_exception(fut, erreur)
    assert fut.exception() is erreur


def test_fonction_js_appelee_sans_attendre_son_retour_ne_laisse_pas_de_coroutine(monkeypatch):
    """SmartTeacher (W1487, journal du 10/12/2026) : ``pont_qt.signaler`` appelle le service « etat » de la page sans
    attendre sa promesse ; ``_en_python`` la rendait dans une coroutine jamais lancée, d'où « coroutine … attendu was
    never awaited » au journal de l'élève à chaque ouverture. Comme la promesse, qui court déjà, le retour se planifie
    tout de suite ; l'attendre rend toujours la valeur convertie."""
    import asyncio
    import gc
    import sys
    import types
    import warnings

    from qtpy6 import web

    class JsProxy:
        typeof = "function"

        def __init__(self, retour):
            self.retour = retour

        def __call__(self, *args):
            return self.retour()

    monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide"))
    monkeypatch.setitem(sys.modules, "pyodide.ffi", types.SimpleNamespace(JsProxy=JsProxy, jsnull=object()))

    async def scenario():
        promesse = asyncio.get_running_loop().create_future()
        promesse.set_result(41)
        service = web._en_python(JsProxy(lambda: promesse))
        service("lancé sans attendre")
        await asyncio.sleep(0)
        gc.collect()
        return await service("attendu")

    with warnings.catch_warnings(record=True) as vus:
        warnings.simplefilter("always")
        assert asyncio.run(scenario()) == 41
        gc.collect()
    assert not [w for w in vus if "never awaited" in str(w.message)], [str(w.message) for w in vus]


def test_rejet_par_une_non_erreur_ecrit_au_journal_meme_sous_un_except_muet(capsys):
    """[L-80] SmartTeacher (W1179) : depuis W1098, le rejet ne passe plus par « unhandledrejection » ; un ``except`` muet
    de l'application l'effaçait du journal. Il s'écrit au moment du rejet, avec l'``await`` qui l'attendait."""
    import asyncio
    import types

    from qtpy6 import web

    aide = types.SimpleNamespace(set_exception=lambda fut, val: fut.set_exception(val))
    web._rejets_tolerants(aide)

    async def promesse_de_la_page(fut):
        return await fut

    async def enregistrer_a_la_sortie(fut):
        try:
            await promesse_de_la_page(fut)
        except Exception:  # noqa: BLE001, S110 - l'except muet d'une application
            pass
        return "fini"

    async def scenario():
        fut = asyncio.get_running_loop().create_future()
        tache = asyncio.ensure_future(enregistrer_a_la_sortie(fut))
        await asyncio.sleep(0)  # la tâche est suspendue sur fut, comme un await de promesse JS
        aide.set_exception(fut, None)  # le rappel « rejeté » de Pyodide, appelé par la page
        return await tache

    assert asyncio.run(scenario()) == "fini"
    sortie = capsys.readouterr().out
    assert "promesse rejetée par une valeur qui n'est pas une erreur : NoneType None" in sortie
    assert "attendue par test_web.py:" in sortie
    assert "enregistrer_a_la_sortie → test_web.py:" in sortie and sortie.rstrip().endswith("promesse_de_la_page")

    # le diagnostic qui lève ne bloque jamais le rejet : l'await se réveille quand même
    casse = types.SimpleNamespace(get_loop=lambda: (_ for _ in ()).throw(RuntimeError("boucle")))
    assert web._qui_attend(casse) == "aucune tâche (Future attendu hors d'une tâche)"
    origine = web._qui_attend
    web._qui_attend = lambda fut: 1 / 0
    try:
        assert asyncio.run(scenario()) == "fini"
    finally:
        web._qui_attend = origine
    assert "attendue par inconnue (ZeroDivisionError)" in capsys.readouterr().out


def test_garde_unique_posee_et_retiree_des_milliers_de_fois():
    # [L-77] (27/11/2026, « memory access out of bounds » dans garder ← _plus_tard) et [L-6] (16/11) : seul code commun
    # aux deux piles, une Garde (QObject) créée et détruite à chaque attente, des milliers de fois. Une seule Garde
    # désormais, posée et retirée ; elle retient les destructions différées posée, plus du tout retirée.
    sortie = simule("""
        from qtpy6.QtCore import QObject
        app = QApplication.instance()
        poses = []
        installer = app.installEventFilter
        app.installEventFilter = lambda f: (poses.append(f), installer(f))
        for _ in range(5000):
            bloquant._garde(True)
            bloquant._garde(False)
        print("gardes", len({id(f) for f in poses}), len(poses))
        bloquant._garde(True)
        a = QObject()
        a.destroyed.connect(lambda: print("a détruit"))
        a.deleteLater()
        tourner()
        print("retenu")
        bloquant._garde(False)
        tourner()
        b = QObject()
        b.destroyed.connect(lambda: print("b détruit"))
        b.deleteLater()
        tourner()
        print("fin")
    """)
    assert sortie.splitlines() == ["gardes 1 5000", "retenu", "a détruit", "b détruit", "fin"]


def test_boite_de_fichiers_qt_seulement_avec_des_lecteurs():
    """[CAD-7] condition 4, côté page : sans lecteurs, QFileDialog garde la doublure de la page (sélecteur du navigateur) ;
    une fois les lecteurs posés (``boite_fichiers.installer``, que seul ``application(lecteurs=…)`` appelle), la boîte
    dessinée par Qt la remplace, posée après elle."""
    sortie = en_navigateur("""
        from qtpy6.QtWidgets import QFileDialog
        from qtpy6 import boite_fichiers
        avant = {QFileDialog.getOpenFileName.__module__, QFileDialog.getSaveFileName.__module__}
        boite_fichiers.installer()
        apres = {QFileDialog.getOpenFileName.__module__, QFileDialog.getExistingDirectory.__module__}
        print(sorted(avant), sorted(apres))
    """)
    assert sortie == "['qtpy6.web.bloquant'] ['qtpy6.boite_fichiers']"


def test_exec_dans_une_methode_virtuelle_attend_par_la_boucle_de_qt():
    """Piste 2b de [CAD-1] (W1725) : quand Python ne peut pas suspendre (méthode virtuelle appelée par Qt, entrée hors
    pompe) mais que Qt le peut (``qtpy6Suspension.qt_peut`` de qtpy6web.js, seul juge), ``QDialog.exec``, ``QMenu.exec``
    et ``QEventLoop.exec`` attendent par la boucle native de Qt (``_par_qt``) et rendent leur vrai résultat ; la doublure
    rendait aussitôt. Si ni l'un ni l'autre ne peut, le repli reste celui d'avant : retour immédiat, ``_par_qt`` jamais
    appelée. Ici l'aiguillage seul (le navigateur simulé n'a pas de boucle de rappels) ; la boucle native elle-même :
    ``essais/exec_virtuelle``, Firefox et Chromium."""
    sortie = en_navigateur("""
        from qtpy6 import QtCore, QtWidgets
        from qtpy6.web import bloquant
        app = QtWidgets.QApplication([])
        bloquant._peut_suspendre = lambda: False
        appels, declencher = [], []
        def par_qt(brancher):  # la boucle native, sans boucle : l'évènement attendu arrive pendant l'attente
            appels.append(1)
            fin = []
            def resoudre(valeur=None):
                fin.append(valeur)
            brancher(resoudre)
            declencher.pop()()
            return fin[0] if fin else None
        bloquant._par_qt = par_qt
        for qt_peut in (True, False):
            bloquant._qt_peut_suspendre = lambda: qt_peut
            d, boucle = QtWidgets.QDialog(), QtCore.QEventLoop()
            avant = len(appels)
            declencher[:] = [lambda: d.done(7)]
            r_d = d.exec()
            declencher[:] = [lambda: boucle.exit(3)]
            r_b = boucle.exec()
            print(qt_peut, r_d, r_b, len(appels) - avant)
    """)
    lignes = sortie.splitlines()
    assert lignes[-2] == "True 7 3 2", sortie  # attendu par Qt, vrai résultat
    assert lignes[-1].startswith("False ") and lignes[-1].endswith(" 0") and " 7 " not in lignes[-1], sortie  # repli


def test_exec_refuse_dans_la_boucle_de_qt_rend_la_main():
    """Piste (b) de [CAD-1] (W1725) : Qt refuse de suspendre la boucle de ``_par_qt`` alors que ``qt_peut`` avait dit oui
    (SuspendError de W929, une frame JavaScript au milieu, vu sur Safari seul) : ``refuser`` (qtpy6web.js) appelle la
    sortie que ``_par_qt`` a empilée dans ``qtpy6Suspension.boucles`` ; la boucle s'arrête et l'appel rend le repli d'avant
    (0 pour un dialogue, qui reste affiché). Sans cette sortie, la boucle tournait sans fin (page figée) : la garde de 10 s
    le dit. Deux boucles imbriquées, seule l'intérieure refusée : l'extérieure attend toujours son vrai résultat."""
    sortie = en_navigateur("""
        import os, threading, types
        threading.Timer(10, lambda: (print("FIGÉ", flush=True), os._exit(0))).start()
        from qtpy6 import QtCore, QtWidgets
        from qtpy6.web import bloquant
        app = QtWidgets.QApplication([])
        bloquant._peut_suspendre, bloquant._qt_peut_suspendre = (lambda: False), (lambda: True)

        class Pile(list):
            push = list.append
        class Proxy:
            def __init__(self, f): self.f = f
            def __call__(self): self.f()
            def destroy(self): pass
        pile = Pile()
        sys.modules["js"] = types.SimpleNamespace(qtpy6Suspension=types.SimpleNamespace(boucles=pile))
        sys.modules["pyodide"], sys.modules["pyodide.ffi"] = types.ModuleType("pyodide"), types.SimpleNamespace(create_proxy=Proxy)

        class Qt(QtCore.QObject):  # timerEvent : une méthode virtuelle que Qt appelle de sa boucle native (postEvent d'un
            def __init__(self): super().__init__(); self.faire = {}  # type User et QTimer passent par la page, absente ici
            def timerEvent(self, e):
                self.killTimer(e.timerId())
                self.faire.pop(e.timerId())()
        q = Qt()
        poster = lambda f: q.faire.__setitem__(q.startTimer(20), f)
        refuser = lambda: pile[-1]() if pile else None  # ce que fait qtpy6web.js après un SuspendError

        d = QtWidgets.QDialog()
        poster(refuser)
        print("seul", d.exec(), d.isVisible(), len(pile), flush=True)
        d.done(0)

        d1, d2, r2 = QtWidgets.QDialog(), QtWidgets.QDialog(), []
        def interieure():
            poster(refuser)
            r2.append(d2.exec())
            poster(lambda: d1.done(7))
        poster(interieure)
        print("imbriquées", d1.exec(), r2, len(pile), flush=True)
        os._exit(0)
    """)
    assert "FIGÉ" not in sortie, sortie
    assert "seul 0 True 0" in sortie, sortie
    assert "imbriquées 7 [0] 0" in sortie, sortie
