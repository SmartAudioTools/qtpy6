"""La page dans Firefox (ou Chromium) sans interface, pour vérifier une application sans écran ni clic : sert un dossier en local,
ouvre la page, attend qu'elle pose ``window.etat`` (l'état attendu, ou "erreur"), imprime son ``window.journal``, capture
l'écran, puis écrit chaque image de ``window.captures`` (``{suffixe: png_en_base64}`` : le ``grab()`` d'une fenêtre
Qt, par exemple) en ``<capture>_<suffixe>.png``. Le code de retour dit si l'état attendu a été atteint. La console de la
page s'écrit au fil de l'eau dans ``<capture>.console.log`` : le seul relevé d'une page qui gèle.

    python -m qtpy6.web.sonde page.html?param=x capture.png [--racine DIR] [--delai 120] [--etat fini]
                             [--taille 1000x900] [--zoom 2] [--tactile] [--visible] [--chromium]
                             [--glisser X1,Y1,X2,Y2 | --glisser page] [--pilote]

``page`` est relative à ``--racine`` (le dossier de la page par défaut), servie par http.server : une page ouverte en
file:// n'a ni modules ni fetch. ``--taille`` : la fenêtre en pixels CSS (Firefox ne descend pas sous 500 de large : une
largeur de téléphone se mesure en natif hors écran, ou avec ``--zoom``) ; ``--zoom`` : le zoom du navigateur ou l'écran
HiDPI (``layout.css.devPixelsPerPx``, la capture en est multipliée) ; ``--tactile`` : un écran au doigt (le seul pointeur
est « coarse », ce que ``tactile.detecte`` voit, et les événements touch sont activés) ; ``--visible`` : une vraie fenêtre
sur l'écran, avec son compositeur et sa synchronisation verticale, pour mesurer la fluidité (hors écran, Firefox cadence
ses images seul). ``--glisser`` : une fois l'état atteint, un glissé souris réel (enfoncé en X1,Y1, dix déplacements,
relâché en X2,Y2, en pixels CSS de la fenêtre), puis la capture : un défaut de glisser-déposer propre à un navigateur.
``--glisser page`` : les points viennent de la page (``window.glisser = [x1, y1, x2, y2]``, posé avec l'état attendu), la
sonde pose ``window.etat = "glissé"`` une fois le glissé fait, et attend que la page finisse (``"fini"``) : c'est la page
qui vérifie le résultat du glissé, et un test automatique qui en dépend. ``--pilote`` : pendant que la page tourne, ses
demandes de gestes réels, qu'un événement synthétique de Qt ne remplace pas (un slot qu'un vrai clic déclenche est reporté
par ``bloquant``, pas celui de ``click()``) : ``window.etat = "cliquer"`` (en ``window.clic = [x, y]``, pixels CSS) ou
``"taper"`` (``window.texte``, au clavier, là où est le focus), ``"raccourci"`` (Ctrl + ``window.touche``, « c », « x »
ou « v »), ``"glisser"`` (un glissé souris réel de ``window.glisser = [x1, y1, x2, y2]``, une sélection de texte à la
souris par exemple), ``"fichier"`` (``window.fichier = {nom, texte}``, déposé
dans le sélecteur de fichiers que la page vient d'ouvrir par ``QFileDialog.getOpenFileName``) ou ``"recharger"`` (la page
rechargée, sans réponse : elle repart de zéro et reconnaît un second passage à ce qu'elle retrouve) ; la sonde fait le
geste et répond ``window.etat`` suivi de ``"_fait"``, puis la page poursuit.

Firefox par défaut, parce que Chromium n'ouvre pas sans socket Unix (son verrou d'instance unique,
``process_singleton_posix``), ce qu'un bac à sable peut interdire. ``--chromium`` passe par QtWebEngine, le même moteur
Blink sans ce verrou (Chrome 140 pour Qt 6.11) : un Python qui a ``PyQt6.QtWebEngineWidgets`` (celui de la sonde, sinon
``/usr/bin/python3``) ouvre la page hors écran, et la sonde la pilote par le protocole DevTools en TCP (websocket-client).
Ni zoom, ni tactile, ni fenêtre visible dans ce mode."""

