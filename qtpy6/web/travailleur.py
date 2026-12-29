"""Un Web Worker Pyodide piloté depuis l'application Qt : ce qui tient lieu de sous-processus dans le navigateur, qui n'en
a pas. Qt-WASM tourne dans le fil de la page ; un calcul long, un programme de l'utilisateur, une boucle infinie y
gèleraient l'écran. Le worker les prend dans un fil à part, sans mémoire partagée : il ne se suspend pas et ne se
reprend pas, ``tuer()`` le termine (le seul « Arrêter » qu'un navigateur connaisse) et le suivant en relance un, Pyodide
compris (quelques secondes).

    Travailleur(indexURL, archives, module)   le worker : Pyodide (``indexURL``, le Pyodide ORDINAIRE, pas Pyodide-Qt),
                                              des archives zip dépaquetées dans le système de fichiers, un module importé
        appeler(fonction, *args, delai=None)  ``module.fonction(*args)`` dans le worker ; rend un numéro, la réponse
                                              revient par les signaux ``termine(numero, retour)``, ``erreur(numero, texte)``,
                                              ``expire(numero)`` (rien au bout de ``delai`` secondes) ; ce que la fonction
                                              imprime arrive au fil de l'eau par ``sortie(numero, texte)``
        tuer()                                termine le worker ; le prochain ``appeler`` en démarre un autre
    ProcessusWeb                              ``QProcess`` dans le navigateur (``qtpy6.QtCore.QProcess`` le désigne) :
                                              ``start(sys.executable, ["-u", "script.py", …])`` lance le script en
                                              ``__main__`` dans un worker neuf, ``write`` est son stdin (JSPI)
    configurer(indexURL, roues, filtre)       le Pyodide du worker, s'il ne vient pas de ``versions.json`` ; ``roues`` :
                                              des URL de roues (.whl) chargées dans le worker d'un ``ProcessusWeb`` au
                                              premier ``import`` de leur module — pour un module absent de la
                                              distribution (le sqlite3 de Pyodide-Qt) ; un programme qui ne l'importe
                                              pas ne paie rien, ni octets ni délai ; ``filtre`` : quels fichiers copier
                                              dans le worker (voir ``configurer``)
    prechauffer(modules)                      monte en réserve UN worker dont le Pyodide charge dès maintenant : le
                                              prochain ``ProcessusWeb.start()`` le consomme et épargne ``loadPyodide``
                                              (plusieurs secondes, l'essentiel du premier lancement) ; ``modules`` : ceux
                                              des ``roues`` que le programme importera sûrement, chargés eux aussi

Les arguments et les retours sont convertis entre Python et JavaScript (dict, list, str, nombres, None) : une fonction
du worker reçoit des listes et des dicts ordinaires et rend de même. Elle peut être ``async``.

Le worker est lu dans ce paquet (``js/travailleur.js``) et lancé depuis une URL ``blob:`` : ``indexURL`` et les URL des
archives sont rendues absolues ici, un worker né d'un blob n'ayant pas d'adresse à laquelle les rapporter."""

import asyncio
import enum
import importlib.resources
import io
import importlib.util
import itertools
import json
import os
import sys
import tempfile
import zipfile

from qtpy6.QtCore import QCoreApplication, QObject, QTimer, Signal  # QtCore en cours de chargement : il importe ce module pour QProcess
from qtpy6.web.preambule import _vers_python

REGLAGES = {}  # configurer() : indexURL, roues, filtre, simultanes
SIMULTANES = 4  # Workers vivants à la fois par défaut ([L-79], mesure de W1487 au DONE Lecteur de SmartTeacher)
# Le tas que les Workers d'une page se partagent (octets) : ils vivent dans UN processus de rendu, quand chaque programme
# du bureau a sa mémoire. Chaque Worker en a sa part, MEMOIRE_PAGE divisé par la borne des vivants, un ▶ seul aussi :
# au lancement rien ne dit si d'autres suivront (le premier programme d'un lot de correction part seul), et sa part ne
# se reprend plus une fois le calcul lancé. Au-delà, MemoryError, comme à la limite RLIMIT_AS du bureau (travailleur.js,
# qtpy6_part). Sans elle, quatre variantes de correction qui allouent sans fin montaient chacune à 620 Mo avant leur
# délai, et la page à 3 Go ([L-128], sonde W1716 de SmartTeacher, DONE Lecteur, d'où vient le seuil).
MEMOIRE_PAGE = 1 << 30
_VIVANTS: list = []  # les ProcessusWeb dont le Worker tourne
_FILE: list = []  # ceux qui attendent une place (``start`` au-delà de la borne), dans l'ordre
_URL_WORKER = None
_WASM = None  # la promesse du WebAssembly.Module de pyodide.asm.wasm, compilé une fois pour tous les Workers de la page
_FICHIERS_WORKER = ("preambule.py", "zmq_web.py", "threading_web.py", "psutil_web.py", "pyxel_web.py",
                    "memoire_partagee.py", "socket_web.py", "son_web.py")  # de qtpy6/web, ce que le préambule du worker importe


