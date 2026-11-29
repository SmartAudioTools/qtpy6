"""La boîte noire de ``qtpy6web.js`` sous node (``boite_noire_harnais.mjs``) : un onglet caché ou une page reprise du cache
du navigateur ne sont pas des gels (50 des 90 alertes des boîtes noires des élèves, 06-09/11/2026, jusqu'à 596 s, n'étaient
que le temps passé ailleurs) ; un vrai gel l'est toujours."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ICI = Path(__file__).parent
JS = ICI.parent / "qtpy6" / "web" / "js" / "qtpy6web.js"


@pytest.fixture(scope="module")
def scenarios() -> dict:
    if shutil.which("node") is None:
        pytest.skip("node absent")
    sortie = subprocess.run(["node", str(ICI / "boite_noire_harnais.mjs"), JS.as_uri()], capture_output=True, text=True,
                            timeout=60, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


def alertes(lignes: list[str]) -> list[str]:
    return [l for l in lignes if l.startswith(("gel de la page", "la boucle de Qt ne tourne plus"))]


def test_onglet_cache_n_est_pas_un_gel(scenarios: dict) -> None:
    assert alertes(scenarios["onglet_cache"]["lignes"]) == []


def test_retour_du_cache_n_est_ni_un_gel_ni_une_page_quittee(scenarios: dict) -> None:
    s = scenarios["cache_navigateur"]
    assert alertes(s["lignes"]) == []
    assert "page reprise du cache du navigateur" in s["lignes"]
    assert s["fin"] is None


def test_retour_du_cache_sans_visibilitychange(scenarios: dict) -> None:
    s = scenarios["cache_sans_visibilite"]
    assert alertes(s["lignes"]) == []
    assert s["fin"] is None


def test_un_fil_bloque_reste_un_gel(scenarios: dict) -> None:
    lignes = alertes(scenarios["fil_bloque"]["lignes"])
    assert any(l.startswith("gel de la page : 11.0 s") for l in lignes), lignes


def test_une_boucle_de_qt_arretee_reste_notee(scenarios: dict) -> None:
    lignes = scenarios["qt_arretee"]["lignes"]
    assert alertes(lignes) == [l for l in lignes if l.startswith("la boucle de Qt ne tourne plus depuis 4.0 s")] != [], lignes


def test_page_morte_cachee_n_est_pas_tuee(scenarios: dict) -> None:
    precedente = scenarios["morte_cachee"]["precedente"]
    assert "pendant qu'elle était cachée" in precedente and "tuée" not in precedente, precedente


def test_page_morte_visible_reste_tuee(scenarios: dict) -> None:
    assert "page tuée sans être quittée" in scenarios["morte_visible"]["precedente"]


def test_page_figee_puis_liberee_n_est_pas_tuee(scenarios: dict) -> None:
    precedente = scenarios["morte_figee"]["precedente"]
    assert "figée puis libérée par le navigateur" in precedente and "tuée" not in precedente, precedente


def test_memoire_dans_l_en_tete(scenarios: dict) -> None:
    assert "mémoire JS : 50 Mo (au plus 50) sur 4096 Mo" in scenarios["morte_visible"]["texte"]


def test_message_long_garde_sa_fin(scenarios: dict) -> None:
    """La cause d'une erreur suit souvent un long chemin : coupé au milieu, le message la garde (W968 SmartTeacher)."""
    ligne = next(l for l in scenarios["message_long"]["lignes"] if l.startswith("bilan "))
    assert ligne.endswith("Error: chemin refusé : la cause") and " … " in ligne and len(ligne) < 1100, ligne


def test_rejet_nomme_sa_valeur(scenarios: dict) -> None:
    """[L-80] SmartTeacher : « promesse rejetée : … » ne disait ni le type ni l'origine de la valeur."""
    assert scenarios["rejet_texte"]["lignes"] == ["promesse rejetée : [string] invalid exception object"]
    (fonction,) = scenarios["rejet_fonction"]["lignes"]
    assert fonction.startswith("promesse rejetée : [Function] lire_fichier : function lire_fichier()")
    (erreur,) = scenarios["rejet_erreur"]["lignes"]
    assert erreur.startswith("promesse rejetée : [TypeError] TypeError: invalid exception object ; pile : ")
    assert "_future_helper.py:7" in erreur


def test_note_de_l_application_scellee_aussitot(scenarios: dict) -> None:
    """[L-79] SmartTeacher : la page tuée 2 s après « feuille 1 : soumise » ; la ligne doit survivre sans tic."""
    assert scenarios["note_application"]["lignes"] == ["feuille 1 : soumise"]


def test_tas_et_pile_du_module_wasm(scenarios: dict) -> None:
    """[L-77] SmartTeacher : « memory access out of bounds » ; le tas et la pile C se relèvent."""
    assert scenarios["wasm"] == {"tas": 64, "pile": 1024, "taille": 5120, "sp": 5 * 1048576}
