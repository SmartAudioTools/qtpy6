"""Le support Dropbox par clé d'application, contre le faux Dropbox HTTP (le contrat commun est joué dans
test_contrat.py) : racine fermée, casse, écriture conditionnelle stricte, corbeille et déplacement sur révision,
curseur, erreurs réseau, jeton renouvelé ; et le synchroniseur devant un dossier effacé d'un bloc."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Iterator

import pytest

from faux_dropbox import FauxDropbox, Reseau, brancher, cle_d_essai
from qtpy6.miroir.support import Conflit, Coupure, CurseurPerime, ErreurSupport, Introuvable
from qtpy6.miroir.support_dropbox import SupportDropbox
from outils import Client, tout_synchroniser

RACINE = "/Essais W1284"


def lancer(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture
def faux() -> Iterator[FauxDropbox]:
    faux = FauxDropbox(RACINE)
    faux.poser("/Autre/secret.txt", b"hors racine")
    faux.poser("/Essais W1284 bis/piege.txt", b"meme prefixe")
    with brancher(faux):
        yield faux


@pytest.fixture
def support(faux: FauxDropbox) -> SupportDropbox:
    faux.reseaux["A"] = Reseau()
    return SupportDropbox(cle_d_essai("A"), RACINE)


def test_tout_reste_sous_la_racine(faux: FauxDropbox, support: SupportDropbox) -> None:
    lancer(support.ecrire("dos/a.txt", b"un", None))
    assert "/Essais W1284/dos/a.txt" in faux.tout()
    assert [e.chemin for e in lancer(support.lister("", recursif=True))] == ["dos/a.txt"]
    for hors in ("../Autre/secret.txt", "dos/../../Autre/secret.txt", ""):
        with pytest.raises(ValueError):
            lancer(support.ecrire(hors, b"x", None))
    assert lancer(support.info("/dos/a.txt")).chemin == "dos/a.txt"     # « / » initial : toujours sous la racine
    c0 = lancer(support.curseur())
    faux.poser("/Essais W1284 bis/autre.txt", b"x")
    faux.poser("/Autre/encore.txt", b"x")
    assert lancer(support.changements(c0))[0] == []
    assert faux.tout()["/Autre/secret.txt"] == b"hors racine"


def test_racine_absente_puis_creee(faux: FauxDropbox, support: SupportDropbox) -> None:
    assert lancer(support.lister("", recursif=True)) == []
    assert lancer(support.lister("dos")) == []
    c0 = lancer(support.curseur())
    faux.poser("/Essais W1284/n.txt", b"n")
    vus, _ = lancer(support.changements(c0))
    assert [(c.chemin, c.entree.revision != "") for c in vus] == [("n.txt", True)]


def test_casse_du_service(faux: FauxDropbox, support: SupportDropbox) -> None:
    assert support.sensible_casse is False
    lancer(support.ecrire("Notes.txt", b"un", None))
    assert lancer(support.info("notes.txt")).chemin == "Notes.txt"
    with pytest.raises(Conflit) as erreur:
        lancer(support.ecrire("NOTES.txt", b"deux", None))
    assert erreur.value.actuelle.chemin == "Notes.txt"
    assert lancer(support.lire("NOTES.TXT"))[0] == b"un"
    r = lancer(support.info("Notes.txt")).revision
    e = lancer(support.deplacer("Notes.txt", "notes.txt", r))          # renommage de casse seule
    assert e.chemin == "notes.txt" and [x.chemin for x in lancer(support.lister(""))] == ["notes.txt"]


def test_ecriture_stricte_contenu_identique_et_cible_absente(faux: FauxDropbox, support: SupportDropbox) -> None:
    r1 = lancer(support.ecrire("a.txt", b"un", None)).revision
    lancer(support.ecrire("a.txt", b"deux", r1))
    with pytest.raises(Conflit):                       # même contenu que l'actuel, révision périmée : conflit quand même
        lancer(support.ecrire("a.txt", b"deux", r1))
    with pytest.raises(Conflit):                       # même contenu, fichier existant : la création est refusée
        lancer(support.ecrire("a.txt", b"deux", None))
    r = lancer(support.info("a.txt")).revision
    lancer(support.mettre_a_la_corbeille("a.txt", r))
    with pytest.raises(Conflit) as erreur:             # effacé ailleurs : une mise à jour ne le recrée pas
        lancer(support.ecrire("a.txt", b"trois", r))
    assert erreur.value.actuelle is None and lancer(support.info("a.txt")) is None


def test_conflit_rend_l_entree_actuelle_sans_ecraser(faux: FauxDropbox, support: SupportDropbox) -> None:
    r1 = lancer(support.ecrire("a.txt", b"un", None)).revision
    r_ailleurs = faux.poser("/Essais W1284/a.txt", b"ailleurs")
    with pytest.raises(Conflit) as erreur:
        lancer(support.ecrire("a.txt", b"ici", r1))
    assert erreur.value.actuelle.revision == r_ailleurs
    assert faux.contenus()["a.txt"] == b"ailleurs"


def test_deplacer_verifie_la_revision(faux: FauxDropbox, support: SupportDropbox) -> None:
    r1 = lancer(support.ecrire("a.txt", b"un", None)).revision
    faux.poser("/Essais W1284/a.txt", b"change ailleurs")
    with pytest.raises(Conflit):
        lancer(support.deplacer("a.txt", "b.txt", r1))
    assert set(faux.contenus()) == {"a.txt"}
    r2 = lancer(support.info("a.txt")).revision
    lancer(support.ecrire("b.txt", b"b", None))
    with pytest.raises(Conflit) as erreur:
        lancer(support.deplacer("a.txt", "B.TXT", r2))
    assert erreur.value.chemin == "B.TXT" and erreur.value.actuelle.chemin == "b.txt"
    with pytest.raises(Conflit):
        lancer(support.deplacer("absent.txt", "c.txt", r2))
    e = lancer(support.deplacer("a.txt", "sous/c.txt", r2))
    assert e.chemin == "sous/c.txt" and faux.contenus() == {"sous/c.txt": b"change ailleurs", "b.txt": b"b"}


def test_corbeille_du_service_sur_revision(faux: FauxDropbox, support: SupportDropbox) -> None:
    r1 = lancer(support.ecrire("a.txt", b"precieux", None)).revision
    faux.poser("/Essais W1284/a.txt", b"plus recent")
    with pytest.raises(Conflit):
        lancer(support.mettre_a_la_corbeille("a.txt", r1))
    assert faux.contenus()["a.txt"] == b"plus recent"
    r2 = lancer(support.info("a.txt")).revision
    lancer(support.mettre_a_la_corbeille("a.txt", r2))
    assert faux.contenus() == {} and ("/Essais W1284/a.txt", b"plus recent", r2) in faux.corbeille
    with pytest.raises(Conflit):
        lancer(support.mettre_a_la_corbeille("a.txt", r2))
    assert "files/delete_v2" in faux.appels and not [a for a in faux.appels if "permanently" in a]


def test_lister_par_pages_et_dossiers(faux: FauxDropbox, support: SupportDropbox) -> None:
    noms = [f"f{i}.txt" for i in range(8)] + ["dos/x.txt", "dos/sous/y.txt"]
    for n in noms:
        lancer(support.ecrire(n, n.encode(), None))
    assert sorted(e.chemin for e in lancer(support.lister("", recursif=True))) == sorted(noms)
    racine = {(e.chemin, e.dossier) for e in lancer(support.lister(""))}
    assert ("dos", True) in racine and len(racine) == 9
    assert sorted(e.chemin for e in lancer(support.lister("DOS", recursif=True))) == ["dos/sous/y.txt", "dos/x.txt"]
    assert lancer(support.info("dos")).dossier


def test_changements_par_pages_deplacement_et_dossier_efface(faux: FauxDropbox, support: SupportDropbox) -> None:
    lancer(support.ecrire("dos/a.txt", b"a", None))
    r = lancer(support.ecrire("m.txt", b"m", None)).revision
    c0 = lancer(support.curseur())
    for i in range(5):
        faux.poser(f"/Essais W1284/n{i}.txt", b"n")
    lancer(support.deplacer("m.txt", "M2.txt", r))
    faux.effacer("/Essais W1284/dos")
    vus, c1 = lancer(support.changements(c0))
    par_chemin = {c.chemin: c.entree for c in vus}
    assert set(par_chemin) == {"n0.txt", "n1.txt", "n2.txt", "n3.txt", "n4.txt", "m.txt", "M2.txt", "dos"}
    assert par_chemin["m.txt"] is None and par_chemin["dos"] is None and par_chemin["M2.txt"].revision
    assert lancer(support.changements(c1))[0] == []


def test_curseur_oublie(faux: FauxDropbox, support: SupportDropbox) -> None:
    c0 = lancer(support.curseur())
    faux.oublie_avant = faux.seq + 1
    with pytest.raises(CurseurPerime):
        lancer(support.changements(c0))
    with pytest.raises(CurseurPerime):
        lancer(support.changements("curseur-inconnu"))


def test_erreurs_reseau_et_service(faux: FauxDropbox, support: SupportDropbox) -> None:
    with pytest.raises(Introuvable):
        lancer(support.lire("absent.txt"))
    assert lancer(support.info("absent.txt")) is None
    faux.reseaux["A"].coupe = True
    with pytest.raises(Coupure):
        lancer(support.ecrire("a.txt", b"un", None))
    faux.reseaux["A"].coupe = False
    assert faux.contenus() == {}
    faux.reseaux["A"].p_coupure_apres = 1.0
    with pytest.raises(Coupure):
        lancer(support.ecrire("a.txt", b"un", None))
    faux.reseaux["A"].p_coupure_apres = 0.0
    assert faux.contenus() == {"a.txt": b"un"}       # écrit, la réponse s'est perdue
    faux.panne = True
    with pytest.raises(Coupure):
        lancer(support.info("a.txt"))
    faux.panne = False
    faux.expirer_apres = 2                             # jeton révoqué : renouvelé une fois, l'appel repart
    for _ in range(4):
        assert lancer(support.lire("a.txt"))[0] == b"un"
    assert issubclass(Coupure, ErreurSupport)


def test_le_client_est_celui_de_qtpy6(support: SupportDropbox) -> None:
    from qtpy6.miroir.dropbox import Client as ClientDropbox  # noqa: PLC0415
    assert isinstance(support.client, ClientDropbox)
    cle = cle_d_essai("A")
    assert cle not in repr(support) and cle not in repr(support.client)   # la clé ne s'affiche jamais


def test_synchroniseur_dossier_efface_d_un_bloc(faux: FauxDropbox, tmp_path: Path) -> None:
    """Dropbox ne signale qu'un « deleted » pour un dossier plein : ses fichiers doivent quitter le cache aussi."""
    faux.reseaux["A"] = Reseau()
    faux.reseaux["B"] = Reseau()
    a = Client(tmp_path / "A", SupportDropbox(cle_d_essai("A"), RACINE))
    b = Client(tmp_path / "B", SupportDropbox(cle_d_essai("B"), RACINE))
    a.ecrire("dos/x.txt", b"x")
    a.ecrire("dos/sous/y.txt", b"y")
    a.ecrire("garde.txt", b"g")
    tout_synchroniser([a, b])
    assert b.fichiers() == {"dos/x.txt": b"x", "dos/sous/y.txt": b"y", "garde.txt": b"g"}
    faux.effacer("/Essais W1284/dos")
    tout_synchroniser([a, b])
    assert a.fichiers() == b.fichiers() == faux.contenus() == {"garde.txt": b"g"}
