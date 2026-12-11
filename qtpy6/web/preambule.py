"""Ce que le Web Worker de ``ProcessusWeb`` exécute avant le programme (``js/travailleur.js`` le charge par son chemin) :
de quoi faire tourner dans le Worker un noyau Jupyter (ipykernel, spyder_kernels) qui parle pyzmq et ``threading`` à la
page. Python pur, sans Qt : ``js`` et ``pyodide`` ne sont importés que dans les fonctions, ce qui laisse les tests natifs
l'importer avec de faux modules.

    installer(dossier_web)   rend ``qtpy6.web.zmq_web`` et ``threading_web`` importables SANS exécuter ``qtpy6/__init__.py``
                             (il importe Qt, absent du Worker : deux paquets factices ``qtpy6`` et ``qtpy6.web`` dont le
                             ``__path__`` est le dossier zippé), pose leurs crochets (``attendre`` suspendu par JSPI,
                             ``plus_tard`` sur la boucle asyncio, ``poster`` vers la page) et les installe ; ``zmq`` et
                             ``threading`` sont alors ceux de qtpy6
    recevoir_page(message)   ce que ``travailleur.js`` appelle pour un ``{zmq}`` reçu de la page
    _vers_python(obj)        octets et conteneurs ramenés à des types Python ordinaires (voir plus bas)"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import types
from typing import Any, Callable


def _vers_python(obj: Any) -> Any:
    """Ce qui traverse ``postMessage`` revient en JsProxy, memoryview (Uint8Array) ou conteneurs : ``bytes`` pour tout
    tampon, ``list`` pour les séquences, ``dict`` pour les objets ; le reste (nombres, str, None) tel quel."""
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return bytes(obj)
    if isinstance(obj, dict):
        return {cle: _vers_python(valeur) for cle, valeur in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_vers_python(valeur) for valeur in obj]
    if isinstance(obj, (set, frozenset)):
        return {_vers_python(valeur) for valeur in obj}
    if hasattr(obj, "to_py"):
        return _vers_python(obj.to_py())
    return obj


def _attendre(condition: Callable[[], bool], delai_ms: int | None) -> bool:
    """Suspend le Python du Worker (JSPI) par pas de 10 ms jusqu'à ``condition()`` ou l'échéance ; la boucle asyncio, donc
    les messages de la page, continue pendant ce temps."""
    from pyodide.ffi import run_sync  # noqa: PLC0415

    fin = None if delai_ms is None or delai_ms < 0 else time.monotonic() + delai_ms / 1000
    while not condition() and (fin is None or time.monotonic() < fin):
        run_sync(asyncio.sleep(0.01))
    return condition()


def _boucle() -> asyncio.AbstractEventLoop:
    """La boucle courante (la WebLoop de Pyodide dans le Worker) ; sans boucle posée, une neuve, posée : depuis Python
    3.14, ``get_event_loop()`` lève au lieu d'en créer une (« There is no current event loop »)."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        pass
    try:
        return asyncio.get_event_loop()
    except RuntimeError:
        neuve = asyncio.new_event_loop()
        asyncio.set_event_loop(neuve)
        return neuve


def _plus_tard(fonction: Callable[[], Any], delai_ms: int = 0) -> None:
    _boucle().call_later(delai_ms / 1000, fonction)


_en_attente: list[int] = []  # SIGINT reçus hors du fil qui a posé le gestionnaire, livrés à son prochain time.sleep
_cible: list[Any] = [None]  # le fil qui a posé le gestionnaire de SIGINT (None : le principal)


def _fil_cible() -> bool:
    import threading  # noqa: PLC0415 - celui de qtpy6 une fois installé

    return threading.current_thread() is (_cible[0] or threading.main_thread())


def _doubler_signal() -> None:
    """Sur un bureau, un signal n'interrompt que le fil principal. Ici tous les fils (ceux d'ipykernel compris) tournent
    sur le seul fil du Worker, et Pyodide (``setInterruptBuffer``) appelle le gestionnaire de SIGINT dans celui qui
    exécute du bytecode à ce moment : souvent un fil d'ipykernel qui veille pendant que le programme dort (mesuré, 12/11 :
    signal consommé, programme jamais interrompu). ``signal.signal(SIGINT, h)`` pose donc un relais : ``h`` dans le fil qui
    l'a posé (ipykernel le pose dans celui de l'exécution), sinon le signal attend son prochain ``time.sleep``."""
    import signal  # noqa: PLC0415

    signal_, getsignal = signal.signal, signal.getsignal

    def signal_double(sig: int, gestionnaire: Any) -> Any:
        gestionnaire = getattr(gestionnaire, "__wrapped__", gestionnaire)
        if sig != signal.SIGINT or not callable(gestionnaire):
            return getattr(signal_(sig, gestionnaire), "__wrapped__", None) or getsignal(sig)
        import threading  # noqa: PLC0415

        _cible[0] = threading.current_thread()

        def relais(s: int, cadre: Any) -> Any:
            if _fil_cible():
                return gestionnaire(s, cadre)
            _en_attente.append(s)
            return None

        relais.__wrapped__ = gestionnaire
        precedent = signal_(sig, relais)
        return getattr(precedent, "__wrapped__", precedent)

    signal.signal = signal_double
    signal.getsignal = lambda sig: getattr(getsignal(sig), "__wrapped__", getsignal(sig))


