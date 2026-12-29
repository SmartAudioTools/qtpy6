"""Jalon 8a : le noyau Jupyter de Spyder dans un Web Worker, vérifié en natif tant que cela se peut sans vrai js ni JSPI
(``subprocess.Popen`` doublé, canal zmq page<->Worker, préambule du Worker). Ce qui dépend du vrai navigateur
(``run_sync``, ``postMessage``, ``loadPyodide``) n'est pas ici : js et pyodide sont remplacés par de faux modules."""

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

from qtpy6.web import fils, psutil_web, sous_processus, travailleur, zmq_web

RACINE = Path(__file__).resolve().parents[1]
PREAMBULE = RACINE / "qtpy6" / "web" / "preambule.py"


def _preambule():
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location("_preambule_essai", PREAMBULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- 1. _commande : -X et -W tolérés, le dossier d'un -m --------------------------------------------------------------

@pytest.mark.parametrize("options", [["-X", "frozen_modules=off"], ["-Xfrozen_modules=off"], ["-W", "ignore"],
                                     ["-u", "-X", "utf8", "-W", "error"]])
def test_commande_tolere_x_et_w(options):
    assert travailleur._commande([*options, "-m", "a.b", "-f", "x.json"]) == ("a.b", ["-m", "a.b", "-f", "x.json"])


def test_commande_refuse_toujours_c():
    with pytest.raises(ValueError):
        travailleur._commande(["-c", "print(1)"])


def test_source_module_est_l_entree_du_sys_path_de_la_page(tmp_path, monkeypatch):
    """Toute l'entrée, pas le paquet seul : le noyau importe ses voisins (ipykernel, IPython…), mesuré au jalon 8a."""
    (tmp_path / "monpaquet").mkdir()
    (tmp_path / "monpaquet" / "__init__.py").write_text("")
    (tmp_path / "monpaquet" / "sous.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert travailleur._source_module("monpaquet.sous", "/cwd") == str(tmp_path)
    assert travailleur._source_module("introuvable_xyz.m", "/cwd") == "/cwd"


# --- 2. l'environnement de Popen arrive au Worker ----------------------------------------------------------------------

class FauxWorker:
    def __init__(self):
        self.postes = []

    def postMessage(self, message, transferts=()):
        self.postes.append(message)

    def terminate(self):
        pass


@pytest.fixture
def faux_js(monkeypatch):
    """Un ``js`` et un ``pyodide.ffi`` suffisants pour ``ProcessusWeb.start`` et ``_poster_zmq``."""
    worker = FauxWorker()
    js = types.ModuleType("js")
    js.Worker = types.SimpleNamespace(new=lambda *a, **k: worker)
    promesse = types.SimpleNamespace(then=lambda *a: None, catch=lambda *a: None)  # le module WASM (_envoyer_wasm) n'arrive jamais
    js.WebAssembly = types.SimpleNamespace(compileStreaming=lambda r: promesse)
    js.fetch = lambda url: None
    monkeypatch.setattr("qtpy6.web.travailleur._WASM", None)
    ffi = types.ModuleType("pyodide.ffi")
    ffi.create_proxy = lambda f: f
    ffi.to_js = lambda o, **k: types.SimpleNamespace(buffer=o) if isinstance(o, bytes) else o
    pyodide = types.ModuleType("pyodide")
    pyodide.ffi = ffi
    monkeypatch.setitem(sys.modules, "js", js)
    monkeypatch.setitem(sys.modules, "pyodide", pyodide)
    monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)
    monkeypatch.setattr(travailleur, "_objet", lambda m: m)
    monkeypatch.setattr(travailleur, "_index_url", lambda: "http://x/")
    monkeypatch.setattr(travailleur, "_roues", lambda: {})
    monkeypatch.setattr(travailleur, "_zipper", lambda *a, **k: b"zip")
    monkeypatch.setattr(travailleur, "_url_worker", lambda: "blob:x")
    monkeypatch.setattr(travailleur, "_VIVANTS", [])  # les processus d'un test ne prennent pas les places du suivant
    monkeypatch.setattr(travailleur, "_FILE", [])
    return worker


def test_start_transmet_env_et_dossier_web(faux_js, tmp_path):
    p = travailleur.ProcessusWeb()
    p.setProcessEnvironment({"JPY_PARENT_PID": "40000", "JUPYTER_RUNTIME_DIR": "/rt"})
    p.setWorkingDirectory(str(tmp_path))
    p.start(sys.executable, ["-X", "frozen_modules=off", "-m", "json.tool"])
    lancer = faux_js.postes[0]["lancer"]
    assert lancer["env"] == {"JPY_PARENT_PID": "40000", "JUPYTER_RUNTIME_DIR": "/rt"}
    assert lancer["web"] == str(RACINE / "qtpy6" / "web")
    assert lancer["argv"] == ["-m", "json.tool"]


def test_set_process_environment_accepte_un_qprocessenvironment(faux_js):
    from qtpy6.QtCore import QProcessEnvironment  # noqa: PLC0415

    env = QProcessEnvironment()
    env.insert("A", "1=2")
    p = travailleur.ProcessusWeb()
    p.setProcessEnvironment(env)
    p.start(sys.executable, ["x.py"])
    assert faux_js.postes[0]["lancer"]["env"] == {"A": "1=2"}


def test_surface_du_client_lsp(faux_js):
    """Le client LSP de Spyder lit ``processEnvironment()``, le complète et le rend (jalon 7 dans le navigateur)."""
    p = travailleur.ProcessusWeb()
    env = p.processEnvironment()
    assert env.keys() == []
    env.insert("B", "2")
    p.setProcessEnvironment(env)
    p.errorOccurred.connect(lambda _erreur: None)
    p.setStandardOutputFile("/nulle/part.log")
    p.start(sys.executable, ["x.py"])
    assert faux_js.postes[0]["lancer"]["env"] == {"B": "2"}
    assert p.processEnvironment().value("B") == "2"
    p.close()  # ``transport.close()`` à l'arrêt de Spyder
    assert p.state() == p.ProcessState.NotRunning
    assert p.waitForFinished(1000)


# --- 3. subprocess.Popen doublé ---------------------------------------------------------------------------------------

class FauxProcessus(travailleur.ProcessusWeb):
    """Un ProcessusWeb sans navigateur : ``start`` note la commande, ``_arrive`` simule la sortie du Worker."""

    dernier = None

    def __init__(self):
        super().__init__()
        FauxProcessus.dernier = self
        self.appels, self.ecrit, self.entree_fermee, self.env, self.tue = [], [], False, None, False

    def start(self, programme="", arguments=(), *_):
        self.appels.append((programme, list(arguments)))

    def write(self, octets):
        self.ecrit.append(bytes(octets))
        return len(octets)

    def closeWriteChannel(self):
        self.entree_fermee = True

    def setProcessEnvironment(self, env):
        self.env = env

    def kill(self):
        self.tue = True
        self.finished.emit(0, self.ExitStatus.CrashExit)  # le vrai le fait au tour suivant


@pytest.fixture
def popen(monkeypatch):
    psutil_web.reinitialiser()
    monkeypatch.setattr(sous_processus, "_fabrique", FauxProcessus)
    monkeypatch.setattr(sous_processus, "_pids", __import__("itertools").count(40000))
    return sous_processus.Popen


CMD = [sys.executable, "-Xfrozen_modules=off", "-m", "spyder_kernels.console", "-f", "c.json"]


def test_popen_indexable(popen):
    """IPython annote ``subprocess.Popen[bytes]`` à l'import (jalon 7 cassé par la doublure, 12/10/2026)."""
    assert popen[bytes].__origin__ is popen


def test_popen_programme_autre_que_python(popen):
    with pytest.raises(FileNotFoundError) as e:
        popen(["hg", "id"])
    assert e.value.filename == "hg"


def test_popen_lance_le_worker_avec_cwd_et_env(popen, tmp_path):
    p = popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(tmp_path),
              env={"A": "1"})
    proc = FauxProcessus.dernier
    assert proc.appels == [(sys.executable, CMD[1:])] and p.args == CMD
    assert proc.env == {"A": "1"} and proc.dossier_travail == str(tmp_path)
    assert p.pid == 40000 and psutil_web.pid_exists(40000) and p.poll() is None and p.returncode is None


