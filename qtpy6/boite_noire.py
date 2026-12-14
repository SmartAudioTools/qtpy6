"""La boîte noire de la page (``qtpy6web.js``, ``ouvrir_boite_noire``) vue de Python : ce que la page a vécu, gardé dans
localStorage à chaque seconde, pour diagnostiquer après coup un gel qu'on n'a pu quitter qu'en rechargeant la page
(demande de l'utilisateur, 06/11/2026, gels du lecteur de SmartTeacher chez les élèves).

La page la tient seule (journal, erreurs JS, onglet, plein écran, fil bloqué) ; ``demarrer`` (appelé par ``qtpy6.web.application``
dans le navigateur) y ajoute le battement de la boucle de Qt, qui distingue une page bloquée d'une boucle de Qt arrêtée dans une page vivante. ``precedente`` rend ce
qu'a vécu la visite précédente de la même page, que l'application envoie où elle veut. La page l'expose aussi, sans import : ``window.qtpy6BoiteNoire.precedente()``. En natif, rien de tout cela n'a
de sens : ``demarrer`` ne fait rien, ``precedente`` rend None, ``noter`` ne fait rien. Chaque fonction importe ``js`` à
l'appel : le module s'importe en natif.

L'application n'a besoin d'aucun de ces noms (W1284, 08/12/2026) : elle écrit dans la boîte par Qt (``qInfo``, ``qWarning``…,
qui passent par la sortie d'erreur, que la page note), et lit la boîte précédente dans ses réglages,
``QSettings().value(CLE)`` (``"qtpy6/boite_noire_precedente"``), que ``poser_precedente`` remplit à chaque chargement de la
page.

En natif, la même boîte, au même format, quand le lanceur natif de l'application l'ouvre (``ouvrir``, le pendant de
``ouvrir_boite_noire`` que la page appelle ; sans effet dans le navigateur) : un fichier par visite dans
``AppDataLocation/boite_noire``, tenu par un ``QLockFile`` tant que le processus vit ; la visite suivante pose la plus récente
des visites mortes dans ``QSettings().value(CLE)``, comme la page, et jette les autres ([L-57] SmartTeacher, 14/12/2026).
Elle n'est pas ouverte d'office par ``application()`` : les tests et les autres applications du bureau n'écrivent rien.
"""
from __future__ import annotations

import os
import platform
import sys
import threading
import time
import traceback
from pathlib import Path

from qtpy6.QtCore import QLockFile, QObject, QStandardPaths, QTimer, qInstallMessageHandler, qVersion

_minuterie: QTimer | None = None
CLE = "qtpy6/boite_noire_precedente"
LIGNES, LONGUEUR = 400, 1000  # comme BOITE de qtpy6web.js : lignes gardées, longueur d'une ligne (coupée au milieu)
QUITTEE = "page quittée"
TUEE = "page tuée sans être quittée (fil bloqué, onglet fermé de force ou plantage)"


def _boite():
    if sys.platform != "emscripten":
        return None
    import js  # noqa: PLC0415
    return getattr(getattr(js, "window", None), "qtpy6BoiteNoire", None)  # js doublé des tests : sans fenêtre


def demarrer(parent: QObject | None = None) -> None:
    """Le battement de la boucle de Qt, chaque seconde, dans la boîte noire ; une fois suffit (les appels suivants ne font
    rien)."""
    global _minuterie
    boite = _boite()
    if boite is None or _minuterie is not None:
        return
    _minuterie = QTimer(parent, interval=1000)
    _minuterie.timeout.connect(lambda: boite.battement_qt())
    _minuterie.start()
    boite.battement_qt()


def precedente() -> str | None:
    """La boîte de la visite précédente de cette page, en texte (en tête : quittée proprement ou tuée, dernier signe de
    vie, dernier battement de Qt, navigateur ; puis ses lignes datées), ou None."""
    boite = _boite()
    if boite is None:
        return None
    from pyodide.ffi import jsnull  # noqa: PLC0415
    texte = boite.precedente()
    return None if texte in (None, jsnull) else str(texte)


def noter(texte: str) -> None:
    """Une ligne dans la boîte noire, sans passer par le journal ni la console."""
    boite = _boite()
    if boite is not None:
        boite.noter(texte)
    elif _visite is not None:
        _visite.noter(texte)