def _nouveau_worker():
    """Un Worker de module, qui reçoit les segments ``SharedMemory`` de la page (``memoire_partagee``)."""
    import js  # noqa: PLC0415
    from . import memoire_partagee  # noqa: PLC0415
    worker = js.Worker.new(_url_worker(), type="module")
    memoire_partagee.enregistrer_worker(worker)
    _envoyer_wasm(worker)
    return worker


def _envoyer_wasm(worker) -> None:
    """Le moteur de Pyodide (``pyodide.asm.wasm``) est compilé UNE fois par la page et transmis à chaque Worker, qui
    l'instancie sans le recompiler (``travailleur.js``, ``wasm_recu``). Chaque Worker le compilait pour lui seul : son
    code (≈ 16 Mo) restait dans le processus de rendu après sa fin, et 149 Workers de correction (sonde W1713,
    Chromium) montaient le plancher de la page de 0,5 à 1,2 Go ; module partagé : 0,7 Go (SmartTeacher [SE-37], DONE
    Lecteur). Une compilation qui échoue (type MIME, réseau) envoie ``None`` : le Worker reprend le chemin de Pyodide et
    le dit dans la console."""
    import js  # noqa: PLC0415
    global _WASM
    if _WASM is None:
        _WASM = js.WebAssembly.compileStreaming(js.fetch(_index_url() + "pyodide.asm.wasm"))
        _WASM.catch(lambda e: js.console.warn(f"qtpy6.web : pyodide.asm.wasm non compilé par la page ({e}), "
                                              "chaque Worker le compile"))
    _WASM.then(lambda m: worker.postMessage(js.Object.fromEntries([["wasm", m]])),
               lambda _e: worker.postMessage(js.Object.fromEntries([["wasm", None]])))


_RESERVE = None  # prechauffer() : (worker, indexURL) — un worker neuf dont le Pyodide charge, consommé par le prochain start()


def configurer(indexURL, roues=(), filtre=None, simultanes=None):
    """Ce que ``ProcessusWeb()`` utilise : le Pyodide du worker (``indexURL`` ; sans appel, celui de ``versions.json``),
    des URL de roues (.whl) que le worker charge au premier ``import`` de leur module — le nom de distribution du
    fichier (``sqlite3-1.0.0-….whl`` → ``sqlite3``) ; paresseux : un script qui n'importe pas le module ne télécharge
    rien, le préchauffage seulement celles qu'on lui nomme (``prechauffer(modules)``). ``filtre`` : quels FICHIERS
    copier dans le worker — ``filtre(chemin absolu) -> bool``, appelé pour chaque fichier des dossiers embarqués
    (script, cwd, temporaire) ; ``None`` les copie tous. Les dossiers eux-mêmes sont toujours créés : l'application écarte ainsi ce que l'enfant
    n'importe jamais (polices, données du parent) au lieu de le zipper à chaque ``start``. ``simultanes`` : combien de
    Workers vivent à la fois (``SIMULTANES`` sans valeur) ; au-delà, ``start`` attend une place ([L-79])."""
    REGLAGES.update(indexURL=indexURL, roues=tuple(roues), filtre=filtre, simultanes=simultanes)


