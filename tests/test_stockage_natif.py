"""``qtpy6.web.stockage`` sur un bureau : les mêmes appels que dans le navigateur (``lire``, ``ecrire``, ``effacer``,
``cles``, ``ecrire_durable``, ``lire_durable``) rangent des fichiers dans le dossier de données de l'application, deux
magasins séparés comme localStorage et IndexedDB. Le lecteur natif de SmartTeacher garde ainsi sa copie en cours par le
même code que la page ([DAP-33], W1284)."""

import asyncio

import pytest

from qtpy6.web import stockage


@pytest.fixture
def dossier(monkeypatch, tmp_path):
    monkeypatch.setattr(stockage, "DOSSIER", str(tmp_path))
    return tmp_path


def test_lire_ecrire_effacer_hors_navigateur(dossier):
    cle = "smartteacher-qt|TP 01/Élève A|date"
    assert stockage.lire(cle) is None
    assert stockage.ecrire(cle, "texte é\n") is True
    assert stockage.lire(cle) == "texte é\n"
    assert stockage.cles() == [cle]
    stockage.effacer(cle)
    assert stockage.lire(cle) is None and stockage.cles() == []
    stockage.effacer(cle)  # absente : sans erreur, comme removeItem


def test_les_deux_magasins_sont_separes(dossier, app):
    cle = "copie"
    stockage.ecrire(cle, "dernier état")
    vu = []
    assert stockage.ecrire_durable(cle, "copie validée", apres=lambda: vu.append(1)) is True
    assert vu == []  # comme IndexedDB : jamais pendant l'appel
    app.processEvents()
    assert vu == [1]
    assert stockage.lire(cle) == "dernier état"
    assert asyncio.run(stockage.lire_durable(cle)) == "copie validée"
    assert stockage.cles() == [cle]  # cles() est celle de localStorage seule
    stockage.effacer(cle)
    assert asyncio.run(stockage.lire_durable(cle)) == "copie validée"
    assert asyncio.run(stockage.lire_durable("absente")) is None


def test_ecrire_refuse_rend_false(monkeypatch, tmp_path):
    fichier = tmp_path / "pas un dossier"
    fichier.write_text("")
    monkeypatch.setattr(stockage, "DOSSIER", str(fichier))
    assert stockage.ecrire("x", "y") is False
    assert stockage.ecrire_durable("x", "y") is False


def test_dossier_par_defaut_sous_les_donnees_de_l_application(monkeypatch, app):
    monkeypatch.setattr(stockage, "DOSSIER", None)
    assert stockage._dossier().endswith("stockage")


@pytest.mark.parametrize("cle", ["", ".", ".h", "é" * 300, "a/b|c d"])
def test_toute_cle_se_range_et_se_relit(dossier, cle):
    assert stockage.ecrire(cle, "x\r\ny\rz") is True
    assert stockage.lire(cle) == "x\r\ny\rz"
    assert stockage.cles() == [cle]
    stockage.effacer(cle)
    assert stockage.lire(cle) is None


def test_un_retour_chariot_n_empeche_pas_apres(dossier, app):
    vu = []
    assert stockage.ecrire_durable("c", "a\r\nb", apres=lambda: vu.append(1)) is True
    app.processEvents()
    assert vu == [1]


def test_texte_inencodable_rend_false_sans_temporaire(dossier):
    assert stockage.ecrire("b", "\udc80") is False
    assert list((dossier / "local").iterdir()) == []
