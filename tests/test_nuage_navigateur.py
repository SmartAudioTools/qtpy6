"""``application(persistant=…, nuage=…)`` dans le vrai navigateur, Firefox et Chromium ([CAD-7], étape 3 ; ~1 min par
moteur). Une application ordinaire (``exemple/nuage.py``) écrit un fichier sans rien savoir du nuage ; le nuage est le faux
Dropbox des tests du miroir (``tests/miroir/faux_dropbox.py``), servi en HTTP local, qu'on peut couper.

- Onglet fermé aussitôt l'écriture faite, réseau coupé pendant ce temps : rien n'a pu partir ; à la visite suivante, le
  fichier est dans le nuage, identique.
- Réseau coupé pendant l'écriture, puis rendu, sans recharger : le fichier part seul (reprise du miroir)."""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from test_web import MOTEURS, RACINE, ouvrir

sys.path.insert(0, str(Path(__file__).parent / "miroir"))
from faux_dropbox import HOTES, FauxDropbox  # noqa: E402

TEXTE = "écrit par l'application ; onglet fermé aussitôt"


class Nuage:
    """Le faux Dropbox derrière un serveur HTTP : ``/api/…`` et ``/content/…`` deviennent ses deux hôtes ; ``coupe`` : la
    connexion se ferme sans réponse, comme un réseau absent."""

    def __init__(self) -> None:
        self.faux, self.coupe, verrou = FauxDropbox("/Essai nuage"), False, threading.Lock()
        nuage = self

        class Gestionnaire(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def entetes_cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "authorization, dropbox-api-arg, content-type")
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Expose-Headers", "*")

            def do_OPTIONS(self):
                self.send_response(204)
                self.entetes_cors()
                self.end_headers()

            def do_POST(self):
                corps = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if nuage.coupe:
                    self.close_connection = True
                    return
                hote, _, reste = self.path.lstrip("/").partition("/")
                with verrou:
                    statut, octets, entetes = nuage.faux.repondre(
                        f"{HOTES.get(hote, 'inconnu')}/{reste}", {k.lower(): v for k, v in self.headers.items()}, corps)
                self.send_response(statut)
                self.entetes_cors()
                for nom, valeur in entetes.items():
                    self.send_header(nom, valeur)
                self.send_header("Content-Length", str(len(octets)))
                self.end_headers()
                self.wfile.write(octets)

        self.serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
        self.port = self.serveur.server_port
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()

    def contenu(self, nom: str) -> bytes | None:
        return self.faux.contenus().get(nom)


def attendre(condition, delai: float, pas: float = 0.25) -> bool:
    fin = time.time() + delai
    while time.time() < fin:
        if condition():
            return True
        time.sleep(pas)
    return False


def commise(navigateur, fin: str) -> bool:
    """Une copie immédiate de ``qtpy6.web.stockage`` a validé un chemin finissant par ``fin`` dans IndexedDB."""
    return bool(navigateur.execute_script(  # Blink (test_web) ne prend pas d'arguments : le chemin est écrit dans le script
        "const s = window.qtpy6Stockage; return !!s && Object.keys(s.commises).some((k) => k.endsWith(%s))" % json.dumps(fin)))


def aller(navigateur, url: str) -> None:
    """Quitte le document en cours pour ``url`` : la page partie, comme un onglet fermé (sa tâche suivante ne vient pas)."""
    if hasattr(navigateur, "cdp"):
        navigateur.cdp("Page.navigate", url=url)
        attendre(lambda: navigateur.execute_script("return location.href") == url, 30, 0.1)
    else:
        navigateur.get(url)


def journal(navigateur) -> str:
    try:
        return "\n".join(navigateur.execute_script("return window.journal || []"))
    except RuntimeError:  # Blink : le document en cours de déchargement
        return ""


@pytest.mark.skipif(not (RACINE / "exemple" / "pyodide-qt").exists(), reason="Pyodide-Qt (hebergement/telecharger.sh) requis")
@pytest.mark.parametrize("moteur", MOTEURS)
def test_le_nuage_dans_le_navigateur(moteur):
    subprocess.run([sys.executable, "exemple/construire.py"], cwd=RACINE, check=True, capture_output=True, timeout=120)

    class Silencieux(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: Silencieux(*a, directory=str(RACINE)))
    threading.Thread(target=page.serve_forever, daemon=True).start()
    nuage = Nuage()
    base = f"http://127.0.0.1:{page.server_port}/exemple/index.html?nuage={nuage.port},"
    navigateur = ouvrir(moteur, base + "attendre")
    try:
        assert attendre(lambda: bool(nuage.faux.appels), 90), journal(navigateur)
        # 1. onglet fermé aussitôt l'écriture faite, réseau coupé : rien ne part ; la visite suivante l'envoie
        nuage.coupe = True
        aller(navigateur, base + "ecrire,ferme.txt," + quote(TEXTE))
        assert attendre(lambda: "écrit ferme.txt" in journal(navigateur), 90, 0.05), journal(navigateur)
        # la page part dès que la copie immédiate de l'écriture est validée dans IndexedDB (sans elle : jamais, rouge) ;
        # QTPY6_FERMETURE_SANS_ATTENTE=1 la fait partir aussitôt le print : la MESURE de la fenêtre restante de Chromium
        # (essais/fermeture_chromium/mesure.sh, README « Tests et niveau de preuve »), pas un test
        if not os.environ.get("QTPY6_FERMETURE_SANS_ATTENTE"):
            assert attendre(lambda: commise(navigateur, "/ferme.txt"), 30, 0.02), journal(navigateur)
        aller(navigateur, "about:blank")
        assert nuage.contenu("ferme.txt") is None
        nuage.coupe = False
        aller(navigateur, base + "attendre")
        assert attendre(lambda: nuage.contenu("ferme.txt") == TEXTE.encode(), 90), journal(navigateur)
        # 2. réseau coupé pendant l'écriture, puis rendu, sans recharger : le fichier part seul
        nuage.coupe = True
        aller(navigateur, base + "ecrire,coupe.txt,hors%20ligne")
        assert attendre(lambda: "écrit coupe.txt" in journal(navigateur), 90), journal(navigateur)
        time.sleep(3)
        assert nuage.contenu("coupe.txt") is None
        nuage.coupe = False
        assert attendre(lambda: nuage.contenu("coupe.txt") == b"hors ligne", 30), journal(navigateur)
    finally:
        navigateur.quit()
        page.shutdown()
        nuage.serveur.shutdown()