def test_popen_pids_distincts(popen):
    assert [popen(CMD).pid, popen(CMD).pid] == [40000, 40001]


def test_popen_stdin(popen):
    p = popen(CMD, stdin=subprocess.PIPE)
    p.stdin.write(b"abc")
    p.stdin.flush()
    assert FauxProcessus.dernier.ecrit == [b"abc"] and not FauxProcessus.dernier.entree_fermee
    p.stdin.close()
    assert FauxProcessus.dernier.entree_fermee and p.stdin.closed
    assert popen(CMD, stdin=None).stdin is None


def test_popen_stdout_lectures_et_fin(popen):
    p = popen(CMD, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc = FauxProcessus.dernier
    proc._arrive("sortie", "ab\ncd")
    proc._arrive("sortie_erreur", "err")
    assert p.stdout.readline() == b"ab\n"
    assert p.stdout.read1(1) == b"c" and p.stdout.read1() == b"d" and p.stderr.read1() == b"err"
    proc._arrive("sortie", "fin")
    proc.finished.emit(3, proc.ExitStatus.NormalExit)
    assert p.stdout.read() == b"fin" and p.stdout.read1() == b"" and p.stdout.readline() == b""
    assert (p.poll(), p.returncode, p.wait()) == (3, 3, 3)
    assert not psutil_web.pid_exists(p.pid)


def test_popen_read1_suspend_par_attendre(popen, monkeypatch):
    p = popen(CMD, stdout=subprocess.PIPE)
    proc = FauxProcessus.dernier
    appels = []

    def attendre(condition, delai_ms=-1):
        appels.append(delai_ms)
        proc._arrive("sortie", "venu")
        return condition()

    monkeypatch.setattr(fils, "_attendre", attendre)
    assert p.stdout.read1() == b"venu" and appels == [-1]


def test_popen_wait_timeout(popen):
    p = popen(CMD)
    with pytest.raises(subprocess.TimeoutExpired):
        p.wait(timeout=0.01)


def test_popen_kill_et_terminate(popen):
    p, q = popen(CMD), popen(CMD)
    p.kill()
    assert FauxProcessus.dernier is q._p and p.returncode == -9 and not psutil_web.pid_exists(p.pid)
    q.terminate()
    assert q.returncode == -15 and not psutil_web.pid_exists(q.pid)


def test_popen_sigint_signale_sans_tuer(popen, faux_js):
    p = popen(CMD)
    p._p.worker = faux_js
    p.send_signal(2)
    assert p.returncode is None and not p._p.tue and faux_js.postes == [{"signal": 2}] and psutil_web.pid_exists(p.pid)


def test_page_isolee_interrompt_en_plein_bytecode(faux_js, monkeypatch):
    """Page isolée (COOP/COEP) : ``start`` donne au Worker un tampon partagé (``pyodide.setInterruptBuffer``) où
    ``signaler`` écrit le signal ; Pyodide appelle son gestionnaire au prochain bytecode, même dans ``while True: pass``.
    Rien n'est posté en plus : ``{signal}`` serait livré une seconde fois au prochain ``time.sleep``."""
    js = sys.modules["js"]
    # Retirés en fin de test, et les balayages de memoire_partagee (pyodide.code, absent hors navigateur) écartés : avec
    # SharedArrayBuffer, ils croient la page isolée (W1139, 01/12/2026)
    from qtpy6.web import memoire_partagee  # noqa: PLC0415
    monkeypatch.setattr(memoire_partagee, "_balayages", lambda: None)
    monkeypatch.setattr(js, "crossOriginIsolated", True, raising=False)
    monkeypatch.setattr(js, "SharedArrayBuffer", types.SimpleNamespace(new=lambda n: bytearray(n)), raising=False)
    monkeypatch.setattr(js, "Uint8Array", types.SimpleNamespace(new=lambda sab: sab), raising=False)
    p = travailleur.ProcessusWeb()
    p.start(sys.executable, ["-m", "json.tool"])
    tampon = faux_js.postes[0]["lancer"]["interruption"]
    p.signaler(2)
    assert tampon == bytearray([2]) and len(faux_js.postes) == 1


def test_page_non_isolee_signal_au_prochain_sleep(faux_js):
    """Sans isolation, pas de SharedArrayBuffer : ``{signal}``, livré par ``time.sleep`` (a4ee0c6)."""
    p = travailleur.ProcessusWeb()
    p.start(sys.executable, ["-m", "json.tool"])
    p.signaler(2)
    assert faux_js.postes[0]["lancer"]["interruption"] is None and faux_js.postes[1:] == [{"signal": 2}]


def test_popen_sorties_redirigees(popen):
    fichier = io.BytesIO()
    p = popen(CMD, stdout=fichier, stderr=subprocess.STDOUT)
    proc = FauxProcessus.dernier
    assert p.stdout is None and p.stderr is None and proc.fusion
    proc._arrive("sortie", "x")
    proc._arrive("sortie_erreur", "y")
    assert fichier.getvalue() == b"xy"
    q = popen(CMD, stdout=subprocess.DEVNULL)
    FauxProcessus.dernier._arrive("sortie", "jeté")  # ne lève pas
    assert q.stdout is None


def test_popen_contexte(popen):
    with popen(CMD, stdout=subprocess.PIPE, stdin=subprocess.PIPE) as p:
        FauxProcessus.dernier.finished.emit(0, FauxProcessus.ExitStatus.NormalExit)
    assert p.stdout.closed and p.stdin.closed


def test_popen_doublee_dans_le_navigateur():
    from test_web import en_navigateur  # noqa: PLC0415

    sortie = en_navigateur("""
        import subprocess
        from qtpy6 import QtCore
        from qtpy6.web import sous_processus
        print(subprocess.Popen is sous_processus.Popen)
    """)
    assert sortie == "True"


# --- 4. le canal zmq côté page ----------------------------------------------------------------------------------------

def test_vers_python_ramene_les_octets_et_les_conteneurs():
    pre = _preambule()
    jsproxy = types.SimpleNamespace(to_py=lambda: memoryview(b"js"))
    resultat = pre._vers_python({"op": "vers_lie", "frames": [memoryview(b"a"), bytearray(b"b"), jsproxy, b"c"],
                                 "t": (1, "x"), "n": None, "d": {"k": memoryview(b"z")}})
    assert resultat == {"op": "vers_lie", "frames": [b"a", b"b", b"js", b"c"], "t": [1, "x"], "n": None,
                        "d": {"k": b"z"}}
    assert all(type(f) is bytes for f in resultat["frames"])


def test_error_et_exitcode_comme_qprocess(faux_js):
    """``error()`` vaut UnknownError tant que rien n'a échoué, ``exitCode()`` 0 puis le code de sortie du Worker (le
    client LSP de Spyder les lit quand le transport s'arrête)."""
    p = travailleur.ProcessusWeb()
    assert p.error() == p.ProcessError.UnknownError and p.exitCode() == 0
    p.start(sys.executable, ["x.py"])
    p._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 143})))
    assert p.exitCode() == 143 and p.error() == p.ProcessError.UnknownError
    q = travailleur.ProcessusWeb()
    q.start(sys.executable, ["x.py"])
    q._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"erreur": "JSPI absent"})))
    assert q.error() == q.ProcessError.FailedToStart


