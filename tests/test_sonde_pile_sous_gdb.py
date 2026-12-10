"""``qtpy6.web.sonde.Blink`` : un hôte QtWebEngine qui meurt laisse TOUJOURS la pile du fil tombé ([L-111] SmartTeacher,
10/12/2026). Chromium bloque tous les signaux autour de son fork() (lancement du processus de rendu) ; un SIGSEGV
synchrone reçu bloqué est remis par le noyau à l'action par défaut : faulthandler ne tourne pas, trois rouges
web_chromium_* des 09-10/12/2026 n'avaient laissé que 3 lignes de stderr. gdb, attaché à l'hôte, voit le signal avant le
noyau ; le SIGTRAP d'IMMEDIATE_CRASH ([MS-5]), que faulthandler ne traite pas, aussi."""

import os
import shutil
from time import sleep as vrai_sleep

import pytest

from qtpy6.web import sonde

# comme le fil qui forke dans Chromium : tous les signaux bloqués, puis la chute
HOTE_BLOQUE = """
import ctypes, signal, sys
sys.stderr.write("DevTools listening on ws://127.0.0.1:1/devtools/browser/x\\n")
sys.stderr.flush()
signal.pthread_sigmask(signal.SIG_BLOCK, set(signal.Signals))
ctypes.string_at(0)
"""

HOTE_TRAP = """
import os, signal, sys
sys.stderr.write("DevTools listening on ws://127.0.0.1:1/devtools/browser/x\\n")
sys.stderr.flush()
os.kill(os.getpid(), signal.SIGTRAP)
"""

HOTE_LIBRE = """
import ctypes
ctypes.string_at(0)
"""

sans_gdb = pytest.mark.skipif(not shutil.which("gdb"), reason="gdb absent : le cas « sans gdb » est testé à part")


def mourir(monkeypatch, hote):
    monkeypatch.setattr(sonde, "HOTE", hote)
    with pytest.raises(RuntimeError) as e:
        sonde.Blink("about:blank", 100, 100, gpu=False)
    return str(e.value)


@sans_gdb
def test_sigsegv_bloque_laisse_la_pile(monkeypatch):
    message = mourir(monkeypatch, HOTE_BLOQUE)
    assert "(code -11, SIGSEGV)" in message, message
    assert "received signal SIGSEGV" in message and "#0 " in message, message
    assert "_ctypes" in message and "ffi_call" in message, message  # le fil tombé : l'appel ctypes, jusqu'à la chute


@sans_gdb
def test_sigtrap_laisse_la_pile(monkeypatch):
    message = mourir(monkeypatch, HOTE_TRAP)
    assert "(code -5, SIGTRAP)" in message, message
    assert "received signal SIGTRAP" in message and "#0 " in message, message


@sans_gdb
def test_signal_libre_garde_aussi_la_pile_python(monkeypatch):
    message = mourir(monkeypatch, HOTE_LIBRE)
    assert "received signal SIGSEGV" in message, message
    assert "Fatal Python error: Segmentation fault" in message, message


@sans_gdb
def test_gdb_ne_survit_pas_a_l_hote(monkeypatch):
    lances = []
    vrai = sonde.subprocess.Popen

    def popen(args, *a, **k):
        p = vrai(args, *a, **k)
        lances.append(p)
        return p

    monkeypatch.setattr(sonde.subprocess, "Popen", popen)
    mourir(monkeypatch, HOTE_BLOQUE)
    assert len(lances) == 2, [p.args for p in lances]
    assert all(p.poll() is not None for p in lances), [p.args for p in lances]


def test_sans_gdb_le_dit(monkeypatch):
    vrai = shutil.which
    monkeypatch.setattr(shutil, "which",lambda n, *a, **k: None if n == "gdb" else vrai(n, *a, **k))
    message = mourir(monkeypatch, HOTE_TRAP)
    assert "sans gdb" in message and "restera muette" in message, message
    assert "(code -5, SIGTRAP)" in message, message


def test_hote_muet_60_s_ni_hote_ni_gdb_orphelin(monkeypatch):
    """Hôte vivant sans page DevTools : au bout des 120 essais, l'hôte est tué et gdb fini (relecture W1408)."""
    lances = []
    vrai = sonde.subprocess.Popen

    def popen(*a, **k):
        lances.append(vrai(*a, **k))
        return lances[-1]

    monkeypatch.setattr(sonde.subprocess, "Popen", popen)
    monkeypatch.setattr(sonde.time, "sleep", lambda s: vrai_sleep(0.001))
    message = mourir(monkeypatch, "import time\ntime.sleep(600)\n")
    assert "pas de page DevTools en 60 s" in message and "(code -9, SIGKILL)" in message, message
    assert len(lances) == 2 and all(p.poll() is not None for p in lances), [p.args for p in lances]
