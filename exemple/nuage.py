"""exemple ?nuage (tests/test_nuage_navigateur.py) : une application ordinaire, son dossier persistant en miroir d'un
Dropbox, ici le faux du test servi en HTTP local. ``nuage.py PORT ecrire NOM TEXTE`` écrit un fichier comme le ferait
une application native, puis rend la main ; ``nuage.py PORT attendre`` ne fait qu'ouvrir l'application, et le miroir
travaille seul. Le chargeur de la page lit ``print`` dans son journal."""
import base64
import os
import sys

from qtpy6.miroir import dropbox
from qtpy6.miroir.support_dropbox import SupportDropbox
from qtpy6.QtWidgets import QLabel
from qtpy6.web import application

DOSSIER = "/home/pyodide/fichiers"
port, mode, *reste = sys.argv[1:]
dropbox.HOTES.update(api=f"http://127.0.0.1:{port}/api", content=f"http://127.0.0.1:{port}/content")
nuage = SupportDropbox(base64.b64encode(b"appli renouvellement").decode(), "/Essai nuage")
app = application(persistant=DOSSIER, nuage=nuage)
print("présents", sorted(n for n in os.listdir(DOSSIER) if n != ".synchro"))
fenetre = QLabel("miroir")
fenetre.show()
if mode == "ecrire":
    nom, texte = reste
    with open(f"{DOSSIER}/{nom}", "w", encoding="utf-8") as f:
        f.write(texte)
    print("écrit", nom)
app.exec()