def test_processid_comme_qprocess(faux_js):
    """``processId()`` : 0 hors exécution, sinon un pid que psutil_web dit vivant (client LSP de Spyder : initialize)."""
    from qtpy6.web import psutil_web
    p, q = travailleur.ProcessusWeb(), travailleur.ProcessusWeb()
    assert p.processId() == 0
    p.start(sys.executable, ["x.py"])
    q.start(sys.executable, ["x.py"])
    pid = p.processId()
    assert pid > 0 and pid != q.processId() and psutil_web.pid_exists(pid)
    p.kill()
    assert p.processId() == 0 and not psutil_web.pid_exists(pid)
    q._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 0})))
    assert q.processId() == 0


def test_kill_puis_destruction_sans_finished_orphelin(faux_js, capfd):
    """Le client LSP de Spyder tue le processus puis le détruit : le ``finished`` différé de ``kill`` ne doit pas partir
    vers un objet détruit (mesuré dans Firefox, jalon 8d : « Signal source has been deleted », travailleur.py:356)."""
    from qtpy6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    p = travailleur.ProcessusWeb()
    p.start(sys.executable, ["x.py"])
    p.kill()
    shiboken6 = pytest.importorskip("shiboken6")
    shiboken6.delete(p)  # détruit avant que le minuteur à 0 ms parte (dans la page : DeferredDelete au même tour)
    for _ in range(5):
        app.processEvents()
    assert "Signal source has been deleted" not in capfd.readouterr().err


