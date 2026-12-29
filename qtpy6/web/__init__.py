"""Une application qtpy6 (PyQt6) dans le navigateur, sous Pyodide-Qt : le code de l'application ne change pas, il
s'exécute en WebAssembly dans un élément de la page. Ce que Qt-WASM n'a pas et qui a un nom Qt est doublé là où qtpy6
charge ce nom, sans rien à importer d'ici :

    QWidget.windowTitle              le titre de l'onglet, celui de la fenêtre active (``_titre_de_la_page``)
    QSettings().value("qtpy6/boite_noire_precedente")   la boîte noire de la visite précédente (``boite_noire``)
    QtCore.QProcess                  un Web Worker Pyodide sous sa surface (``travailleur.ProcessusWeb``)
    QtGui.QFontDatabase.systemFont(FixedFont)   la première police à chasse fixe que l'application a chargée
    QtCore.QThread, QThreadPool, QMutex…      des fils coopératifs (``fils``)
    subprocess.run (posé par QtCore)           un script Python dans ce même worker, attendu par JSPI (``sous_processus``)
    exec() et boîtes statiques de QtWidgets    suspendus par JSPI jusqu'à leur fin (``bloquant``)
    QtPdf.QPdfDocument, QtPdfWidgets.QPdfView  pdf.js dans un <div> de la page calé sur le widget (``pdf``)
    QGuiApplication.applicationState(Changed)  la page visible, sans le focus, cachée, quittée (``_etat_de_la_page``)
    QCoreApplication.aboutToQuit     la page quittée pour de bon (``pagehide`` hors cache de pages)
    QGuiApplication.sessionId(), isSessionRestored()   l'onglet est la session, un rechargement un programme relancé
    QStandardPaths.RuntimeLocation   le dossier d'exécution, gardé le temps de l'onglet (``_session_de_l_onglet``)
    QWidget.closeEvent               l'onglet qu'on ferme : refusé (``ignore()``), le navigateur demande de confirmer
    QCoreApplication.arguments()     les paramètres de l'adresse en options (``?essai=3`` : ``--essai=3``)
    QProcess.startDetached(l'application, options)   la page rouverte à l'adresse de ces options (une relance)
    QtNetwork.QNetworkInformation    la joignabilité de ``navigator.onLine`` et ses changements (``reseau_web``)

Le reste, qui n'a pas d'équivalent Qt, est dans ce paquet :

    navigateur()                     True sous Pyodide (``sys.platform == "emscripten"``) : l'interrupteur de tout le reste
    application(polices, defaut, persistant)   la QApplication, créée au besoin ; hors écran sans session graphique ; les
                                     polices livrées avec l'application dans le navigateur, qui n'en a aucune ; le dossier
                                     des fichiers de l'utilisateur, qui survit d'un lancement à l'autre (disque en natif,
                                     IndexedDB dans le navigateur) ; le ramasse-miettes entre deux événements
    tactile                          détecter un écran au doigt, grossir les cibles, faire défiler au doigt
    dispositions                     des dispositions qui se replient quand la place manque (Disposition, Rangee)
    defilement                       ZoneDefilante : une QScrollArea qui, dans le navigateur, ne repeint que la bande qui entre
    travailleur                      le Web Worker Pyodide piloté depuis Qt (Travailleur, ProcessusWeb, configurer)
    page_python(objet_js)            un objet JS de la page vu en Python : None, bytes, SimpleNamespace, coroutines
    importer(nom, signaler)          importe un module en rendant la main à la page entre deux modules (l'avancement)
    lancer(script, args, pret)       exécute un script écrit pour le bureau, ``sys.exit(app.exec())`` compris
    lanceur                          un .py ou un .zip quelconque, dont il trouve le point d'entrée (la page du site)
    bloquant                         exec() des boîtes, menus, boucles et de l'application, et les boîtes statiques
    fils                             QThread, QThreadPool, verrous : des fils coopératifs sur le fil unique de la page
    stockage                         localStorage, un dossier rangé dans IndexedDB, téléchargement d'un fichier
    requete                          une requête HTTP qu'une coroutine attend (demander), une coroutine sur la boucle de Qt (executer)
    assembler                        l'archive que la page dépaquette : fichiers, paquets, distributions, polices
    construire                       ``python -m qtpy6.web.construire app.py site/`` : la page, l'archive, le chargeur
    sonde                            ``python -m qtpy6.web.sonde`` : la page dans Firefox sans interface, journal et capture

Côté page, ``js/qtpy6web.js`` charge Pyodide-Qt et l'archive de l'application (``preparer``), ``js/travailleur.js`` est le
Worker, ``js/gabarit.html`` la page minimale. Rien ici n'importe ``js`` au niveau du module, ni Qt : le paquet s'importe
tel quel en natif, où tout est inerte, et ``QtCore`` l'importe en cours de chargement pour y prendre ``QProcess``."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from qtpy6.QtGui import QFont
    from qtpy6.QtWidgets import QApplication

_APP = None


def navigateur():
    """Le code tourne dans le navigateur (Pyodide). Une fonction, pas une constante : un test peut forcer ``sys.platform``."""
    return sys.platform == "emscripten"


def recharger() -> None:
    """L'onglet rechargé : l'application relancée à la même adresse (rien ne revient de cet appel) ; sa session
    (``QGuiApplication.isSessionRestored()``, ``QStandardPaths.RuntimeLocation``) survit (``_session_de_l_onglet``)."""
    import js  # noqa: PLC0415 - voir la docstring du module

    js.location.reload()


def options_de_la_page() -> list[str]:
    """Les paramètres de l'adresse de la page en options de ligne de commande : ``?essai=3&plein`` donne
    ``["--essai=3", "--plein"]``, que ``QCoreApplication.arguments()`` (ou un ``QCommandLineParser``) rend comme sur un
    bureau lancé par ``programme --essai=3 --plein``. Réciproque : ``page_des_options``."""
    from urllib.parse import parse_qsl  # noqa: PLC0415

    import js  # noqa: PLC0415

    paires = parse_qsl(str(js.location.search).lstrip("?"), keep_blank_values=True)
    return [f"--{k}={v}" if v else f"--{k}" for k, v in paires]


def page_des_options(arguments) -> str:
    """La recherche d'adresse (``?essai=3&plein``) des options ``--essai=3 --plein`` de ``arguments`` ; le reste (le
    script, des fichiers) est déjà la page et s'ignore. Réciproque de ``options_de_la_page``."""
    from urllib.parse import urlencode  # noqa: PLC0415

    paires = [tuple(a[2:].split("=", 1)) if "=" in a else (a[2:], "") for a in map(str, arguments) if a.startswith("--")]
    return "?" + urlencode(paires) if paires else ""


