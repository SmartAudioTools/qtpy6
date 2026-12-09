"""Le contrat de support, joué sur chaque support témoin ; le journal ; les noms."""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from qtpy6.miroir.chemins import normaliser
from qtpy6.miroir.journal import EtatConnu, Journal
from qtpy6.miroir.support import Conflit, Coupure, Introuvable, Support
from qtpy6.miroir.support_dossier import SupportDossier
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.miroir.temporaires import est_temporaire, nom_de_conflit


def lancer(coro: Any) -> Any:
    return asyncio.run(coro)


FABRIQUES: dict[str, Callable[[Path], Support]] = {
    "memoire": lambda p: SupportMemoire(EspaceMemoire(sensible_casse=True)),
    "memoire_insensible": lambda p: SupportMemoire(EspaceMemoire(sensible_casse=False)),
    "dossier": lambda p: SupportDossier(p / "distant"),
}


@pytest.fixture(params=[*FABRIQUES, "dropbox"])
def support(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Support]:
    if request.param != "dropbox":
        yield FABRIQUES[request.param](tmp_path)
        return
    from faux_dropbox import FauxDropbox, Reseau, brancher, cle_d_essai  # noqa: PLC0415
    from qtpy6.miroir.support_dropbox import SupportDropbox  # noqa: PLC0415
    faux = FauxDropbox("/Essais W1284")
    faux.reseaux["A"] = Reseau()
    with brancher(faux):
        yield SupportDropbox(cle_d_essai("A"), "/Essais W1284")


def test_ecrire_puis_lire(support: Support) -> None:
    e = lancer(support.ecrire("dos/a.txt", b"un", None))
    assert e.chemin == "dos/a.txt" and e.revision
    donnees, lue = lancer(support.lire("dos/a.txt"))
    assert donnees == b"un" and lue.revision == e.revision
    assert lancer(support.info("dos/a.txt")) == lue
    assert lancer(support.info("absent.txt")) is None
    with pytest.raises(Introuvable):
        lancer(support.lire("absent.txt"))


def test_creation_sur_existant_est_un_conflit_sans_ecraser(support: Support) -> None:
    lancer(support.ecrire("a.txt", b"un", None))
    with pytest.raises(Conflit) as erreur:
        lancer(support.ecrire("a.txt", b"deux", None))
    assert erreur.value.actuelle is not None
    assert lancer(support.lire("a.txt"))[0] == b"un"


def test_revision_perimee_est_un_conflit_sans_ecraser(support: Support) -> None:
    r1 = lancer(support.ecrire("a.txt", b"un", None)).revision
    r2 = lancer(support.ecrire("a.txt", b"deux", r1)).revision
    assert r2 != r1
    with pytest.raises(Conflit):
        lancer(support.ecrire("a.txt", b"trois", r1))
    assert lancer(support.lire("a.txt"))[0] == b"deux"
    with pytest.raises(Conflit):
        lancer(support.ecrire("nouveau.txt", b"x", "r-inventee"))
    assert lancer(support.info("nouveau.txt")) is None


def test_deplacer(support: Support) -> None:
    r = lancer(support.ecrire("a.txt", b"un", None)).revision
    lancer(support.ecrire("b.txt", b"deux", None))
    with pytest.raises(Conflit):
        lancer(support.deplacer("a.txt", "b.txt", r))
    with pytest.raises(Conflit):
        lancer(support.deplacer("a.txt", "c.txt", "r-perimee"))
    e = lancer(support.deplacer("a.txt", "dos/c.txt", r))
    assert e.chemin == "dos/c.txt"
    assert lancer(support.info("a.txt")) is None
    assert lancer(support.lire("dos/c.txt"))[0] == b"un"