def test_reserve_morte_n_est_pas_consommee(faux_js, monkeypatch):
    """Un Pyodide de réserve qui meurt (on_fatal de travailleur.js : ``{sortie_erreur}`` puis ``{fin: 1}``, Worker fermé)
    quitte la réserve : le ``start`` suivant crée un Worker neuf au lieu de consommer le mort."""
    monkeypatch.setattr(travailleur, "_RESERVE", None)
    travailleur.prechauffer()
    assert travailleur._RESERVE is not None
    for m in ({"sortie_erreur": "\nPyodide mort\n"}, {"fin": 1}):
        faux_js.onmessage(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda m=m: m)))
    assert travailleur._RESERVE is None


def test_finished_code_et_exitstatus_comme_qprocess(faux_js):
    """``finished(int, QProcess.ExitStatus)`` comme QProcess : un slot à deux paramètres (Spyder en branche) reçoit
    ``NormalExit`` à la fin du programme, ``CrashExit`` après ``kill``."""
    from qtpy6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    recus = []
    p = travailleur.ProcessusWeb()
    p.finished.connect(lambda code, statut: recus.append((code, statut)))
    p.start(sys.executable, ["x.py"])
    p._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 3})))
    p.start(sys.executable, ["x.py"])
    p.kill()
    for _ in range(5):
        app.processEvents()
    assert recus == [(3, p.ExitStatus.NormalExit), (0, p.ExitStatus.CrashExit)]


def test_page_recoit_zmq_du_worker():
    zmq_web.reinitialiser()
    p = travailleur.ProcessusWeb()
    p._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(
        to_py=lambda: {"zmq": {"op": "bind", "port": 5555}})))
    assert zmq_web._distants == {5555: p}
    zmq_web.reinitialiser()


def test_page_poste_zmq_au_worker(faux_js):
    p = travailleur.ProcessusWeb()
    p.worker = faux_js
    p._poster_zmq({"op": "connect", "port": 1})
    assert faux_js.postes == [{"zmq": {"op": "connect", "port": 1}}]
    p.worker = None
    p._poster_zmq({"op": "x"})  # sans worker : rien


# --- 5. le préambule du Worker ----------------------------------------------------------------------------------------

def _sous_processus(code):
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "PYTHONPATH": ""})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


