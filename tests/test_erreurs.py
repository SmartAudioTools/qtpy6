"""``qtpy6.erreurs`` : une exception non rattrapée passe au crochet précédent puis s'affiche, depuis n'importe quel fil."""

import sys
import threading

import pytest

from qtpy6.QtCore import Qt
from qtpy6.QtWidgets import QApplication

from qtpy6 import erreurs


@pytest.fixture
def installe(app, monkeypatch):
    vues, montrees = [], []
    monkeypatch.setattr(sys, "excepthook", lambda *e: vues.append(e[0]))
    monkeypatch.setattr(threading, "excepthook", lambda a: vues.append(a.exc_type))
    monkeypatch.setattr(erreurs, "_relais", None)
    monkeypatch.setattr(erreurs._Relais, "montrer", lambda self, m: montrees.append((m, threading.current_thread())))
    erreurs.installer()
    return vues, montrees


def lever(exc):
    try:
        raise exc
    except Exception:  # noqa: BLE001
        sys.excepthook(*sys.exc_info())


def test_crochet_precedent_puis_boite(installe):
    vues, montrees = installe
    lever(ValueError("perdue"))
    assert vues == [ValueError]
    assert len(montrees) == 1 and "ValueError: perdue" in montrees[0][0]


def test_autre_fil_affiche_dans_le_fil_principal(installe):
    vues, montrees = installe
    fil = threading.Thread(target=lever, args=(KeyError("fil"),))
    fil.start()
    fil.join()
    assert vues == [KeyError] and montrees == []
    QApplication.processEvents()
    assert len(montrees) == 1 and montrees[0][1] is threading.main_thread()


def test_threading_thread(installe):
    vues, montrees = installe

    def fil(exc):
        raise exc

    for exc in (OSError("fil"), SystemExit()):
        f = threading.Thread(target=fil, args=(exc,))
        f.start()
        f.join()
    QApplication.processEvents()
    assert vues == [OSError, SystemExit]
    assert len(montrees) == 1 and "OSError: fil" in montrees[0][0]


def test_second_appel_ne_double_pas(installe):
    vues, montrees = installe
    erreurs.installer()
    lever(ValueError())
    assert len(vues) == 1 and len(montrees) == 1


def test_boite_selectionnable_sans_toucher_au_style(app):
    app.setStyleSheet("QLabel { color: red; }")
    b = erreurs.boite("Traceback ...")
    assert "Traceback ..." in b.text()
    assert b.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    assert app.styleSheet() == "QLabel { color: red; }"
    copier = next(c for c in b.buttons() if c.text() == "Copier")
    copier.click()
    assert QApplication.clipboard().text() == "An unexpected Exception has occured!\nTraceback ..."
    app.setStyleSheet("")


def test_boite_se_ferme_par_echap(app):
    # [AUD-103] SmartFramework, 02/01/2027 : avec Ok et « Copier » (ActionRole), Qt ne trouve aucun bouton d'échappement
    # seul ; Échap et la croix ne fermaient plus la boîte
    from qtpy6.QtTest import QTest
    b = erreurs.boite("Traceback ...")
    b.show()
    QTest.keyClick(b, Qt.Key.Key_Escape)
    assert not b.isVisible()


def test_crochet_tolerant_a_une_valeur_qui_n_est_pas_une_exception(capsys):
    """[L-80] SmartTeacher, Safari 27 : ``sys.excepthook`` appelé avec une fonction en valeur et un texte en trace ;
    ``traceback.print_exception`` levait « 'str' object has no attribute 'tb_frame' » et perdait l'appelant."""
    import traceback

    def lire_fichier():
        pass

    erreurs.tolerant(traceback.print_exception)(TypeError, lire_fichier, "trace")
    sortie = capsys.readouterr().err
    assert "sys.excepthook appelé sans exception" in sortie and "lire_fichier" in sortie and "'trace'" in sortie
    assert "test_crochet_tolerant_a_une_valeur" in sortie  # l'appelant
    crochet = erreurs.tolerant(print)
    assert erreurs.tolerant(crochet) is crochet


def test_crochet_tolerant_laisse_passer_une_vraie_exception():
    vues = []
    try:
        raise ValueError("x")
    except ValueError as e:
        erreurs.tolerant(lambda *t: vues.append(t))(type(e), e, e.__traceback__)
    assert vues[0][0] is ValueError and vues[0][2] is not None


def test_crochet_tolerant_garde_l_exception_quand_seule_la_trace_est_fausse():
    vues = []
    try:
        raise KeyError("k")
    except KeyError as e:
        erreurs.tolerant(lambda *t: vues.append(t))(ValueError, e, "trace")
        assert vues[0][0] is KeyError and vues[0][2] is e.__traceback__