def prechauffer(modules=()):
    """Monte en réserve UN worker neuf dont le Pyodide (``configurer``, sinon ``versions.json``) charge dès maintenant :
    le prochain ``ProcessusWeb.start()`` du même Pyodide le consomme au lieu de tout payer (``loadPyodide``, plusieurs
    secondes). À appeler aux moments calmes — le programme affiché, le précédent arrêté. Idempotent tant que la réserve
    n'est pas consommée ; un worker de réserve n'a JAMAIS exécuté de code, et un worker consommé n'y revient jamais.
    Si son chargement a échoué (Pyodide injoignable), l'échec ressort en erreur du ``start`` qui le consomme, et le
    ``start`` suivant repart à froid, comme sans réserve.

    ``modules`` : ceux des ``roues`` de ``configurer`` que le programme importera à coup sûr. Leur roue est installée dans
    la réserve après Pyodide, hors du chemin du ``start`` ; une roue qui n'a pas pu l'être reste chargée au premier
    import, comme sans réserve. Rappeler avec d'autres modules les ajoute à la réserve existante."""
    global _RESERVE
    from pyodide.ffi import create_proxy  # noqa: PLC0415

    indexURL = _index_url()
    roues = _roues()
    urls = [roues[m] for m in modules if m in roues]
    if _RESERVE is not None and _RESERVE[1] != indexURL:  # l'indexURL a changé (configurer) : ce worker ne servira plus
        _RESERVE[0].terminate()
        _detruire(_RECEPTEUR_RESERVE)
        _RESERVE = None
    if _RESERVE is None:
        _RESERVE = (_nouveau_worker(), indexURL)
        _RESERVE[0].onmessage = _RECEPTEUR_RESERVE[0] = create_proxy(_reserve_morte(_RESERVE[0]))  # détruit au start
    elif not urls:
        return
    _RESERVE[0].postMessage(_objet({"prechauffer": {"indexURL": indexURL, "roues": urls}}))


def _noter(texte: str) -> None:
    """Une ligne dans la boîte noire de la page : lancement et fin de chaque programme, pour qu'une page tuée sans être
    quittée dise lequel tournait encore à sa mort ([L-79])."""
    from qtpy6 import boite_noire  # noqa: PLC0415

    boite_noire.noter(texte)


def _detruire(recepteurs: list) -> None:
    """Le proxy d'un récepteur qui ne servira plus, détruit (un PyProxy n'est jamais libéré seul : il garderait son
    ``ProcessusWeb``, tampons compris, dans le tas WebAssembly de la page à chaque programme lancé, [L-79] W1487)."""
    recepteur, recepteurs[0] = recepteurs[0], None
    if recepteur is not None and hasattr(recepteur, "destroy"):
        recepteur.destroy()


_RECEPTEUR_RESERVE: list = [None]  # le proxy du récepteur de la réserve, détruit quand un start la consomme


def _reserve_morte(worker):
    """Le récepteur d'un worker de réserve : un Pyodide mort pendant son chargement (``on_fatal`` de travailleur.js :
    ``{fin}`` ou ``{erreur}``, Worker fermé) quitte la réserve, et le prochain ``start`` repart à froid."""
    def recevoir(evenement):
        global _RESERVE
        m = evenement.data.to_py()
        if _RESERVE is not None and _RESERVE[0] is worker and ("fin" in m or "erreur" in m):
            _RESERVE = None
    return recevoir


def _index_url():
    import js  # noqa: PLC0415

    return js.URL.new(REGLAGES.get("indexURL") or _pyodide(), js.location.href).href


def _roues():
    """``{module: url absolue}`` des roues de ``configurer`` — le module est le nom de distribution du fichier."""
    import js  # noqa: PLC0415

    return {url.rsplit("/", 1)[-1].partition("-")[0]: js.URL.new(url, js.location.href).href
            for url in REGLAGES.get("roues") or ()}


def _url_worker():
    global _URL_WORKER
    if _URL_WORKER is None:
        import js  # noqa: PLC0415

        source = importlib.resources.files(__package__).joinpath("js/travailleur.js").read_text(encoding="utf-8")
        _URL_WORKER = js.URL.createObjectURL(js.Blob.new([source], type="text/javascript"))
    return _URL_WORKER