def _livrer_signaux() -> None:
    """Les signaux envoyés par la page (``Popen.send_signal`` : ``{signal: n}``, gardés dans ``self.signaux`` par
    travailleur.js) : le gestionnaire Python de chacun, appelé ici, dans la pile du programme. Celui de SIGINT, par défaut
    ou posé par ipykernel pendant une exécution, lève ``KeyboardInterrupt``."""
    import js  # noqa: PLC0415
    import signal  # noqa: PLC0415

    while _en_attente and _fil_cible():
        sig = _en_attente.pop(0)
        gestionnaire = signal.getsignal(sig)
        if callable(gestionnaire):
            gestionnaire(sig, sys._getframe(1))
    signaux = getattr(js, "signaux", None)
    while signaux is not None and signaux.length:
        sig = int(signaux.shift())
        gestionnaire = signal.getsignal(sig)
        if callable(gestionnaire):
            gestionnaire(sig, sys._getframe(1))


def _doubler_sleep() -> None:
    """``time.sleep`` suspend le Worker (JSPI) au lieu de le bloquer : les messages de la page (zmq, signaux) passent
    pendant l'attente, et les signaux reçus sont livrés au réveil (une boucle ``while True: time.sleep(…)`` s'interrompt)."""
    from pyodide.ffi import can_run_sync, run_sync  # noqa: PLC0415

    from qtpy6.web import memoire_partagee  # noqa: PLC0415

    sleep = time.sleep

    def sleep_(secs: float) -> None:
        if can_run_sync():
            run_sync(asyncio.sleep(secs))
        else:  # sans JSPI, la minuterie de memoire_partagee ne passe pas : les segments se réconcilient ici
            memoire_partagee.reconcilier()
            sleep(secs)
            memoire_partagee.reconcilier()
        _livrer_signaux()

    time.sleep = sleep_


def _poster(destination: Any, message: dict[str, Any]) -> None:
    """Dans le Worker, la seule destination est la page : ``destination`` n'est pas lue."""
    import js  # noqa: PLC0415
    from pyodide.ffi import to_js  # noqa: PLC0415

    js.postMessage(to_js({"zmq": message}, dict_converter=js.Object.fromEntries))


def recevoir_page(message: Any) -> None:
    from qtpy6.web import zmq_web  # noqa: PLC0415

    zmq_web.recevoir(None, _vers_python(message))


def _garde_vie(boucle: asyncio.AbstractEventLoop) -> None:
    """Sur la WebLoop de Pyodide ``run_forever()`` rend la main aussitôt et ``stop()`` ne fait rien : ipykernel
    (``io_loop.start()``) laisserait finir le programme, donc le Worker. ``run_forever`` devient une attente suspendue
    (JSPI) sur un Future que ``stop()`` résout."""
    from pyodide.ffi import run_sync  # noqa: PLC0415

    futur: list[asyncio.Future] = []

    def run_forever() -> None:
        futur[:] = [boucle.create_future()]
        run_sync(futur[0])

    def stop() -> None:
        if futur and not futur[0].done():
            futur[0].set_result(None)

    boucle.run_forever, boucle.stop = run_forever, stop


# Les numéros de Linux, tous nommés comme au bureau : un programme qui pose une limite que le Worker ne sait pas tenir
# (RLIMIT_CPU…) reçoit ValueError de ``setrlimit``, pas AttributeError en la nommant (verifier.py de SmartTeacher, W1466).
_RLIMITS = {"RLIMIT_CPU": 0, "RLIMIT_FSIZE": 1, "RLIMIT_DATA": 2, "RLIMIT_STACK": 3, "RLIMIT_CORE": 4, "RLIMIT_RSS": 5,
            "RLIMIT_NPROC": 6, "RLIMIT_NOFILE": 7, "RLIMIT_MEMLOCK": 8, "RLIMIT_AS": 9, "RLIMIT_LOCKS": 10,
            "RLIMIT_SIGPENDING": 11, "RLIMIT_MSGQUEUE": 12, "RLIMIT_NICE": 13, "RLIMIT_RTPRIO": 14, "RLIMIT_RTTIME": 15}
RLIMIT_AS, RLIMIT_NOFILE, RLIM_INFINITY = _RLIMITS["RLIMIT_AS"], _RLIMITS["RLIMIT_NOFILE"], -1