import argparse
import base64
import http.server
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    a.add_argument("page")
    a.add_argument("capture")
    a.add_argument("--racine", help="le dossier servi (celui de la page par défaut)")
    a.add_argument("--delai", type=float, default=120, help="secondes avant d'abandonner")
    a.add_argument("--etat", default="fini", help="la valeur de window.etat attendue")
    a.add_argument("--taille", default="1000x900")
    a.add_argument("--zoom")
    a.add_argument("--tactile", action="store_true")
    a.add_argument("--visible", action="store_true", help="une vraie fenêtre sur l'écran, pas hors écran")
    a.add_argument("--chromium", action="store_true", help="le moteur Blink de QtWebEngine au lieu de Firefox")
    a.add_argument("--glisser", help="X1,Y1,X2,Y2, ou page (window.glisser) : un glissé souris une fois l'état atteint")
    a.add_argument("--sans-jspi", action="store_true", help="Firefox sans WebAssembly.Suspending : un navigateur trop ancien")
    a.add_argument("--pilote", action="store_true", help="les clics et frappes réels que la page demande (window.etat)")
    a.add_argument("--coupure", action="store_true",
                   help="avec --chromium et --pilote : tout le réseau du navigateur par un relais que les gestes "
                        "« couper » et « retablir » de la page ferment et rouvrent")
    o = a.parse_args(argv)
    if o.chromium and (o.zoom or o.tactile or o.visible or o.sans_jspi):
        a.error("--chromium : ni --zoom, ni --tactile, ni --visible, ni --sans-jspi")
    if o.coupure and not (o.chromium and o.pilote):
        a.error("--coupure : avec --chromium et --pilote")

    chemin, _, requete = o.page.partition("?")
    racine = Path(o.racine).resolve() if o.racine else Path(chemin).resolve().parent
    relatif = Path(chemin).resolve().relative_to(racine) if o.racine else Path(chemin).name

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def end_headers(self):
            self.send_header("Access-Control-Allow-Origin", "*")  # comme GitHub Pages : un cadre isolé charge en CORS
            super().end_headers()

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: Silencieux(*args, directory=str(racine)))
    threading.Thread(target=serveur.serve_forever, daemon=True).start()

    url = f"http://127.0.0.1:{serveur.server_port}/{relatif}{'?' + requete if requete else ''}"
    largeur, hauteur = o.taille.split("x")
    navigateur = (Blink(url, int(largeur), int(hauteur), Coupure() if o.coupure else None) if o.chromium
                  else firefox(o, largeur, hauteur, url))
    attendu = o.etat
    try:
        debut = time.time()
        etat = attendre(navigateur, o.etat, debut + o.delai, o.pilote)
        if o.glisser and etat == o.etat:
            points = navigateur.execute_script("return window.glisser") if o.glisser == "page" else o.glisser.split(",")
            glisser(navigateur, *map(float, points))
            if o.glisser == "page":
                navigateur.execute_script("window.etat = 'glissé'")
                attendu = "fini"
                etat = attendre(navigateur, attendu, debut + o.delai)
        print("\n".join(navigateur.execute_script("return window.journal || []")))
        print("état :", etat, "; fenêtre", *navigateur.execute_script("return [innerWidth, innerHeight, devicePixelRatio]"),
              "; tactile" if navigateur.execute_script("return matchMedia('(any-pointer: coarse)').matches") else "; souris",
              "; " + navigateur.execute_script("return navigator.userAgent").split(") ")[-1])
        navigateur.save_screenshot(o.capture)
        for suffixe, b64 in (navigateur.execute_script("return window.captures || {}") or {}).items():
            Path(o.capture).with_stem(Path(o.capture).stem + "_" + suffixe).write_bytes(base64.b64decode(b64))
    finally:
        navigateur.quit()
        serveur.shutdown()
    return etat == attendu


def attendre(navigateur, etat, fin, pilote=False):
    """`window.etat` relu jusqu'à `etat` ou "erreur", ou "délai dépassé" à l'heure `fin` ; avec `pilote`, les gestes que
    la page demande en chemin (``GESTES``) faits au passage."""
    while time.time() < fin:
        lu = navigateur.execute_script("return window.etat")
        if lu in (etat, "erreur"):
            return lu
        if pilote and lu in GESTES:
            if GESTES[lu](navigateur) is not False:  # False : un geste qui ne se répond pas (recharger)
                # Compare-and-set : la page a pu reprendre pendant le geste (sur l'événement d'un dialogue) et demander
                # déjà le suivant ; un « _fait » posé par-dessus l'effacerait, et chacun attendrait l'autre (jalons 3 et 5).
                navigateur.execute_script(f"if (window.etat === '{lu}') window.etat = '{lu}_fait'")
            continue
        time.sleep(0.2 if pilote else 0.5)
    return "délai dépassé"


