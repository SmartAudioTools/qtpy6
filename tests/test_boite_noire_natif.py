"""La boîte noire vue d'une application sur un bureau : ``QSettings().value(boite_noire.CLE)`` n'y est jamais posée (None),
``poser_precedente`` ne fait rien, ``qInfo`` passe sans erreur ; l'application lit et écrit les mêmes noms Qt qu'en ligne
(SmartTeacher, [DAP-33], W1284)."""

from qtpy6.QtCore import QSettings, qInfo
from qtpy6.web import boite_noire


def test_la_boite_precedente_est_absente_en_natif(app, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path))
    boite_noire.poser_precedente(app)
    assert boite_noire.precedente() is None
    assert QSettings().value(boite_noire.CLE) is None
    qInfo("une ligne de la boîte noire, sur la sortie d'erreur en natif")
    boite_noire.noter("sans effet en natif")


# La boîte native ([L-57] SmartTeacher, 14/12/2026) : ouverte par le lanceur natif, relue par la visite suivante dans
# QSettings au format de la page. Dossier et réglages dans tmp_path : rien dans le vrai AppDataLocation ni les vrais QSettings.
import sys  # noqa: E402

import pytest  # noqa: E402
from qtpy6.QtCore import QLockFile, qInstallMessageHandler  # noqa: E402


@pytest.fixture
def reglages(app, tmp_path):
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path / "reglages"))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "reglages"))
    yield tmp_path / "boite"
    boite_noire.fermer()


def _visite_precedente(app, dossier):
    boite_noire.ouvrir(app, dossier)
    return QSettings().value(boite_noire.CLE)


def test_la_visite_tuee_se_relit_a_la_suivante_au_format_de_la_page(app, reglages):
    boite_noire.ouvrir(app, reglages)
    qInfo("feuille 1 : soumise, validée ou figée")
    try:
        raise ValueError("cassé")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    boite_noire.fermer(quittee=False)  # le processus tué : ni aboutToQuit ni « page quittée »
    texte = _visite_precedente(app, reglages)
    tete = texte.splitlines()[0]
    assert tete.startswith("visite du ") and "dernier signe de vie" in tete and boite_noire.TUEE in tete
    assert "feuille 1 : soumise" in texte and "Traceback (most recent call last)" in texte and "ValueError: cassé" in texte
    assert len(list(reglages.glob("*.txt"))) == 1  # la visite morte jetée, seule reste celle-ci


def test_la_visite_quittee_le_dit(app, reglages):
    boite_noire.ouvrir(app, reglages)
    boite_noire.noter("copie rendue")
    boite_noire.fermer(quittee=True)
    texte = _visite_precedente(app, reglages)
    assert boite_noire.QUITTEE in texte.splitlines()[0] and boite_noire.TUEE not in texte


def test_une_visite_encore_vivante_n_est_pas_prise_pour_une_page_tuee(app, reglages):
    reglages.mkdir()
    (reglages / "1000-999999.txt").write_text("navigateur : natif\n00:00:01 autre lecteur ouvert\n", encoding="utf-8")
    autre = QLockFile(str(reglages / "1000-999999.lock"))  # l'autre lecteur, vivant : son verrou tenu
    assert autre.tryLock(0)
    try:
        assert _visite_precedente(app, reglages) is None
        assert (reglages / "1000-999999.txt").exists()
    finally:
        autre.unlock()


def test_les_gestionnaires_d_avant_sont_chaines(app, reglages):
    vus, exceptions = [], []
    avant_message = qInstallMessageHandler(lambda genre, contexte, texte: vus.append(texte))
    avant_crochet, sys.excepthook = sys.excepthook, lambda *e: exceptions.append(e[1])
    try:
        boite_noire.ouvrir(app, reglages)
        qInfo("message de Qt")
        sys.excepthook(KeyError, KeyError("k"), None)
        assert vus == ["message de Qt"] and len(exceptions) == 1
        boite_noire.fermer()
        qInfo("après")
        assert vus[-1] == "après"
    finally:
        qInstallMessageHandler(avant_message)
        sys.excepthook = avant_crochet


def test_la_boite_reste_bornee_et_compte_les_repetitions(app, reglages):
    boite_noire.ouvrir(app, reglages)
    for i in range(2 * boite_noire.LIGNES + 10):
        boite_noire.noter(f"ligne {i}")
    for _ in range(5):
        boite_noire.noter("la même")
    boite_noire.noter("x" * 5000)
    (chemin,) = reglages.glob("*.txt")
    lignes = chemin.read_text(encoding="utf-8").splitlines()
    assert len(lignes) <= 2 * boite_noire.LIGNES  # ramené à LIGNES dès qu'il en a le double : jamais réécrit à chaque ligne
    assert lignes[-2].endswith("la même (×5 depuis " + lignes[-2][:8] + ")")
    assert len(lignes[-1]) < boite_noire.LONGUEUR + 20 and " … " in lignes[-1]
    boite_noire.fermer(quittee=False)
    texte = _visite_precedente(app, reglages)  # la visite suivante n'en relit que LIGNES, comme la page
    assert len(texte.splitlines()) == 4 + boite_noire.LIGNES and "la même (×5" in texte