ENTETE_WORKER = f"""
import asyncio, importlib.util, sys, time, types
js = types.ModuleType("js"); js.posts = []; js.prets = []
js.postMessage = js.posts.append; js.Object = types.SimpleNamespace(fromEntries=None); js.zmq_pret = js.prets.append
ffi = types.ModuleType("pyodide.ffi"); pyodide = types.ModuleType("pyodide"); pyodide.ffi = ffi
_dormir = time.sleep  # le préambule double time.sleep, qui appelle run_sync
def run_sync(c):
    _dormir(0.01); c.close()
ffi.run_sync = run_sync; ffi.can_run_sync = lambda: True; ffi.to_js = lambda o, **k: o; ffi.create_proxy = lambda f: f
sys.modules.update(js=js, pyodide=pyodide, **{{"pyodide.ffi": ffi}})
spec = importlib.util.spec_from_file_location("_pre", {str(PREAMBULE)!r})
pre = importlib.util.module_from_spec(spec); spec.loader.exec_module(pre)
WEB = {str(RACINE / "qtpy6" / "web")!r}
"""


def test_preambule_installe_zmq_et_threading_sans_qt():
    sortie = _sous_processus(ENTETE_WORKER + """
import threading
pre.installer(WEB)
from qtpy6.web import zmq_web, threading_web
print(zmq_web.en_travailleur, threading.Thread is threading_web.Thread, "PySide6" in sys.modules, hasattr(sys.modules["qtpy6"], "API"))
print(len(js.prets), js.prets[0] is pre.recevoir_page)
""")
    assert sortie == "True True False False\n1 True"


def test_preambule_crochets_attendre_plus_tard_poster():
    sortie = _sous_processus(ENTETE_WORKER + """
pre.installer(WEB)
from qtpy6.web import threading_web, zmq_web
t = time.monotonic()
print(threading_web.attendre(lambda: False, 60), time.monotonic() - t >= 0.05, threading_web.attendre(lambda: True, 60))
zmq_web.poster(None, {"op": "bind", "port": 1})
print(js.posts)
touches = []
async def principal():
    threading_web.plus_tard(lambda: touches.append("tot"), 0)
    threading_web.plus_tard(lambda: touches.append("tard"), 30)
    await asyncio.sleep(0.1)
asyncio.run(principal(), loop_factory=asyncio.SelectorEventLoop)  # une boucle réelle : new_event_loop est doublée
print(touches)
""")
    assert sortie == "False True True\n[{'zmq': {'op': 'bind', 'port': 1}}]\n['tot', 'tard']"


def test_preambule_sleep_livre_les_signaux():
    sortie = _sous_processus(ENTETE_WORKER + """
class Signaux(list):
    length = property(len)
    def shift(self):
        return self.pop(0)
js.signaux = Signaux()
pre.installer(WEB)
time.sleep(0.01)  # rien en attente : rend normalement
js.signaux.append(2)
try:
    while True:
        time.sleep(0.01)
except KeyboardInterrupt:
    print("interrompu", len(js.signaux))
""")
    assert sortie == "interrompu 0"


def test_preambule_sigint_relaye_au_fil_qui_a_pose_le_gestionnaire():
    """``setInterruptBuffer`` appelle le gestionnaire de SIGINT dans le fil qui exécute du bytecode, souvent un fil
    d'ipykernel qui veille : le relais de ``_doubler_signal`` le garde pour le fil qui a posé le gestionnaire (celui de
    l'exécution), qui le reçoit à son prochain ``time.sleep`` ; ``getsignal`` rend le gestionnaire, pas le relais."""
    sortie = _sous_processus(ENTETE_WORKER + """
pre.installer(WEB)
import _signal, signal, threading
recus = []
def h(s, cadre):
    recus.append(threading.current_thread().name)
signal.signal(signal.SIGINT, h)
relais = _signal.getsignal(signal.SIGINT)
execution, pre._cible[0] = pre._cible[0], object()  # vu d'un autre fil (les fils de qtpy6 se relaient sur le seul fil)
relais(2, None)
time.sleep(0.01)  # pas le fil de l'exécution : le signal attend
print(recus, signal.getsignal(signal.SIGINT) is h, relais is not h)
pre._cible[0] = execution
time.sleep(0.01)
relais(2, None)
print(recus)
""")
    assert sortie == "[] True True\n['MainThread', 'MainThread']"


def test_preambule_recevoir_page():
    sortie = _sous_processus(ENTETE_WORKER + """
pre.installer(WEB)
from qtpy6.web import zmq_web
pre.recevoir_page(types.SimpleNamespace(to_py=lambda: {"op": "bind", "port": 7777}))
print(zmq_web._distants)
""")
    assert sortie == "{7777: None}"