def test_corbeille_conditionnelle(support: Support) -> None:
    r = lancer(support.ecrire("a.txt", b"un", None)).revision
    lancer(support.ecrire("a.txt", b"deux", r))
    with pytest.raises(Conflit):
        lancer(support.mettre_a_la_corbeille("a.txt", r))
    assert lancer(support.lire("a.txt"))[0] == b"deux"
    r2 = lancer(support.info("a.txt")).revision
    lancer(support.mettre_a_la_corbeille("a.txt", r2))
    assert lancer(support.info("a.txt")) is None


def test_le_contrat_n_a_aucun_effacement(support: Support) -> None:
    interdits = ("effacer", "supprimer", "delete", "remove", "unlink", "purger")
    publics = [n for n in dir(support) if not n.startswith("_")]
    assert not [n for n in publics if any(m in n.lower() for m in interdits)]


def test_lister(support: Support) -> None:
    for chemin in ("a.txt", "dos/b.txt", "dos/sous/c.txt"):
        lancer(support.ecrire(chemin, chemin.encode(), None))
    racine = {(e.chemin, e.dossier) for e in lancer(support.lister(""))}
    assert racine == {("a.txt", False), ("dos", True)}
    tous = sorted(e.chemin for e in lancer(support.lister("", recursif=True)))
    assert tous == ["a.txt", "dos/b.txt", "dos/sous/c.txt"]
    assert sorted(e.chemin for e in lancer(support.lister("dos", recursif=True))) == ["dos/b.txt", "dos/sous/c.txt"]


def test_changements_depuis_un_curseur(support: Support) -> None:
    r = lancer(support.ecrire("a.txt", b"un", None)).revision
    c0 = lancer(support.curseur())
    lancer(support.ecrire("b.txt", b"deux", None))
    lancer(support.mettre_a_la_corbeille("a.txt", r))
    changements, c1 = lancer(support.changements(c0))
    vus = {ch.chemin: ch.entree for ch in changements}
    assert set(vus) == {"a.txt", "b.txt"}
    assert vus["a.txt"] is None and vus["b.txt"] is not None
    assert lancer(support.changements(c1))[0] == []


def test_insensible_a_la_casse() -> None:
    support = SupportMemoire(EspaceMemoire(sensible_casse=False))
    assert support.sensible_casse is False
    lancer(support.ecrire("Notes.txt", b"un", None))
    assert lancer(support.info("notes.txt")).chemin == "Notes.txt"
    with pytest.raises(Conflit):
        lancer(support.ecrire("notes.txt", b"deux", None))
    assert lancer(support.lire("NOTES.TXT"))[0] == b"un"


def test_memoire_coupure_et_reponse_perdue() -> None:
    espace = EspaceMemoire()
    support = SupportMemoire(espace, coupe=True)
    with pytest.raises(Coupure):
        lancer(support.ecrire("a.txt", b"un", None))
    assert espace.contenus() == {}
    support.coupe = False
    perdue = SupportMemoire(espace, p_coupure_apres=1.0)
    with pytest.raises(Coupure):
        lancer(perdue.ecrire("a.txt", b"un", None))
    assert espace.contenus() == {"a.txt": b"un"}   # écrit, mais la réponse n'est jamais arrivée


def test_memoire_lenteur_cede_la_main() -> None:
    support = SupportMemoire(EspaceMemoire(), pas_max=5, graine=3)
    ordre: list[str] = []

    async def ecrire() -> None:
        await support.ecrire("a.txt", b"un", None)
        ordre.append("ecrit")

    async def autre() -> None:
        ordre.append("autre")

    async def scenario() -> None:
        await asyncio.gather(ecrire(), autre())

    lancer(scenario())
    assert ordre == ["autre", "ecrit"]


def test_dossier_modification_externe_change_la_revision(tmp_path: Path) -> None:
    support = SupportDossier(tmp_path / "distant")
    r = lancer(support.ecrire("a.txt", b"un", None)).revision
    c0 = lancer(support.curseur())
    (tmp_path / "distant" / "a.txt").write_bytes(b"change dehors")
    e = lancer(support.info("a.txt"))
    assert e.revision != r
    assert [ch.chemin for ch in lancer(support.changements(c0))[0]] == ["a.txt"]
    with pytest.raises(Conflit):
        lancer(support.ecrire("a.txt", b"deux", r))