def cliquer(navigateur):
    """Un vrai clic gauche en ``window.clic`` (pixels CSS de la fenêtre)."""
    x, y = navigateur.execute_script("return window.clic")
    if isinstance(navigateur, Blink):
        for genre, boutons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
            navigateur.cdp("Input.dispatchMouseEvent", type=genre, x=x, y=y, button="left", buttons=boutons, clickCount=1)
    else:
        from selenium.webdriver.common.action_chains import ActionBuilder  # noqa: PLC0415

        actions = ActionBuilder(navigateur)
        actions.pointer_action.move_to_location(round(x), round(y)).click()
        actions.perform()
    repeint(navigateur)


def taper(navigateur):
    """``window.texte`` tapé au vrai clavier, touche par touche, là où le navigateur a le focus ; ``"\\n"`` est la touche
    Entrée (envoyé tel quel, le navigateur ferait un KeyboardEvent de touche ``"\\n"``, que Qt rend en Key 0xa au lieu de
    Key_Return : Spyder n'y voit pas une Entrée, et QPlainTextEdit n'insère pas ce caractère non imprimable)."""
    texte = navigateur.execute_script("return window.texte")
    if isinstance(navigateur, Blink):
        for c in texte:
            if c == "\n":
                navigateur.cdp("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
                navigateur.cdp("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
            else:
                navigateur.cdp("Input.dispatchKeyEvent", type="keyDown", key=c, text=c)
                navigateur.cdp("Input.dispatchKeyEvent", type="keyUp", key=c)
    else:
        from selenium.webdriver.common.action_chains import ActionChains  # noqa: PLC0415
        from selenium.webdriver.common.keys import Keys  # noqa: PLC0415

        ActionChains(navigateur).send_keys(texte.replace("\n", Keys.ENTER)).perform()
    repeint(navigateur)


def raccourci(navigateur):
    """``window.touche`` (« c », « x », « v », ou une autre lettre : « f ») avec Ctrl, au vrai clavier, là où le navigateur a le focus. Blink piloté en
    DevTools ne déclenche pas seul la commande d'édition d'un raccourci : ``commands`` la lui donne, comme le clavier
    (les événements ``copy``, ``cut`` et ``paste`` de la page)."""
    c = navigateur.execute_script("return window.touche")
    if isinstance(navigateur, Blink):
        touche = dict(key=c, code="Key" + c.upper(), windowsVirtualKeyCode=ord(c.upper()), modifiers=2)
        commande = {"c": "copy", "x": "cut", "v": "paste"}.get(c)  # Ctrl+F n'a pas de commande d'édition : la page seule le voit
        navigateur.cdp("Input.dispatchKeyEvent", type="rawKeyDown", commands=[commande] if commande else [], **touche)
        navigateur.cdp("Input.dispatchKeyEvent", type="keyUp", **touche)
    else:
        from selenium.webdriver.common.action_chains import ActionChains  # noqa: PLC0415
        from selenium.webdriver.common.keys import Keys  # noqa: PLC0415

        ActionChains(navigateur).key_down(Keys.CONTROL).send_keys(c).key_up(Keys.CONTROL).perform()
    repeint(navigateur)


def glisse(navigateur):
    """Le glissé de ``window.glisser`` (``[x1, y1, x2, y2]``, pixels CSS), demandé en chemin par la page."""
    glisser(navigateur, *map(float, navigateur.execute_script("return window.glisser")))


def fichier(navigateur):
    """``window.fichier`` ({nom, texte}) déposé dans le sélecteur de fichiers que la page a ouvert (``bloquant.ELEMENT_FICHIERS``,
    déjà présent : la page ne rend la main qu'une fois suspendue dessus) : ce que l'utilisateur fait en choisissant un fichier
    de son disque. Écrit dans un dossier temporaire, qui reste : le navigateur ne lit le fichier qu'après le geste."""
    import tempfile  # noqa: PLC0415

    from .bloquant import ELEMENT_FICHIERS  # noqa: PLC0415

    f = navigateur.execute_script("return window.fichier")
    chemin = os.path.join(tempfile.mkdtemp(prefix="sonde-"), f["nom"])
    Path(chemin).write_text(f["texte"], encoding="utf-8")
    if isinstance(navigateur, Blink):
        # deux sélecteurs possibles : showOpenFilePicker (appel dans l'activation d'un clic), auquel l'hôte répond par
        # ``choix`` (``chooseFiles``, qui le consomme), ou le <input> de repli, qui n'apparaît qu'après le refus du premier
        Path(navigateur.choix).write_text(chemin, encoding="utf-8")
        fin = time.time() + 30
        while os.path.exists(navigateur.choix) and time.time() < fin:
            racine = navigateur.cdp("DOM.getDocument")["root"]["nodeId"]
            noeud = navigateur.cdp("DOM.querySelector", nodeId=racine, selector="#" + ELEMENT_FICHIERS)["nodeId"]
            if noeud:
                os.remove(navigateur.choix)
                navigateur.cdp("DOM.setFileInputFiles", files=[chemin], nodeId=noeud)
                break
            time.sleep(0.1)
    else:
        from selenium.webdriver.common.by import By  # noqa: PLC0415

        navigateur.find_element(By.ID, ELEMENT_FICHIERS).send_keys(chemin)
    repeint(navigateur)


def recharger(navigateur):
    """La page rechargée (F5), sans réponse « _fait » (rend False) : le nouveau document repart de zéro — son chargeur pose
    ``window.etat = "en cours"`` — et reconnaît un second passage à ce qu'il retrouve (IndexedDB, localStorage). Rend la
    main une fois le nouveau document chargé (Blink : rechargement asynchrone, attendu sur ce témoin et readyState)."""
    if isinstance(navigateur, Blink):
        navigateur.cdp("Page.reload")
        fin = time.time() + 60
        while time.time() < fin:
            try:
                if navigateur.execute_script("return document.readyState === 'complete' && window.etat !== 'recharger'"):
                    break
            except RuntimeError:  # l'évaluation tombe sur le document en cours de déchargement
                pass
            time.sleep(0.2)
    else:
        navigateur.refresh()  # bloque jusqu'au chargement du nouveau document
    return False


def couper(navigateur):
    """Le réseau coupé (``--coupure``) : plus aucune requête du navigateur n'aboutit, ni de la page, ni de son service
    worker, ni de ses workers, ni vers le serveur local de la sonde."""
    navigateur.coupure.couper()


def retablir(navigateur):
    """Le réseau revenu (``--coupure``)."""
    navigateur.coupure.retablir()


GESTES = {"cliquer": cliquer, "taper": taper, "raccourci": raccourci, "glisser": glisse, "fichier": fichier, "recharger": recharger,
          "couper": couper, "retablir": retablir}


class Coupure:
    """Un relais HTTP local par lequel passe TOUT le réseau du navigateur (``--proxy-server`` de Chromium, boucle locale
    comprise) : couper ferme ses connexions ouvertes et refuse les suivantes. Couper au niveau du navigateur et non par
    l'émulation DevTools d'une cible : celle-ci ne s'applique qu'à la page, pas au service worker ni aux workers, qui
    continuaient de joindre le réseau. Relaie vers le mandataire de l'environnement (``HTTPS_PROXY``, un bac à sable) s'il
    y en a un, sauf pour la boucle locale."""

    def __init__(self):
        self.coupee = False
        self.ouvertes = set()
        self.verrou = threading.Lock()
        mandataire = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        self.amont = urllib.parse.urlsplit(mandataire) if mandataire else None
        self.serveur = socket.create_server(("127.0.0.1", 0))
        self.port = self.serveur.getsockname()[1]
        threading.Thread(target=self._accepter, daemon=True).start()

    def couper(self):
        with self.verrou:
            self.coupee = True
            for s in list(self.ouvertes):
                self._fermer(s)

    def retablir(self):
        self.coupee = False

    def _fermer(self, s):
        self.ouvertes.discard(s)
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        s.close()

    def _accepter(self):
        while True:
            client, _ = self.serveur.accept()
            with self.verrou:
                if self.coupee:
                    self._fermer(client)
                    continue
                self.ouvertes.add(client)
            threading.Thread(target=self._relayer, args=(client,), daemon=True).start()

    def _relayer(self, client):
        try:
            tete = b""
            while b"\r\n\r\n" not in tete:
                bloc = client.recv(65536)
                if not bloc:
                    raise ConnectionError
                tete += bloc
            ligne = tete.split(b"\r\n", 1)[0].decode("latin-1")
            methode, cible, _ = ligne.split(" ", 2)
            if methode == "CONNECT":
                hote, _, port = cible.rpartition(":")
                distant = self._ouvrir(hote, int(port), tunnel=True)
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                reste = tete.split(b"\r\n\r\n", 1)[1]
            else:
                url = urllib.parse.urlsplit(cible)
                local = url.hostname in ("127.0.0.1", "localhost")
                distant = self._ouvrir(url.hostname, url.port or 80, tunnel=False)
                # une requête par connexion : seule la première ligne de requête est réécrite ci-dessous
                entete, corps = tete.split(b"\r\n\r\n", 1)
                lignes = [l for l in entete.split(b"\r\n") if not l.lower().startswith((b"connection:", b"proxy-connection:"))]
                tete = b"\r\n".join(lignes + [b"Connection: close"]) + b"\r\n\r\n" + corps
                if local or not self.amont:  # le serveur lui-même : la ligne de requête en chemin seul
                    chemin = (url.path or "/") + ("?" + url.query if url.query else "")
                    tete = tete.replace(cible.encode("latin-1"), chemin.encode("latin-1"), 1)
                elif self.amont.username:
                    tete = tete.replace(b"\r\n", b"\r\n" + self._autorisation(), 1)
                reste = tete
            with self.verrou:
                if self.coupee:
                    raise ConnectionError
                self.ouvertes.add(distant)
            if reste:
                distant.sendall(reste)
            threading.Thread(target=self._pomper, args=(distant, client), daemon=True).start()
            self._pomper(client, distant)
        except (OSError, ValueError, ConnectionError):
            with self.verrou:
                self._fermer(client)

    def _autorisation(self):
        jeton = base64.b64encode(f"{urllib.parse.unquote(self.amont.username)}:{urllib.parse.unquote(self.amont.password or '')}".encode())
        return b"Proxy-Authorization: Basic " + jeton + b"\r\n"

    def _ouvrir(self, hote, port, tunnel):
        if hote in ("127.0.0.1", "localhost") or not self.amont:
            return socket.create_connection((hote, port), timeout=30)
        s = socket.create_connection((self.amont.hostname, self.amont.port), timeout=30)
        if tunnel:
            s.sendall(f"CONNECT {hote}:{port} HTTP/1.1\r\nHost: {hote}:{port}\r\n".encode() + (self._autorisation() if self.amont.username else b"") + b"\r\n")
            reponse = b""
            while b"\r\n\r\n" not in reponse:
                bloc = s.recv(4096)
                if not bloc:
                    raise ConnectionError
                reponse += bloc
            if b" 200" not in reponse.split(b"\r\n", 1)[0]:
                raise ConnectionError
        return s

    def _pomper(self, de, vers):
        try:
            de.settimeout(None)
            while bloc := de.recv(65536):
                vers.sendall(bloc)
        except OSError:
            pass
        with self.verrou:
            self._fermer(de)
            self._fermer(vers)


def repeint(navigateur):
    navigateur.execute_script("return new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    time.sleep(0.3)  # Qt-WASM traite l'événement dans sa boucle, puis repeint : deux images et un peu plus


def firefox(o, largeur, hauteur, url):
    from selenium import webdriver  # noqa: PLC0415 - la dépendance optionnelle [sonde]
    from selenium.webdriver.firefox.service import Service  # noqa: PLC0415

    options = webdriver.FirefoxOptions()
    # la console aussi dans <capture>.console.log, au fil de l'eau : le seul relevé d'une page qui gèle (le journal ne se
    # lit qu'à la fin, par execute_script, qu'une page gelée ne sert plus)
    options.set_preference("devtools.console.stdout.content", True)
    if not o.visible:
        options.add_argument("--headless")
    options.add_argument(f"--width={largeur}")
    options.add_argument(f"--height={hauteur}")
    if o.sans_jspi:
        options.set_preference("javascript.options.wasm_js_promise_integration", False)
    if o.zoom:
        options.set_preference("layout.css.devPixelsPerPx", o.zoom)
    if o.tactile:
        for pref in ("ui.primaryPointerCapabilities", "ui.allPointerCapabilities"):
            options.set_preference(pref, 1)  # 1 = coarse, sans hover : ce que répondent les media queries pointer/any-pointer
        options.set_preference("dom.w3c_touch_events.enabled", 1)
    navigateur = webdriver.Firefox(options=options, service=Service(log_output=os.path.splitext(o.capture)[0] + ".console.log"))
    navigateur.get(url)
    return navigateur


def glisser(navigateur, x1, y1, x2, y2, pas=10):
    """Enfoncé en (x1, y1), `pas` déplacements, relâché en (x2, y2) : de vrais événements souris du navigateur."""
    points = [(x1 + (x2 - x1) * k / pas, y1 + (y2 - y1) * k / pas) for k in range(1, pas + 1)]
    if isinstance(navigateur, Blink):
        souris = navigateur.cdp
        souris("Input.dispatchMouseEvent", type="mouseMoved", x=x1, y=y1)
        souris("Input.dispatchMouseEvent", type="mousePressed", x=x1, y=y1, button="left", buttons=1, clickCount=1)
        for x, y in points:
            souris("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, button="left", buttons=1)
            time.sleep(0.03)
        souris("Input.dispatchMouseEvent", type="mouseReleased", x=x2, y=y2, button="left", buttons=0, clickCount=1)
    else:
        from selenium.webdriver.common.action_chains import ActionBuilder  # noqa: PLC0415

        actions = ActionBuilder(navigateur, duration=30)
        actions.pointer_action.move_to_location(x1, y1).pointer_down()
        for x, y in points:
            actions.pointer_action.move_to_location(round(x), round(y))
        actions.pointer_action.pointer_up()
        actions.perform()
    repeint(navigateur)


# avant HOTE ([L-111]) : la sonde, et donc le gdb qu'elle lance, peut tracer l'hôte (Yama, ptrace_scope 1 :
# PR_SET_PTRACER) ; puis l'hôte attend que gdb soit attaché (une ligne de la sonde sur stdin)
AMORCE = """
import ctypes as _ctypes, os as _os, sys as _sys
_ctypes.CDLL(None).prctl(0x59616d61, _os.getppid(), 0, 0, 0)
_sys.stdin.readline()
del _ctypes, _os, _sys
"""

HOTE = """
import os, sys, time
from PyQt6.QtCore import QEventLoop, QUrl
from PyQt6.QtWebEngineCore import QWebEnginePage
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView

class Page(QWebEnginePage):
    def chooseFiles(self, mode, anciens, types):  # showOpenFilePicker : le fichier du geste « fichier » (sys.argv[4])
        boucle, fin = QEventLoop(), time.time() + 30
        while not os.path.exists(sys.argv[4]) and time.time() < fin:
            boucle.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 100)
        if not os.path.exists(sys.argv[4]):
            return []
        with open(sys.argv[4], encoding="utf-8") as f:
            chemin = f.read()
        os.remove(sys.argv[4])
        return [chemin]

app = QApplication(sys.argv[:1])
vue = QWebEngineView()
vue.setPage(Page(vue))
vue.resize(int(sys.argv[2]), int(sys.argv[3]))
vue.setUrl(QUrl(sys.argv[1]))
vue.show()
app.exec()
"""


class Blink:
    """La page dans QtWebEngine hors écran, pilotée par le protocole DevTools : les trois méthodes de Selenium dont la
    sonde se sert (execute_script, save_screenshot, quit), plus `cdp` pour le reste."""

    def __init__(self, url, largeur, hauteur, coupure=None, gpu: bool = True):
        """``gpu=False`` : --disable-gpu, ni ANGLE ni SwiftShader, pour une page qui n'a pas besoin de WebGL. Le GPU tourne
        dans l'hôte (QtWebEngine), et sa mort emporte tout : l'essai du service worker du déploiement est mort ainsi le
        09/12/2026 15:38 (SIGTRAP d'un fil « Chrome_InProcGp », machine chargée, [MS-5]). Avec SwiftShader ces fils sont
        21, sans lui un seul (la composition logicielle) : moins d'exposition, pas zéro. La sonde garde le GPU : Quick,
        Graphs et Quick3D rendent par WebGL."""
        import websocket  # noqa: PLC0415 - websocket-client, la dépendance de Selenium

        self.coupure = coupure
        rendu = ("--no-zygote --in-process-gpu --ignore-gpu-blocklist --use-gl=angle --use-angle=swiftshader "
                 "--enable-unsafe-swiftshader" if gpu else "--no-zygote --disable-gpu")
        relais = (f" --proxy-server=http://127.0.0.1:{coupure.port} --proxy-bypass-list=<-loopback>" if coupure else "")

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        python = sys.executable if importlib.util.find_spec("PyQt6.QtWebEngineWidgets") else "/usr/bin/python3"
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_DISABLE_SANDBOX="1",
                   # le zygote et le processus GPU veulent des sockets ; WebGL en rendu logiciel (SwiftShader) dans le
                   # processus : avec --disable-gpu, pas de contexte WebGL, Quick/Graphs/Quick3D rendaient vide (11/10/2026)
                   QTWEBENGINE_CHROMIUM_FLAGS=rendu + relais,
                   QTWEBENGINE_REMOTE_DEBUGGING=f"127.0.0.1:{port}",
                   # un SIGSEGV de l'hôte écrit la pile Python de tous ses fils dans `erreurs` : les cores partent à
                   # systemd-coredump, illisible de ce compte ([L-108], 09/12/2026)
                   PYTHONFAULTHANDLER="1",
                   # aucun pilote Vulkan : le fil GPU énumérait les ICD (vkEnumerateInstanceExtensionProperties), chargeait
                   # puis déchargeait libGLX_nvidia, l'ICD NVIDIA, pendant qu'un autre fil lançait le processus de rendu par
                   # fork() ; le gestionnaire pthread_atfork de cette bibliothèque en plein dlclose tombait (SIGSEGV dans
                   # libnvidia-glcore, pile sous gdb, [L-108], 10/12/2026). Le rendu passe par GL logiciel, pas par Vulkan.
                   VK_LOADER_DRIVERS_DISABLE="*")
        import tempfile  # noqa: PLC0415

        # stderr dans un fichier (un tube plein bloquerait Chromium, bavard) : sa fin dit pourquoi l'hôte est mort,
        # cause invisible du seul échec vu (0,9 s, suite complète du 20/10/2026), jamais reproduit depuis
        erreurs = tempfile.TemporaryFile()
        self.choix = os.path.join(tempfile.mkdtemp(prefix="sonde-choix-"), "choix")  # le geste « fichier » -> l'hôte
        self.processus = subprocess.Popen([python, "-c", AMORCE + HOTE, url, str(largeur), str(hauteur), self.choix],
                                          env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=erreurs)
        try:
            self.attacher_gdb()
        except BaseException:  # gdb introuvable au lancement, interruption : ni hôte ni gdb orphelin
            self.processus.kill()
            self.processus.wait()
            self.fermer_gdb()
            raise
        sans_mandataire = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(120):
            try:
                cibles = json.load(sans_mandataire.open(f"http://127.0.0.1:{port}/json"))
                page = next(c for c in cibles if c["type"] == "page")
                break
            except (OSError, StopIteration):
                if self.processus.poll() is not None:
                    self.fermer_gdb()
                    erreurs.seek(0)
                    raise RuntimeError(self.diagnostic(python, erreurs.read().decode(errors="replace"))) from None
                time.sleep(0.5)
        else:  # hôte lent, ou arrêté par gdb qui écrit encore sa pile : tué, gdb fini, pile gardée
            self.processus.kill()
            self.processus.wait()
            self.fermer_gdb()
            erreurs.seek(0)
            raise RuntimeError("QtWebEngine : pas de page DevTools en 60 s ; "
                               + self.diagnostic(python, erreurs.read().decode(errors="replace")))
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], suppress_origin=True)
        self.n = 0

    def diagnostic(self, python: str, stderr: str) -> str:
        """Pourquoi l'hôte est mort, pour le log qui garde l'erreur : code et signal, PID, heure, la commande qui lit son
        rapport de plantage, et son stderr ENTIER (borné). Chromium release meurt par IMMEDIATE_CRASH (SIGTRAP) sans
        rien écrire : seul coredumpctl dit alors quel fil est tombé (déploiement du 09/12/2026 15:38, « Chrome_InProcGp »,
        le GPU dans le processus, [MS-5]) ; cinq lignes de stderr n'en disaient rien."""
        import resource  # noqa: PLC0415
        import signal  # noqa: PLC0415

        code, pid = self.processus.returncode, self.processus.pid
        tue = f", {signal.Signals(-code).name}" if code < 0 and -code in signal.valid_signals() else ""
        lignes = stderr.strip().splitlines()
        coupe = f"[… {len(lignes) - 200} lignes plus haut]\n" if len(lignes) > 200 else ""
        pile = ("" if resource.getrlimit(resource.RLIMIT_CORE)[0] else
                " ; RLIMIT_CORE vaut 0 ici : pas de pile, seulement le fil tombé (TID)")
        if self.sans_gdb:
            gdb = f"sans gdb ({self.sans_gdb}) : une chute signal bloqué (fork de Chromium, [L-111]) restera muette\n"
        else:
            self.pile.seek(0)
            traces = self.pile.read().decode(errors="replace").strip().splitlines()
            gdb = (f"pile sous gdb ({len(traces)} lignes) :\n" + "\n".join(traces[:1500])
                   + (f"\n[… {len(traces) - 1500} lignes plus bas]" if len(traces) > 1500 else "") + "\n")
        return (f"{python} : QtWebEngine n'a pas démarré (code {code}{tue}), PID {pid}, mort vers "
                f"{time.strftime('%d/%m/%Y %H:%M:%S')} ; rapport : coredumpctl info --no-pager {pid}{pile}\n"
                f"{gdb}stderr de l'hôte ({len(lignes)} lignes) :\n{coupe}" + "\n".join(lignes[-200:]))

    # gdb ne s'arrête qu'aux signaux fatals : il écrit la pile du fil tombé puis de tous les fils, et repasse le signal à
    # l'hôte (faulthandler y écrit alors la pile Python, si le signal n'était pas bloqué ; le code de sortie reste celui
    # du signal). SIGTRAP en « nopass » : ses propres points d'arrêt (chargement d'une bibliothèque) tueraient l'hôte ; un
    # vrai SIGTRAP (IMMEDIATE_CRASH, [MS-5]) lui est rendu par « signal SIGTRAP ». Symboles chargés à la chute seulement.
    GDB = ("set pagination off", "set confirm off", "set auto-solib-add off", "set width 0",
           "handle all nostop noprint pass", "handle SIGINT nostop noprint pass",
           "handle SIGSEGV SIGBUS SIGILL SIGFPE SIGABRT stop print pass", "handle SIGTRAP stop print nopass",
           "continue", "sharedlibrary", "bt 40", "info threads", "thread apply all bt 15",
           "python gdb.execute('signal SIGTRAP' if gdb.selected_inferior().pid and "
           "int(gdb.parse_and_eval('$_siginfo.si_signo')) == 5 else 'continue')")

    def attacher_gdb(self):
        """gdb attaché à l'hôte avant qu'il ne charge Qt ([L-111], 10/12/2026). Chromium bloque tous les signaux autour de
        son fork() ; un SIGSEGV synchrone reçu bloqué, le noyau le remet à l'action par défaut : le gestionnaire de
        faulthandler ne tourne pas, trois rouges web_chromium_* n'avaient laissé que 3 lignes de stderr. gdb voit le signal
        avant le noyau. L'hôte (AMORCE) se déclare traçable par la sonde, puis attend sa ligne sur stdin."""
        import shutil  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        self.gdb, self.sans_gdb, self.pile = None, "", tempfile.TemporaryFile()  # lu par diagnostic()
        chemin = shutil.which("gdb")
        if not chemin:
            self.sans_gdb = "gdb absent"
        else:
            self.gdb = subprocess.Popen([chemin, "-q", "-nx", "-batch", *(a for c in self.GDB for a in ("-ex", c)),
                                         "-p", str(self.processus.pid)],
                                        stdin=subprocess.DEVNULL, stdout=self.pile, stderr=subprocess.STDOUT)
            fin = time.monotonic() + 30
            while self.gdb.poll() is None and time.monotonic() < fin:
                with open(f"/proc/{self.processus.pid}/status", encoding="utf-8") as f:
                    if f"TracerPid:\t{self.gdb.pid}\n" in f.read():  # gdb lui-même, pas un autre traceur
                        break
                time.sleep(0.05)
            else:
                self.fermer_gdb()
                self.pile.seek(0)
                self.sans_gdb = "gdb n'a pas pu s'attacher : " + " / ".join(
                    self.pile.read().decode(errors="replace").strip().splitlines()[-3:])
        try:
            self.processus.stdin.write(b"\n")
            self.processus.stdin.close()
        except BrokenPipeError:
            pass

    def fermer_gdb(self):
        """L'hôte mort ou arrêté, gdb finit seul (fin de sa liste) ; borné, puis tué : jamais d'orphelin."""
        if self.gdb is None:
            return
        try:
            self.gdb.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.gdb.kill()
            self.gdb.wait()

    DELAI = 60  # secondes sans réponse avant d'abandonner : sans borne, une page gelée figeait la sonde (un rejeu 2 h muet)

    def cdp(self, methode, **params):
        import websocket  # noqa: PLC0415

        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": methode, "params": params}))
        fin = time.monotonic() + self.DELAI  # une échéance, pas un délai par recv : un événement sans id ne la repousse pas
        while True:
            try:
                self.ws.settimeout(max(fin - time.monotonic(), 0.01))
                r = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                raise TimeoutError(f"{methode} : pas de réponse en {self.DELAI} s, la page ne répond plus") from None
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError(f"{methode} : {r['error']}")
                return r["result"]

    def execute_script(self, code):
        r = self.cdp("Runtime.evaluate", expression=f"(async () => {{ {code} }})()", awaitPromise=True,
                     returnByValue=True)
        return r["result"].get("value")

    def save_screenshot(self, chemin):
        Path(chemin).write_bytes(base64.b64decode(self.cdp("Page.captureScreenshot", format="png")["data"]))

    def quit(self):
        self.ws.close()
        self.processus.terminate()
        self.processus.wait()
        self.fermer_gdb()


if __name__ == "__main__":
    sys.exit(not main())
