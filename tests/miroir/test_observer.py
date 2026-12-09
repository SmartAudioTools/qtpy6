"""Synchroniseur.observer() : ce qu'une application ordinaire fait au cache sans rien signaler (open/write, os.remove,
os.rename) est constaté et part, sans jamais lever les règles anti-perte ([CAD-7], étape 2)."""
from __future__ import annotations

import os
from pathlib import Path

from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from outils import Client, tout_synchroniser


def deux(tmp_path: Path) -> tuple[EspaceMemoire, Client, Client]:
    espace = EspaceMemoire()
    return espace, Client(tmp_path / "A", SupportMemoire(espace)), Client(tmp_path / "B", SupportMemoire(espace))


def ecrire_sans_signal(c: Client, chemin: str, donnees: bytes) -> None:
    cible = c.cache / chemin
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(donnees)


def test_ecriture_non_signalee_part(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    ecrire_sans_signal(a, "dos/notes.txt", b"v1")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"dos/notes.txt": b"v1"}
    assert b.fichiers() == {"dos/notes.txt": b"v1"}
    ecrire_sans_signal(a, "dos/notes.txt", b"v2 plus long")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert b.fichiers() == {"dos/notes.txt": b"v2 plus long"}


def test_suppression_non_signalee_part(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    a.ecrire("x.txt", b"x")
    a.ecrire("y.txt", b"y")
    tout_synchroniser([a, b])
    a.sync.observer()                       # x.txt est VU ici
    os.remove(a.cache / "x.txt")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"y.txt": b"y"}
    assert b.fichiers() == {"y.txt": b"y"}


def test_renommage_non_signale_part(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    a.ecrire("ancien.txt", b"contenu")
    tout_synchroniser([a, b])
    a.sync.observer()
    os.rename(a.cache / "ancien.txt", a.cache / "nouveau.txt")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"nouveau.txt": b"contenu"}
    assert b.fichiers() == {"nouveau.txt": b"contenu"}


def test_absent_au_demarrage_reste_rapatrie(tmp_path: Path) -> None:
    """Règle 1 : un fichier qui manque dès le démarrage (cache purgé) n'a pas été VU disparaître."""
    espace, a, b = deux(tmp_path)
    a.ecrire("garde.txt", b"g")
    tout_synchroniser([a, b])
    os.remove(a.cache / "garde.txt")        # pendant l'arrêt
    a.relancer()
    a.sync.observer()
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"garde.txt": b"g"}
    assert a.fichiers() == {"garde.txt": b"g"}


def test_ce_que_pose_le_synchroniseur_ne_produit_aucun_signal(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    b.sync.observer()
    a.ecrire("venu.txt", b"v")
    tout_synchroniser([a, b])               # rapatrié chez B
    signaux = dict(b.sync._signaux)
    b.sync.observer()
    assert b.sync._signaux == signaux
    a.supprimer("venu.txt")
    tout_synchroniser([a, b])               # retiré chez B par le synchroniseur
    b.sync.observer()
    assert b.sync._signaux == signaux
    assert espace.contenus() == {} and b.fichiers() == {}


def test_fichier_ouvert_ignore_jusqu_a_sa_fermeture(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    a.sync.signaler_ouverture("long.txt")
    ecrire_sans_signal(a, "long.txt", b"moitie")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {}
    ecrire_sans_signal(a, "long.txt", b"moitie et fin")
    a.sync.signaler_fermeture("long.txt")
    tout_synchroniser([a, b])
    assert espace.contenus() == {"long.txt": b"moitie et fin"}


def test_temporaire_qsavefile_jamais_envoye(tmp_path: Path) -> None:
    espace, a, b = deux(tmp_path)
    ecrire_sans_signal(a, "doc.txt.Ab12Cd", b"en cours")   # nom d'un temporaire de QSaveFile
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {}
    os.rename(a.cache / "doc.txt.Ab12Cd", a.cache / "doc.txt")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"doc.txt": b"en cours"}


def test_renommage_sur_un_fichier_de_meme_taille_et_de_meme_date(tmp_path: Path) -> None:
    """Relecture du 09/12 : ``a`` renommé par-dessus ``b`` (même taille, même date, vieux tous deux) gardait la taille et
    la date de ``b`` ; ``b`` n'était pas relu, ``a`` partait à la corbeille et « AAAA » n'existait plus qu'ici."""
    espace, a, b = deux(tmp_path)
    a.ecrire("a.txt", b"AAAA")
    a.ecrire("b.txt", b"BBBB")
    for nom in ("a.txt", "b.txt"):
        os.utime(a.cache / nom, ns=(10**18 // 1000, 10**18 // 1000))   # 2001 : vieux, même date
    tout_synchroniser([a, b])
    a.sync.observer()
    a.sync._vus_a += 5_000_000_000                                      # le relevé précédent, cinq secondes plus tôt
    os.rename(a.cache / "a.txt", a.cache / "b.txt")
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"b.txt": b"AAAA"}
    assert b.fichiers() == {"b.txt": b"AAAA"}


def test_reecriture_de_meme_taille_dans_le_meme_tic(tmp_path: Path) -> None:
    """Une réécriture de même taille qui garde la même date (même tic d'horloge) est relue tant que la date est récente."""
    espace, a, b = deux(tmp_path)
    ecrire_sans_signal(a, "n.txt", b"v1")
    a.sync.observer()
    tout_synchroniser([a, b])
    a.sync.observer()
    avant = os.stat(a.cache / "n.txt")
    (a.cache / "n.txt").write_bytes(b"v2")
    os.utime(a.cache / "n.txt", ns=(avant.st_atime_ns, avant.st_mtime_ns))
    a.sync.observer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"n.txt": b"v2"}
