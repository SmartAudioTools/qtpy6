"""qt.Miroir sur un bureau : sous un simple app.exec(), ce que l'application écrit, renomme ou supprime dans le dossier
part seul, et ce qu'un autre appareil envoie arrive ([CAD-7], étape 2)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Callable

from qtpy6.QtCore import QCoreApplication, QDeadlineTimer, QEventLoop, QTimer
from qtpy6.miroir.qt import Miroir, en_fond
from qtpy6.miroir.support_memoire import EspaceMemoire, SupportMemoire
from qtpy6.web import application


def attendre(condition: Callable[[], bool], delai: float = 10.0) -> bool:
    """Fait tourner la boucle de Qt jusqu'à ``condition`` (ou ``delai`` secondes)."""
    fin = QDeadlineTimer(int(delai * 1000))
    while not condition():
        if fin.hasExpired():
            return False
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    return True


def test_en_fond_sous_exec() -> None:
    app = application()
    traces: list[object] = []

    async def tache() -> None:
        boucle = asyncio.get_running_loop()
        futur = boucle.create_future()
        QTimer.singleShot(20, lambda: futur.set_result(7))
        traces.append(await futur)
        await asyncio.sleep(0.02)
        traces.append("fin")

    t = en_fond(tache())
    QTimer.singleShot(5000, app.quit)
    t.add_done_callback(lambda _t: app.quit())
    app.exec()
    assert traces == [7, "fin"] and t.done() and t.exception() is None


def test_ecritures_ordinaires_partent(tmp_path: Path) -> None:
    application()
    espace = EspaceMemoire()
    a = Miroir(tmp_path / "A", SupportMemoire(espace), delai=50)
    b = Miroir(tmp_path / "B", SupportMemoire(espace), delai=50, intervalle=100)
    (tmp_path / "A" / "dos").mkdir()
    (tmp_path / "A" / "dos" / "notes.txt").write_bytes(b"v1")         # open/write ordinaire, aucun signal
    assert attendre(lambda: espace.contenus() == {"dos/notes.txt": b"v1"})
    assert attendre(lambda: (tmp_path / "B" / "dos" / "notes.txt").exists())
    os.rename(tmp_path / "A" / "dos" / "notes.txt", tmp_path / "A" / "notes.txt")
    assert attendre(lambda: espace.contenus() == {"notes.txt": b"v1"})
    os.remove(tmp_path / "A" / "notes.txt")
    assert attendre(lambda: espace.contenus() == {})
    assert attendre(lambda: not (tmp_path / "B" / "notes.txt").exists() and not (tmp_path / "B" / "dos" / "notes.txt").exists())
    for m in (a, b):
        m.deleteLater()


def test_terminer_envoie_ce_qui_reste(tmp_path: Path) -> None:
    application()
    espace = EspaceMemoire()
    m = Miroir(tmp_path / "A", SupportMemoire(espace), delai=60_000)   # la rafale ne partirait pas d'elle-même
    attendre(lambda: m._tache is not None and m._tache.done())
    (tmp_path / "A" / "dernier.txt").write_bytes(b"juste avant de fermer")
    t = en_fond(m.terminer())
    assert attendre(t.done)
    assert t.result() is True
    assert espace.contenus() == {"dernier.txt": b"juste avant de fermer"}
    m.deleteLater()


def test_survit_a_requete_executer(tmp_path: Path) -> None:
    """requete.executer quitte la QApplication à chaque appel (QtAsyncio.run) : la boucle du miroir n'en meurt pas."""
    from qtpy6.web import requete

    application()
    espace = EspaceMemoire()
    m = Miroir(tmp_path / "A", SupportMemoire(espace), delai=50)

    async def rien() -> int:
        return 1

    assert requete.executer(rien()) == 1
    (tmp_path / "A" / "apres.txt").write_bytes(b"ok")
    assert attendre(lambda: espace.contenus() == {"apres.txt": b"ok"})
    m.deleteLater()

