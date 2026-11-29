"""Un navigateur sans JSPI (``WebAssembly.Suspending`` absent : Safari avant 27, Chrome ou Edge avant 137, Firefox
ancien) : ``preparer`` (``qtpy6web.js``) le refuse avant tout téléchargement par une erreur ``NavigateurSansJSPI`` qui
nomme le navigateur et dit quoi faire, au lieu du « WebAssembly stack switching not supported in this JavaScript
runtime » de Pyodide (élève du 22/11/2026, W925 de SmartTeacher). Sous node (``navigateur_harnais.mjs``)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ICI = Path(__file__).parent
JS = ICI.parent / "qtpy6" / "web" / "js" / "qtpy6web.js"


@pytest.fixture(scope="module")
def mesure() -> dict:
    if shutil.which("node") is None:
        pytest.skip("node absent")
    sortie = subprocess.run(["node", str(ICI / "navigateur_harnais.mjs"), JS.as_uri()],
                            capture_output=True, text=True, timeout=60, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


def test_refus_avant_tout_telechargement(mesure: dict) -> None:
    assert mesure["refus"]["nom"] == "NavigateurSansJSPI"
    assert mesure["demandes"] == []


def test_le_message_nomme_le_navigateur_et_dit_quoi_faire(mesure: dict) -> None:
    assert mesure["refus"]["navigateur"] == "iOS 26.1"
    assert "(iOS 26.1)" in mesure["refus"]["message"] and "Chrome" in mesure["refus"]["message"]


def test_navigateurs_reconnus(mesure: dict) -> None:
    assert mesure["navigateurs"] == {"chrome_windows": "Chrome 131", "edge": "Edge 120", "firefox": "Firefox 128",
                                     "safari_mac": "Safari 26.1", "edge_158": "Edge 158",
                                     "chrome_iphone": "iOS 26.1"}


def test_le_conseil_suit_l_appareil(mesure: dict) -> None:
    """iPhone : mettre à jour iOS, sinon un ordinateur ; Mac : macOS ; Firefox : Firefox ; tous : Chrome ou Edge."""
    c = mesure["conseils"]
    assert "Mise à jour logicielle" in c["chrome_iphone"] and "ordinateur" in c["chrome_iphone"]
    assert "macOS" in c["safari_mac"] and "Firefox" in c["firefox"]
    assert all("Chrome ou Microsoft Edge" in t for t in c.values())
    assert "Mise à jour logicielle" in mesure["refus"]["message"]


def test_un_chrome_ou_edge_a_jour_n_est_pas_dit_trop_ancien(mesure: dict) -> None:
    """Edge 158 sans JSPI ([L-78] de SmartTeacher, 28/11/2026) : à jour, il la bloque ; « mettez-le à jour » le contredisait."""
    r = mesure["refus_par_navigateur"]
    assert "trop ancien" not in r["edge_158"] and "mettez-le à jour" not in r["edge_158"].lower()
    assert "à jour" in r["edge_158"] and "sécurité renforcée" in r["edge_158"]
    assert "trop ancien" in r["edge"] and "trop ancien" in r["chrome_windows"]


def test_le_journal_dit_pourquoi_la_jspi_manque(mesure: dict) -> None:
    boite = " ".join(mesure["ranges"].values())
    assert "navigateur sans JSPI" in boite and "WebAssembly object, Suspending undefined, promising" in boite
    assert mesure["refus"]["detail"].startswith("WebAssembly object, Suspending undefined, promising")