def test_preambule_garde_vie_run_forever_attend_stop():
    pre = _preambule()
    ffi = types.ModuleType("pyodide.ffi")
    def run_sync(futur):
        while not futur.done():
            time.sleep(0.005)

    ffi.run_sync = run_sync
    pyodide = types.ModuleType("pyodide")
    pyodide.ffi = ffi
    sys.modules.update({"pyodide": pyodide, "pyodide.ffi": ffi})
    try:
        class BoucleWeb(asyncio.SelectorEventLoop):  # la WebLoop de Pyodide : run_forever ne bloque pas, stop ne fait rien
            def run_forever(self):
                pass

            def stop(self):
                pass

        boucle = BoucleWeb()
        pre._garde_vie(boucle)
        for _ in range(2):  # et recommence après un stop
            threading.Timer(0.06, boucle.stop).start()
            debut = time.monotonic()
            boucle.run_forever()
            assert time.monotonic() - debut >= 0.05
        boucle.stop()  # sans run_forever en cours : sans effet
        boucle.close()
    finally:
        for nom in ("pyodide", "pyodide.ffi"):
            sys.modules.pop(nom, None)


def test_executer_vide_atexit_et_charge_le_preambule():
    """Vérifié sur le source seulement : ``_executer`` vit dans du Python lancé par le JS, hors de portée en natif."""
    js = (RACINE / "qtpy6" / "web" / "js" / "travailleur.js").read_text()
    assert "atexit._run_exitfuncs()" in js and js.index("atexit._run_exitfuncs()") < js.index("postMessage({ fin: code })")
    assert "preambule.installer" in js and "m.zmq" in js and "env" in js


def test_zipper_ajoute_des_fichiers_isoles(tmp_path):
    import zipfile  # noqa: PLC0415

    (tmp_path / "un.py").write_text("")
    noms = zipfile.ZipFile(io.BytesIO(travailleur._zipper([], None, [tmp_path / "un.py"]))).namelist()
    assert noms == [f"{os.path.relpath(tmp_path, '/')}/un.py"]


# --- 6. l'installation côté page --------------------------------------------------------------------------------------

def test_page_installe_les_crochets_zmq_et_threading():
    from test_web import en_navigateur  # noqa: PLC0415

    sortie = en_navigateur("""
        import threading
        from qtpy6 import QtCore
        from qtpy6.web import fils, threading_web, zmq_web
        print(threading.Thread is threading_web.Thread, threading_web._attendre_hote is fils._attendre,
              "zmq" in sys.modules or True)
        recu = []
        class Dest:
            def _poster_zmq(self, m): recu.append(m)
        zmq_web.poster(Dest(), {"op": "x"})
        zmq_web.poster(None, {"op": "bind", "port": 1})  # la page elle-même : rien à poster
        print(recu)
    """)
    assert sortie == "True True True\n[{'op': 'x'}]"


def test_wait_for_started_comme_qprocess(faux_js):
    """``waitForStarted`` (greffon spyder_code_analysis, W563) : vrai dès que le Worker est lancé, comme ``state()``
    Running ; faux avant ``start`` et après ``kill``."""
    p = travailleur.ProcessusWeb()
    assert p.waitForStarted() is False
    p.start(sys.executable, ["-m", "json.tool"])
    assert p.waitForStarted(1000) is True
    p.kill()
    assert p.waitForStarted() is False


# --- 7. RLIMIT_AS : le tas du Worker borné, MemoryError comme au bureau (SmartTeacher [L-79]) ------------------------

def test_plafond_du_tas_refuse_memory_grow_au_dela():
    """Sans plafond, une boucle d'allocation dans le Worker gonfle le processus de rendu jusqu'à ce que le navigateur tue
    la page ; ``Memory.grow`` refusé au-delà de ``qtpy6_plafond`` fait échouer malloc, d'où MemoryError."""
    import json  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    if shutil.which("node") is None:
        pytest.skip("node absent")
    js = RACINE / "qtpy6" / "web" / "js" / "travailleur.js"
    r = subprocess.run(["node", str(Path(__file__).parent / "plafond_harnais.mjs"), js.as_uri()], capture_output=True,
                       text=True, timeout=60, check=True)
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {"sans": "ok", "sous": "ok", "au_dela": "RangeError",
                                                              "taille": 4, "leve": "ok", "part_sous": "ok",
                                                              "part_au_dela": "RangeError"}


def test_part_de_la_page_rend_memory_error_dans_le_vrai_pyodide():
    """[L-128] Le vrai Pyodide du Worker sous ``travailleur.js`` : un programme qui alloue sans fin lit MemoryError à la
    part de la page (``qtpy6_part``), et l'interpréteur vit encore. Sans elle, quatre variantes de correction montaient
    chacune à 620 Mo et la page à 3 Go, tuée chez un élève (SmartTeacher, DONE Lecteur)."""
    pyodide = Path(__file__).parent.parent / "site" / "pyodide"
    if shutil.which("node") is None or not (pyodide / "pyodide.mjs").exists():
        pytest.skip("node ou site/pyodide absent")
    js = Path(__file__).parent.parent / "qtpy6" / "web" / "js" / "travailleur.js"
    r = subprocess.run(["node", str(Path(__file__).parent / "part_pyodide_harnais.cjs"), str(js), pyodide.as_uri() + "/"],
                       capture_output=True, text=True, timeout=120, check=True)
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {"lu": "MemoryError", "vivant": 45, "depasse": False}