class Travailleur(QObject):
    pret = Signal()
    sortie = Signal(int, str)
    termine = Signal(int, object)
    erreur = Signal(int, str)
    expire = Signal(int)

    def __init__(self, indexURL, archives, module, cwd="/home/pyodide", parent=None):
        super().__init__(parent)
        self.indexURL, self.archives, self.module, self.cwd = indexURL, list(archives), module, cwd
        self.worker, self.numeros, self.en_cours = None, itertools.count(1), {}  # en_cours : numéro -> minuteur ou None

    @property
    def actif(self):
        return self.worker is not None

    def demarrer(self):
        """Le worker : Pyodide, les archives, le module. Le signal ``pret`` quand il peut répondre ; les appels faits avant
        attendent dans sa file."""
        import js  # noqa: PLC0415
        from pyodide.ffi import create_proxy  # noqa: PLC0415

        absolu = lambda url: js.URL.new(url, js.location.href).href  # noqa: E731
        self.worker = _nouveau_worker()
        self._recepteur = create_proxy(self._recevoir)  # gardé : un proxy sans référence Python est détruit
        self.worker.onmessage = self._recepteur
        self._poster({"init": {"indexURL": absolu(self.indexURL), "module": self.module, "cwd": self.cwd,
                               "archives": [{"url": absolu(url), "dossier": dossier} for url, dossier in self.archives]}})

    def appeler(self, fonction, *args, delai=None):
        """``module.fonction(*args)`` dans le worker (démarré au besoin) ; rend le numéro de l'appel, sous lequel les signaux
        répondent. ``delai`` en secondes : passé, ``expire(numero)`` est émis et la réponse qui arriverait ensuite est ignorée."""
        if self.worker is None:
            self.demarrer()
        numero = next(self.numeros)
        self.en_cours[numero] = None
        if delai:
            minuteur = self.en_cours[numero] = QTimer(self, singleShot=True, interval=int(delai * 1000))
            minuteur.setProperty("numero", numero)
            minuteur.timeout.connect(self._expirer)
            minuteur.start()
        self._poster({"appel": {"id": numero, "fonction": fonction, "args": list(args)}})
        return numero

    def tuer(self):
        """Termine le worker (et ce qu'il exécutait) ; les appels en cours n'auront pas de réponse."""
        if self.worker is not None:
            self.worker.terminate()
            self.worker = None
            for numero in list(self.en_cours):
                self._clore(numero)

    def _poster(self, message):
        import js  # noqa: PLC0415
        from pyodide.ffi import to_js  # noqa: PLC0415

        self.worker.postMessage(to_js(message, dict_converter=js.Object.fromEntries))

    def _clore(self, numero):
        """L'appel est fini, quelle qu'en soit l'issue ; False s'il ne l'attendait plus (expiré, ou worker tué)."""
        if numero not in self.en_cours:
            return False
        minuteur = self.en_cours.pop(numero)
        if minuteur is not None:
            minuteur.stop()
        return True

    def _expirer(self):
        numero = self.sender().property("numero")
        if self._clore(numero):
            self.expire.emit(numero)

    def _recevoir(self, evenement):
        m = evenement.data.to_py()
        numero = m.get("id")
        if m.get("pret"):
            self.pret.emit()
        elif "sortie" in m:
            self.sortie.emit(numero, m["sortie"])
        elif numero is None:  # le worker lui-même est tombé (Pyodide injoignable, archive introuvable) : tout appel échoue
            en_cours = list(self.en_cours) or [0]
            self.tuer()
            for n in en_cours:
                self.erreur.emit(n, m["erreur"])
        elif self._clore(numero):
            if "retour" in m:
                self.termine.emit(numero, m["retour"])
            else:
                self.erreur.emit(numero, m["erreur"])