def application(polices: str | os.PathLike[str] | None = None, defaut: QFont | tuple | None = None,
                persistant: str | os.PathLike[str] | None = None, disque: bool = False, nuage: Any = None,
                lecteurs: Any = None) -> QApplication:
    """La QApplication du processus, créée au besoin et rendue ; une QApplication créée ailleurs (la SpyderApplication de
    Spyder) est préparée de même, une seule fois. Hors session graphique (ni DISPLAY ni WAYLAND_DISPLAY),
    ``QT_QPA_PLATFORM`` passe à ``offscreen`` : les tests et les exports tournent sans écran. Dans le navigateur, Qt n'a
    AUCUNE police système : les fichiers ``.ttf``/``.otf`` du dossier ``polices`` y sont chargés (la première à chasse
    fixe devient ``systemFont(FixedFont)``), et ``defaut`` (un QFont, ou ``("Noto Sans", 9)``) devient la police de
    l'interface. En natif, ni l'un ni l'autre ne s'appliquent : le système a les siennes. ``persistant`` est le dossier
    des fichiers de l'utilisateur, qui survit d'un lancement à l'autre : en natif un dossier du disque, créé au besoin ;
    dans le navigateur le même chemin, rangé dans IndexedDB (``stockage.monter``), d'où reviennent les fichiers de la
    visite précédente et où le navigateur recopie seul chaque écriture. L'application y lit et y écrit des fichiers
    ordinaires, sans savoir où elle tourne ; le montage suspend le temps de la restauration, donc depuis le script ou
    un slot. Avec ``disque``, l'utilisateur d'un navigateur qui le permet (Chrome, Edge) peut choisir à la place un dossier
    réel de son disque, retrouvé d'une séance à l'autre (``stockage.monter``) ; sans effet en natif, ni sous Firefox.
    Dans le navigateur, ce dossier devient aussi la maison de l'utilisateur (``_maison``) : les emplacements standard de
    Qt, ses réglages et sa corbeille y survivent au rechargement, comme sur le disque d'un bureau.
    ``nuage`` (un support de ``qtpy6.miroir``, ``SupportDropbox`` par exemple) tient en plus ce dossier en miroir du
    nuage, en natif comme dans le navigateur (``_miroir``) : ce que l'application y écrit, renomme ou supprime part, ce
    que les autres appareils y mettent arrive, sans qu'elle le sache ; rien ne se perd (``qtpy6/miroir/README.md``).
    Partout, le ramasse-miettes ne passe plus qu'entre deux événements (``_ramasser``)."""
    from qtpy6.QtGui import QFont, QFontDatabase  # noqa: PLC0415 - voir la docstring du module
    from qtpy6.QtWidgets import QApplication  # noqa: PLC0415

    from . import stockage  # noqa: PLC0415

    global _APP
    app, neuve = QApplication.instance(), False
    if app is None:
        if not navigateur() and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication(sys.argv[:1] + (options_de_la_page() if navigateur() else []))
    if _APP is not app:
        # Préparée une fois, qu'elle vienne d'ici ou de l'application (Spyder crée sa SpyderApplication, jalon 7).
        _APP, neuve = app, True  # gardée : sous PyQt6, une
        # QApplication dont la dernière référence Python disparaît est détruite, et toutes ses fenêtres avec elle
        _ramasser(app)
        if navigateur():
            _exceptions_tolerantes()
            for police in sorted(Path(polices).glob("*.[to]tf")) if polices else ():
                QFontDatabase.addApplicationFont(str(police))
            if defaut is not None:
                app.setFont(defaut if isinstance(defaut, QFont) else QFont(*defaut))
            _coller()
            _garder_le_focus()
            _valider_la_composition()
            _suivre_le_texte_de_qt()
            _dessiner_aussitot()
            _plein_ecran(app)
            _etat_de_la_page(app)
            _session_de_l_onglet()
            from qtpy6 import boite_noire  # noqa: PLC0415

            boite_noire.demarrer(app)  # le battement de la boucle de Qt dans la boîte noire de la page
            _titre_de_la_page(app)
    if persistant is not None and str(persistant) not in stockage._montes:
        if navigateur():
            stockage.monter(persistant, disque)
        else:
            os.makedirs(persistant, exist_ok=True)
    if persistant is not None and navigateur():
        _maison(persistant)
    if nuage is not None:
        if persistant is None:
            raise ValueError("application(nuage=…) : le dossier persistant est le cache du nuage")
        _miroir(app, persistant, nuage)
    if lecteurs:
        if persistant is None:
            raise ValueError("application(lecteurs=…) : les caches des lecteurs vont dans le dossier persistant")
        _lecteurs(app, persistant, lecteurs)
    if neuve and navigateur():
        from qtpy6 import boite_noire  # noqa: PLC0415

        boite_noire.poser_precedente(app)  # la visite précédente, dans QSettings, une fois son dossier en place (_maison)
    return QApplication.instance()


def _titre_de_la_page(app):
    """Le titre de l'onglet suit celui de la fenêtre active (``windowTitle``), comme la barre des tâches d'un bureau : la
    fenêtre qui prend le focus (``focusWindowChanged``) le pose, son titre changé ensuite aussi. Un menu, une infobulle, une
    fenêtre sans titre le laissent tel quel (W1284, 08/12/2026 : SmartTeacher écrivait ``document.title`` lui-même)."""
    import js  # noqa: PLC0415 - voir la docstring du module
    from qtpy6.QtCore import Qt  # noqa: PLC0415

    suivie = []
    types = (Qt.WindowType.Window, Qt.WindowType.Dialog)

    def poser(titre):
        if titre:
            js.document.title = titre

    def focus(fenetre):
        if fenetre is None or fenetre.type() not in types:
            return
        if suivie:
            try:
                suivie[0].windowTitleChanged.disconnect(poser)
            except (TypeError, RuntimeError):  # déjà détruite
                pass
        suivie[:] = [fenetre]
        fenetre.windowTitleChanged.connect(poser)
        poser(fenetre.title())
    app.focusWindowChanged.connect(focus)
    focus(app.focusWindow())


MIROIRS: dict[str, Any] = {}  # dossier persistant -> son qtpy6.miroir.qt.Miroir


def _lecteurs(app: QApplication, dossier: str | os.PathLike[str], lecteurs: Any) -> None:
    """Les nuages de la boîte de fichiers (``[(nom, support), …]``), une fois : la boîte dessinée par Qt remplace alors
    celle du système (``QFileDialog.getOpenFileName`` et les trois autres), au bureau comme dans la page. Un fichier
    enregistré dans un nuage qui n'est pas parti se VOIT : à la fermeture (passe de cinq secondes au plus, puis un
    message), et au lancement suivant, où son envoi reprend (la file est au journal du cache)."""
    from qtpy6 import boite_fichiers  # noqa: PLC0415
    from qtpy6.QtCore import QTimer  # noqa: PLC0415

    if boite_fichiers.LECTEURS:
        return
    for nom, support in lecteurs:
        boite_fichiers.LECTEURS.append(boite_fichiers.Lecteur(
            nom, support, os.path.join(dossier, boite_fichiers.CACHES, nom), parent=app))
    boite_fichiers.installer()
    QTimer.singleShot(0, lambda: boite_fichiers.signaler_en_attente("au lancement"))
    if navigateur():
        return

    def derniere_passe() -> None:
        from qtpy6.QtCore import QDeadlineTimer, QEventLoop  # noqa: PLC0415

        for lecteur in boite_fichiers.LECTEURS:
            lecteur.miroir.lancer()
        fin = QDeadlineTimer(5000)
        while any(lt.miroir.occupe() for lt in boite_fichiers.LECTEURS) and not fin.hasExpired():
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
        boite_fichiers.signaler_en_attente("à la fermeture")

    app.aboutToQuit.connect(derniere_passe)


def _miroir(app: QApplication, dossier: str | os.PathLike[str], nuage: Any) -> None:
    """Le dossier ``dossier`` en miroir de ``nuage``, une fois. Il se lance une fois le dossier restauré (``monter``). En
    natif, une passe part à la fermeture (``aboutToQuit``), attendue cinq secondes au plus : ce qui n'est pas parti attend
    le lancement suivant, au journal du miroir ; le miroir n'est pas arrêté, parce que ``aboutToQuit`` vient aussi de
    chaque ``requete.executer`` (``QtAsyncio.run``) sans que l'application se ferme. Dans le navigateur, rien ne peut attendre la fermeture de l'onglet : ce
    qui y était écrit est dans IndexedDB et part à la visite suivante."""
    from qtpy6.miroir.qt import Miroir  # noqa: PLC0415

    if str(dossier) in MIROIRS:
        return
    miroir = MIROIRS[str(dossier)] = Miroir(dossier, nuage, parent=app)
    if navigateur():
        return

    def derniere_passe() -> None:
        from qtpy6.QtCore import QDeadlineTimer, QEventLoop  # noqa: PLC0415

        miroir.lancer()
        fin = QDeadlineTimer(5000)
        while miroir.occupe() and not fin.hasExpired():
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)

    app.aboutToQuit.connect(derniere_passe)


def _maison(dossier: str | os.PathLike[str]) -> None:
    """Dans le navigateur, le dossier persistant devient la maison de l'utilisateur (``HOME``) : Qt en tire ses
    emplacements standard (``QStandardPaths`` : documents, données, réglages, état… ; la corbeille, ``QSettings`` au
    format Ini), Python ``~`` et ``Path.home()``. Ce qui survit à un redémarrage sur un bureau survit ainsi au
    rechargement de la page, sans rien changer à l'application ; la maison de Pyodide (/home/pyodide) est en mémoire,
    perdue à chaque rechargement. Mais le dossier persistant est relu EN ENTIER en mémoire à chaque visite
    (``stockage.monter``) : rien de jetable ne doit y tomber par défaut. Les caches restent donc dans la maison volatile,
    sauf si l'application a déjà choisi leur place : ``XDG_CACHE_HOME`` (fontconfig, pip, jedi, parso…), ``MPLCONFIGDIR``
    (hors Linux, matplotlib range son cache de polices dans ``~/.matplotlib`` ; son ``matplotlibrc`` éventuel suit, à
    poser par l'application si elle veut le garder), et le bytecode (``sys.pycache_prefix``, sinon un script rangé dans le
    dossier persistant puis importé y laisserait son ``__pycache__``). Le temporaire et le dossier d'exécution ne dépendent
    pas de ``HOME``. Sans dossier persistant, rien ne change : rien ne peut survivre, et monter un dossier de son propre
    chef demanderait au navigateur un stockage que l'application n'a pas réclamé."""
    cache = os.environ.setdefault("XDG_CACHE_HOME", os.path.join(os.path.expanduser("~"), ".cache"))
    os.environ.setdefault("MPLCONFIGDIR", os.path.join(cache, "matplotlib"))
    if sys.pycache_prefix is None:  # PYTHONPYCACHEPREFIX ou -X pycache_prefix l'auraient posé au démarrage
        sys.pycache_prefix = os.path.join(cache, "pycache")
    os.environ["HOME"] = os.path.abspath(dossier)


