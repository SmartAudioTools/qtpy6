"""``qtpy6.web.requete`` : une requête HTTP qu'une coroutine attend, sur ``QNetworkAccessManager`` (le fetch du navigateur
dans Qt-WASM, le réseau de Qt sur un bureau), et ``executer`` qui fait tourner une coroutine sur la boucle de Qt en natif
(``QtAsyncio``), comme Pyodide le fait dans la page. Les services Dropbox du lecteur de SmartTeacher s'écrivent ainsi
une fois pour la page et pour le bureau ([DAP-33], W1284)."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from qtpy6.web import requete


class _Echo(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        corps = self.rfile.read(int(self.headers["Content-Length"]))
        reponse = self.headers["X-Essai"].encode() + b"|" + corps
        self.send_response(201)
        self.send_header("X-Retour", "r1")
        self.send_header("Content-Length", str(len(reponse)))
        self.end_headers()
        self.wfile.write(reponse)

    def do_GET(self):  # noqa: N802
        self.send_response(409)
        self.send_header("Content-Length", "3")
        self.end_headers()
        self.wfile.write(b"non")

    def log_message(self, *args):
        pass


@pytest.fixture
def serveur():
    s = HTTPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}/"
    s.shutdown()


def test_post_attendu_rend_statut_et_octets(app, serveur):
    async def principal():
        return await requete.demander(serveur, "POST", {"X-Essai": "a1"}, "corps é".encode())

    assert requete.executer(principal()) == (201, b"a1|" + "corps é".encode())


def test_un_statut_d_erreur_n_est_pas_une_exception(app, serveur):
    async def principal():
        return await requete.demander(serveur)

    assert requete.executer(principal()) == (409, b"non")


def test_hote_injoignable_rend_none(app):
    async def principal():
        return await requete.demander("http://127.0.0.1:9/")

    statut, octets = requete.executer(principal())
    assert statut is None and octets == b""


def test_avec_entetes_rend_ceux_de_la_reponse(app, serveur):
    async def principal():
        return await requete.demander(serveur, "POST", {"X-Essai": "a1"}, b"", avec_entetes=True)

    statut, octets, entetes = requete.executer(principal())
    assert (statut, octets, entetes["x-retour"]) == (201, b"a1|", "r1")