class ProcessusWeb(QObject):
    """La surface de ``QProcess`` dans le navigateur : ``start(sys.executable, ["-u", "enfant.py", ...])`` lance vraiment
    ``enfant.py`` dans un Web Worker, sous le Pyodide ordinaire (``versions.json``), avec une copie du dossier du script
    (au même chemin : ses imports et son ``__file__`` sont ceux du bureau), de son dossier de travail et du dossier
    temporaire (``tempfile`` : là qu'un parent dépose ce qu'il passe à l'enfant), et ``sys.argv``. Le worker n'a que ces
    copies : ce que l'enfant écrit ne revient pas. Ce que ``write`` envoie est son stdin, qu'il lit comme sur le bureau
    (``input()``, ``sys.stdin.readline()`` attendent : JSPI, ``run_sync``) ; ``closeWriteChannel`` lui donne la fin de
    fichier ; ce qu'il imprime se lit par ``readAllStandardOutput`` et ``readAllStandardError`` après les signaux
    ``readyRead…``, ou tout par la sortie standard avec ``MergedChannels`` ; ``finished(code, statut)`` quand il se termine, ou
    après ``kill``. Un ``start`` après ``kill`` en relance un neuf, comme un vrai processus."""

    readyReadStandardOutput = Signal()
    readyReadStandardError = Signal()
    errorOccurred = Signal(object)

    # Les énumérations de Qt, valeurs comprises, et leurs membres aussi à plat sur la classe comme PySide6 les sert
    # (``QProcess.MergedChannels``) : Spyder les lit dès la définition de ses classes (``@Slot(QProcess.ProcessError)``).
    ProcessChannelMode = enum.IntEnum("ProcessChannelMode", dict(
        SeparateChannels=0, MergedChannels=1, ForwardedChannels=2, ForwardedOutputChannel=3, ForwardedErrorChannel=4))
    ProcessError = enum.IntEnum("ProcessError", dict(
        FailedToStart=0, Crashed=1, Timedout=2, ReadError=3, WriteError=4, UnknownError=5))
    ProcessState = enum.IntEnum("ProcessState", dict(NotRunning=0, Starting=1, Running=2))
    ExitStatus = enum.IntEnum("ExitStatus", dict(NormalExit=0, CrashExit=1))
    ProcessChannel = enum.IntEnum("ProcessChannel", dict(StandardOutput=0, StandardError=1))
    InputChannelMode = enum.IntEnum("InputChannelMode", dict(ManagedInputChannel=0, ForwardedInputChannel=1))
    locals().update({m.name: m for e in (ProcessChannelMode, ProcessError, ProcessState, ExitStatus, ProcessChannel,
                                         InputChannelMode) for m in e})
    finished = Signal(int, ExitStatus)  # comme QProcess ; après ExitStatus, qu'il nomme
    started = Signal()  # comme QProcess : le Worker lancé, après une attente en file s'il y en a eu une

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker, self.dossier_travail, self.environnement, self._interruption = None, None, {}, None
        self.tampons, self.fusion = {"sortie": b"", "sortie_erreur": b""}, False
        self._en_file: list = []  # les messages (stdin, zmq, signal) d'un processus en file, postés à son lancement

    def setProcessChannelMode(self, mode):
        self.fusion = mode == self.ProcessChannelMode.MergedChannels

    def setWorkingDirectory(self, dossier):
        self.dossier_travail = dossier

    def setProcessEnvironment(self, env: "dict[str, str] | QProcessEnvironment") -> None:
        """L'environnement du programme dans le worker (``os.environ``) : un dict, ou un ``QProcessEnvironment``."""
        if not isinstance(env, dict):
            env = dict(ligne.split("=", 1) for ligne in env.toStringList())
        self.environnement = env

    def processEnvironment(self) -> "QProcessEnvironment":
        """Comme ``QProcess`` : vide tant que ``setProcessEnvironment`` n'a rien posé (client LSP de Spyder)."""
        from qtpy6.QtCore import QProcessEnvironment
        env = QProcessEnvironment()
        for nom, valeur in self.environnement.items():
            env.insert(nom, valeur)
        return env

    def setStandardOutputFile(self, _fichier: str, *_mode) -> None:
        """Accepté et sans effet : le worker n'écrit pas dans les fichiers du parent (journaux du client LSP)."""

    setStandardErrorFile = setStandardOutputFile

    @staticmethod
    def startDetached(programme="", arguments=(), *_):  # noqa: N802
        """Relancer l'application elle-même (``applicationFilePath()``, ou l'interpréteur qui la porte) avec d'autres
        options, comme on redémarre un programme de bureau : la page se rouvre à l'adresse de ces options
        (``page_des_options``). Un navigateur ne lance pas d'autre programme détaché : ``(False, 0)``."""
        import js  # noqa: PLC0415

        from . import page_des_options  # noqa: PLC0415

        app = QCoreApplication.instance()
        if str(programme) not in {sys.executable, sys.argv[0], app.applicationFilePath() if app else ""}:
            return False, 0
        js.location.search = page_des_options(arguments)
        return True, 0

    def start(self, programme="", arguments=(), *_):
        global _RESERVE
        import js  # noqa: PLC0415
        from pyodide.ffi import create_proxy, to_js  # noqa: PLC0415

        self._code_sortie = 0  # comme QProcess : exitCode remis à zéro au démarrage (l'erreur, elle, reste)
        cible, argv = _commande(arguments)
        cwd = os.path.abspath(self.dossier_travail or os.getcwd())
        dossier = a_zipper = os.path.dirname(os.path.abspath(cible))
        if argv[0] == "-m":
            dossier = a_zipper = _source_module(cible, cwd)
        web = os.path.dirname(os.path.abspath(__file__))
        zip_ = to_js(_zipper([a_zipper, cwd, tempfile.gettempdir()], REGLAGES.get("filtre"),
                             [os.path.join(web, f) for f in _FICHIERS_WORKER]))
        self._lancement = {"zip": zip_, "roues": _roues(), "env": self.environnement, "web": web,
                           "dossier": dossier, "argv": argv, "cwd": cwd}
        _FILE.append(self)
        _placer()

    def _lancer(self) -> None:
        """Le Worker de ce processus, à sa place (``_placer``) : la réserve préchauffée ou un neuf, puis ce qui attendait."""
        global _RESERVE
        import js  # noqa: PLC0415
        from pyodide.ffi import create_proxy  # noqa: PLC0415

        lancement, self._lancement = self._lancement, None
        indexURL = _index_url()
        if _RESERVE is not None and _RESERVE[1] == indexURL:  # le worker préchauffé : son Pyodide charge depuis prechauffer()
            self.worker, _RESERVE = _RESERVE[0], None
            self.worker.onmessage = None
            _detruire(_RECEPTEUR_RESERVE)
        else:
            self.worker = _nouveau_worker()
        self._pid = next(ProcessusWeb._pids)
        _psutil_web("inscrire", self._pid)
        self._recepteur = create_proxy(self._recevoir)
        self.worker.onmessage = self._recepteur
        # Page isolée (COOP/COEP, sw.js ``isoler``) : un octet partagé où ``signaler`` écrit, que Pyodide lit à chaque
        # bytecode (``setInterruptBuffer``) : SIGINT arrête aussi un calcul qui ne dort jamais
        self._interruption = js.Uint8Array.new(js.SharedArrayBuffer.new(1)) if getattr(js, "crossOriginIsolated", False) \
            else None
        _VIVANTS.append(self)
        part = MEMOIRE_PAGE // (REGLAGES.get("simultanes") or SIMULTANES)
        self.worker.postMessage(_objet({"lancer": {**lancement, "indexURL": indexURL, "interruption": self._interruption,
                                                   "part": part}}),
                                [lancement["zip"].buffer])
        en_file, self._en_file = self._en_file, []
        for message in en_file:
            self._poster(message)
        _noter(f"programme {self._pid} lancé : {' '.join(lancement['argv'])[-120:]}")
        self.started.emit()

    def _poster(self, message: dict) -> None:
        """Au Worker s'il tourne, en attente s'il est en file ; rien après sa fin."""
        if self.worker is not None:
            self.worker.postMessage(_objet(message))
        elif self in _FILE:
            self._en_file.append(message)

    def write(self, octets):
        self._poster({"entree": bytes(octets).decode("utf-8")})
        return len(octets)

    def _poster_zmq(self, message: dict) -> None:
        """Un message de ``zmq_web`` pour le noyau qui tourne dans ce worker."""
        self._poster({"zmq": message})

    def signaler(self, sig: int) -> None:
        """Un signal qui ne termine pas le processus (SIGINT…), livré au gestionnaire Python du Worker : page isolée, par
        l'octet partagé, au prochain bytecode, comme sur un bureau ; sinon au prochain ``time.sleep``
        (``preambule._doubler_sleep``), et un calcul qui ne dort jamais ne le voit pas."""
        if self.worker is None:
            return
        if self._interruption is not None:
            self._interruption[0] = int(sig)
        else:
            self.worker.postMessage(_objet({"signal": int(sig)}))

    def closeWriteChannel(self):
        self._poster({"entree": None})

    def state(self) -> "ProcessusWeb.ProcessState":
        if self in _FILE:
            return self.ProcessState.Starting
        return self.ProcessState.Running if self.worker is not None else self.ProcessState.NotRunning

    def error(self) -> "ProcessusWeb.ProcessError":
        """Comme QProcess : UnknownError tant que rien n'a échoué, FailedToStart si le Worker n'a pas pu naître."""
        return getattr(self, "_derniere_erreur", self.ProcessError.UnknownError)

    def exitCode(self) -> int:
        """Comme QProcess : 0 tant que le Worker n'a pas fini, puis son code de sortie."""
        return getattr(self, "_code_sortie", 0)

    _pids = itertools.count(30000)  # les pid factices des Workers (ceux de Popen partent de 40000)

    def processId(self) -> int:
        """Comme QProcess : le pid tant que le Worker tourne (vivant pour psutil_web), 0 sinon."""
        return getattr(self, "_pid", 0) if self.worker is not None else 0

    def readAllStandardOutput(self):
        return self._vider("sortie")

    def readAllStandardError(self):
        return self._vider("sortie_erreur")

    def _vider(self, canal):
        octets, self.tampons[canal] = self.tampons[canal], b""
        return octets

    def kill(self):
        if self in _FILE:  # jamais lancé : retiré de la file, ``finished`` comme pour un tué
            _FILE.remove(self)
            self._lancement, self._en_file = None, []
        elif self.worker is None:
            return
        else:
            self._mourir()
        # comme QProcess : ``finished`` après le retour de ``kill`` ; ``self`` en contexte : rien si l'objet est détruit
        # entre-temps (client LSP de Spyder, jalon 8d : « Signal source has been deleted »)
        QTimer.singleShot(0, self, lambda: self.finished.emit(0, self.ExitStatus.CrashExit))

    close = kill  # ``QProcess.close`` tue le processus (client LSP de Spyder : ``transport.close()``)

    def waitForFinished(self, _msecs: int = 30000) -> bool:
        """Vrai une fois tué (``close``/``kill`` puis ``waitForFinished(1000)`` : arrêt du client LSP de Spyder) ; un
        Worker qui tourne encore ne s'attend pas ici, faux tout de suite, comme un délai dépassé."""
        return self.worker is None

    def waitForStarted(self, _msecs: int = 30000) -> bool:
        """Vrai dès que le Worker est lancé (``state()`` Running dès ``start``) : rien à attendre ; faux sans processus."""
        return self.worker is not None

    def _mourir(self, fin: str = "tué") -> None:
        from . import memoire_partagee  # noqa: PLC0415

        _noter(f"programme {getattr(self, '_pid', 0)} {fin}")
        self.worker.terminate()
        self.worker.onmessage = None
        memoire_partagee.oublier_worker(self.worker)
        self.worker = None
        if self in _VIVANTS:
            _VIVANTS.remove(self)
        _placer()
        recepteur, self._recepteur = getattr(self, "_recepteur", None), None
        if recepteur is not None:  # appelé depuis ce récepteur même (« fin ») : détruit après son retour
            asyncio.get_event_loop().call_soon(_detruire, [recepteur])
        _psutil_web("retirer", getattr(self, "_pid", 0))
        zmq_web = sys.modules.get("qtpy6.web.zmq_web")
        if zmq_web is not None:  # plus de battement de cœur répondu pour lui : jupyter_client le voit mort
            zmq_web.oublier(self)

    def _recevoir(self, evenement):
        m = evenement.data.to_py()
        if "zmq" in m:  # le noyau parle à la page : ``recevoir`` apprend d'où (ce processus) à qui répondre
            from . import zmq_web  # noqa: PLC0415

            zmq_web.recevoir(self, _vers_python(m["zmq"]))
            return
        for canal in ("sortie", "sortie_erreur"):
            if m.get(canal):  # le décodeur au fil de l'eau rend "" sur un caractère coupé
                self._arrive(canal, m[canal])
        if "fin" in m:
            self._mourir(f"fini : code {m['fin']}")
            self._code_sortie = m["fin"]
            self.finished.emit(m["fin"], self.ExitStatus.NormalExit)
        elif "erreur" in m:  # Pyodide injoignable, JSPI absent : le processus n'a pas pu naître
            self._erreur(0, m["erreur"])

    def _arrive(self, canal, texte):
        if self.fusion:
            canal = "sortie"
        self.tampons[canal] += texte.encode("utf-8")
        (self.readyReadStandardOutput if canal == "sortie" else self.readyReadStandardError).emit()

    def _erreur(self, _, texte):
        self._derniere_erreur = self.ProcessError.FailedToStart
        self._arrive("sortie_erreur", f"\n■ {texte}\n")
        self.kill()  # le worker ne servira plus : le prochain ``start`` en relance un


