"""Le miroir dans une application Qt : un dossier ordinaire, où l'application lit et écrit sans rien savoir, tenu en
miroir d'un support distant ([CAD-7], étape 2).

``Miroir(dossier, support)`` surveille le dossier (``QFileSystemWatcher``, sur le disque d'un bureau comme dans le
système de fichiers de la page), regroupe les changements d'une rafale (``delai``), les constate (``observer``) et lance
une synchronisation en tâche de fond ; une passe régulière (``intervalle``) rapporte ce que les autres appareils ont
envoyé ; une passe que le réseau a coupée est reprise au bout de deux secondes, puis quatre, huit…, jusqu'à la
passe régulière. Une application qui sait mieux (enregistrement long, renommage) peut encore appeler les ``signaler_*`` de
``miroir.sync`` : ils priment sur ce que la surveillance devine.

La tâche de fond tourne sur la boucle de Pyodide dans la page ; sur un bureau, sur une boucle de QtAsyncio que porte la
boucle d'événements de Qt elle-même (``boucle``) : rien à lancer de plus que ``app.exec()``."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, Callable

from qtpy6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from .journal import DOSSIER
from .support import Support
from .synchroniseur import Synchroniseur

_boucle: list[asyncio.AbstractEventLoop] = []


REPRISE = 2000  # ms : la première reprise après une passe que le réseau a coupée


def _courante(boucle: asyncio.AbstractEventLoop, rappel: Callable[..., Any]) -> Callable[..., Any]:
    """Le rappel s'exécute avec ``boucle`` pour boucle courante (``asyncio.get_running_loop``), comme sous ``run``."""

    def appel(*args: Any) -> Any:
        avant = asyncio.events._get_running_loop()
        asyncio.events._set_running_loop(boucle)
        try:
            return rappel(*args)
        finally:
            asyncio.events._set_running_loop(avant)

    return appel


def boucle() -> asyncio.AbstractEventLoop:
    """Sur un bureau : une boucle d'asyncio dont les rappels passent par la boucle d'événements de Qt, sans
    ``run_forever`` : elle avance tant que ``app.exec()`` tourne (créée une fois, après la QApplication). QtAsyncio
    route chaque rappel par ``call_soon``/``call_later``/``call_at`` ; chacun se pose « boucle courante » le temps de
    s'exécuter, ce que ``run`` ferait, pour que ``get_running_loop`` et ``requete.demander`` y marchent."""
    if not _boucle:
        from qtpy6 import QtAsyncio  # noqa: PLC0415 - natif seulement
        from qtpy6.QtWidgets import QApplication  # noqa: PLC0415

        class Boucle(QtAsyncio.QAsyncioEventLoop):  # type: ignore[misc, name-defined]
            def call_soon(self, rappel, *args, context=None):  # type: ignore[no-untyped-def]
                return super().call_soon(_courante(self, rappel), *args, context=context)

            def call_soon_threadsafe(self, rappel, *args, context=None):  # type: ignore[no-untyped-def]
                return super().call_soon_threadsafe(_courante(self, rappel), *args, context=context)

            def call_later(self, delai, rappel, *args, context=None):  # type: ignore[no-untyped-def]
                return super().call_later(delai, _courante(self, rappel), *args, context=context)

            def call_at(self, quand, rappel, *args, context=None):  # type: ignore[no-untyped-def]
                return super().call_at(quand, _courante(self, rappel), *args, context=context)

            def _about_to_quit_cb(self) -> None:
                """QtAsyncio ferme sa boucle à ``aboutToQuit`` ; celle-ci vit autant que la QApplication, qui survit à un
                ``quit()`` et repart au ``exec()`` suivant (``requete.executer`` en fait un à chaque appel)."""

        _boucle.append(Boucle(QApplication.instance()))
    return _boucle[0]


def en_fond(coroutine: Coroutine[Any, Any, Any]) -> asyncio.Future[Any]:
    """Lance ``coroutine`` sans l'attendre et rend sa tâche : sur la boucle qui tourne déjà (Pyodide dans la page, ou un
    appelant sous asyncio), sinon sur ``boucle()``."""
    try:
        return asyncio.get_running_loop().create_task(coroutine)
    except RuntimeError:
        pass
    from qtpy6.web import navigateur  # noqa: PLC0415

    if navigateur():
        return asyncio.ensure_future(coroutine)
    return boucle().create_task(coroutine)


