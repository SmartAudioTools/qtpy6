"""Une exception non rattrapée s'affiche dans une boîte de dialogue, en plus de la console.

``installer()`` remplace ``sys.excepthook`` et ``threading.excepthook`` (celui d'un ``threading.Thread``) :
l'exception passe d'abord au crochet en place (la trace en console reste), puis sa trace s'affiche dans une
``QMessageBox`` critique au texte sélectionnable, avec un bouton « Copier » qui met toute la trace dans le presse-papiers. Levée dans un autre fil, elle traverse un signal
jusqu'au fil de l'objet relais, celui qui a appelé ``installer()`` (le fil principal) : un widget ne se crée que là.
Levée dans ce fil-là, le signal est livré directement, la boîte s'ouvre aussitôt. Sans ``QApplication``, la boîte en
crée une. ``SystemExit`` dans un fil reste muet, comme ``threading`` le fait.

Repris de SmartFramework (``ui/exceptionDialog.py``, qui l'installait à l'import, et sa variante sans signal
``exceptionDialog_mono_thread.py``, que celle-ci couvre)."""

import sys
import threading
import traceback
import types

from qtpy6.QtCore import QObject, Qt, Signal
from qtpy6.QtWidgets import QApplication, QMessageBox

_relais = None


def _court(objet: object) -> str:
    texte = repr(objet)
    return texte if len(texte) <= 200 else texte[:200] + "…"


def normaliser(exc_type: object, exc_value: object, exc_traceback: object) -> tuple:
    """Le triplet d'un appel à ``sys.excepthook``, rendu valide : un appel qui ne passe pas une exception (une fonction en
    valeur et un texte en trace, Safari à la sortie de la page, [L-80] SmartTeacher) devient un ``TypeError`` qui dit ce qui
    a été passé et d'où vient l'appel. ``traceback.print_exception`` (le crochet de Pyodide) levait sinon à son tour, et la
    trace en console perdait l'appelant."""
    if isinstance(exc_value, BaseException) and (exc_traceback is None or isinstance(exc_traceback, types.TracebackType)):
        return exc_type, exc_value, exc_traceback
    if isinstance(exc_value, BaseException):  # seule la trace est fausse : l'exception garde la sienne
        return type(exc_value), exc_value, exc_value.__traceback__
    appel = "".join(traceback.format_stack(limit=14)[:-2])
    erreur = TypeError(f"sys.excepthook appelé sans exception : type {_court(exc_type)}, valeur {_court(exc_value)}, "
                       f"trace {_court(exc_traceback)} ; appelé depuis :\n{appel}")
    return TypeError, erreur, None


def tolerant(crochet):
    """``crochet`` (un ``sys.excepthook``) qui reçoit toujours un triplet valide (``normaliser``)."""
    if getattr(crochet, "_tolerant", False):
        return crochet

    def crochet_tolerant(exc_type, exc_value=None, exc_traceback=None):
        crochet(*normaliser(exc_type, exc_value, exc_traceback))

    crochet_tolerant._tolerant = True
    return crochet_tolerant


def boite(message):
    """La boîte affichée pour ``message`` (la trace), pas encore ouverte."""
    texte = "An unexpected Exception has occured!\n" + message
    b = QMessageBox(QMessageBox.Icon.Critical, "Critical Error", texte)
    b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
                              | Qt.TextInteractionFlag.LinksAccessibleByMouse)
    ok = b.addButton(QMessageBox.StandardButton.Ok)
    b.setEscapeButton(ok)  # avec « Copier » en plus, Qt ne trouve plus seul le bouton d'Échap et de la croix ([AUD-103])
    # la trace entière d'un clic, sans avoir à la sélectionner (demande de l'utilisateur, 03/10/2026)
    copier = b.addButton("Copier", QMessageBox.ButtonRole.ActionRole)
    copier.clicked.connect(lambda: QApplication.clipboard().setText(texte))
    return b


class _Relais(QObject):
    message = Signal(str)

    def __init__(self):
        super().__init__()
        self.precedent, self.precedent_fil = sys.excepthook, threading.excepthook
        self.message.connect(self.montrer)

    def montrer(self, message):
        if QApplication.instance() is None:
            QApplication(sys.argv)
        boite(message).exec()

    def crochet(self, exc_type, exc_value=None, exc_traceback=None):
        exc_type, exc_value, exc_traceback = normaliser(exc_type, exc_value, exc_traceback)
        self.precedent(exc_type, exc_value, exc_traceback)
        self.emettre(exc_type, exc_value, exc_traceback)

    def crochet_fil(self, args):
        self.precedent_fil(args)
        if args.exc_type is not SystemExit:  # la sortie normale d'un fil, que threading tait aussi
            self.emettre(args.exc_type, args.exc_value, args.exc_traceback)

    def emettre(self, exc_type, exc_value, exc_traceback):
        try:
            self.message.emit("\n".join(traceback.format_exception(exc_type, exc_value, exc_traceback)))
        except RuntimeError:  # relais détruit : un fil qui lève pendant la fermeture de l'interpréteur
            pass


def installer():
    """Affiche désormais les exceptions non rattrapées ; à appeler depuis le fil principal. Un second appel ne change
    rien."""
    global _relais
    if _relais is None or sys.excepthook != _relais.crochet:
        _relais = _Relais()
        sys.excepthook, threading.excepthook = _relais.crochet, _relais.crochet_fil