def test_preambule_resource_rlimit_as_pose_le_plafond():
    sortie = _sous_processus(ENTETE_WORKER + """
js.qtpy6_plafond = float("inf")
pre.installer(WEB)
import resource
print(resource.getrlimit(resource.RLIMIT_AS) == (resource.RLIM_INFINITY,) * 2, js.qtpy6_plafond)
resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
print(js.qtpy6_plafond, resource.getrlimit(resource.RLIMIT_AS))
try:
    resource.setrlimit(resource.RLIMIT_AS, (resource.RLIM_INFINITY,) * 2)
except ValueError:
    print("pas de hausse")
print(resource.getrlimit(resource.RLIMIT_NOFILE)[0] > 0, hasattr(resource, "getrusage"))
""")
    assert sortie.splitlines() == ["True inf", f"{1 << 30} ({1 << 30}, {1 << 30})", "pas de hausse", "True True"]


def test_preambule_resource_nomme_rlimit_cpu_et_le_refuse():
    """Une limite que le Worker ne tient pas (RLIMIT_CPU, que verifier.py de SmartTeacher pose à son enfant) se nomme
    comme au bureau et ``setrlimit`` lève ValueError ; AttributeError notait 0 toute question de code (W1466)."""
    sortie = _sous_processus(ENTETE_WORKER + """
sys.modules["resource"] = None  # comme Pyodide, qui n'en a pas
pre.installer(WEB)
import resource
print(resource.RLIMIT_CPU, resource.RLIMIT_AS)
try:
    resource.setrlimit(resource.RLIMIT_CPU, (10, 11))
except ValueError:
    print("refusée")
""")
    assert sortie.splitlines() == ["0 9", "refusée"]


def test_processus_termine_libere_son_recepteur_et_son_worker(faux_js, monkeypatch):
    """[L-79] (W1487) : chaque programme lancé (une correction de SmartTeacher) créait un PyProxy de son récepteur jamais
    détruit, et laissait son Worker dans ``memoire_partagee._WORKERS`` : le tas de la page gardait chaque processus fini.
    Terminé, le processus détruit son proxy (après le retour du récepteur), celui de la réserve qu'il a consommée, et
    oublie son Worker."""
    import asyncio  # noqa: PLC0415

    from qtpy6.web import memoire_partagee  # noqa: PLC0415

    class Proxy:
        def __init__(self, f):
            self.f, self.detruit = f, False
            crees.append(self)

        def __call__(self, *a):
            return self.f(*a)

        def destroy(self):
            self.detruit = True

    crees: list = []
    sys.modules["pyodide.ffi"].create_proxy = Proxy
    monkeypatch.setattr(memoire_partagee, "_WORKERS", [])
    monkeypatch.setattr(memoire_partagee, "_balayages", lambda: None)
    monkeypatch.setattr(travailleur, "_RESERVE", None)
    boucle = asyncio.new_event_loop()
    asyncio.set_event_loop(boucle)
    try:
        travailleur.prechauffer()
        p = travailleur.ProcessusWeb()
        p.start(sys.executable, ["x.py"])
        assert len(crees) == 2 and crees[0].detruit, "proxy de la réserve consommée gardé"
        p.kill()
        boucle.run_until_complete(asyncio.sleep(0))
        assert all(c.detruit for c in crees), "proxy du récepteur gardé après la fin du processus"
        assert memoire_partagee._WORKERS == [], "Worker terminé gardé dans memoire_partagee._WORKERS"
    finally:
        asyncio.set_event_loop(None)
        boucle.close()


