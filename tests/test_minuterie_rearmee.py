"""Qt-WASM, ``QEventDispatcherWasm::sendTimerEvents`` : la minuterie native n'était réarmée que si une QTimer était échue.
Firefox tire ``setTimeout`` jusqu'à 1 ms avant l'échéance : rien n'était échu, aucune minuterie ne restait, et un
``exec()`` suspendu (QEventLoop, dialogue par la boucle native) gelait jusqu'au prochain événement du navigateur
(W1725 de SmartTeacher, [CAD-1], 30/12/2026 : 5 séries sur 9 de 60 à 80 dialogues gelaient sous Firefox 162). Corrigé par
``wasm/patches/qtbase-wasm-minuterie-rearmee.patch``. Le Pyodide-Qt dynamique de construire.sh, sous node, harnais
``minuterie_rearmee_harnais.mjs`` (setTimeout en avance de 3 ms : node tire en retard et absorberait 1 ms)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ICI = Path(__file__).parent
DYNAMIQUE = Path(os.environ.get("PYODIDE_QT_DYNAMIQUE", "/DATA/Python/outils_wasm/pyside6/build/dynamique/dist"))


def test_une_minuterie_tiree_en_avance_ne_gele_pas_exec() -> None:
    node = shutil.which("node")
    if not node or not (DYNAMIQUE / "pyodide.mjs").exists():
        pytest.skip("node ou le Pyodide-Qt de construire.sh absent")
    js = ICI.parent / "qtpy6" / "web" / "js" / "qtpy6web.js"
    sortie = subprocess.run([node, str(ICI / "minuterie_rearmee_harnais.mjs"), js.as_uri(), DYNAMIQUE.as_uri() + "/"],
                            capture_output=True, text=True, timeout=180, check=True).stdout
    r = json.loads(sortie.strip().splitlines()[-1])
    assert r["fini"] is True, r  # les quinze QEventLoop.exec sont sortis ; sans le correctif : False (gel)
    assert r["refus"] == 0
