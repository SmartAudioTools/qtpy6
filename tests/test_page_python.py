"""``qtpy6.web.page_python`` sous le vrai Pyodide (``site/pyodide-qt``, node, harnais ``page_python_harnais.mjs``) : un
objet JS de page vu en Python, sans ``jsnull`` ni ``to_bytes`` à connaître (SmartTeacher, [DAP-33], W1284)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ICI = Path(__file__).parent
SOURCE = ICI.parent / "qtpy6" / "web" / "__init__.py"
PYODIDE = ICI.parent / "site" / "pyodide-qt"


@pytest.fixture(scope="module")
def r() -> dict:
    if shutil.which("node") is None or not (PYODIDE / "pyodide.mjs").exists():
        pytest.skip("node ou site/pyodide-qt absent")
    sortie = subprocess.run(["node", str(ICI / "page_python_harnais.mjs"), PYODIDE.as_uri() + "/", str(SOURCE)],
                            capture_output=True, text=True, timeout=120, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


def test_valeurs_simples_et_absences(r: dict) -> None:
    assert r["echeances"] == "texte"
    assert r["vide"] is None and r["indefini"] is None and r["absent"] is None
    assert r["getattr"] is None  # un membre absent vaut None, comme null


def test_objets_tableaux_octets(r: dict) -> None:
    assert r["identites"] == ["{}", "r1", 3, None]
    assert r["liste"] == [1, None, "a"]
    assert r["octets"] == ["bytes", [1, 2, 255]]
    assert r["lien"] == "JsProxy:True"  # un élément du DOM passe tel quel


def test_fonctions_et_promesses(r: dict) -> None:
    assert r["statut"] is None and r["recu"] == ["t", True]
    assert r["lire"] == ["c", 12, "bytes", "SimpleNamespace"]
    assert r["lire_absent"] is None
    assert r["rejet"] is True


def test_membre_ajoute_apres(r: dict) -> None:
    assert r["ajoute"] == "tard"
