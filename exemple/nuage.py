"""exemple ?nuage (tests/test_nuage_navigateur.py) : une application ordinaire, son dossier persistant en miroir d'un
Dropbox, ici le faux du test servi en HTTP local. ``nuage.py PORT ecrire NOM TEXTE`` écrit un fichier comme le ferait
une application native, puis rend la main ; ``nuage.py PORT attendre`` ne fait qu'ouvrir l'application, et le miroir
travaille seul. Le chargeur de la page lit ``print`` dans son journal.

Modes de la boîte de fichiers (``application(lecteurs=[("Dropbox", …)])``, dossier « /Essai boite » du nuage) : ``boite``
ne fait qu'ouvrir l'application (le message d'un envoi en attente s'écrit au journal) ; ``boite_ecrire NOM TEXTE`` pilote la
boîte comme un utilisateur autour d'un ``QFileDialog.getSaveFileName`` ordinaire puis écrit au chemin rendu ;
``boite_ouvrir NOM`` de même autour de ``getOpenFileName``, et imprime le contenu lu."""
import base64
import os
import sys

from qtpy6.miroir import dropbox
from qtpy6.miroir.support_dropbox import SupportDropbox
from qtpy6.QtCore import QTimer
from qtpy6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox
from qtpy6.web import application

DOSSIER = "/home/pyodide/fichiers"
port, mode, *reste = sys.argv[1:]
dropbox.HOTES.update(api=f"http://127.0.0.1:{port}/api", content=f"http://127.0.0.1:{port}/content")
nuage = SupportDropbox(base64.b64encode(b"appli renouvellement").decode(), "/Essai nuage")
if mode.startswith("boite"):
    def avertir(parent, titre, texte, *_a, **_k):
        print("message", titre, "|", texte.replace("\n", " / "))
        return QMessageBox.StandardButton.Ok
    QMessageBox.warning = staticmethod(avertir)  # le message de signaler_en_attente, capté avant le premier tour de boucle
    app = application(persistant=DOSSIER, lecteurs=[("Dropbox", SupportDropbox(
        base64.b64encode(b"appli renouvellement").decode(), "/Essai boite"))])
else:
    app = application(persistant=DOSSIER, nuage=nuage)
print("présents", sorted(n for n in os.listdir(DOSSIER) if n != ".synchro"))


def piloter(nom):
    """Un utilisateur devant la boîte : le lieu « Dropbox », le nom, « Ok »."""
    def pas():
        b = QApplication.activeModalWidget()
        if b is None or not hasattr(b, "lieux"):
            return QTimer.singleShot(100, pas)
        b.lieux.setCurrentRow(1)
        b.nom.setText(nom)
        b._valider()
    QTimer.singleShot(100, pas)


fenetre = QLabel("miroir")
fenetre.show()
if mode == "ecrire":
    nom, texte = reste
    with open(f"{DOSSIER}/{nom}", "w", encoding="utf-8") as f:
        f.write(texte)
    print("écrit", nom)
if mode == "boite_ecrire":
    nom, texte = reste
    piloter(nom)
    chemin, _ = QFileDialog.getSaveFileName(None, "Enregistrer", "", "Textes (*.txt)")
    print("chemin rendu", chemin)
    with open(chemin, "w", encoding="utf-8") as f:
        f.write(texte)
    print("écrit", nom)
elif mode == "boite_ouvrir":
    piloter(reste[0])
    chemin, _ = QFileDialog.getOpenFileName(None, "Ouvrir", "", "Textes (*.txt)")
    print("chemin rendu", chemin)
    with open(chemin, encoding="utf-8") as f:
        print("lu", f.read())
app.exec()
