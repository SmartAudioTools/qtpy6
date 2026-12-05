"""Une requête HTTP qu'une coroutine attend, la même ligne dans le navigateur et sur un bureau : ``QNetworkAccessManager``
(le fetch de la page dans Qt-WASM, le réseau de Qt en natif) dont la réponse résout un futur d'asyncio. ``executer``
fait tourner une coroutine sur la boucle de Qt en natif (``QtAsyncio``) ; dans la page, Pyodide a déjà sa boucle.

Le lecteur de SmartTeacher y écrit une fois ses échanges avec le dossier Dropbox du professeur, pour la page et pour le
bureau ([DAP-33], W1284). Un statut d'erreur n'est pas une exception (l'appelant lit 409, 401…) ; un hôte injoignable
rend ``(None, b"")``."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Coroutine
from typing import Any

from qtpy6 import API_NAME
from qtpy6.QtCore import QByteArray, QUrl

from . import navigateur

_reseau = importlib.import_module(f"{API_NAME}.QtNetwork")
_gestionnaire: list = []  # [QNetworkAccessManager], créé au premier appel (après la QApplication)


async def demander(url: str, methode: str = "GET", entetes: dict[str, str] | None = None,
                   corps: bytes | None = None, delai: int = 60_000) -> tuple[int | None, bytes]:
    """Envoie la requête et rend ``(statut HTTP, octets du corps)`` à son retour. ``delai`` (ms) : un transfert
    qui ne bouge plus depuis ce délai est abandonné (``setTransferTimeout``) et rend ``(None, b"")``, comme un hôte injoignable."""
    if not _gestionnaire:
        _gestionnaire.append(_reseau.QNetworkAccessManager())
    demande = _reseau.QNetworkRequest(QUrl(url))
    demande.setTransferTimeout(delai)
    for nom, valeur in (entetes or {}).items():
        demande.setRawHeader(QByteArray(nom.encode()), QByteArray(valeur.encode()))
    reponse = _gestionnaire[0].sendCustomRequest(demande, QByteArray(methode.encode()), QByteArray(corps or b""))
    futur = asyncio.get_running_loop().create_future()

    def fini() -> None:
        statut = reponse.attribute(_reseau.QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        octets = bytes(reponse.readAll().data())
        reponse.deleteLater()
        if not futur.done():
            futur.set_result((int(statut) if statut is not None else None, octets if statut is not None else b""))

    reponse.finished.connect(fini)
    return await futur


def executer(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """Sur un bureau : fait tourner ``coroutine`` sur la boucle de Qt jusqu'à sa fin et rend son résultat (la
    QApplication doit exister ; elle survit et resert). Dans la page : la confie à la boucle de Pyodide et rend la tâche."""
    if navigateur():
        return asyncio.ensure_future(coroutine)
    from qtpy6 import QtAsyncio  # noqa: PLC0415

    resultat: list = []

    async def garder() -> None:
        resultat.append(await coroutine)

    # quit_qapp=True : avec False, QtAsyncio 6.11 ne sort jamais de exec() (stop ne quitte pas). La QApplication survit à
    # ce quit() et un exec() suivant repart (vérifié : trois executer de suite dans test_requete).
    QtAsyncio.run(garder(), keep_running=False, quit_qapp=True)
    return resultat[0]