def poser_precedente(app: QObject) -> None:
    """La boîte de la visite précédente (``precedente``) dans les réglages par défaut de l'application (``QSettings()``, clé
    ``CLE``), retirée s'il n'y en a pas ; reposée si l'application change ensuite son nom ou celui de son organisation (le
    fichier des réglages change avec eux). Rien en natif."""
    if sys.platform != "emscripten":
        return
    from qtpy6.QtCore import QSettings  # noqa: PLC0415
    texte = precedente()

    def poser(*_):
        reglages = QSettings()
        if texte is None:
            reglages.remove(CLE)
        else:
            reglages.setValue(CLE, texte)
    poser()
    app.organizationNameChanged.connect(poser)
    app.applicationNameChanged.connect(poser)


def _heure(t: float | None) -> str:
    """Une date comme ``toLocaleString("fr-FR")`` de la page : « 12/12/2026 10:57:20 »."""
    return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(t)) if t else "?"


class _Visite:
    """La boîte de cette visite, sur le disque : des lignes « HH:MM:SS texte » ajoutées en fin de fichier (une ligne
    identique à la précédente compte ses répétitions, réécrite en place, comme la page), le fichier ramené à ``LIGNES``
    lignes quand il en a le double ; sa date de modification, touchée par le battement de Qt chaque seconde, est le
    dernier signe de vie (aucune réécriture) ; « page quittée » en dernière ligne, la sortie propre."""

    def __init__(self, chemin: Path, verrou: QLockFile):
        self.chemin, self.verrou = chemin, verrou
        self.fichier = open(chemin, "w+", encoding="utf-8", newline="\n")  # noqa: SIM115 - tenu ouvert ; tell() en octets partout
        self.fil = threading.Lock()  # Qt note depuis n'importe quel fil
        self.derniere, self.repetitions, self.depuis, self.debut_derniere, self.lignes = None, 0, "", 0, 0
        self.fichier.write(f"navigateur : natif, {platform.platform()}, Python {platform.python_version()}, Qt {qVersion()}\n")
        self.fichier.flush()

    def noter(self, m: str) -> None:
        """Jamais d'exception : la boîte est facultative (disque plein, fichier fermé, fil concurrent)."""
        with self.fil:
            if self.fichier.closed:
                return
            try:
                self._noter(str(m))
            except (OSError, ValueError):
                pass

    def _noter(self, m: str) -> None:
        h = time.strftime("%H:%M:%S")
        m = " ⏎ ".join(str(m).rstrip("\n").splitlines())  # une ligne par note : la visite suivante relit ligne à ligne
        if len(m) > LONGUEUR:
            m = m[:LONGUEUR // 2] + " … " + m[-LONGUEUR // 2:]
        f = self.fichier
        if m == self.derniere and self.lignes:
            self.repetitions += 1
            f.seek(self.debut_derniere)
            f.truncate()
            f.write(f"{h} {m} (×{self.repetitions} depuis {self.depuis})\n")
        else:
            self.derniere, self.repetitions, self.depuis = m, 1, h
            f.seek(0, os.SEEK_END)
            self.debut_derniere = f.tell()
            f.write(f"{h} {m}\n")
            self.lignes += 1
            if self.lignes >= 2 * LIGNES:
                f.seek(0)
                tete, *corps = f.read().splitlines(keepends=True)
                f.seek(0)
                f.truncate()
                f.write(tete + "".join(corps[-LIGNES:]))
                self.lignes = LIGNES
                self.debut_derniere = f.tell() - len(corps[-1].encode())
        f.flush()

    def battement(self) -> None:
        try:
            os.utime(self.chemin)
        except OSError:
            pass

    def fermer(self, quittee: bool) -> None:
        if quittee:
            self.noter(QUITTEE)
        with self.fil:
            self.fichier.close()
        if quittee:
            self.battement()
        self.verrou.unlock()


_visite: _Visite | None = None
_avant: dict = {}


def _lire(chemin: Path) -> str:
    """Le texte d'une visite morte, au format de ``boite_noire_precedente`` (qtpy6web.js)."""
    vivant = chemin.stat().st_mtime
    debut = int(chemin.stem.split("-")[0]) / 1000
    tete, *lignes = chemin.read_text(encoding="utf-8", errors="replace").splitlines() or [""]
    quittee = bool(lignes) and lignes[-1].endswith(" " + QUITTEE)
    return "\n".join([f"visite du {_heure(debut)}, dernier signe de vie {_heure(vivant)}, "
                      + (f"{QUITTEE} {_heure(vivant)}" if quittee else TUEE),
                      f"dernier battement de Qt : {_heure(vivant)}", tete, "", *lignes[-LIGNES:]])


def _ramasser(dossier: Path) -> str | None:
    """La plus récente des visites mortes (verrou libre) en texte, ou None ; toutes les visites mortes sont jetées : leur
    texte n'a plus que ``QSettings`` pour suite, comme la boîte de la page, réécrite à chaque chargement."""
    morts = []
    for chemin in dossier.glob("*.txt"):
        if not chemin.stem.split("-")[0].isdigit():
            continue
        verrou = QLockFile(str(chemin.with_suffix(".lock")))
        verrou.setStaleLockTime(0)  # un verrou d'un processus vivant n'est jamais périmé, quelle que soit la durée de la visite
        if verrou.tryLock(0) and chemin.exists():  # libre, ou tenu par un mort ; exists : pas déjà ramassée par un autre lancement
            morts.append((chemin, verrou))
        elif verrou.isLocked():
            verrou.unlock()
    morts.sort(key=lambda m: int(m[0].stem.split("-")[0]))
    texte = None
    for chemin, _ in reversed(morts):
        try:
            texte = _lire(chemin)
            break
        except OSError:
            continue
    for chemin, verrou in morts:
        chemin.unlink(missing_ok=True)
        verrou.unlock()  # retire le fichier .lock
    return texte


def ouvrir(app: QObject, dossier: str | os.PathLike[str] | None = None) -> None:
    """La boîte noire d'une application native, ouverte par son lanceur : la visite précédente dans ``QSettings`` (clé
    ``CLE``, comme ``poser_precedente`` dans la page), puis cette visite notée (messages de Qt, exceptions Python non
    rattrapées, ``noter``, battement de Qt) jusqu'à ``aboutToQuit``. Les gestionnaires déjà là (message de Qt,
    ``sys.excepthook``) sont appelés ensuite, inchangés. ``dossier`` : ``AppDataLocation/boite_noire`` par défaut. Dans le
    navigateur, rien : la page a ouvert la sienne. Une fois suffit."""
    if sys.platform == "emscripten" or _visite is not None:
        return
    try:
        _ouvrir(app, dossier)
    except (OSError, ValueError) as erreur:  # la boîte est facultative : le lecteur démarre sans elle
        print(f"boîte noire non ouverte ({erreur})", file=sys.__stderr__)


def _ouvrir(app: QObject, dossier: str | os.PathLike[str] | None) -> None:
    global _visite, _minuterie
    from qtpy6.QtCore import QSettings  # noqa: PLC0415
    dossier = Path(dossier or Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "boite_noire")
    dossier.mkdir(parents=True, exist_ok=True)
    texte = _ramasser(dossier)
    reglages = QSettings()
    if texte is None:
        reglages.remove(CLE)
    else:
        reglages.setValue(CLE, texte)
    nom = f"{int(time.time() * 1000)}-{os.getpid()}"
    verrou = QLockFile(str(dossier / f"{nom}.lock"))
    if not verrou.tryLock(0):
        return
    visite = _visite = _Visite(dossier / f"{nom}.txt", verrou)
    avant = {"message": None, "excepthook": sys.excepthook}

    def message(genre, contexte, texte):  # appelée depuis n'importe quel fil, même pendant ``fermer`` : visite locale
        visite.noter(texte)
        if avant["message"] is not None:
            avant["message"](genre, contexte, texte)
        else:
            sys.__stderr__.write(texte + "\n")

    def exception(type_, valeur, pile):
        visite.noter("".join(traceback.format_exception(type_, valeur, pile)))
        avant["excepthook"](type_, valeur, pile)
    _avant.update(avant, excepthook_pose=exception)
    avant["message"] = _avant["message"] = qInstallMessageHandler(message)
    sys.excepthook = exception
    _minuterie = QTimer(app, interval=1000)
    _minuterie.timeout.connect(_visite.battement)
    _minuterie.start()
    app.aboutToQuit.connect(lambda: fermer(quittee=True))


def fermer(quittee: bool = True) -> None:
    """La visite close : « page quittée » si ``quittee`` (sinon elle se lira comme tuée), gestionnaires d'avant remis."""
    global _visite, _minuterie
    if _visite is None:
        return
    if _minuterie is not None:
        _minuterie.stop()
        _minuterie = None
    qInstallMessageHandler(_avant["message"])
    if sys.excepthook is _avant["excepthook_pose"]:
        sys.excepthook = _avant["excepthook"]
    _visite.fermer(quittee)
    _visite = None