def test_processus_au_dela_de_la_borne_attendent_une_place(faux_js, monkeypatch):
    """[L-79] (W1487) : une correction de SmartTeacher lance 45 programmes, autant à la fois que de cœurs (20), chacun un
    Pyodide de 34 à 57 Mo dans le processus de rendu (pic 2,1 Go mesuré) : la page meurt sur un poste modeste. Au-delà de
    ``simultanes`` Workers vivants, ``start`` met le processus en file (Starting, aucun Worker) ; son stdin et sa fin de
    fichier attendent avec lui, ``started`` ne part qu'au vrai lancement (``subprocess.run`` y arme son délai), une place
    libérée (fin ou ``kill``) lance le suivant, et un ``kill`` en file l'en retire sans jamais créer son Worker."""
    import asyncio  # noqa: PLC0415

    from qtpy6.web import memoire_partagee  # noqa: PLC0415

    crees: list = []

    def nouveau(*_a, **_k):
        crees.append(FauxWorker())
        return crees[-1]

    sys.modules["js"].Worker = types.SimpleNamespace(new=nouveau)
    monkeypatch.setattr(memoire_partagee, "_WORKERS", [])
    monkeypatch.setattr(memoire_partagee, "_balayages", lambda: None)
    monkeypatch.setattr(travailleur, "_RESERVE", None)
    monkeypatch.setitem(travailleur.REGLAGES, "simultanes", 2)
    asyncio.set_event_loop(boucle := asyncio.new_event_loop())  # ``_mourir`` détruit le récepteur au tour suivant
    demarres: list = []
    p = [travailleur.ProcessusWeb() for _ in range(4)]
    for n, q in enumerate(p):
        q.started.connect(lambda n=n: demarres.append(n))
        q.start(sys.executable, ["x.py"])
        q.write(b"entree\n")
        q.closeWriteChannel()
    assert len(crees) == 2 and demarres == [0, 1], "au-delà de la borne, un Worker de plus est né"
    assert p[2].state() == p[2].ProcessState.Starting and p[2].processId() == 0
    p[3].kill()  # retiré de la file : jamais lancé, ``finished`` quand même
    p[0]._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 0})))
    assert len(crees) == 3 and demarres == [0, 1, 2], "une place libérée n'a pas lancé le suivant"
    assert [list(m) for m in crees[2].postes] == [["lancer"], ["entree"], ["entree"]], "stdin d'un processus en file perdu"
    # [L-128] chaque Worker reçoit sa part du tas de la page, le premier aussi, lancé seul : sans elle, quatre programmes
    # qui allouent sans fin portaient la page à 3 Go
    assert {w.postes[0]["lancer"]["part"] for w in crees} == {travailleur.MEMOIRE_PAGE // 2}
    assert p[2].state() == p[2].ProcessState.Running
    p[1].kill()
    assert len(crees) == 3, "un processus tué en file a été lancé"
    asyncio.set_event_loop(None)
    boucle.close()


def test_run_en_file_compte_son_delai_du_vrai_lancement(faux_js, monkeypatch):
    """[L-79] (W1487) : un ``subprocess.run(timeout=…)`` en file derrière la borne de Workers n'a pas commencé ; son délai
    compté dès l'appel aurait rendu « boucle infinie ? » à une variante courte qui attendait sa place (45 par correction)."""
    import asyncio  # noqa: PLC0415

    from qtpy6.QtCore import QTimer  # noqa: PLC0415
    from qtpy6.web import bloquant, memoire_partagee, sous_processus  # noqa: PLC0415

    monkeypatch.setattr(memoire_partagee, "_WORKERS", [])
    monkeypatch.setattr(memoire_partagee, "_balayages", lambda: None)
    monkeypatch.setattr(travailleur, "_RESERVE", None)
    monkeypatch.setitem(travailleur.REGLAGES, "simultanes", 1)
    asyncio.set_event_loop(boucle := asyncio.new_event_loop())
    minuteries: list = []
    monkeypatch.setattr(QTimer, "singleShot", staticmethod(lambda ms, *a: minuteries.append(ms)))
    monkeypatch.setattr(bloquant, "_peut_suspendre", lambda: True)
    occupant = travailleur.ProcessusWeb()
    occupant.start(sys.executable, ["x.py"])
    vus: list = []

    def suspendre(brancher):
        brancher(lambda code: None)
        vus.append(list(minuteries))  # en file : aucun délai armé
        occupant._recevoir(types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 0})))
        vus.append(list(minuteries))  # lancé : le délai part maintenant
        return 0

    monkeypatch.setattr(bloquant, "_suspendre", suspendre)
    sous_processus.run([sys.executable, "y.py"], capture_output=True, timeout=60)
    asyncio.set_event_loop(None)
    boucle.close()
    assert vus == [[], [60000]], "le délai d'un run en file a couru avant son lancement"


def test_boite_noire_note_lancement_et_fin_des_programmes(faux_js, monkeypatch, tmp_path):
    """[L-79] : une page tuée sans être quittée juste après « Corriger » ; sa boîte noire doit dire quel programme
    tournait encore à sa mort : chaque lancement et chaque fin (code, ou tué) y laissent une ligne."""
    from qtpy6 import boite_noire

    notes = []
    monkeypatch.setattr(boite_noire, "noter", notes.append)
    boucle = asyncio.new_event_loop()  # _mourir y détruit le récepteur après coup, comme dans la page
    asyncio.set_event_loop(boucle)
    p = travailleur.ProcessusWeb()
    p.setWorkingDirectory(str(tmp_path))
    p.start(sys.executable, ["-m", "json.tool"])
    pid = p.processId()
    assert notes == [f"programme {pid} lancé : -m json.tool"]
    evenement = types.SimpleNamespace(data=types.SimpleNamespace(to_py=lambda: {"fin": 3}))
    p._recevoir(evenement)
    assert notes[-1] == f"programme {pid} fini : code 3"
    q = travailleur.ProcessusWeb()
    q.start(sys.executable, ["-m", "json.tool"])
    pid = q.processId()
    q.kill()
    assert notes[-1] == f"programme {pid} tué"
    asyncio.set_event_loop(None)
    boucle.close()
