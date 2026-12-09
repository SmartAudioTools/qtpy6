"""Les quatre règles anti-perte du § 5 du plan [CAD-7], et la file d'écritures qui survit à l'arrêt."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from qtpy6.miroir.support import Support
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.miroir.synchroniseur import A_JOUR, EN_ATTENTE, EN_CONFLIT, IGNORE
from outils import MARQUE_CONFLIT, Client, arbre, tout_synchroniser


class Espion(SupportMemoire):
    """Retient le nom de chaque opération demandée au support."""

    def __init__(self, espace: EspaceMemoire) -> None:
        super().__init__(espace)
        self.appels: list[str] = []

    def __getattribute__(self, nom: str):  # type: ignore[no-untyped-def]
        if nom in ("info", "lister", "lire", "ecrire", "deplacer", "mettre_a_la_corbeille", "curseur", "changements"):
            object.__getattribute__(self, "appels").append(nom)
        return object.__getattribute__(self, nom)


def deux_clients(tmp_path: Path, sensible_casse: bool = True) -> tuple[EspaceMemoire, Client, Client]:
    espace = EspaceMemoire(sensible_casse=sensible_casse)
    return espace, Client(tmp_path / "A", SupportMemoire(espace)), Client(tmp_path / "B", SupportMemoire(espace))


def vider(client: Client, tmp_path: Path, n: int = 0) -> None:
    """Le navigateur efface le stockage de la page : tout le cache part, journal compris."""
    os.rename(client.cache, tmp_path / f"cache_vide_{n}")
    client.cache.mkdir()
    client.relancer()


# ---------------------------------------------------------------- règle 1 : cache vidé ≠ suppression

def test_r1_cache_vide_ne_supprime_rien(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    for nom in ("un.txt", "dos/deux.txt", "dos/sous/trois.txt"):
        a.ecrire(nom, nom.encode())
    assert a.synchroniser()
    avant = espace.contenus()
    vider(a, tmp_path)
    assert a.synchroniser()
    assert espace.contenus() == avant
    assert espace.corbeille == []
    assert a.fichiers() == avant                       # tout est rapatrié


def test_r1_journal_absent_premiere_visite_ni_suppression_ni_ecrasement(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("commun.txt", b"version du nuage")
    a.ecrire("seul_au_nuage.txt", b"garde-moi")
    assert a.synchroniser()
    # B a des fichiers dans son cache mais aucun journal (première visite, ou journal perdu)
    (b.cache / "commun.txt").write_bytes(b"version locale")
    (b.cache / "seul_en_local.txt").write_bytes(b"garde-moi aussi")
    b.relancer()
    assert b.synchroniser()
    assert espace.corbeille == []
    distant = espace.contenus()
    assert distant["commun.txt"] == b"version du nuage"
    assert distant["commun" + MARQUE_CONFLIT + ".txt"] == b"version locale"
    assert distant["seul_au_nuage.txt"] == b"garde-moi"
    assert distant["seul_en_local.txt"] == b"garde-moi aussi"
    assert b.fichiers() == distant


def test_r1_journal_corrompu_vaut_premiere_visite(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    a.ecrire("deux.txt", b"2")
    assert a.synchroniser()
    (a.cache / "deux.txt").unlink()                   # disparu sans que l'application l'ait supprimé
    (a.cache / ".synchro" / "journal.json").write_text("{ pas du json")
    a.relancer()
    assert a.synchroniser()
    assert espace.corbeille == []
    assert espace.contenus() == {"un.txt": b"1", "deux.txt": b"2"}
    assert a.fichiers() == {"un.txt": b"1", "deux.txt": b"2"}


def test_r1_suppression_hors_application_ne_part_pas(tmp_path: Path) -> None:
    # une absence constatée n'est jamais une suppression (décision du Superviseur, défaut 4) : seule une suppression
    # VUE (signaler_suppression, intention au journal) part ; l'absence découverte au démarrage est rapatriée
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"1")
    assert a.synchroniser()
    (a.cache / "un.txt").unlink()                     # supprimé hors application : vu au redémarrage
    a.relancer()
    assert a.synchroniser()
    assert espace.corbeille == []
    assert a.fichiers() == espace.contenus() == {"un.txt": b"1"}


# ---------------------------------------------------------------- règle 2 : la corbeille, jamais l'effacement

def test_r2_seules_les_operations_du_contrat_sont_appelees(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    espion = Espion(espace)
    a = Client(tmp_path / "A", espion)
    a.ecrire("un.txt", b"1")
    a.ecrire("deux.txt", b"2")
    assert a.synchroniser()
    a.supprimer("un.txt")
    a.renommer("deux.txt", "trois.txt")
    assert a.synchroniser()
    assert set(espion.appels) <= {"info", "lister", "lire", "ecrire", "deplacer", "mettre_a_la_corbeille",
                                  "curseur", "changements"}
    assert "mettre_a_la_corbeille" in espion.appels


def test_r2_suppression_locale_va_a_la_corbeille_distante(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("un.txt", b"precieux")
    assert a.synchroniser()
    a.supprimer("un.txt")
    assert a.synchroniser()
    assert espace.contenus() == {}
    assert [(c, d) for c, d, _ in espace.corbeille] == [("un.txt", b"precieux")]


def test_r2_suppression_distante_va_a_la_corbeille_locale(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("un.txt", b"precieux")
    tout_synchroniser([a, b])
    b.supprimer("un.txt")
    tout_synchroniser([a, b])
    assert a.fichiers() == {} and espace.contenus() == {}
    gardes = [p.read_bytes() for p in a.sync.corbeille_locale.rglob("*") if p.is_file()]
    assert gardes == [b"precieux"]


def test_r2_suppression_distante_d_un_fichier_modifie_ici_le_renvoie(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("un.txt", b"v1")
    tout_synchroniser([a, b])
    b.supprimer("un.txt")
    assert b.synchroniser()
    a.ecrire("un.txt", b"v2 de A")                    # A modifie sans savoir que B a supprimé
    tout_synchroniser([a, b])
    assert espace.contenus() == {"un.txt": b"v2 de A"}
    assert b.fichiers() == {"un.txt": b"v2 de A"}


# ---------------------------------------------------------------- règle 3 : écritures concurrentes

def test_r3_deux_modifications_concurrentes_gardent_les_deux(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("f.txt", b"v0")
    tout_synchroniser([a, b])
    a.ecrire("f.txt", b"de A")
    b.ecrire("f.txt", b"de B")
    assert a.synchroniser()
    b.synchroniser()
    copie = "f" + MARQUE_CONFLIT + ".txt"
    assert espace.contenus() == {"f.txt": b"de A", copie: b"de B"}
    assert b.sync.etat("f.txt") == EN_CONFLIT and b.sync.etat(copie) == EN_CONFLIT
    tout_synchroniser([a, b])
    assert a.fichiers() == b.fichiers() == espace.contenus()


def test_r3_deux_creations_concurrentes_gardent_les_deux(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("g.txt", b"de A")
    b.ecrire("g.txt", b"de B")
    tout_synchroniser([a, b])
    assert espace.contenus() == {"g.txt": b"de A", "g" + MARQUE_CONFLIT + ".txt": b"de B"}
    assert a.fichiers() == b.fichiers() == espace.contenus()


def test_r3_meme_contenu_des_deux_cotes_pas_de_conflit(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("g.txt", b"pareil")
    b.ecrire("g.txt", b"pareil")
    tout_synchroniser([a, b])
    assert espace.contenus() == {"g.txt": b"pareil"}
    assert b.sync.etat("g.txt") == A_JOUR


def test_r3_reponse_perdue_ne_fabrique_pas_de_conflit(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    support = SupportMemoire(espace, p_coupure_apres=1.0)
    a = Client(tmp_path / "A", support)
    a.ecrire("f.txt", b"v1")
    assert not a.synchroniser()                       # écrit là-bas, réponse perdue
    support.p_coupure_apres = 0.0
    assert a.synchroniser()
    assert espace.contenus() == {"f.txt": b"v1"}
    assert a.sync.etat("f.txt") == A_JOUR


def test_r3_suppression_locale_contre_modification_distante(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("f.txt", b"v1")
    tout_synchroniser([a, b])
    b.ecrire("f.txt", b"v2 de B")
    assert b.synchroniser()
    a.supprimer("f.txt")                              # A supprime la v1 sans avoir vu la v2
    tout_synchroniser([a, b])
    assert espace.contenus() == {"f.txt": b"v2 de B"}
    assert a.fichiers() == {"f.txt": b"v2 de B"}


def test_r3_casse_differente_sur_support_insensible(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path, sensible_casse=False)
    a.ecrire("Notes.txt", b"de A")
    assert a.synchroniser()
    b.ecrire("notes.txt", b"de B")
    tout_synchroniser([a, b])
    distant = espace.contenus()
    assert distant["Notes.txt"] == b"de A"
    assert sorted(distant.values()) == [b"de A", b"de B"]
    assert a.fichiers() == b.fichiers() == distant


# ---------------------------------------------------------------- règle 4 : seul un fichier fermé part

def test_r4_fichier_ouvert_ne_part_pas(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.sync.signaler_ouverture("long.txt")
    with open(a.cache / "long.txt", "wb") as f:
        f.write(b"debut ")
        f.flush()
        a.synchroniser()
        assert espace.contenus() == {}
        assert a.sync.etat("long.txt") == EN_ATTENTE
        f.write(b"fin")
    a.sync.signaler_fermeture("long.txt")
    assert a.synchroniser()
    assert espace.contenus() == {"long.txt": b"debut fin"}


def test_r4_temporaire_de_qsavefile_ne_part_jamais(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("rapport.txt", b"v1")
    assert a.synchroniser()
    temp = "rapport.txt.kxpqzr"                       # six minuscules : seule la déclaration le reconnaît
    a.sync.signaler_ouverture("rapport.txt")
    a.sync.signaler_temporaire(temp)
    (a.cache / temp).write_bytes(b"v2 a moitie")
    a.sync.signaler_fermeture(temp)
    assert a.synchroniser()
    assert espace.contenus() == {"rapport.txt": b"v1"}
    (a.cache / temp).write_bytes(b"v2 complete")
    os.replace(a.cache / temp, a.cache / "rapport.txt")
    a.sync.signaler_renommage(temp, "rapport.txt")
    a.sync.signaler_fermeture("rapport.txt")
    assert a.synchroniser()
    assert espace.contenus() == {"rapport.txt": b"v2 complete"}
    assert not [n for n in espace.noms_ecrits if n != "rapport.txt"]


def test_r4_temporaire_reste_apres_un_plantage_ne_part_pas(tmp_path: Path) -> None:
    espace, a, _ = deux_clients(tmp_path)
    a.ecrire("rapport.txt", b"v1")
    a.sync.signaler_temporaire("rapport.txt.kxpqzr")   # déclaré, puis plantage
    (a.cache / "rapport.txt.kxpqzr").write_bytes(b"moitie")
    (a.cache / "cours.odt.Xq81bZ").write_bytes(b"moitie")  # non déclaré : reconnu à son nom
    a.relancer()
    assert a.synchroniser()
    assert espace.contenus() == {"rapport.txt": b"v1"}
    assert a.sync.etat("rapport.txt.kxpqzr") == IGNORE
    assert a.sync.etat("cours.odt.Xq81bZ") == IGNORE


def test_r4_fichier_ouvert_ici_n_est_pas_ecrase_par_le_nuage(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("f.txt", b"v1")
    tout_synchroniser([a, b])
    b.ecrire("f.txt", b"v2 de B")
    assert b.synchroniser()
    a.sync.signaler_ouverture("f.txt")
    (a.cache / "f.txt").write_bytes(b"v2 de A en cours")
    a.synchroniser()
    assert (a.cache / "f.txt").read_bytes() == b"v2 de A en cours"
    a.sync.signaler_fermeture("f.txt")
    tout_synchroniser([a, b])
    assert sorted(espace.contenus().values()) == [b"v2 de A en cours", b"v2 de B"]


# ---------------------------------------------------------------- file d'écritures, reprise, état visible

def test_file_survit_a_l_arret(tmp_path: Path) -> None:
    espace = EspaceMemoire()
    support = SupportMemoire(espace, coupe=True)
    a = Client(tmp_path / "A", support)
    a.ecrire("hors_ligne.txt", b"ecrit sans reseau")
    assert not a.synchroniser()
    assert a.sync.etat("hors_ligne.txt") == EN_ATTENTE
    a.relancer()                                      # onglet fermé puis rouvert, toujours hors ligne
    assert a.sync.etat("hors_ligne.txt") == EN_ATTENTE
    support.coupe = False
    assert a.synchroniser()
    assert a.sync.etat("hors_ligne.txt") == A_JOUR
    assert espace.contenus() == {"hors_ligne.txt": b"ecrit sans reseau"}


def test_renommage_part_en_deplacement(tmp_path: Path) -> None:
    espace, a, b = deux_clients(tmp_path)
    a.ecrire("a.txt", b"x")
    tout_synchroniser([a, b])
    a.renommer("a.txt", "dos/b.txt")
    tout_synchroniser([a, b])
    assert espace.contenus() == {"dos/b.txt": b"x"}
    assert espace.corbeille == []                     # un déplacement, pas corbeille + création
    assert b.fichiers() == {"dos/b.txt": b"x"}