def _ramasser(app):
    """Le ramasse-miettes de Python ne passe plus n'importe quand, mais entre deux événements de Qt. Livré à lui-même,
    il se déclenche au hasard d'une allocation, parfois au milieu d'un appel de Qt : s'il libère alors un cycle qui tient
    un widget sans parent (un enfant qui garde son widget, une lambda branchée sur un signal), le widget est
    détruit sous les pieds de Qt, qui plante (segmentation fault, mesuré sur les tests de SmartTeacher le 01/10/2026).
    Ici, une minuterie regarde toutes les demi-secondes les compteurs du ramasse-miettes, et ramasse la génération qu'il
    aurait ramassée lui-même : le même travail, à un moment où aucun appel de Qt n'est en cours."""
    import gc  # noqa: PLC0415

    from qtpy6.QtCore import QTimer  # noqa: PLC0415

    gc.disable()
    minuterie = QTimer(app)
    minuterie.timeout.connect(ramasser)
    minuterie.start(500)


def ramasser() -> None:
    """Ramasse ce que le ramasse-miettes aurait ramassé de lui-même depuis son dernier passage (la génération que ses
    compteurs désignent ; rien s'ils sont sous le seuil). La minuterie de ``_ramasser`` l'appelle entre deux événements ;
    une boucle de LOT, qui enchaîne les éléments sans rendre la main à Qt, doit l'appeler elle-même entre deux éléments,
    hors de tout appel de Qt : sans boucle d'événements, la minuterie ne passe jamais, et chaque cycle reste en mémoire
    (``exporter_eleve.py --deposes-en-retard`` de SmartTeacher : 13,8 Go sur 1206 sujets, les déploiements du 23 et du
    24/12/2026 morts dans cette étape ; 0,7 Go stable avec un appel par sujet, W1685). Le ramasse-miettes automatique
    n'est pas rendu aux scripts : un appel de Qt qui rappelle Python (slot synchrone, méthode surchargée) peut s'y
    trouver sous la pile, et c'est le plantage que ``_ramasser`` évite. Sans effet si le ramasse-miettes est actif."""
    import gc  # noqa: PLC0415

    if gc.isenabled():
        return
    seuils = gc.get_threshold()
    n0, n1, n2 = gc.get_count()
    if n0 > seuils[0]:
        gc.collect(2 if n2 > seuils[2] else 1 if n1 > seuils[1] else 0)


def _plein_ecran(app):
    """Une fenêtre de premier plan qui occupe la page n'a ni cadre, ni titre, ni boutons. Une fenêtre Qt-WASM ordinaire
    est dessinée par Qt DANS le canevas, avec une barre de titre qui permet de la réduire ou de la déplacer dans la page
    (SmartPythonEditor dans Chromium, 12/10/2026 : « il faut qu'il utilise toute la page du navigateur sans cadre ni
    titre ni boutons de fenêtre »). Le sens est celui que l'application donne déjà sur un bureau (W1284, 08/12/2026) :
      - ``showMaximized`` : la fenêtre occupe la page, sans cadre (maximisée sans cadre remplit tout le canevas, comme
        plein écran : Firefox et Chromium, 08/12/2026) ;
      - ``showFullScreen`` : de plus, le plein écran du NAVIGATEUR (barres d'onglets, d'adresse et d'outils masquées,
        « un bouton pour passer le navigateur en plein ecran », 12/10/2026) et, dans Chrome et Edge, le clavier
        (``navigator.keyboard.lock`` : Échap ne fait plus sortir qu'appuyée longuement). La fenêtre ne devient plein écran
        (``isFullScreen()``, ``WindowStateChange``) qu'une fois le navigateur passé en plein écran ; il ne l'accorde que
        pendant un geste de l'utilisateur (clic, touche) : demandé hors geste, il refuse sans bruit, et la fenêtre reste
        maximisée, sans avoir jamais été plein écran ;
      - ``show`` : ce que Qt-WASM en fait, une fenêtre de premier plan qui couvre la page (il la met d'office en plein
        écran ; ici maximisée sans cadre, même géométrie, état vrai : essais/pile_fenetres, 08/12/2026) ; un dialogue
        garde sa taille et son cadre ;
      - ``showNormal`` : une fenêtre à sa taille, avec son cadre, flottante dans la page (volets détachés de Spyder,
        fenêtres d'outils) ; celle qui sort ainsi du plein écran ou de la page retrouve son cadre. Limite : les doublures
        sont celles de ``QWidget.show*`` ; ``setVisible(True)`` n'y passe pas (TODO « Supprimer les doublures web », 4) ;
      - une sortie par le navigateur (Échap, F11, une autre application devant) rend maximisées, par UN
        ``WindowStateChange`` chacune, les fenêtres qui étaient plein écran, comme un gestionnaire de fenêtres.
    Chaque sens ne fait rien si l'autre côté est déjà dans l'état voulu : pas de boucle. Une fenêtre ne reste jamais
    plein écran pour Qt sans le navigateur (``setWindowState`` compris) : elle revient à maximisée.

    La fenêtre principale (la première QMainWindow sans parent montrée) occupe toujours la page, même montrée par ``show``
    ou ``showNormal``, et y est ramenée après ``setWindowState``, ``restoreGeometry`` ou ``restoreState`` (Spyder restaure
    sa géométrie) : sans cela une application faite pour le bureau s'ouvre dans un cadre au milieu de la page. Pour la
    trouver, un filtre d'événements de toute l'application, retiré dès qu'elle est trouvée (W577 : ce filtre coûtait un
    appel Python par événement, 40 463 au démarrage de SmartPythonEditor, 1,7 s profilées ; pendant un jeu Pyxel, chaque
    minuterie et chaque peinture) ; ensuite, un filtre sur les seules fenêtres qui occupent la page."""
    import weakref  # noqa: PLC0415

    import js  # noqa: PLC0415
    from pyodide.ffi import create_proxy  # noqa: PLC0415

    from qtpy6.QtCore import QEvent, QObject, Qt, QTimer  # noqa: PLC0415
    from qtpy6.QtWidgets import QWidget  # noqa: PLC0415

    page, principale = js.document, []
    pages, demandeuses = weakref.WeakSet(), weakref.WeakSet()  # les fenêtres qui occupent la page ; celles qui attendent
    sans_cadre = Qt.WindowType.FramelessWindowHint  # le plein écran du navigateur
    plein_ecran, maximisee = Qt.WindowState.WindowFullScreen, Qt.WindowState.WindowMaximized
    qt_montrer, qt_plein, qt_maximisee, qt_normale = (QWidget.show, QWidget.showFullScreen, QWidget.showMaximized,
                                                      QWidget.showNormal)
    rien = create_proxy(lambda _: None)

    def navigateur_plein():
        return bool(getattr(page, "fullscreenElement", None))  # null arrive en jsnull, faux comme None

    def clavier():
        return getattr(js.navigator, "keyboard", None)  # Chrome et Edge seuls

    def oublier(fenetre):
        pages.discard(fenetre)
        demandeuses.discard(fenetre)

    def occuper(fenetre):
        """La fenêtre occupe la page : sans cadre, suivie par le filtre. Faux pour un widget qui n'est pas une fenêtre."""
        if fenetre in pages:
            return True
        if not fenetre.isWindow():
            return False
        pages.add(fenetre)
        # une fenêtre détruite dont l'application garde l'enveloppe Python quitte la page : la parcourir lèverait
        # « already deleted » (SmartTeacher [L-124], lecteur détruit au retour à l'accueil, 11/12 et 16/12/2026)
        # une fenêtre lâchée par l'application meurt par son enveloppe : les références faibles tombent d'abord (les
        # ensembles faibles l'ont déjà oubliée), puis le destructeur C++ émet destroyed, où f() vaut None ([L-127])
        fenetre.destroyed.connect(lambda _=None, f=weakref.ref(fenetre): (g := f()) is None or oublier(g))
        fenetre.installEventFilter(filtre)
        if not fenetre.windowFlags() & sans_cadre:
            fenetre.setWindowFlag(sans_cadre, True)  # cache la fenêtre si elle était montrée : remontrée par l'appelant
            fenetre._qtpy6_cadre_ote = True
        return True

    def liberer(fenetre):
        """La fenêtre redevient flottante, avec son cadre si c'est ici qu'il a été ôté."""
        pages.discard(fenetre)
        fenetre.removeEventFilter(filtre)
        if getattr(fenetre, "_qtpy6_cadre_ote", False):
            fenetre._qtpy6_cadre_ote = False
            fenetre.setWindowFlag(sans_cadre, False)

    def est_principale(fenetre):
        return bool(principale) and fenetre is principale[0]

    def quitter_le_plein_ecran(fenetre):
        """Le navigateur quitte le plein écran si plus aucune autre fenêtre ne l'occupe ; le clavier est rendu."""
        demandeuses.discard(fenetre)
        autres = [f for f in pages if f is not fenetre and (f.isFullScreen() or f in demandeuses)]
        if navigateur_plein() and not autres:
            getattr(page.exitFullscreen(), "catch")(rien)  # le clavier rendu par fullscreenchange
        elif not autres and (k := clavier()) is not None:
            k.unlock()

    def show_full_screen(self):
        if not occuper(self):
            return qt_plein(self)
        if not self.isVisible() or not self.windowState() & (maximisee | plein_ecran):
            qt_maximisee(self)  # montrée tout de suite ; plein écran quand le navigateur l'accorde
        if not navigateur_plein():
            demandeuses.add(self)
            getattr(page.documentElement.requestFullscreen(), "catch")(rien)
        elif not self.isFullScreen():
            qt_plein(self)
        if (k := clavier()) is not None:
            getattr(k.lock(), "catch")(rien)
        return None

    def show_maximized(self):
        if not occuper(self):
            return qt_maximisee(self)
        if self.isFullScreen() or self in demandeuses:
            quitter_le_plein_ecran(self)
        if self.windowState() != maximisee or not self.isVisible():
            qt_maximisee(self)
        return None

    def show_normal(self):
        if est_principale(self):
            return show_maximized(self)
        if self in pages:
            if self.isFullScreen() or self in demandeuses:
                quitter_le_plein_ecran(self)
            liberer(self)
        return qt_normale(self)

    def show(self):
        if est_principale(self) and not self.isVisible():
            return show_maximized(self)
        # Qt-WASM montre d'office une fenêtre de premier plan (Qt.Window) en plein écran (mesuré : essais/pile_fenetres,
        # 08/12/2026) : elle couvre la page, mais isFullScreen() mentirait, le navigateur ne l'étant pas. Même page
        # couverte, état vrai : maximisée sans cadre, posés AVANT l'affichage (ôter le cadre d'une fenêtre affichée la
        # recrée, et Qt la laisse inactive : isActiveWindow faux, focusWidget None). Dialogue, outil, menu, infobulle :
        # à leur taille.
        if (self.windowType() == Qt.WindowType.Window and not self.isVisible() and self not in demandeuses
                and not self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized)
                and not navigateur_plein()):
            occuper(self)
            return qt_maximisee(self)
        return qt_montrer(self)

    QWidget.show, QWidget.showNormal = show, show_normal
    QWidget.showFullScreen, QWidget.showMaximized = show_full_screen, show_maximized

    def navigateur_change(_evenement):
        if navigateur_plein():
            for fenetre in list(demandeuses):
                if not fenetre.isFullScreen():
                    qt_plein(fenetre)
        else:
            if (k := clavier()) is not None:
                k.unlock()
            for fenetre in list(pages):
                if fenetre.isFullScreen():
                    qt_maximisee(fenetre)
        demandeuses.clear()

    page.addEventListener("fullscreenchange", create_proxy(navigateur_change))

    def remettre(fenetre):
        """Plein écran pour Qt sans le navigateur : maximisée ; la principale ni maximisée ni plein écran : maximisée."""
        etat = fenetre.windowState()
        if fenetre.isVisible() and fenetre in pages and (
                etat & plein_ecran and not navigateur_plein() or est_principale(fenetre) and not etat & (maximisee | plein_ecran)):
            qt_maximisee(fenetre)

    class PleinEcran(QObject):
        def eventFilter(self, objet, evenement):  # noqa: N802
            if evenement.type() not in (QEvent.Type.Show, QEvent.Type.WindowStateChange) or not objet.isWidgetType():
                return False
            if not principale and objet.inherits("QMainWindow") and objet.parent() is None:
                principale.append(objet)
                app.removeEventFilter(self)  # W577 : la principale trouvée, seules les fenêtres de la page comptent
                # hors de l'événement (le cadre ôté cache la fenêtre, remontrée aussitôt) ; déjà dans la page, elle garde
                # son état : la principale passée en plein écran entre-temps n'est pas remaximisée (SmartTeacher, W1284)
                QTimer.singleShot(0, lambda: remettre(objet) if objet in pages else (occuper(objet), qt_maximisee(objet)))
            elif objet in pages:
                QTimer.singleShot(0, lambda: remettre(objet))  # hors de l'événement en cours de traitement
            return False

    filtre = app._qtpy6_plein_ecran = PleinEcran(app)
    app.installEventFilter(filtre)


