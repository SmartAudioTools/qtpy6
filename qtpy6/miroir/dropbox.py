"""Le client Dropbox de qtpy6, par la clé d'une application : transport QtNetwork (même code en natif et dans la page,
où QNetworkAccessManager passe par le fetch du navigateur), jeton renouvelé, en-tête Dropbox-API-Arg échappé.

La clé est donnée par l'appelant (« client_id renouvellement » en base64, celle qu'une page déployée publie) ; elle
n'est gardée qu'en mémoire, par le client, jamais écrite. Rien ici ne connaît une application : le support du miroir
(``support_dropbox``) et les services d'une application (le lecteur de SmartTeacher) s'appuient sur ``Client.route``.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from typing import Any
from urllib.parse import urlencode

from qtpy6.QtCore import QByteArray, QUrl
from qtpy6.QtNetwork import QNetworkAccessManager, QNetworkRequest

HOTES = {"api": "https://api.dropboxapi.com", "content": "https://content.dropboxapi.com"}  # remplacés par les tests
CONTENU = re.compile(r"^files/(upload|download)")   # hôte content, argument dans l'en-tête ; le reste : api, corps JSON


def echapper(arg: Any) -> str:
    """``JSON.stringify(arg)`` puis chaque unité UTF-16 au-delà de 0x7e en ``\\uXXXX`` : un en-tête HTTP n'admet que
    l'ASCII (Dropbox-API-Arg)."""
    def unite(m: re.Match) -> str:
        octets = m.group(0).encode("utf-16-be")
        return "".join(f"\\u{int.from_bytes(octets[i:i + 2], 'big'):04x}" for i in range(0, len(octets), 2))
    return re.sub(r"[\x7f-\U0010ffff]", unite, json.dumps(arg, ensure_ascii=False, separators=(",", ":")))


_gestionnaire: list[QNetworkAccessManager] = []  # créé au premier envoi (après la QApplication)


async def envoyer(url: str, entetes: dict[str, str], corps: bytes | None, delai: int = 60_000, methode: str = "POST",
                  ) -> tuple[int | None, bytes, dict[str, str]]:
    """POST par Qt (GET pour ``methode`` « GET ») ; rend ``(statut, corps, {en-tête en minuscules: valeur})``,
    ``(None, b"", {})`` si l'hôte ne répond pas ou si le transfert ne bouge plus depuis ``delai`` ms. Un statut d'erreur
    n'est pas une exception (409, 401…). Les tests remplacent cette fonction par un faux Dropbox."""
    if not _gestionnaire:
        _gestionnaire.append(QNetworkAccessManager())
    demande = QNetworkRequest(QUrl(url))
    demande.setTransferTimeout(delai)
    for nom, valeur in entetes.items():
        demande.setRawHeader(QByteArray(nom.encode()), QByteArray(valeur.encode()))
    reponse = (_gestionnaire[0].get(demande) if methode == "GET"
               else _gestionnaire[0].post(demande, QByteArray(corps or b"")))
    futur = asyncio.get_running_loop().create_future()

    def fini() -> None:
        statut = reponse.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        rendu: tuple[int | None, bytes, dict[str, str]] = (None, b"", {})
        if statut:                       # None sur un bureau, 0 dans la page (Qt-WASM) : l'hôte n'a pas répondu
            rendu = (int(statut), bytes(reponse.readAll().data()),
                     {bytes(n.data()).decode("latin-1").lower(): bytes(v.data()).decode("utf-8", "replace")
                      for n, v in reponse.rawHeaderPairs()})
        reponse.deleteLater()
        if not futur.done():
            futur.set_result(rendu)

    reponse.finished.connect(fini)
    return await futur


class Reponse:
    def __init__(self, statut: int, octets: bytes, entetes: dict[str, str]):
        self.statut, self.octets, self.entetes = statut, octets, entetes

    def texte(self) -> str:
        return self.octets.decode("utf-8-sig", errors="replace")  # TextDecoder : BOM retiré, octets fautifs remplacés

    def json(self) -> Any:
        return json.loads(self.texte())

    def resultat(self) -> dict[str, Any]:
        """Les métadonnées d'un files/download, dans l'en-tête Dropbox-API-Result."""
        return json.loads(self.entetes["dropbox-api-result"])


class Client:
    """Le dossier d'application dont ``cle`` est la clé. ``route`` est le seul appel de l'API v2 ; les erreurs du
    service (409, 429…) sont rendues telles quelles, à l'appelant de les lire."""

    def __init__(self, cle: str):
        # atob : « = » final facultatif ; split(" ") déstructuré : parties en trop ignorées, manquante → "undefined"
        parties = base64.b64decode(cle + "=" * (-len(cle) % 4)).decode("latin-1").split(" ") + ["undefined"]
        self._client, self._renouvellement = parties[0], parties[1]
        self._acces: str | None = None

    def __repr__(self) -> str:                          # jamais la clé ni le jeton
        return f"{type(self).__name__}()"

    async def _demander(self, url: str, entetes: dict[str, str], corps: bytes | None) -> Reponse:
        """Une requête ; OSError si l'hôte ne répond pas (réseau absent, réponse perdue)."""
        statut, octets, recus = await envoyer(url, entetes, corps)
        if statut is None:
            raise OSError("Dropbox injoignable")
        return Reponse(statut, octets, recus)

    async def _jeton(self) -> str:
        """Le jeton d'accès, renouvelé par la clé au premier appel ; PermissionError si Dropbox refuse la clé."""
        if not self._acces:
            r = await self._demander(HOTES["api"] + "/oauth2/token",
                                     {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                                     urlencode({"grant_type": "refresh_token", "refresh_token": self._renouvellement,
                                                "client_id": self._client}).encode())
            if not 200 <= r.statut < 300:
                raise PermissionError(f"Dropbox refuse la clé ({r.statut})")
            self._acces = r.json()["access_token"]
        return self._acces

    async def route(self, route: str, arg: dict[str, Any], corps: bytes | None = None) -> Reponse:
        """Un appel de l'API v2 (``files/upload``…) : la réponse, quel que soit son statut. Un 401 (jeton expiré ou
        révoqué) renouvelle le jeton une fois et rejoue l'appel ; un second 401 est rendu."""
        contenu = bool(CONTENU.match(route))
        for essai in range(2):
            entetes = {"Authorization": "Bearer " + await self._jeton()}
            if contenu:
                entetes["Dropbox-API-Arg"] = echapper(arg)
                if corps is not None:
                    entetes["Content-Type"] = "application/octet-stream"
                envoi = corps
            else:
                entetes["Content-Type"] = "application/json"
                envoi = json.dumps(arg, ensure_ascii=False, separators=(",", ":")).encode()
            r = await self._demander(f"{HOTES['content' if contenu else 'api']}/2/{route}", entetes, envoi)
            if r.statut == 401 and not essai:
                self._acces = None
                continue
            return r
        raise AssertionError("inatteignable")