class Miroir(QObject):
    """``dossier`` tenu en miroir de ``support`` tant que l'application tourne."""

    synchronise = Signal(bool)   # fin d'une passe : True si plus rien n'attend, False si le réseau ou le support manque

    def __init__(self, dossier: str | os.PathLike[str], support: Support, delai: int = 500,
                 intervalle: int = 60_000, parent: QObject | None = None, partiel: bool = False) -> None:
        super().__init__(parent)
        self.dossier = Path(dossier)
        self.dossier.mkdir(parents=True, exist_ok=True)
        self.sync = Synchroniseur(self.dossier, support, partiel=partiel)   # partiel : la boîte de fichiers
        self._tache: asyncio.Future[Any] | None = None
        self._encore = False
        self._veille = QFileSystemWatcher(self)
        self._veille.directoryChanged.connect(self._bouge)
        self._veille.fileChanged.connect(self._bouge)
        self._rafale = QTimer(self, singleShot=True, interval=delai)
        self._rafale.timeout.connect(self.lancer)
        self._regulier = QTimer(self, interval=intervalle)
        self._regulier.timeout.connect(self.lancer)
        self._regulier.start()
        self._reprise = QTimer(self, singleShot=True)   # après une passe qui n'a pas pu tout faire (réseau coupé)
        self._reprise.timeout.connect(self.lancer)
        self._attente = REPRISE
        self._fini = False               # terminer() appelé : plus de reprise
        self._suivre()
        self.lancer()                    # ce qui a changé pendant l'arrêt, et ce que les autres ont envoyé

    def _suivre(self) -> None:
        """Le dossier, ses sous-dossiers et ses fichiers (hors ``.synchro``) sous surveillance."""
        chemins: list[str] = []
        for racine, dossiers, fichiers in os.walk(self.dossier):
            if Path(racine) == self.dossier:
                dossiers[:] = [d for d in dossiers if d != DOSSIER]
            chemins.append(racine)
            chemins.extend(os.path.join(racine, f) for f in fichiers)
        deja = set(self._veille.directories()) | set(self._veille.files())
        neufs = [c for c in chemins if c not in deja]
        if neufs:
            self._veille.addPaths(neufs)

    def _bouge(self, _chemin: str = "") -> None:
        self._rafale.start()             # relancé à chaque changement : une rafale ne fait qu'une passe

    def lancer(self) -> None:
        """Constate les changements et lance une passe ; si une passe tourne, une autre la suivra."""
        self.sync.observer()
        self._suivre()
        if self._tache is not None and not self._tache.done():
            self._encore = True
            return
        self._encore = False
        self._tache = en_fond(self._passe())

    def occupe(self) -> bool:
        """Une passe tourne (ou une autre est demandée derrière elle)."""
        return self._tache is not None and not self._tache.done()

    async def _passe(self) -> None:
        ok = await self.sync.synchroniser()
        self.sync.observer()
        self._suivre()
        self.synchronise.emit(ok)
        if ok:
            self._attente = REPRISE
        elif not self._encore and not self._fini:  # de deux secondes en deux fois plus, jusqu'à la passe régulière
            self._reprise.start(self._attente)
            self._attente = min(2 * self._attente, self._regulier.interval())
        if self._encore:
            self._encore = False
            self._tache = en_fond(self._passe())

    async def rapatrier(self, chemin: str) -> bool:
        """Mode partiel : ``chemin`` suivi désormais, et une passe attendue jusqu'au bout (rapatrié s'il a changé dans
        le nuage, y compris s'il était déjà là) ; True si plus rien n'attend."""
        self.sync.suivre(chemin)
        while self.occupe():
            await asyncio.gather(self._tache, return_exceptions=True)   # type: ignore[arg-type]
        self.lancer()
        while self.occupe():
            await asyncio.gather(self._tache, return_exceptions=True)   # type: ignore[arg-type]
        return not self.sync.journal.a_traiter

    async def terminer(self) -> bool:
        """À la fermeture : attend la passe en cours, puis en fait une dernière ; True si tout est parti."""
        self._fini = True
        self._rafale.stop()
        self._regulier.stop()
        self._reprise.stop()
        if self._tache is not None and not self._tache.done():
            await asyncio.gather(self._tache, return_exceptions=True)
        self.sync.observer()
        return await self.sync.synchroniser()