def _etat_de_la_page(app):
    """La vie de la page rendue par les signaux de Qt, que Qt-WASM n'émet pas : aucun rappel de visibilité n'est importé par
    ``pyodide.asm.wasm`` (mesuré le 08/12/2026), et ``exec()`` n'y rend jamais la main, donc ``aboutToQuit`` ne part pas
    (documentation Qt 6, « Qt for WebAssembly »). L'application écrit les mêmes lignes qu'en natif :
      - ``applicationStateChanged`` / ``applicationState()`` : ``ApplicationHidden`` quand la page est cachée (onglet changé,
        fenêtre réduite), ``ApplicationInactive`` visible sans le focus, ``ApplicationActive`` visible avec, et
        ``ApplicationSuspended`` quand la page part (``pagehide``) : sauver son état, elle peut être tuée sans autre avis ;
      - ``aboutToQuit`` quand la page part pour de bon (``pagehide`` hors cache de retour arrière) ;
      - ``closeEvent`` des fenêtres de premier plan visibles avant la fermeture de l'onglet (``beforeunload``) : une
        fenêtre qui l'ignore (``evenement.ignore()``, ou un filtre qui le refuse) fait demander au navigateur « Quitter la
        page ? », comme un éditeur refuse sa fermeture sur un bureau. Comme sur un bureau, ``QEvent.Close`` n'est qu'une
        demande : la fenêtre n'est fermée qu'acceptée et cachée (``QEvent.Hide``) ; ici elle ne se cache pas, la page part
        ou reste. Un filtre qui tenait ``Close`` pour la fermeture retirait la copie de SmartTeacher même quand l'élève
        reste (sonde ``quitter_annule``, W1284).
    de ``pagehide`` à ``pageshow``, les slots passent sur place (``bloquant._partante``) : reportés à la tâche suivante,
    ils ne passeraient jamais, ni ceux de ces signaux ni ceux qu'un écouteur de la page émet après. De même pendant les
    ``closeEvent`` de ``beforeunload`` : Chromium décharge la page sans rendre la main à la tâche suivante, et le signal
    qu'un ``closeEvent`` émet (SmartTeacher : ``enregistree`` du lecteur, qui range la copie) restait sans effet, la
    réponse perdue 15 fois sur 20 (sonde ``fermer_onglet`` de SmartTeacher sous QtWebEngine, W1284, 08/12/2026)."""
    import js  # noqa: PLC0415 - voir la docstring du module
    from pyodide.ffi import create_proxy  # noqa: PLC0415
    from qtpy6.QtCore import Qt  # noqa: PLC0415
    from qtpy6.QtGui import QCloseEvent, QGuiApplication  # noqa: PLC0415
    from qtpy6.QtWidgets import QApplication  # noqa: PLC0415

    from . import bloquant  # noqa: PLC0415

    etats = Qt.ApplicationState
    etat = [None]

    def lu():
        if js.document.hidden:
            return etats.ApplicationHidden
        return etats.ApplicationActive if js.document.hasFocus() else etats.ApplicationInactive

    def poser(nouveau):
        if nouveau != etat[0]:
            etat[0] = nouveau
            app.applicationStateChanged.emit(nouveau)

    def quittee(evenement):
        bloquant._partante = True  # avant tout slot : ceux de ce départ, puis ceux des écouteurs posés après qtpy6
        poser(etats.ApplicationSuspended)
        if not getattr(evenement, "persisted", False):
            app.aboutToQuit.emit()

    def fermee(evenement):
        refus, avant = False, bloquant._partante
        bloquant._partante = True  # la page peut partir sans autre tâche : les slots de ces closeEvent, sur place
        try:
            for fenetre in QApplication.topLevelWidgets():
                if fenetre.isVisible():
                    demande = QCloseEvent()
                    QApplication.sendEvent(fenetre, demande)
                    refus = refus or not demande.isAccepted()
        finally:
            bloquant._partante = avant
        if refus:
            evenement.preventDefault()
            evenement.returnValue = ""

    etat[0] = lu()
    QGuiApplication.applicationState = staticmethod(lambda: etat[0])
    revue = create_proxy(lambda *_: poser(lu()))
    for cible, nom in ((js.document, "visibilitychange"), (js.window, "focus"), (js.window, "blur")):
        cible.addEventListener(nom, revue)

    def revenue(*_):  # du cache de retour arrière : les tâches reprennent
        bloquant._partante = False
        poser(lu())

    js.window.addEventListener("pageshow", create_proxy(revenue))
    js.window.addEventListener("pagehide", create_proxy(quittee))
    js.window.addEventListener("beforeunload", create_proxy(fermee))


