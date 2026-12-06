"""``qtpy6.web.stockage`` hors navigateur : la file des copies vers IndexedDB, Pyodide remplacé par une doublure. Le
montage lui-même (restauration, copie, relecture après démontage) est éprouvé dans Firefox :
web.md, « Rendre une application qtpy6 compatible », point 5."""

import sys
import types

import pytest

from qtpy6.web import bloquant, stockage


@pytest.fixture
def pyodide(monkeypatch):
    """Un ``FS.syncfs`` qui garde ses rappels : le test décide quand chaque copie finit."""
    rappels = []
    fs = types.SimpleNamespace(syncfs=lambda peupler, rappel: rappels.append((peupler, rappel)))
    monkeypatch.setitem(sys.modules, "pyodide_js", types.SimpleNamespace(FS=fs))
    ffi = types.ModuleType("pyodide.ffi")
    ffi.create_once_callable = lambda f: f
    monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide"))
    monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)
    monkeypatch.setattr(stockage, "_synchro", {"etat": None, "attente": []})
    monkeypatch.setattr(stockage, "_web", lambda: True)  # la doublure tient lieu du navigateur : pas le magasin du bureau
    return rappels


def test_monter_hors_navigateur():
    with pytest.raises(ModuleNotFoundError):
        stockage.monter("/tmp/x")


def test_monter_laisse_le_navigateur_recopier_seul(pyodide, monkeypatch, tmp_path):
    """Le montage demande ``autoPersist`` à IDBFS (la copie après chaque écriture est au navigateur, pas à l'application),
    restaure (``syncfs(True)``) en suspendant, et note le dossier dans ``_montes`` pour ``application(persistant=...)``."""
    montages = []
    fs = sys.modules["pyodide_js"].FS
    fs.filesystems = types.SimpleNamespace(IDBFS="idbfs")
    fs.mount = lambda type_, options, chemin: montages.append((type_, options, chemin))
    monkeypatch.setitem(sys.modules, "js", types.SimpleNamespace(Object=types.SimpleNamespace(new=types.SimpleNamespace),
                                                                 navigator=types.SimpleNamespace()))
    monkeypatch.setattr(bloquant, "_suspendre", lambda brancher: (brancher(lambda e=None: None), pyodide[-1][1]()) and None)
    monkeypatch.setattr(stockage, "_montes", set())
    dossier = tmp_path / "eleve"
    stockage.monter(dossier)
    assert dossier.is_dir()
    assert [(t, o.autoPersist, c) for t, o, c in montages] == [("idbfs", True, str(dossier))]
    assert [p for p, _ in pyodide] == [True]  # la restauration, et aucune copie à la charge de l'application
    assert stockage._montes == {str(dossier)}


def test_monter_dit_la_taille_et_avertit_au_dela_du_seuil(pyodide, monkeypatch, tmp_path, capsys):
    """À l'ouverture, la taille de ce qu'IndexedDB a remis dans le dossier (tout relu en mémoire à chaque visite) est dite
    dans la console ; au-delà de ``SEUIL_PERSISTANT``, un avertissement : une détection, l'application continue."""
    fs = sys.modules["pyodide_js"].FS
    fs.filesystems, fs.mount = types.SimpleNamespace(IDBFS="idbfs"), lambda *a: None
    monkeypatch.setitem(sys.modules, "js", types.SimpleNamespace(Object=types.SimpleNamespace(new=types.SimpleNamespace),
                                                                 navigator=types.SimpleNamespace()))
    monkeypatch.setattr(bloquant, "_suspendre", lambda brancher: (brancher(lambda e=None: None), pyodide[-1][1]()) and None)
    monkeypatch.setattr(stockage, "_montes", set())
    monkeypatch.setattr(stockage, "SEUIL_PERSISTANT", 3 * 2**20, raising=False)
    petit, gros = tmp_path / "petit", tmp_path / "gros"
    (petit / "a").mkdir(parents=True)
    (petit / "a" / "f.txt").write_bytes(b"x" * 1000)
    gros.mkdir()
    with open(gros / "lourd.bin", "wb") as f:
        f.truncate(5 * 2**20)  # creux : 5 Mio annoncés sans les écrire
    stockage.monter(petit)
    sortie = capsys.readouterr().out
    assert f"{petit} : 1 fichiers, 0,0 Mio" in sortie and "attention" not in sortie
    stockage.monter(gros)
    sortie = capsys.readouterr().out
    assert f"{gros} : 1 fichiers, 5,0 Mio" in sortie and "attention" in sortie and "3 Mio" in sortie


def test_une_ecriture_pendant_la_copie_en_relance_une_seule(pyodide):
    stockage.synchroniser()
    stockage.synchroniser()
    stockage.synchroniser()
    assert [p for p, _ in pyodide] == [False]  # une copie en cours, les deux écritures suivantes attendent sa fin
    pyodide[0][1]()
    assert len(pyodide) == 2  # une seule relance pour les deux
    pyodide[1][1]()
    assert len(pyodide) == 2 and stockage._synchro["etat"] is None


def test_attendre_reprend_quand_tout_est_copie(pyodide, monkeypatch, capsys):
    repris = []
    monkeypatch.setattr(bloquant, "_suspendre", lambda brancher: brancher(lambda: repris.append(True)))
    stockage.synchroniser(attendre=True)
    stockage.synchroniser()
    pyodide[0][1]("QuotaExceededError")
    assert not repris  # la relance n'est pas finie
    pyodide[1][1]()
    assert repris == [True]
    assert "QuotaExceededError" in capsys.readouterr().out


class _Promesse:
    """Une promesse JS factice : le test décide quand elle se résout (``tenir``) ou échoue (``rompre``)."""

    def __init__(self):
        self.suites = []

    def then(self, ok, ko):
        self.suites.append((ok, ko))

    def tenir(self, valeur):
        for ok, _ in self.suites:
            ok(valeur)

    def rompre(self, erreur):
        for _, ko in self.suites:
            ko(erreur)


def test_ecrire_durable_n_appelle_apres_que_sur_une_ecriture_relue_identique(pyodide, monkeypatch):
    """``ecrire_durable`` ([L-76] SmartTeacher) : ``apres`` n'est appelé que quand IndexedDB a validé l'écriture et la
    rend identique ; un refus va à la boîte noire, sans ``apres`` ; IndexedDB absent : False tout de suite."""
    from qtpy6.web import boite_noire

    promesses, notes, appeles = [], [], []
    magasin = types.SimpleNamespace(ecrire=lambda cle, texte: promesses.append(_Promesse()) or promesses[-1])
    monkeypatch.setattr(stockage, "_durable", [magasin])
    monkeypatch.setattr(boite_noire, "noter", notes.append)
    assert stockage.ecrire_durable("k", "v1", apres=lambda: appeles.append(1))
    assert stockage.ecrire_durable("k", "v2", apres=lambda: appeles.append(2))
    promesses[0].tenir(False)  # relue : v2 est passée entre-temps
    promesses[1].rompre("QuotaExceededError")
    assert appeles == [] and "QuotaExceededError" in notes[0] and stockage.SIGNE_DE_REFUS in notes[0]
    assert stockage.ecrire_durable("k", "v3", apres=lambda: appeles.append(3))
    promesses[2].tenir(True)
    assert appeles == [3]
    magasin.ecrire = lambda cle, texte: (_ for _ in ()).throw(RuntimeError("indexedDB absent"))
    assert stockage.ecrire_durable("k", "v4") is False and "indexedDB absent" in notes[-1]