def _placer() -> None:
    """Lance les processus en file, dans l'ordre, tant que les Workers vivants restent sous la borne ([L-79], W1487) :
    une correction de SmartTeacher lance un programme par variante testée (45), autant à la fois que de cœurs, et
    chaque Worker est un Pyodide de 34 à 57 Mo dans le processus de rendu de la page (pic de 2,1 Go à 20 à la fois)."""
    borne = REGLAGES.get("simultanes") or SIMULTANES
    while _FILE and len(_VIVANTS) < borne:
        _FILE.pop(0)._lancer()


def _psutil_web(fonction: str, pid: int) -> None:
    """``psutil_web.inscrire`` / ``retirer`` du pid d'un Worker, si la doublure est là."""
    try:
        from . import psutil_web  # noqa: PLC0415
    except ImportError:
        return
    getattr(psutil_web, fonction)(pid)


def _commande(arguments) -> "tuple[str, list[str]]":
    """``(chemin du script ou nom du module, argv)`` d'une ligne de commande Python : les options d'une lettre sans
    argument (``-u``, ``-B``…) et ``-X``/``-W`` (avec leur valeur) sont sans objet dans le worker ; ``-m module`` donne ``argv[0] == "-m"``."""
    args = list(arguments)
    while args and args[0].startswith("-") and args[0] != "-m":
        if args[0] == "-c":
            raise ValueError(f"ProcessusWeb : l'option {args[0]} n'est pas prise en charge")
        option = args.pop(0)
        if option in ("-X", "-W") and args:  # ``-X utf8``, ``-W error`` : l'argument est le suivant (``-Xutf8`` : collé)
            args.pop(0)
    if not args:
        raise ValueError("ProcessusWeb : ni script ni -m module à lancer")
    if args[0] == "-m":
        return args[1], args
    return args[0], [os.path.abspath(args[0]), *args[1:]]