SESSION = "/run/user/qtpy6"  # XDG_RUNTIME_DIR de la page : le dossier d'exécution, adossé à sessionStorage
_CLE_SESSION = "qtpy6-session|"  # préfixe des clés de sessionStorage : l'identifiant, puis un fichier par clé

_SESSION_JS = r"""
(FS, racine, prefixe, enospc) => {
  const s = window.sessionStorage, dedans = (p) => typeof p === "string" && p.startsWith(racine + "/");
  FS.mkdirTree(racine);
  for (const cle of Object.keys(s)) {
    if (!cle.startsWith(prefixe + racine + "/")) continue;
    const chemin = cle.slice(prefixe.length), texte = atob(s.getItem(cle));
    FS.mkdirTree(chemin.slice(0, chemin.lastIndexOf("/")));
    FS.writeFile(chemin, Uint8Array.from(texte, (c) => c.charCodeAt(0)));
  }
  const garder = (chemin) => {
    const octets = FS.readFile(chemin);
    let texte = "";
    for (let i = 0; i < octets.length; i += 32768) texte += String.fromCharCode.apply(null, octets.subarray(i, i + 32768));
    try { s.setItem(prefixe + chemin, btoa(texte)); }
    catch (e) { s.removeItem(prefixe + chemin); throw new FS.ErrnoError(enospc); }  // plein : OSError, rien d'ancien
  };
  const oublier = (chemin) => { for (const cle of Object.keys(s)) if (cle === prefixe + chemin || cle.startsWith(prefixe + chemin + "/")) s.removeItem(cle); };
  const fermer = FS.close, effacer = FS.unlink, renommer = FS.rename, retirer = FS.rmdir;
  FS.close = (flux) => {
    const r = fermer(flux);
    if (dedans(flux.path) && (flux.flags & 3)) garder(flux.path);  // le chemin d'abord : rien ailleurs
    return r;
  };
  FS.unlink = (chemin) => { const r = effacer(chemin); if (dedans(chemin)) oublier(chemin); return r; };
  FS.rmdir = (chemin) => { const r = retirer(chemin); if (dedans(chemin)) oublier(chemin); return r; };
  FS.rename = (de, vers) => {
    const r = renommer(de, vers);
    if (dedans(de)) oublier(de);
    if (dedans(vers) && FS.isFile(FS.stat(vers).mode)) garder(vers);
    return r;
  };
}
"""


def _session_de_l_onglet() -> None:
    """La session de Qt (``QGuiApplication.sessionId()``, ``sessionKey()``, ``isSessionRestored()``) et le dossier
    d'exécution (``QStandardPaths.RuntimeLocation``, ``XDG_RUNTIME_DIR``) rendus à l'onglet : sur un bureau, ils durent
    la session de connexion et un programme relancé par le gestionnaire de session y retrouve son état ; ici l'onglet
    est la session, chaque rechargement un programme relancé. ``sessionId()`` est le même dans l'onglet (rechargement,
    retour arrière, onglet dupliqué ou restauré), neuf dans un onglet neuf ; ``isSessionRestored()`` est vrai dès le
    deuxième lancement de l'onglet ; ``sessionKey()`` compte les lancements.
    Le dossier d'exécution est en mémoire, recopié dans ``sessionStorage`` À CHAQUE fermeture d'un fichier écrit, de
    façon synchrone (unlink, rmdir, rename reflétés) : un fichier écrit au départ de la page dans un dossier IDBFS
    (``stockage.monter``) n'était relu après aucun rechargement, Firefox comme Chromium, 0 sur 12 (synchronisation
    asynchrone, non finie quand la page meurt ; mesure de SmartTeacher W1284, 08/12/2026), sessionStorage 12 sur 12.
    Un sessionStorage plein fait échouer la fermeture (``OSError`` ENOSPC) et le fichier n'y est plus. Contenu
    quelconque (octets en base64), quelques Mio au plus pour tout le dossier : des états, pas des données."""
    import errno  # noqa: PLC0415
    import uuid  # noqa: PLC0415

    import js  # noqa: PLC0415 - voir la docstring du module
    import pyodide_js  # noqa: PLC0415
    from pyodide.code import run_js  # noqa: PLC0415
    from qtpy6.QtGui import QGuiApplication  # noqa: PLC0415

    from pyodide.ffi import jsnull  # noqa: PLC0415

    def lu(cle: str) -> str | None:  # getItem rend jsnull, pas None, pour une clé absente
        valeur = s.getItem(_CLE_SESSION + cle)
        return None if valeur in (None, jsnull) else str(valeur)

    s = js.sessionStorage
    ident, lancement = lu("id"), int(lu("lancement") or 0) + 1
    restauree = ident is not None
    if not restauree:
        ident = uuid.uuid4().hex
        s.setItem(_CLE_SESSION + "id", ident)
    s.setItem(_CLE_SESSION + "lancement", str(lancement))
    QGuiApplication.sessionId = lambda _self: ident
    QGuiApplication.sessionKey = lambda _self: str(lancement)
    QGuiApplication.isSessionRestored = lambda _self: restauree
    run_js(_SESSION_JS)(pyodide_js.FS, SESSION, _CLE_SESSION, errno.ENOSPC)
    os.chmod(SESSION, 0o700)  # Qt refuse un dossier d'exécution ouvert aux autres
    os.environ["XDG_RUNTIME_DIR"] = SESSION


def _garder_le_focus():
    """Un clic sur un widget qui n'est pas un champ de texte laisse le clavier à Qt, comme sur le bureau. Qt-WASM reçoit
    les touches par l'élément de son conteneur qui a le focus du navigateur (``qt-window-focus-helper``, ou
    ``qt-window-input-element`` pour un champ de texte) et ne le lui redonne que quand le widget focus CHANGE ; or un clic
    sur le canevas, sans rien de focusable dessous, donne le focus du navigateur au ``body``. Cliquer sur un widget qui
    avait déjà le focus de Qt (l'écran du jeu Pyxel) le laissait sans touche : 0 KeyPress, 3 sur 3 avec ceci (Firefox,
    12/11/2026, item 8 du TODO Portage, note W565). Seul l'élément de Qt qui perd le focus vers RIEN pendant un appui
    le reprend ; un focus donné à un autre élément n'est pas touché."""
    import js  # noqa: PLC0415 - voir la docstring du module

    js.Function.new("""let presse = false;
        window.addEventListener("pointerdown", () => { presse = true; }, true);
        for (const n of ["pointerup", "pointercancel"]) window.addEventListener(n, () => { presse = false; }, true);
        document.addEventListener("focusout", e => {
          const el = e.composedPath()[0];
          if (!presse || e.relatedTarget || !String(el.className).startsWith("qt-window-")) return;
          setTimeout(() => { if (!document.activeElement || document.activeElement === document.body) el.focus({preventScroll: true}); }, 0);
        }, true);""")()


_VALIDER_LA_COMPOSITION = """let compose = false, mot = "", debut = 0, longueur = 0;
    const de_qt = el => String(el.className).startsWith("qt-window-");
    document.addEventListener("compositionstart", e => {
      compose = true; mot = "";
      const el = e.composedPath()[0], repris = e.data || "";  // repris : le mot existant que le clavier recompose
      if (!de_qt(el) || el.selectionStart == null) return;
      debut = el.selectionStart; longueur = el.selectionEnd - debut;
      if (!longueur && repris && el.value.slice(debut - repris.length, debut) === repris) {
        debut -= repris.length; longueur = repris.length;
      }
    }, true);
    document.addEventListener("compositionupdate", e => { compose = true; mot = e.data || ""; }, true);
    document.addEventListener("compositionend", () => { compose = false; }, true);
    document.addEventListener("beforeinput", e => {
      const el = e.composedPath()[0];
      if (e.inputType === "insertCompositionText" && de_qt(el)) {
        if (!e.getTargetRanges().length) {  // la plage que Qt lit : celle du mot composé, que Blink donne sur l'ordinateur
          const plage = {startOffset: debut, endOffset: debut + longueur};
          e.getTargetRanges = () => [plage];
        }
        longueur = (e.data || "").length;
        return;
      }
      const ligne = e.inputType === "insertLineBreak" || e.inputType === "insertParagraph";
      // un texte avec lettre ou chiffre (suggestion, autocorrection) remplace le mot : la plage du beforeinput est juste
      const separe = e.inputType === "insertText" && !/[\\p{L}\\p{N}]/u.test(e.data || "");
      if (!compose || !(ligne || separe) || !de_qt(el)) return;
      compose = false;
      el.dispatchEvent(new CompositionEvent("compositionend", {data: mot, bubbles: true}));
      e.stopPropagation();  // sa plage (le mot composé) n'atteint pas Qt : l'input qui suit s'insère après le mot
      if (!ligne) return;
      e.preventDefault();  // Entrée, que Qt a laissée passer pendant la composition, lui revient en touche
      for (const type of ["keydown", "keyup"])
        el.dispatchEvent(new KeyboardEvent(type, {key: "Enter", code: "Enter", keyCode: 13, bubbles: true}));
    }, true);"""


