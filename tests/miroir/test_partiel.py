"""Mode partiel du synchroniseur (boîte de fichiers sur tout un nuage) : seuls les fichiers demandés ou écrits ici
sont tenus à jour ; le contrat anti-perte reste le même."""
from __future__ import annotations

from pathlib import Path

from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.miroir.synchroniseur import Synchroniseur
from outils import MARQUE_CONFLIT, Client, arbre


def partiel(cache: Path, espace: EspaceMemoire) -> Client:
    c = Client(cache, SupportMemoire(espace))
    c.sync = Synchroniseur(cache, c.support, horloge=c.horloge, partiel=True)
    return c


def test_partiel_ne_rapatrie_que_ce_qui_est_suivi(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    autre = Client(tmp_path / "autre", SupportMemoire(espace))
    for nom in ("a.txt", "dos/b.txt", "dos/c.txt"):
        autre.ecrire(nom, nom.encode())
    assert autre.synchroniser()
    p = partiel(tmp_path / "p", espace)
    assert p.synchroniser()
    assert arbre(p.cache, p.sync._ignore) == {}                     # rien de toute la racine
    p.sync.suivre("dos/b.txt")
    assert p.synchroniser()
    assert arbre(p.cache, p.sync._ignore) == {"dos/b.txt": b"dos/b.txt"}
    autre.ecrire("dos/b.txt", b"neuf")                                # changé ailleurs : suivi
    autre.ecrire("dos/c.txt", b"neuf aussi")                          # changé ailleurs : pas suivi
    assert autre.synchroniser()
    assert p.synchroniser()
    assert arbre(p.cache, p.sync._ignore) == {"dos/b.txt": b"neuf"}


def test_partiel_envoi_et_conflit(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    p = partiel(tmp_path / "p", espace)
    p.ecrire("note.txt", b"ici")                                      # écrit par la boîte : part
    assert p.synchroniser()
    assert espace.contenus() == {"note.txt": b"ici"}
    autre = Client(tmp_path / "autre", SupportMemoire(espace))
    assert autre.synchroniser()
    autre.ecrire("note.txt", b"la-bas")
    assert autre.synchroniser()
    p.ecrire("note.txt", b"ici encore")                               # les deux ont changé
    assert p.synchroniser()
    assert espace.contenus()["note.txt"] == b"la-bas"                 # arrivée la première : garde le nom
    assert espace.contenus()["note" + MARQUE_CONFLIT + ".txt"] == b"ici encore"


def test_miroir_rapatrier_releve_un_cache_perime(tmp_path: Path) -> None:
    """Condition 3 : un fichier du cache plus vieux que celui du nuage se rapatrie de nouveau à l'ouverture."""
    from qtpy6.miroir.qt import Miroir, en_fond
    from qtpy6.web import application
    from test_qt import attendre
    application()
    espace = EspaceMemoire()
    autre = Client(tmp_path / "autre", SupportMemoire(espace))
    autre.ecrire("d/f.txt", b"v1")
    assert autre.synchroniser()
    m = Miroir(tmp_path / "cache", SupportMemoire(espace), partiel=True)
    t = en_fond(m.rapatrier("d/f.txt"))
    assert attendre(t.done) and t.result()
    assert (tmp_path / "cache/d/f.txt").read_bytes() == b"v1"
    autre.ecrire("d/f.txt", b"v2")
    assert autre.synchroniser()
    t = en_fond(m.rapatrier("d/f.txt"))
    assert attendre(t.done) and t.result()
    assert (tmp_path / "cache/d/f.txt").read_bytes() == b"v2"