def test_dossier_corbeille_garde_le_contenu(tmp_path: Path) -> None:
    support = SupportDossier(tmp_path / "distant")
    r = lancer(support.ecrire("a.txt", b"precieux", None)).revision
    lancer(support.mettre_a_la_corbeille("a.txt", r))
    gardes = [p.read_bytes() for p in (tmp_path / "distant").rglob("*") if p.is_file()]
    assert b"precieux" in gardes


# ---------------------------------------------------------------- journal

def test_journal_atomique_et_relu(tmp_path: Path) -> None:
    j = Journal.charger(tmp_path)
    assert j.premiere_visite
    j.fichiers["a.txt"] = EtatConnu("r1", "e1")
    j.a_traiter.add("b.txt")
    j.curseur = "c7"
    j.enregistrer()
    restes = [p.name for p in (tmp_path / ".synchro").iterdir()]
    assert restes == ["journal.json"]          # aucun temporaire laissé
    k = Journal.charger(tmp_path)
    assert not k.premiere_visite
    assert k.fichiers["a.txt"].revision == "r1" and k.a_traiter == {"b.txt"} and k.curseur == "c7"


def test_journal_corrompu_est_une_premiere_visite_et_reste_garde(tmp_path: Path) -> None:
    j = Journal.charger(tmp_path)
    j.fichiers["a.txt"] = EtatConnu("r1", "e1")
    j.enregistrer()
    fichier = tmp_path / ".synchro" / "journal.json"
    contenu = json.loads(fichier.read_text())
    contenu["corps"]["fichiers"]["a.txt"]["revision"] = "r-modifiee-a-la-main"   # contrôle faux
    fichier.write_text(json.dumps(contenu))
    k = Journal.charger(tmp_path)
    assert k.premiere_visite and k.fichiers == {}
    assert any(p.name.startswith("journal.corrompu") for p in (tmp_path / ".synchro").iterdir())


# ---------------------------------------------------------------- noms

def test_normaliser() -> None:
    assert normaliser("/dos//a.txt") == "dos/a.txt"
    assert normaliser("dos\\a.txt") == "dos/a.txt"
    with pytest.raises(ValueError):
        normaliser("../a.txt")


def test_temporaires() -> None:
    assert est_temporaire("dos/rapport.txt.aB3xY9")     # QSaveFile / QTemporaryFile (nom.XXXXXX)
    assert est_temporaire("Makefile.Q7c2Zt")
    assert est_temporaire("a.tmp") and est_temporaire("~$cours.docx") and est_temporaire(".~lock.cours.odt#")
    assert not est_temporaire("rapport.txt")
    assert not est_temporaire("sauvegarde.backup")        # six minuscules : un vrai nom, pas un temporaire
    assert not est_temporaire("cours.docx")


def test_nom_de_conflit() -> None:
    quand = datetime(2026, 12, 6, 23, 5)
    assert nom_de_conflit("dos/a.txt", quand, lambda c: False) == "dos/a (conflit du 06-12 23h05).txt"
    assert nom_de_conflit("Makefile", quand, lambda c: False) == "Makefile (conflit du 06-12 23h05)"
    pris = {"a (conflit du 06-12 23h05).txt"}
    assert nom_de_conflit("a.txt", quand, pris.__contains__) == "a (conflit du 06-12 23h05 2).txt"
    # une copie de conflit en conflit ne s'allonge pas sans fin
    assert nom_de_conflit("a (conflit du 06-12 23h05).txt", quand, pris.__contains__) == \
        "a (conflit du 06-12 23h05 2).txt"
    assert not est_temporaire(nom_de_conflit("a.txt", quand, lambda c: False))
