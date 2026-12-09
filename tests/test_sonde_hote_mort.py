"""``qtpy6.web.sonde.Blink`` : un hôte QtWebEngine qui meurt avant de lister sa page laisse dans l'erreur ce qu'il faut
pour trouver pourquoi (signal, PID, commande coredumpctl, stderr entier). Le 09/12/2026, l'essai du service worker du
déploiement n'a rendu que « code -5 » et une ligne « DevTools listening » ([MS-5])."""

import pytest

from qtpy6.web import sonde

# un hôte qui écrit beaucoup puis meurt comme Chromium release sur un CHECK : SIGTRAP, sans message
HOTE_TUE = """
import os, signal, sys
for i in range(250):
    sys.stderr.write(f"ligne {i}\\n")
sys.stderr.write("DevTools listening on ws://127.0.0.1:1/devtools/browser/x\\n")
sys.stderr.flush()
os.kill(os.getpid(), signal.SIGTRAP)
"""


def test_hote_tue_par_sigtrap_dit_pid_signal_coredumpctl_et_stderr(monkeypatch):
    monkeypatch.setattr(sonde, "HOTE", HOTE_TUE)
    with pytest.raises(RuntimeError) as e:
        sonde.Blink("about:blank", 100, 100, gpu=False)
    message = str(e.value)
    assert "(code -5, SIGTRAP), PID " in message
    pid = message.split(", PID ")[1].split(",")[0]
    assert f"coredumpctl info --no-pager {pid}" in message
    assert "stderr de l'hôte (251 lignes)" in message and "[… 51 lignes plus haut]" in message
    assert "ligne 51\n" in message and "ligne 50\n" not in message and message.endswith("devtools/browser/x")
