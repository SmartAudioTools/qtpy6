"""miroir.modele.ModeleNuage : le nuage dossier par dossier pour une vue Qt, à la demande, sans rien sur le disque."""
from __future__ import annotations

from pathlib import Path

from qtpy6.QtCore import QModelIndex
from qtpy6.miroir.modele import ModeleNuage
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.web import application
from outils import Client
from test_qt import attendre


def nuage(tmp_path: Path) -> EspaceMemoire:
    espace = EspaceMemoire()
    c = Client(tmp_path / "remplir", SupportMemoire(espace))
    for nom in ("z.txt", "Dos/b.txt", "Dos/Sous/c.txt", "a.txt"):
        c.ecrire(nom, b"x" * 2048)
    assert c.synchroniser()
    return espace


def test_liste_a_la_demande(tmp_path: Path) -> None:
    application()
    m = ModeleNuage(SupportMemoire(nuage(tmp_path), pas_max=3))
    racine = QModelIndex()
    assert m.rowCount(racine) == 0 and m.canFetchMore(racine)
    m.fetchMore(racine)
    assert attendre(lambda: m.rowCount(racine) == 3)
    noms = [m.data(m.index(i, 0)) for i in range(3)]
    assert noms == ["Dos", "a.txt", "z.txt"]                       # dossiers d'abord, puis par nom
    assert m.data(m.index(1, 1)) == "2,0 Ko"
    dos = m.index(0, 0)
    assert m.est_dossier(dos) and m.hasChildren(dos) and m.rowCount(dos) == 0   # pas encore listé
    m.fetchMore(dos)
    assert attendre(lambda: m.rowCount(dos) == 2)
    assert [m.chemin(m.index(i, 0, dos)) for i in range(2)] == ["Dos/Sous", "Dos/b.txt"]
    assert m.parent(m.index(1, 0, dos)) == dos


def test_erreur_signalee_puis_relue(tmp_path: Path) -> None:
    application()
    support = SupportMemoire(nuage(tmp_path), coupe=True)
    m = ModeleNuage(support)
    erreurs: list[str] = []
    m.erreur.connect(lambda d, msg: erreurs.append(d))
    m.fetchMore(QModelIndex())
    assert attendre(lambda: erreurs == [""])
    assert m.canFetchMore(QModelIndex())                           # se relira
    support.coupe = False
    m.fetchMore(QModelIndex())
    assert attendre(lambda: m.rowCount(QModelIndex()) == 3)
