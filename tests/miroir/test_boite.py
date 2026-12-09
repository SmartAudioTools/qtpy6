"""qtpy6.boite_fichiers : la boîte dessinée par Qt rend un chemin local ; un fichier du nuage est rapatrié dans le
cache de son lecteur, un fichier enregistré dans un nuage part par le miroir partiel."""
from __future__ import annotations

from pathlib import Path

from qtpy6.QtCore import QModelIndex
from qtpy6.boite_fichiers import ENREGISTRER, OUVRIR, BoiteFichiers, Lecteur
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.web import application
from outils import Client
from test_qt import attendre


def lecteur(tmp_path: Path, espace: EspaceMemoire) -> Lecteur:
    return Lecteur("Nuage", SupportMemoire(espace), tmp_path / "cache")


def test_ouvrir_dans_le_nuage(tmp_path: Path) -> None:
    application()
    espace = EspaceMemoire()
    autre = Client(tmp_path / "autre", SupportMemoire(espace))
    autre.ecrire("cours/a.txt", b"contenu")
    assert autre.synchroniser()
    lec = lecteur(tmp_path, espace)
    b = BoiteFichiers(None, "", "", "Textes (*.txt)", OUVRIR, [lec])
    b.lieux.setCurrentRow(1)
    m = lec.modele
    assert attendre(lambda: m.rowCount(QModelIndex()) == 1)
    b._double_clic(m.index(0, 0))                                  # entre dans « cours »
    m.fetchMore(b.vue.rootIndex())
    assert attendre(lambda: m.rowCount(b.vue.rootIndex()) == 1)
    b._clic(m.index(0, 0, b.vue.rootIndex()))
    assert b.nom.text() == "a.txt"
    b._valider()
    assert b.choisis == [str(tmp_path / "cache/cours/a.txt")]
    assert Path(b.choisis[0]).read_bytes() == b"contenu"
    assert b.filtre_choisi == "Textes (*.txt)"


def test_enregistrer_dans_le_nuage_part(tmp_path: Path) -> None:
    application()
    espace = EspaceMemoire()
    lec = lecteur(tmp_path, espace)
    b = BoiteFichiers(None, "", "", "Textes (*.txt)", ENREGISTRER, [lec])
    b.lieux.setCurrentRow(1)
    b.nom.setText("neuf")
    b._valider()
    assert b.choisis == [str(tmp_path / "cache/neuf.txt")]          # extension du filtre
    Path(b.choisis[0]).write_bytes("écrit".encode())
    assert attendre(lambda: espace.contenus().get("neuf.txt") == "écrit".encode())


def test_ouvrir_sur_le_disque(tmp_path: Path) -> None:
    application()
    (tmp_path / "local.txt").write_text("x")
    b = BoiteFichiers(None, "", str(tmp_path), "", OUVRIR, [])
    b.nom.setText("local.txt")
    b._valider()
    assert b.choisis == [str(tmp_path / "local.txt")]


def test_envoi_en_attente_se_voit_et_reprend(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Condition 2 : un fichier enregistré dans un nuage injoignable n'est jamais « enregistré » en silence : message,
    puis envoi repris au lancement suivant (la file est au journal du cache)."""
    from qtpy6 import boite_fichiers
    from qtpy6.miroir.qt import en_fond
    application()
    vus: list[str] = []
    monkeypatch.setattr(boite_fichiers.QMessageBox, "warning", lambda *a: vus.append(a[2]))
    espace = EspaceMemoire()
    lec = Lecteur("Nuage", SupportMemoire(espace, coupe=True), tmp_path / "cache")
    monkeypatch.setattr(boite_fichiers, "LECTEURS", [lec])
    b = BoiteFichiers(None, "", "", "", ENREGISTRER, None)
    b.lieux.setCurrentRow(1)
    b.nom.setText("hors_ligne.txt")
    b._valider()
    Path(b.choisis[0]).write_text("à garder")
    t = en_fond(lec.miroir.terminer())
    assert attendre(t.done) and t.result() is False
    assert "hors_ligne.txt" in boite_fichiers.signaler_en_attente("à la fermeture")
    assert vus and "prochain lancement" in vus[0]
    relance = Lecteur("Nuage", SupportMemoire(espace), tmp_path / "cache")      # lancement suivant, réseau revenu
    assert attendre(lambda: espace.contenus().get("hors_ligne.txt") == "à garder".encode())
    monkeypatch.setattr(boite_fichiers, "LECTEURS", [relance])
    assert boite_fichiers.signaler_en_attente("au lancement") == ""


def test_sans_lecteurs_rien_ne_change(tmp_path: Path) -> None:
    """Condition 4 : sans lecteurs déclarés, QFileDialog reste celui du binding."""
    from qtpy6 import boite_fichiers
    from qtpy6.QtWidgets import QFileDialog
    application(persistant=tmp_path / "p")
    if not boite_fichiers.LECTEURS:
        assert QFileDialog.getOpenFileName is not boite_fichiers.getOpenFileName
        assert "boite_fichiers" not in (getattr(QFileDialog.getSaveFileName, "__module__", "") or "")
