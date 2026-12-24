"""Un module de Pyodide refusé par le réseau (``pyodide.asm.js``, importé par ``import()``) : un import raté ne se refait
pas dans la même page, ``preparer`` (``qtpy6web.js``) recharge donc la page UNE fois (``recharger_une_fois("import")``),
et si cela recommence rejette par ``TelechargementImpossible``, en français, au lieu du message anglais du navigateur
(élève du 14/12/2026, SmartTeacher [SE-33]). Une seule garde pour toute la page : une autre cause (la révision d'un sujet,
SmartTeacher [SE-32]) recharge elle aussi une fois par marque, sans que les deux s'enchaînent sans fin. Sous node
(``rechargement_harnais.mjs``, faux Pyodide de ``faux_pyodide_import/``), un processus par chargement de page, le
sessionStorage gardé dans un fichier de l'un à l'autre."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ICI = Path(__file__).parent
JS = ICI.parent / "qtpy6" / "web" / "js" / "qtpy6web.js"


def charger(stockage: Path | str, asm_refuse: bool, *cause: str) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node absent")
    sortie = subprocess.run(["node", str(ICI / "rechargement_harnais.mjs"), JS.as_uri(),
                             (ICI / "faux_pyodide_import").as_uri() + "/", str(stockage), "1" if asm_refuse else "0",
                             *cause], capture_output=True, text=True, timeout=60, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


def servi(mesure: dict) -> bool:
    return mesure["issue"] == "erreur" and "on_fatal" in mesure["message"]


def test_une_coupure_passagere_recharge_une_fois_puis_demarre(tmp_path: Path) -> None:
    stockage = tmp_path / "session.json"
    assert charger(stockage, True)["issue"] == "rechargée"
    assert servi(charger(stockage, False))


def test_une_coupure_durable_dit_quoi_faire_apres_un_seul_rechargement(tmp_path: Path) -> None:
    stockage = tmp_path / "session.json"
    assert charger(stockage, True)["issue"] == "rechargée"
    mesure = charger(stockage, True)
    assert mesure["issue"] == "erreur" and mesure["nom"] == "TelechargementImpossible", mesure
    assert mesure["fichier"] == "pyodide.asm.js" and "antivirus" in mesure["message"] and not mesure["recharge"]


def test_le_rechargement_reussi_rend_sa_garde(tmp_path: Path) -> None:
    stockage = tmp_path / "session.json"
    charger(stockage, True)
    assert servi(charger(stockage, False))
    assert charger(stockage, True)["issue"] == "rechargée"  # une nouvelle coupure, plus tard, recharge encore une fois


def test_deux_causes_a_la_suite_une_fois_chacune(tmp_path: Path) -> None:
    stockage = tmp_path / "session.json"
    rechargements = 0
    for _ in range(4):  # sujet plus récent que le lecteur, puis module refusé : jamais plus d'un rechargement par cause
        mesure = charger(stockage, True, "lecteur-perime", "5800")
        rechargements += mesure["issue"] == "rechargée"
    assert rechargements == 2, rechargements
    assert mesure["nom"] == "TelechargementImpossible"
    # la préparation réussie n'efface que la marque « import » : le même sujet ne recharge plus
    assert charger(stockage, False, "lecteur-perime", "5800")["issue"] != "rechargée"
    assert charger(stockage, False, "lecteur-perime", "5801")["issue"] == "rechargée"


def test_rechargerait_annonce_la_garde_sans_rien_marquer(tmp_path: Path) -> None:
    """``rechargerait`` dit d'avance ce que ``recharger_une_fois`` fera, sans marquer : SmartTeacher [SE-32] ne vide ses
    caches qu'avant un rechargement qui aura lieu (W1706, 24/12/2026)."""
    stockage = tmp_path / "session.json"
    premier = charger(stockage, False, "lecteur-perime", "a")
    assert premier["avant"] is True and premier["issue"] == "rechargée", premier
    second = charger(stockage, False, "lecteur-perime", "a")
    assert second["avant"] is False and second["issue"] != "rechargée", second
    assert charger("-", False, "lecteur-perime", "a")["avant"] is False  # sans sessionStorage : ni l'un ni l'autre


def test_sans_session_storage_pas_de_rechargement() -> None:
    mesure = charger("-", True)
    assert mesure["nom"] == "TelechargementImpossible" and not mesure["recharge"], mesure