def _source_module(nom: str, cwd: str) -> str:
    """L'entrée du ``sys.path`` de la page d'où ``-m nom`` s'importe (``find_spec``) : zippée entière (``configurer(filtre=…)``
    l'allège) et mise dans le ``sys.path`` du worker, comme un sous-processus du bureau voit tout son ``site-packages`` — le
    paquet seul ne suffit pas, un noyau importe ses voisins (ipykernel, IPython…). Introuvable : le dossier de travail,
    comme un ``-m`` d'un module local."""
    try:
        spec = importlib.util.find_spec(nom.partition(".")[0])
    except (ImportError, ValueError):
        spec = None
    if spec is not None and spec.submodule_search_locations:
        return os.path.dirname(list(spec.submodule_search_locations)[0])
    if spec is not None and spec.origin and os.path.isfile(spec.origin):
        return os.path.dirname(spec.origin)
    return cwd


def _zipper(dossiers, filtre=None, isoles=()) -> bytes:
    """Les ``dossiers``, zippés sans compression avec leurs chemins depuis la racine (le worker les dépaquette au même
    endroit) ; un fichier de deux dossiers imbriqués n'y est qu'une fois. Les dossiers aussi ont leur entrée : un dossier
    vide que le parent a créé pour l'enfant (``tempfile.mkdtemp``) doit exister de l'autre côté. ``filtre`` ne s'applique
    qu'aux fichiers : il écarte ceux pour lesquels il rend faux. ``isoles`` : des fichiers isolés, ajoutés tels quels."""
    tampon, vus = io.BytesIO(), set()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_STORED) as z:
        for dossier in dossiers:
            for racine, sous, fichiers in os.walk(dossier):
                sous[:] = [d for d in sous if d != "__pycache__"]
                retenus = [f for f in fichiers if filtre is None or filtre(os.path.join(racine, f))]
                for chemin in [racine, *(os.path.join(racine, f) for f in retenus)]:
                    if chemin not in vus:
                        vus.add(chemin)
                        z.write(chemin, os.path.relpath(chemin, "/"))
        for chemin in map(os.fspath, isoles):
            if chemin not in vus:
                vus.add(chemin)
                z.write(chemin, os.path.relpath(chemin, "/"))
    return tampon.getvalue()


def _pyodide():
    return json.loads(importlib.resources.files(__package__).joinpath("versions.json").read_text())["pyodide"]["url"]


def _objet(message):
    import js  # noqa: PLC0415
    from pyodide.ffi import to_js  # noqa: PLC0415

    return to_js(message, dict_converter=js.Object.fromEntries)