def _valider_la_composition():
    """Le mot en cours de composition est validé avant un texte inséré qui ne la termine pas. Le clavier d'un téléphone
    compose chaque mot (souligné, texte prédictif) ; certains (téléphone d'un élève, 24/11/2026) envoient l'espace en
    ``insertText`` pendant que la composition est encore ouverte, sans ``compositionend`` avant. Qt-WASM 6.10.2
    (``qwasminputcontext.cpp``) ne valide sa pré-édition qu'au ``compositionend`` : l'``insertText`` la remplaçait, et
    chaque mot disparaissait à l'espace (« les mot se soulignent, puis quand on appuis sur espace se supriment
    completement »). Un ``compositionend`` est donc envoyé à l'élément de Qt juste avant, en phase de capture : Qt y
    valide sa propre pré-édition. Le ``beforeinput`` de l'espace s'arrête là : sa plage cible est le mot composé, que
    Qt aurait remplacé par l'espace (``insertText`` avec ``rangesPair``) ; sans elle, l'``input`` qui suit insère
    l'espace après le mot. Entrée en pleine composition (``insertLineBreak``, ``insertParagraph``) : Qt a ignoré sa
    touche (``isComposing``) et n'a pas de cas pour ces deux types ; le mot restait souligné, jamais validé, et le retour
    à la ligne perdu. Le mot est validé de même, puis Entrée lui est rendue en touche. Un texte qui porte une lettre ou un
    chiffre (suggestion choisie, autocorrection) remplace le mot composé : Qt le fait juste avec la plage, on n'y touche
    pas ; seuls l'espace et la ponctuation séparent le mot. Sans effet quand le navigateur
    termine lui-même la composition (Gboard) ; si Qt corrige un jour ce cas, son ``compositionend`` trouvera une pré-édition
    vide et n'en fera rien. Un ``insertCompositionText`` sans plage cible (``getTargetRanges`` vide : clavier Samsung S23
    sous Chrome Android, 25/11/2026, qui reprend le mot collé au curseur puis l'efface en composition) reçoit celle du
    mot composé, suivie depuis le ``compositionstart`` (le mot repris qu'il porte, juste avant le curseur) : sans plage,
    Qt calcule le remplacement depuis son propre curseur et effaçait les premières lettres du mot (« print( » devenait
    « rint( », puis « nt( »). Une plage donnée par le navigateur (Blink sur l'ordinateur) n'est pas touchée."""
    import js  # noqa: PLC0415 - voir la docstring du module

    js.Function.new(_VALIDER_LA_COMPOSITION)()


_SUIVRE_LE_TEXTE_DE_QT = """let compose = false, verifier = null;
    document.addEventListener("compositionstart", () => { compose = true; }, true);
    document.addEventListener("compositionend", () => { compose = false; }, true);
    const champ = () => {
      let el = document.activeElement;
      while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
      return el && String(el.className).startsWith("qt-window-input-element") ? el : null;
    };
    // après la frappe, une fois Qt passé (son écouteur est sur le champ) : le champ et Qt doivent dire le même texte
    document.addEventListener("input", e => {
      if (compose || e.isComposing || !verifier) return;
      setTimeout(() => { const el = champ(); if (el && !compose) verifier(el.value, e.inputType || ""); }, 0);
    }, true);
    return {
      attendre: f => { verifier = f; },
      poser: (valeur, ancre, curseur) => {  // rend true si le texte du champ a changé
        const el = champ();
        if (compose || !el) return false;
        const debut = Math.min(ancre, curseur), fin = Math.max(ancre, curseur);
        if (el.value === valeur && el.selectionStart === debut && el.selectionEnd === fin) return false;
        const change = el.value !== valeur;
        if (change) el.value = valeur;
        el.setSelectionRange(debut, fin, ancre > curseur ? "backward" : "forward");
        return change;
      },
      // un widget qui refuse la prédiction (ImhNoPredictiveText, que Qt-WASM ignore) : le clavier ne suggère ni ne corrige
      sans_prediction: sans => {
        const el = champ();
        if (!el || el.hasAttribute("autocorrect") === sans) return;
        for (const nom of ["autocomplete", "autocorrect", "autocapitalize"])
          sans ? el.setAttribute(nom, "off") : el.removeAttribute(nom);
        sans ? el.setAttribute("spellcheck", "false") : el.removeAttribute("spellcheck");
      },
    };"""


def _suivre_le_texte_de_qt():
    """Le champ caché du navigateur suit le texte et le curseur de Qt. Qt-WASM 6.10.2 (``qwasminputcontext.cpp``,
    ``updateInputElement``) n'y recopie le texte du widget (``ImSurroundingText``) et sa sélection qu'au changement de
    focus ; or le clavier d'un téléphone lit dans ce champ le mot collé au curseur pour le recomposer (prédiction,
    reprise du mot) et Qt applique la plage qu'il en tire. Un texte changé par Qt seul (champ vidé ou réécrit par
    l'application) ou un curseur déplacé par un tap laissaient au champ l'ancien texte : le clavier recomposait le mot
    effacé (« bonjour », vidé, puis « s » : « bonjours »), ou réinsérait le mot de fin de ligne là où l'élève avait
    tapé (Samsung S23 sous Chrome, élève de SECONDE 3, 25/11/2026 ; reproduit sous Chromium par CDP). À chaque
    déplacement du curseur de Qt, le champ reprend donc texte et sélection de Qt, comme au focus, hors composition (le
    mot composé n'est pas encore chez Qt). Une frappe après laquelle le champ et Qt diffèrent encore (cas non prévu ici)
    est notée une fois par visite dans la boîte noire (« saisie divergente »), puis le champ est réaligné. Qt-WASM ignore
    aussi ``ImhNoPredictiveText`` : le champ porte alors autocomplete, autocorrect, autocapitalize « off » et spellcheck
    false (éditeur de code, le professeur, 25/11/2026 : « pour les questions de code, il faut pas autoriser la suggestion
    de mots »), retirés pour un widget qui ne la refuse pas."""
    import js  # noqa: PLC0415 - voir la docstring du module
    from pyodide.ffi import create_proxy  # noqa: PLC0415
    from qtpy6.QtCore import QCoreApplication, Qt, QTimer  # noqa: PLC0415
    from qtpy6.QtGui import QGuiApplication, QInputMethodQueryEvent  # noqa: PLC0415

    from qtpy6 import boite_noire  # noqa: PLC0415

    champ = js.Function.new(_SUIVRE_LE_TEXTE_DE_QT)()
    Q = Qt.InputMethodQuery
    notee = [False]

    def qt() -> tuple[str, int, int] | None:
        objet = QGuiApplication.focusObject()
        if objet is None:
            return None
        requete = QInputMethodQueryEvent(Q.ImEnabled | Q.ImSurroundingText | Q.ImAnchorPosition | Q.ImCursorPosition
                                         | Q.ImHints)
        QCoreApplication.sendEvent(objet, requete)
        if not requete.value(Q.ImEnabled):
            return None
        sans = bool(Qt.InputMethodHint(int(requete.value(Q.ImHints) or 0)) & Qt.InputMethodHint.ImhNoPredictiveText)
        return str(requete.value(Q.ImSurroundingText) or ""), int(requete.value(Q.ImAnchorPosition) or 0), \
            int(requete.value(Q.ImCursorPosition) or 0), sans

    def poser() -> None:
        etat = qt()
        if etat is not None:
            champ.sans_prediction(etat[3])
            champ.poser(*etat[:3])

    def verifier(valeur, genre) -> None:
        etat = qt()
        if etat is None or str(valeur) == etat[0]:
            return
        if not notee[0]:
            notee[0] = True
            boite_noire.noter(f"saisie divergente après {genre} : champ {str(valeur)[-60:]!r}, Qt {etat[0][-60:]!r}")
        champ.poser(*etat[:3])

    minuterie = QTimer(QCoreApplication.instance(), singleShot=True, interval=0)  # une fois par tour de boucle
    minuterie.timeout.connect(poser)
    methode = QGuiApplication.inputMethod()
    methode.cursorRectangleChanged.connect(minuterie.start)
    methode.anchorRectangleChanged.connect(minuterie.start)
    QGuiApplication.instance().focusObjectChanged.connect(lambda _objet: minuterie.start())
    champ.attendre(create_proxy(verifier))