def _doubler_resource() -> None:
    """``resource`` (absent de Pyodide) : ``setrlimit(RLIMIT_AS, …)`` borne le tas du Worker comme l'espace d'adressage
    d'un processus du bureau, par le plafond de ``travailleur.js`` (``qtpy6_plafond``, que ``Memory.grow`` respecte) ;
    au-delà, ``MemoryError``. Sans lui, la limite était omise : le Worker grandissait sans borne (≈ 570 Mo
    en 10 s pour la boucle de SmartTeacher [L-79], sous Chromium). RLIMIT_NOFILE se lit (1024), comme la
    doublure de ``socket_web`` ; une autre ressource va au ``resource`` de l'interpréteur s'il en a un (getrusage…),
    sinon lève ValueError, comme un numéro inconnu sur le bureau."""
    import importlib  # noqa: PLC0415

    import js  # noqa: PLC0415
    try:
        reel: Any = importlib.import_module("resource")
    except ImportError:
        reel = None
    limites = {RLIMIT_AS: (RLIM_INFINITY, RLIM_INFINITY), RLIMIT_NOFILE: (1024, 1024)}

    def getrlimit(ressource: int) -> tuple[int, int]:
        if ressource in limites:
            return limites[ressource]
        if reel is None:
            raise ValueError("invalid resource specified")
        return reel.getrlimit(ressource)

    def setrlimit(ressource: int, valeurs: tuple[int, int]) -> None:
        if ressource not in limites:
            if reel is None:
                raise ValueError("invalid resource specified")
            reel.setrlimit(ressource, valeurs)
            return
        douce, dure = valeurs
        if dure != RLIM_INFINITY and (douce == RLIM_INFINITY or douce > dure):
            raise ValueError("current limit exceeds maximum limit")
        ancienne = limites[ressource][1]
        if ancienne != RLIM_INFINITY and (dure == RLIM_INFINITY or dure > ancienne):
            raise ValueError("not allowed to raise maximum limit")
        limites[ressource] = (douce, dure)
        if ressource == RLIMIT_AS:
            js.qtpy6_plafond = float("inf") if douce == RLIM_INFINITY else douce

    module = types.ModuleType("resource")
    if reel is not None:
        module.__dict__.update({k: v for k, v in vars(reel).items() if not k.startswith("__")})
    module.error = OSError
    module.__dict__.update(_RLIMITS)
    module.RLIM_INFINITY = RLIM_INFINITY
    module.getrlimit, module.setrlimit = getrlimit, setrlimit
    sys.modules["resource"] = module


def _completer_site() -> None:
    """CPython rend ``None`` pour ``site.getuserbase()`` et ``getusersitepackages()`` sous emscripten (pas de dossier
    personnel), là où toute autre plateforme rend un chemin : spyder_kernels (``create_pathlist``) le range parmi les
    chemins de bibliothèque et ``in`` lève TypeError au premier ``runfile`` (12/10/2026). Les chemins du schéma POSIX,
    qui n'existent pas : rien n'y est installé, comme un ``~/.local`` vide."""
    import site  # noqa: PLC0415
    if site.getuserbase() is None:
        site.USER_BASE = os.path.expanduser("~/.local")
        site.USER_SITE = os.path.join(site.USER_BASE, "lib", f"python{sys.version_info[0]}.{sys.version_info[1]}",
                                      "site-packages")


def installer(dossier_web: str, boucle: asyncio.AbstractEventLoop | None = None) -> None:
    """``dossier_web`` : le dossier ``qtpy6/web`` dépaqueté dans le Worker ; ``boucle`` : celle du Worker (par défaut la
    courante)."""
    import js  # noqa: PLC0415
    from pyodide.ffi import create_proxy  # noqa: PLC0415

    paquet = types.ModuleType("qtpy6")
    paquet.__path__ = [os.path.dirname(dossier_web)]
    web = types.ModuleType("qtpy6.web")
    web.__path__ = [dossier_web]
    sys.modules.update({"qtpy6": paquet, "qtpy6.web": web})
    from qtpy6.web import memoire_partagee, psutil_web, pyxel_web, threading_web, zmq_web  # noqa: PLC0415

    zmq_web.en_travailleur = True
    zmq_web.installer(_attendre, _plus_tard, _poster)
    threading_web.installer(_attendre, _plus_tard)
    threading_web.doubler_futures(_attendre, _plus_tard)  # IPython importe ThreadPoolExecutor, absent de Pyodide
    pyxel_web.installer()  # au premier import pyxel : init, flip, run du Worker
    memoire_partagee.installer()  # SharedMemory(name=…) : un segment créé par la page
    psutil_web.installer()  # ipykernel l'importe au chargement ; le noyau surveille son parent (JPY_PARENT_PID)
    boucle = boucle or _boucle()
    threading_web.partager_boucle(boucle)  # les boucles qu'ipykernel crée par fil
    _garde_vie(boucle)
    _doubler_sleep()
    _doubler_signal()
    _doubler_resource()
    _completer_site()
    js.zmq_pret(create_proxy(recevoir_page))  # la page a pu écrire avant : travailleur.js vide ce qu'il a gardé
