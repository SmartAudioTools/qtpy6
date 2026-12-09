"""``application(persistant=…, nuage=…)`` sur un bureau ([CAD-7], étape 3) ; le navigateur : tests/test_nuage_navigateur.py."""
from __future__ import annotations

from pathlib import Path

import pytest

from qtpy6 import web
from qtpy6.miroir.qt import Miroir
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.web import application
from test_qt import attendre


def test_application_nuage_en_natif(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    """``application(persistant=…, nuage=…)`` : une écriture ordinaire dans le dossier part dans le nuage, ce qu'un autre
    appareil y met arrive ; redonné, rien ne double ; sans dossier persistant, refusé ([CAD-7], étape 3)."""
    monkeypatch.setattr(web, "MIROIRS", {})
    espace, dossier = EspaceMemoire(), tmp_path / "fichiers"
    with pytest.raises(ValueError):
        application(nuage=SupportMemoire(espace))
    application(persistant=dossier, nuage=SupportMemoire(espace))
    application(persistant=dossier, nuage=SupportMemoire(espace))
    assert list(web.MIROIRS) == [str(dossier)]
    (dossier / "notes.txt").write_text("écrit sans rien signaler", encoding="utf-8")
    assert attendre(lambda: espace.contenus().get("notes.txt") == "écrit sans rien signaler".encode())
    autre = Miroir(tmp_path / "autre", SupportMemoire(espace))
    (tmp_path / "autre" / "venu.txt").write_bytes(b"d'ailleurs")
    assert attendre(lambda: "venu.txt" in espace.contenus())
    web.MIROIRS[str(dossier)].lancer()      # la passe régulière, sans attendre sa minute
    assert attendre(lambda: (dossier / "venu.txt").exists())
    assert (dossier / "venu.txt").read_bytes() == b"d'ailleurs"
    autre.deleteLater()


def test_deux_appareils_le_premier_arrive_garde_le_nom(tmp_path: Path) -> None:
    """Deux appareils modifient le même fichier, le second hors ligne : la version arrivée la première dans le nuage
    garde le nom, l'autre est gardée à côté, « nom (conflit du JJ-MM HHhMM).ext » ; les deux appareils finissent avec
    les deux versions, rien ne se perd (README du miroir, « Deux appareils »)."""
    import re
    application()
    espace = EspaceMemoire()
    reseau_b = SupportMemoire(espace)
    a, b = Miroir(tmp_path / "A", SupportMemoire(espace)), Miroir(tmp_path / "B", reseau_b)
    (tmp_path / "A" / "notes.txt").write_bytes(b"commun")
    assert attendre(lambda: espace.contenus().get("notes.txt") == b"commun")
    b.lancer()
    assert attendre(lambda: (tmp_path / "B" / "notes.txt").exists() and not b.occupe())
    reseau_b.coupe = True
    passes_b: list[bool] = []
    b.synchronise.connect(passes_b.append)
    (tmp_path / "B" / "notes.txt").write_bytes(b"de B, hors ligne")
    assert attendre(lambda: False in passes_b)       # B a vu sa modification et n'a pas pu l'envoyer
    (tmp_path / "A" / "notes.txt").write_bytes(b"de A")
    assert attendre(lambda: espace.contenus().get("notes.txt") == b"de A")
    reseau_b.coupe = False

    def conflit(contenus: dict[str, bytes]) -> bool:
        return any(re.fullmatch(r"notes \(conflit du \d\d-\d\d \d\dh\d\d\)\.txt", n) and v == b"de B, hors ligne"
                   for n, v in contenus.items())
    assert attendre(lambda: espace.contenus().get("notes.txt") == b"de A" and conflit(espace.contenus()), delai=15)
    a.lancer()
    for d in ("A", "B"):
        local = lambda d=d: {p.name: p.read_bytes() for p in (tmp_path / d).iterdir() if p.is_file()}
        assert attendre(lambda: local().get("notes.txt") == b"de A" and conflit(local()), delai=15), (d, local())
    a.deleteLater(), b.deleteLater()