def _coller():
    """Ctrl+V colle le texte du presse-papiers du système dans le champ qui a le focus. Qt-WASM laisse passer Ctrl+V au
    navigateur pour recevoir son événement ``paste``, mais n'en fait rien : ni texte, ni touche (mesuré dans Firefox,
    28/09/2026, sur un QLineEdit ; ``paste()`` depuis le presse-papiers interne de Qt marche). L'événement est pris ici,
    avant Qt (phase de capture, sur le document) et arrêté : si Qt apprend à coller, le texte n'arrivera pas deux fois.
    Le texte passe par Qt comme sur le bureau : posé dans le presse-papiers de Qt, puis un Ctrl+V envoyé au champ, que
    voient les filtres d'événements de l'application (un filtre qui interdit de coller depuis l'extérieur le bloque ici
    aussi ; SmartTeacher, 02/10/2026 : insérer le texte directement passait outre)."""
    import js  # noqa: PLC0415 - voir la docstring du module
    from pyodide.ffi import create_proxy  # noqa: PLC0415
    from qtpy6.QtCore import QEvent, Qt  # noqa: PLC0415
    from qtpy6.QtGui import QKeyEvent  # noqa: PLC0415
    from qtpy6.QtWidgets import QApplication  # noqa: PLC0415

    def coller(evenement):
        champ = QApplication.focusWidget()
        texte = evenement.clipboardData and evenement.clipboardData.getData("text/plain")
        if champ is None:
            return
        evenement.preventDefault()
        evenement.stopPropagation()
        if texte:  # sans texte, le Ctrl+V part quand même : un filtre qui colle d'un presse-papiers à lui (SmartTeacher,
            QApplication.clipboard().setText(texte)  # dont Ctrl+C n'écrit rien au système) n'en recevait aucun (12/10/2026)
        for genre in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(champ, QKeyEvent(genre, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier, "\x16"))

    js.document.addEventListener("paste", create_proxy(coller), True)


def _dessiner_aussitot():
    """Ce qui change à l'écran est envoyé au canevas dans l'image où cela change, pas une sur deux. Un widget ne se
    redessine pas tout de suite : Qt poste un ``UpdateRequest``, traité plus tard par la boucle d'événements, et
    Qt-WASM n'envoie le dessin au canevas qu'au ``requestAnimationFrame`` que demande ce dessin : l'image SUIVANTE.
    Pendant un défilement, une image sur deux restait ainsi sans envoi (56 envois pour 110 roulements, un par image ;
    86 à 89 pour 110 pas d'une minuterie de 16 ms : Firefox, 01/10/2026). Deux moments, chacun nécessaire (mesuré en
    retirant l'autre) :
      - au début de chaque image, avant le rappel qu'elle exécute, les ``UpdateRequest`` en attente sont traités, et
        les images que leur dessin demande sont servies DANS celle-ci : animations, minuteries, défilement au doigt
        (minuterie : 103 à 104 envois, le plafond étant les ~105 images de la durée) ;
      - sitôt une entrée traitée par Qt (molette, souris, clavier ; bouillonnement sur ``window``, donc après Qt) :
        une entrée qui arrive pendant la phase des rappels d'image serait sinon dessinée après (molette : 110 sur 110,
        57 sans ces écouteurs)."""
    import js  # noqa: PLC0415 - voir la docstring du module
    from pyodide.ffi import create_proxy  # noqa: PLC0415
    from qtpy6.QtCore import QEvent  # noqa: PLC0415
    from qtpy6.QtWidgets import QApplication  # noqa: PLC0415

    vider = create_proxy(lambda: QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest))
    js.Function.new("vider", """const raf = window.requestAnimationFrame.bind(window);
        let pendant = null;
        window.requestAnimationFrame = rappel => {
          if (pendant) { pendant.push(rappel); return 0; }
          return raf(t => { pendant = []; try { vider(); } finally { const p = pendant; pendant = null; p.forEach(r => r(t)); } rappel(t); });
        };
        for (const nom of ["wheel", "pointerdown", "pointermove", "pointerup", "keydown", "keyup"])
          window.addEventListener(nom, () => vider());""")(vider)


def page_python(objet_js: Any) -> Any:
    """Un objet JS de la page (ses données et ses fonctions, qu'une page passe à l'application) vu en Python : chaque
    membre lu, et le retour de chaque fonction appelée, arrive converti. null et undefined (et un membre absent) valent
    None, une chaîne ou un nombre est déjà Python, un Uint8Array des ``bytes``, un tableau une liste, un objet simple
    (``{texte, rev}``) un ``SimpleNamespace`` aux membres convertis, une fonction une fonction Python au retour converti ;
    une promesse devient une coroutine qui rend la valeur convertie. Le reste (un élément du DOM) passe tel quel.
    L'application n'a ainsi ni ``jsnull`` ni ``to_bytes`` à connaître, et la même page peut lui être donnée en natif par
    un objet Python ordinaire. Les membres de ``objet_js`` lui-même sont lus à chaque accès (la page peut en ajouter
    après) ; ceux d'un objet rendu, une fois."""
    return _PagePython(objet_js)


class _PagePython:
    __slots__ = ("_js",)

    def __init__(self, objet_js: Any) -> None:
        self._js = objet_js

    def __getattr__(self, nom: str) -> Any:
        return _en_python(getattr(self._js, nom, None))

    def __repr__(self) -> str:
        return f"page_python({self._js!r})"


def _en_python(valeur: Any) -> Any:
    import inspect  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from pyodide.ffi import JsProxy, jsnull  # noqa: PLC0415

    if valeur is None or valeur is jsnull:
        return None
    if not isinstance(valeur, JsProxy):
        return valeur
    if valeur.typeof == "function":
        def appel(*args: Any) -> Any:
            retour = valeur(*args)
            if inspect.isawaitable(retour):  # une promesse arrive en PyodideFuture
                async def attendu() -> Any:
                    return _en_python(await retour)
                # planifiée comme la promesse, qui court déjà : un appel qui n'attend pas son retour (« etat » de
                # SmartTeacher) ne laisse pas de coroutine jamais lancée (« was never awaited »)
                return asyncio.ensure_future(attendu())
            return _en_python(retour)
        return appel
    import js  # noqa: PLC0415

    if js.Object.prototype.toString.call(valeur) == "[object Uint8Array]":
        return valeur.to_bytes()
    if js.Array.isArray(valeur):
        return [_en_python(v) for v in valeur]
    if js.Object.getPrototypeOf(valeur) in (js.Object.prototype, None, jsnull):  # {…} : un objet simple
        return SimpleNamespace(**{str(k): _en_python(getattr(valeur, k)) for k in js.Object.keys(valeur)})
    return valeur


class RejetJs(Exception):  # noqa: N818 - le nom dit ce que c'est : une promesse rejetée, pas une erreur de Python
    """Une promesse JavaScript rejetée par une valeur qui n'est pas une erreur (``reject("…")``, ``reject(undefined)``,
    une fonction), attendue depuis Python : l'``await`` lève celle-ci, qui nomme la valeur."""


def _en_exception(valeur: object) -> BaseException:
    if isinstance(valeur, BaseException):
        return valeur
    texte = repr(valeur)
    return RejetJs(f"promesse rejetée par une valeur qui n'est pas une erreur : {type(valeur).__name__} "
                   f"{texte if len(texte) <= 200 else texte[:200] + '…'}")


def _qui_attend(fut: Any) -> str:
    """Les ``await`` de la tâche suspendue sur ``fut``, du plus extérieur au plus intérieur (``fichier:ligne fonction``,
    séparés par « → ») : la chaîne ``cr_await`` des coroutines, que ``Task.get_stack`` ne suit pas."""
    import asyncio  # noqa: PLC0415

    try:
        taches = asyncio.all_tasks(fut.get_loop())
    except Exception:  # noqa: BLE001 - boucle fermée, Future sans boucle : le rejet s'écrit quand même
        taches = set()
    for tache in taches:
        if getattr(tache, "_fut_waiter", None) is not fut:
            continue
        etapes, coro = [], tache.get_coro()
        while coro is not None and len(etapes) < 30:
            cadre = getattr(coro, "cr_frame", None) or getattr(coro, "gi_frame", None)
            if cadre is not None:
                etapes.append(f"{Path(cadre.f_code.co_filename).name}:{cadre.f_lineno} {cadre.f_code.co_name}")
            coro = getattr(coro, "cr_await", None) or getattr(coro, "gi_yieldfrom", None)
        return " → ".join(etapes) or tache.get_name()
    return "aucune tâche (Future attendu hors d'une tâche)"


