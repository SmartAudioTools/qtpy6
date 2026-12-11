"""``qtpy6.web.stockage`` hors navigateur : la file des copies vers IndexedDB, Pyodide remplacé par une doublure. Le
montage lui-même (restauration, copie, relecture après démontage) est éprouvé dans Firefox :
web.md, « Rendre une application qtpy6 compatible », point 5."""

import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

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
    # la restauration d'un montage, le sien seul (_IDBFS_JS, éprouvé avec le vrai IDBFS plus bas)
    monkeypatch.setattr(stockage, "_idbfs", lambda: types.SimpleNamespace(
        restaurer=lambda chemin, rappel: rappels.append((True, rappel))))
    return rappels


def test_monter_hors_navigateur():
    with pytest.raises(ModuleNotFoundError):
        stockage.monter("/tmp/x")


def test_monter_laisse_le_navigateur_recopier_seul(pyodide, monkeypatch, tmp_path):
    """Le montage demande ``autoPersist`` à IDBFS (la copie après chaque écriture est au navigateur, pas à l'application),
    restaure ce montage seul en suspendant, et note le dossier dans ``_montes`` pour ``application(persistant=...)``."""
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


# Le vrai IDBFS d'Emscripten et ce module sous node, sur un faux indexedDB qui ordonne les transactions comme la norme
# (harnais stockage_idbfs_harnais.mjs). [CAD-7], W1284 : deux défauts prouvés par trace dans Firefox (sonde
# SmartTeacher_essais/equipe/w1284/etape3/idbfs/).
HARNAIS = Path(__file__).parent / "stockage_idbfs_harnais.mjs"
PYODIDE = Path(__file__).parent.parent / "site" / "pyodide-qt"
# le témoin : la correction retirée (IDBFS d'Emscripten tel quel, restauration par FS.syncfs(true) de tous les montages)
SANS_CORRECTION = """(FS) => ({ restaurer: (chemin, cb) => FS.syncfs(true, (err) => cb(err ? String(err) : null)) })"""


def idbfs(cas: str, source: Path = Path(stockage.__file__)) -> dict:
    if shutil.which("node") is None or not (PYODIDE / "pyodide.mjs").exists():
        pytest.skip("node ou site/pyodide-qt absent")
    sortie = subprocess.run(["node", str(HARNAIS), PYODIDE.as_uri() + "/", str(source), cas], capture_output=True,
                            text=True, timeout=300, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


@pytest.fixture
def sans_correction(tmp_path: Path) -> Path:
    texte = Path(stockage.__file__).read_text(encoding="utf-8")
    debut = texte.index('_IDBFS_JS = r"""') + len('_IDBFS_JS = r"""')
    fin = texte.index('"""', debut)
    (tmp_path / "stockage.py").write_text(texte[:debut] + SANS_CORRECTION + texte[fin:], encoding="utf-8")
    return tmp_path / "stockage.py"


def test_chaque_copie_validee_est_le_dossier_a_un_instant():
    """Défaut 1 : la copie d'IDBFS prenait la liste des fichiers, attendait la base, puis lisait les contenus ; le
    journal, écrit APRÈS le fichier qu'il décrit, était validé neuf à côté de l'ancien fichier, resté hors de la liste.
    Aucun état validé de la base ne doit avoir un journal plus récent qu'un fichier."""
    r = idbfs("ordre")
    assert r["copies"] == 20 and r["etats"] >= r["copies"] and r["incoherents"] == 0 and r["final"], r
    # beforeunload : armé pendant chaque copie, jamais laissé une fois tout écrit (aucune boîte « quitter la page ? »)
    assert r["retenue"]["armee"] >= r["copies"] and r["retenue"]["restante"] == 0, r


def test_un_put_qui_leve_ne_retient_pas_la_page():
    """Relecture W1357 : un put qui lève (DataCloneError, base fermée) dans la copie complète sortait par son catch
    sans retirer beforeunload : « quitter la page ? » à chaque fermeture, même tout écrit."""
    r = idbfs("put-leve")
    assert r["restant"] == 0 and r["retenue"] == 0 and r["ecrit"] == "après les erreurs", r


def test_temoin_sans_correction_le_journal_devance_les_fichiers(sans_correction):
    r = idbfs("ordre", sans_correction)
    assert r["copies"] == 20 and r["incoherents"] >= r["copies"], r  # chaque tour provoqué


def test_deux_montages_se_restaurent_apres_un_rechargement():
    """Défaut 2 : la copie lancée par autoPersist pendant la restauration de A effaçait de la base ce qui n'était pas
    encore remis, et la restauration de B (FS.syncfs(true), tous les montages) relisait A : « entry is undefined »."""
    r = idbfs("recharge")
    assert r["montages"] == {"A": "ok", "B": "ok"}, r
    assert r["fichiers"] == {"A": 63, "B": 63} and r["cles"]["apres"] == r["cles"]["avant"], r


def test_temoin_sans_correction_le_second_montage_echoue(sans_correction):
    assert "undefined" in idbfs("recharge", sans_correction)["montages"]["B"]


def test_onglet_ferme_dans_la_tache_de_l_ecriture():
    """Défaut 3 ([CAD-7], W1357, mesuré dans Chromium : 5 pertes sur 6) : la copie d'autoPersist partait au tour de
    boucle suivant, puis lisait la base avant d'écrire ; un onglet fermé juste après l'écriture la perdait. La copie
    se fait maintenant dans la tâche même ; la page neuve retrouve le fichier par le montage ordinaire, date comprise."""
    r = idbfs("fermeture")
    assert r["relu"] == "écrit puis onglet fermé" and r["mtime_relu"] == r["mtime"] and r["n"] == 201, r


def test_une_ecriture_pendant_la_destruction_de_la_page_revient_par_le_journal():
    """Reste de l'étape 3 ([CAD-7], W1357 puis W1503) : Chromium peut détruire la page avant que la transaction de la
    copie immédiate arrive à la base, même commise. La dernière écriture de chaque fichier est aussi notée, dans la même
    tâche, dans localStorage (synchrone), rejouée au montage suivant, puis retirée quand sa copie est validée."""
    r = idbfs("journal")
    assert r["relu"] == "écrit pendant la destruction" and r["bin"] == list(range(256)), r
    assert r["ancien"] == "copié" and r["journal_avant"], r
    assert r["efface"] is None and r["tmp"] is None and r["h"] == "renommé", r  # rien d'effacé ne ressuscite
    assert r["base"] == "écrit pendant la destruction" and r["journal_apres"] == [], r


def test_un_renommage_est_copie_tout_de_suite_sans_erreur():
    """Reste de l'étape 3 ([CAD-7], W1357 puis W1503) : IDBFS appelle queuePersist depuis node_ops.rename, AVANT que
    FS.rename ait remis le nœud dans sa table des noms ; la copie immédiate y relisait le nouveau nom et levait ENOENT
    (errno 44, une fois par visite), puis retombait sur la copie complète, au tour de boucle suivant."""
    r = idbfs("renommage")
    assert r["avertis"] == [] and r["immediate"] >= 1, r
    assert r["final"] == "sûr" and r["temporaire"] is False, r


def test_temoin_sans_copie_immediate_l_onglet_ferme_perd_le_fichier(tmp_path):
    texte = Path(stockage.__file__).read_text(encoding="utf-8")
    sans = texte.replace("try { fait = immediate(mount); }", "try { fait = false; }")
    assert sans != texte
    (tmp_path / "stockage.py").write_text(sans, encoding="utf-8")
    assert idbfs("fermeture", tmp_path / "stockage.py")["relu"] is None

