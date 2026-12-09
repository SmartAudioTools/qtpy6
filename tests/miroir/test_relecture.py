"""Défauts relevés par la relecture indépendante de [CAD-7] (W1284) : un test par défaut, vu rouge avant correctif."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from qtpy6.miroir.journal import DOSSIER, NOM, Journal
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.miroir.synchroniseur import ABSENT_ICI
from outils import Client, tout_synchroniser


def deux_clients(tmp_path: Path, sensible_casse: bool = True) -> tuple[EspaceMemoire, Client, Client]:
    espace = EspaceMemoire(sensible_casse=sensible_casse)
    return espace, Client(tmp_path / "A", SupportMemoire(espace)), Client(tmp_path / "B", SupportMemoire(espace))


@pytest.fixture
def illisible():
    """Rend un fichier illisible (droit refusé), et le rend lisible à la fin du test."""
    rendus: list[Path] = []

    def poser(p: Path) -> None:
        os.chmod(p, 0)
        rendus.append(p)
        try:
            p.read_bytes()
        except PermissionError:
            return
        pytest.skip("le droit refusé ne s'applique pas ici (root ?)")

    yield poser
    for p in rendus:
        if p.exists():
            os.chmod(p, 0o644)


# ---------------------------------------------------------------- défaut 1 : illisible ≠ absent

def test_d1a_fichier_illisible_ne_part_pas_a_la_corbeille(tmp_path: Path, illisible) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("f.txt", b"v1")
    assert a.synchroniser()
    illisible(a.cache / "f.txt")
    a.sync.signaler_fermeture("f.txt")
    assert not a.synchroniser()                       # reporté au tour suivant
    a.relancer()                                      # et au redémarrage (rescan)
    assert not a.synchroniser()
    assert espace.corbeille == []
    assert espace.contenus() == {"f.txt": b"v1"}
    os.chmod(a.cache / "f.txt", 0o644)
    assert a.synchroniser()
    assert espace.contenus() == {"f.txt": b"v1"} and espace.corbeille == []


def test_d1b_fichier_illisible_n_est_pas_ecrase_par_le_nuage(tmp_path: Path, illisible) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("f.txt", b"v1")
    tout_synchroniser([a, b])
    b.ecrire("f.txt", b"v2 de B")
    assert b.synchroniser()
    a.ecrire("f.txt", b"v2 de A")
    illisible(a.cache / "f.txt")
    assert not a.synchroniser()
    os.chmod(a.cache / "f.txt", 0o644)
    assert (a.cache / "f.txt").read_bytes() == b"v2 de A"
    tout_synchroniser([a, b])
    assert sorted(espace.contenus().values()) == [b"v2 de A", b"v2 de B"]


# ---------------------------------------------------------------- défaut 2 : temporaire déclaré et journal corrompu

def test_d2_temporaire_declare_survit_au_journal_corrompu(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("rapport.txt", b"v1")
    assert a.synchroniser()
    temp = "rapport.txt.kxpqzr"                       # une seule classe : seule la déclaration le reconnaît
    a.sync.signaler_temporaire(temp)
    (a.cache / temp).write_bytes(b"moitie")
    journal = a.cache / DOSSIER / NOM
    contenu = json.loads(journal.read_text(encoding="utf-8"))
    contenu["controle"] = "faux"                      # journal corrompu (contrôle faux), puis plantage
    journal.write_text(json.dumps(contenu), encoding="utf-8")
    a.relancer()
    assert a.synchroniser()
    assert temp not in espace.noms_ecrits
    assert espace.contenus() == {"rapport.txt": b"v1"}


# ---------------------------------------------------------------- défaut 3 : ouvert puis renommé

def test_d3_fichier_ouvert_puis_renomme_ne_part_pas(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.sync.signaler_ouverture("f.txt")
    with open(a.cache / "f.txt", "wb") as f:
        f.write(b"debut ")
        f.flush()
        os.rename(a.cache / "f.txt", a.cache / "g.txt")
        a.sync.signaler_renommage("f.txt", "g.txt")
        a.synchroniser()
        assert espace.contenus() == {}
        f.write(b"fin")
    a.sync.signaler_fermeture("g.txt")
    assert a.synchroniser()
    assert espace.contenus() == {"g.txt": b"debut fin"}


# ---------------------------------------------------------------- défaut 4 : une suppression part si elle a été VUE

def test_d4_purge_partielle_ne_supprime_rien_et_rapatrie(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    n = 20
    for i in range(n):
        a.ecrire(f"dos/f{i:02}.txt", str(i).encode())
    assert a.synchroniser()
    avant = espace.contenus()
    for racine, dossiers, fichiers in os.walk(a.cache):
        dossiers[:] = [d for d in dossiers if d != DOSSIER]
        for nom in fichiers:
            os.unlink(Path(racine, nom))              # le stockage perd les fichiers, pas .synchro/
    a.relancer()
    assert a.synchroniser()
    assert espace.corbeille == []
    assert espace.contenus() == avant
    assert a.fichiers() == avant                       # les 20 sont rapatriés


def test_d4_suppression_vue_en_session_part_meme_apres_un_redemarrage(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    a.ecrire("deux.txt", b"2")
    assert a.synchroniser()
    a.supprimer("un.txt")                             # vue : l'intention est au journal avant tout envoi
    a.relancer()                                      # arrêt avant la passe
    assert a.synchroniser()
    assert espace.contenus() == {"deux.txt": b"2"}
    assert [(c, d) for c, d, _ in espace.corbeille] == [("un.txt", b"1")]


def test_d4_plantage_entre_unlink_et_intention_rien_ne_part(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    assert a.synchroniser()
    (a.cache / "un.txt").unlink()                     # plantage avant signaler_suppression
    a.relancer()
    assert a.sync.etat("un.txt") == ABSENT_ICI
    assert a.synchroniser()
    assert espace.corbeille == []
    assert a.fichiers() == espace.contenus() == {"un.txt": b"1"}


def test_d4_absent_ici_se_montre_hors_ligne(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    support = SupportMemoire(espace)
    a = Client(tmp_path / "A", support)
    a.ecrire("un.txt", b"1")
    assert a.synchroniser()
    (a.cache / "un.txt").unlink()
    support.coupe = True
    a.relancer()
    assert not a.synchroniser()
    assert a.sync.etat("un.txt") == ABSENT_ICI
    assert a.sync.etats() == {"un.txt": ABSENT_ICI}


def test_d4_renomme_sur_un_nom_connu_puis_efface_hors_session_rien_ne_part(tmp_path: Path) -> None:
    # graine 123 : le nouveau nom était déjà connu (autre contenu), il disparaît sans être vu avant l'envoi ;
    # le contenu renommé n'existe plus que sous l'ancien nom, sur le support : il ne part pas à la corbeille
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    a.ecrire("deux.txt", b"2")
    assert a.synchroniser()
    a.renommer("un.txt", "deux.txt")                  # écrase deux.txt, rien d'envoyé encore
    (a.cache / "deux.txt").unlink()                   # plantage : effacé sans signal
    a.relancer()
    assert a.synchroniser()
    assert espace.corbeille == []
    assert b"1" in espace.contenus().values()
    assert b"1" in a.fichiers().values()


def test_d4_aller_retour_de_renommage_converge(tmp_path: Path) -> None:
    # graine 102 : un -> deux -> un laissait au journal « un renommé en un », qui attendait son propre envoi
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    assert a.synchroniser()
    a.renommer("un.txt", "deux.txt")
    a.renommer("deux.txt", "un.txt")
    a.ecrire("un.txt", b"1 modifie")
    assert a.synchroniser()
    assert a.sync.journal.renommes == {}
    assert espace.contenus() == a.fichiers() == {"un.txt": b"1 modifie"}
    assert espace.corbeille == []


def test_d4_absent_ici_sous_une_autre_casse_converge(tmp_path: Path) -> None:
    # graine 194 : « A.txt » absent sans être vu, le support insensible ne connaît plus que « a.txt » ;
    # l'état « absent ici » de A.txt restait au journal et la passe ne finissait jamais
    espace, a, b = deux_clients(tmp_path, sensible_casse=False)
    a.ecrire("A.txt", b"1")
    tout_synchroniser([a, b])
    a.renommer("A.txt", "a.txt")
    assert a.synchroniser()
    (b.cache / "A.txt").unlink()                      # plantage : effacé sans signal
    b.relancer()
    assert b.synchroniser()
    assert b.sync.journal.absents == {}
    assert espace.contenus() == b.fichiers() == {"a.txt": b"1"}
    assert espace.corbeille == []


# ---------------------------------------------------------------- défaut 5 : renommage de casse, support insensible

def test_d5_renommage_de_casse_se_propage(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path, sensible_casse=False)
    a.ecrire("A.txt", b"x")
    tout_synchroniser([a, b])
    a.renommer("A.txt", "a.txt")
    tout_synchroniser([a, b])
    assert espace.contenus() == {"a.txt": b"x"}
    assert a.fichiers() == {"a.txt": b"x"}
    assert b.fichiers() == {"a.txt": b"x"}


def test_d5_renommage_de_casse_sans_signal_au_redemarrage(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path, sensible_casse=False)
    a.ecrire("A.txt", b"x")
    tout_synchroniser([a, b])
    os.rename(a.cache / "A.txt", a.cache / "a.txt")   # fait application fermée : vu au rescan
    a.relancer()
    tout_synchroniser([a, b])
    assert espace.contenus() == {"a.txt": b"x"}
    assert a.fichiers() == b.fichiers() == {"a.txt": b"x"}


# ---------------------------------------------------------------- défaut 6 : nom non UTF-8

def test_d6_nom_non_utf8_ne_fait_pas_lever(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    nom = os.fsdecode(b"caf\xe9.txt")                 # octet non UTF-8 : « caf\udce9.txt » par surrogateescape
    (a.cache / nom).write_bytes(b"x")
    a.relancer()                                      # le rescan l'enregistre au démarrage
    tout_synchroniser([a, b])
    assert espace.contenus() == {nom: b"x"}
    assert Journal.charger(a.cache).fichiers.keys() == {nom}
    assert (b.cache / nom).read_bytes() == b"x"


# ---------------------------------------------------------------- défaut 7 : journal illisible

def test_d7_journal_illisible_vaut_premiere_visite(tmp_path: Path, illisible) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    a.ecrire("deux.txt", b"2")
    assert a.synchroniser()
    (a.cache / "deux.txt").unlink()                   # disparu sans signal : ne doit pas partir à la corbeille
    illisible(a.cache / DOSSIER / NOM)
    a.relancer()
    assert a.synchroniser()
    assert espace.corbeille == []
    assert a.fichiers() == {"un.txt": b"1", "deux.txt": b"2"}