def _rejets_tolerants(aide: Any) -> None:
    """``aide`` est ``_pyodide._future_helper``, dont ``set_exception`` reçoit la valeur de rejet d'une promesse attendue
    par Python. Une valeur qui n'est pas une erreur JS (convertie en ``str``, ``None``, fonction…) y levait « TypeError:
    invalid exception object » : le Future ne finissait jamais, l'``await`` restait suspendu pour toujours, et l'erreur
    partait en promesse rejetée sans nom ([L-80] SmartTeacher, Safari 27 à la sortie de la page ; reproduit sous node avec
    ``Promise.reject("…")``). Elle devient un ``RejetJs`` : l'``await`` lève. Le rejet est écrit ICI, avec l'``await`` qui
    l'attendait (``_qui_attend``) : il ne passe plus par « unhandledrejection », et un ``except`` muet de l'application
    l'effaçait du journal, qui ne disait alors ni la promesse ni même le rejet (W1179) ; la ligne contient « promesse
    rejetée », le signe qui fait déposer la boîte noire (SmartTeacher, ``pont_qt.SIGNES_DE_GEL``).
    ``get_future_resolvers`` relit ``set_exception`` dans son module à chaque appel : le remplacer suffit."""
    origine = aide.set_exception
    if getattr(origine, "_qtpy6", False):
        return

    def set_exception(fut, val):
        if not isinstance(val, BaseException):
            val = _en_exception(val)
            try:
                attente = _qui_attend(fut)
            except Exception as erreur:  # noqa: BLE001 - le diagnostic ne doit jamais laisser le Future en suspens
                attente = f"inconnue ({type(erreur).__name__})"
            print(f"{val} ; attendue par {attente}")
        return origine(fut, val)

    set_exception._qtpy6 = True
    aide.set_exception = set_exception


def _exceptions_tolerantes() -> None:
    """Les deux trous de Pyodide sur une valeur qui n'est pas une exception ([L-80] SmartTeacher) : le rejet d'une promesse
    (``_rejets_tolerants``) et ``sys.excepthook`` (``traceback.print_exception``, qui levait à son tour sur une fonction en
    valeur et un texte en trace : ``qtpy6.erreurs.tolerant``)."""
    from .. import erreurs  # noqa: PLC0415

    try:
        from _pyodide import _future_helper  # noqa: PLC0415
    except ImportError:  # navigateur simulé des tests (sys.platform forcé), ou un Pyodide qui l'aurait renommé
        _future_helper = None
    if _future_helper is not None:
        _rejets_tolerants(_future_helper)
    sys.excepthook = erreurs.tolerant(sys.excepthook)


def importer(nom, signaler=None, periode=0.04):
    """Importe le module ``nom`` en rendant la main à la page toutes les ``periode`` secondes, entre deux modules : un import
    de plusieurs secondes (un téléphone) bloquait le fil de la page, qui ne se repeignait plus, et l'avancement du chargement
    restait figé. ``signaler(n)`` reçoit le nombre de modules cherchés jusque-là (le même d'une visite à l'autre : la page
    le retient pour en faire une fraction). L'ordre des imports ne change pas : un chercheur en tête de ``sys.meta_path``
    suspend l'appel (JSPI) puis laisse chercher les autres. Pas de pause dans un onglet caché (le navigateur y retarde les
    minuteries d'une seconde) ni hors d'une entrée suspendable : l'import se fait alors d'un bloc. À appeler par
    ``callPromising`` (``preparer`` de qtpy6web.js). Rend le module."""
    import importlib  # noqa: PLC0415
    import time  # noqa: PLC0415

    from . import bloquant  # noqa: PLC0415

    if not navigateur():
        return importlib.import_module(nom)
    import js  # noqa: PLC0415
    from pyodide.ffi import JsException, create_once_callable  # noqa: PLC0415

    vu, pause, refusee = [0], [time.monotonic()], [False]

    class Pause:
        @staticmethod
        def find_spec(*_):
            vu[0] += 1
            if (not refusee[0] and time.monotonic() - pause[0] > periode and js.document.visibilityState == "visible"
                    and bloquant._pyodide_peut()):
                try:
                    bloquant._pyodide_suspendre(lambda reprendre: js.setTimeout(create_once_callable(reprendre), 0))
                except JsException:  # le moteur refuse (frame JS sous l'import, Safari : syncify_refusable de qtpy6web.js)
                    refusee[0] = True  # la suite de l'import d'un bloc, comme hors d'une entrée suspendable
                    return None
                pause[0] = time.monotonic()
                if signaler:
                    signaler(vu[0])

    sys.meta_path.insert(0, Pause)
    try:
        return importlib.import_module(nom)
    finally:
        sys.meta_path.remove(Pause)
        if signaler:
            signaler(vu[0])


def _executable():
    """``sys.executable`` de Pyodide (``/home/pyodide/this.program``) n'est pas un fichier : une application qui le
    range parmi ses interpréteurs le voit retiré (Spyder, ``validate_custom_interpreters_list``) ou mal nommé. qtpy6 le
    remplace par un vrai fichier (vide) au chemin d'un environnement pyenv, ``…/versions/3.13/bin/python`` : l'application
    écrit ``sys.executable`` comme sur le bureau (Interpréteur, W559, 12/11/2026). Le nom finit par ``python`` : les
    sous-processus le reconnaissent (``sous_processus._PYTHONS``)."""
    if os.path.isfile(sys.executable):
        return
    python = f"/home/pyodide/versions/{sys.version_info.major}.{sys.version_info.minor}/bin/python"
    os.makedirs(os.path.dirname(python), exist_ok=True)
    open(python, "a").close()
    sys.executable = python


def _reglages_du_worker():
    """Le Worker d'un ``QProcess`` (``travailleur``) prend par défaut le Pyodide et les roues de la page (posés par
    ``preparer`` de qtpy6web.js) au lieu du Pyodide en ligne de ``versions.json`` : l'application n'appelle plus
    ``travailleur.configurer`` (D4, 12/11/2026). Un ``configurer`` du script les remplace. Hors de la page (``lancer``
    des tests natifs) : sans effet."""
    try:
        import js  # noqa: PLC0415
    except ImportError:
        return

    from . import travailleur  # noqa: PLC0415

    fenetre = getattr(js, "window", None)  # un js doublé (tests) peut ne pas avoir de fenêtre
    if getattr(fenetre, "qtpy6Pyodide", None):
        travailleur.REGLAGES.setdefault("indexURL", fenetre.qtpy6Pyodide)
        travailleur.REGLAGES.setdefault("roues", tuple(fenetre.qtpy6Roues))


def lancer(script, args=(), pret=None, module=None):
    """Exécute ``script`` comme ``python script args…`` sur un bureau : ``__name__ == "__main__"``, ``sys.argv``, le
    dossier du script en tête de ``sys.path`` et comme dossier courant. Avec ``module``, ``script`` est son
    ``__main__.py`` et c'est ``python -m module`` qui est imité, depuis le dossier qui contient le paquet (ses imports
    relatifs marchent). ``app.exec()`` y suspend jusqu'à ``quit()`` (la
    page continue), ``sys.exit`` est rattrapé. À appeler depuis une entrée suspendable (``lancer`` de qtpy6web.js,
    ``runPythonAsync``). ``pret()`` est appelé une fois, quand l'application entre dans ``exec()`` ou, à défaut, quand le
    script se termine. Rend le code de sortie."""
    import runpy  # noqa: PLC0415

    from .. import _qtpy  # noqa: PLC0415
    from . import bloquant  # noqa: PLC0415

    _qtpy.installer()  # qtpy servi par qtpy6 : Spyder, qtconsole… trouvent les doublures de la page sous « qtpy »
    _reglages_du_worker()
    _executable()
    from . import chardet_web, keyring_web  # noqa: PLC0415

    chardet_web.installer()  # chardet.detect : utf-8 sans charger chardet (63 Mio) quand le fichier en est (D6)
    keyring_web.installer()  # trousseau en mémoire de la page : pas de trousseau dans un navigateur (4d)

    chemin = os.path.abspath(script)
    appele = []

    def prevenir():
        if pret is not None and not appele:
            appele.append(True)
            pret()

    dossier = os.path.dirname(os.path.dirname(chemin) if module else chemin)
    sys.argv = [chemin, *args]
    sys.path.insert(0, dossier)
    os.chdir(dossier)
    bloquant._au_demarrage.append(prevenir)
    avant, bloquant._actif = bloquant._actif, True  # une entrée promettante connue (voir bloquant._peut_suspendre)
    try:
        if module:
            runpy.run_module(module, run_name="__main__", alter_sys=True)
        else:
            runpy.run_path(chemin, run_name="__main__")
        return 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else int(e.code is not None)
    finally:
        bloquant._actif = avant
        prevenir()
