"""Essai page (W1725, SmartTeacher [CAD-1], étude « Suppression des doublures » § 2, piste 2b, essai de 2 points) :
un ``exec()`` lancé dans une MÉTHODE VIRTUELLE que Qt appelle lui-même peut-il bloquer comme en natif si on le laisse à
la boucle de Qt (``QEventLoop::exec`` → ``qtSuspendJs``, le chemin qui sert déjà ``QDrag.exec``), au lieu de la doublure
``bloquant`` qui y ouvre sans attendre et rend None ?

``exec_`` n'est pas doublé par ``bloquant`` (seul ``exec`` l'est) : c'est le ``QMenu::exec`` / ``QDialog::exec`` natif de
Qt. Scénarios, chacun dans la méthode virtuelle d'un widget :
  R. la doublure (``menu.exec``) dans ``contextMenuEvent`` : avant la piste 2b, None tout de suite ; depuis, la boucle
     native de Qt (``bloquant._par_qt``), attendu « B » ; RD, de même ``QDialog.exec`` doublé, attendu 7 ;
  X. deux dialogues doublés : le second ouvert par une minuterie pendant que le premier bloque, fermés dans le désordre
     (le premier d'abord) : le premier rend 7, le second 8 (X2). Dans le navigateur, le premier rend dès sa fermeture
     (deux piles indépendantes : Qt suspend l'une, Python l'autre) ; en natif, après le second (boucles imbriquées) ;
  N. sans suspension possible (``qtpy6Suspension.qt_peut`` forcé à faux) : le repli d'avant, None sans bloquer ;
  A. ``menu.exec_`` dans ``contextMenuEvent``, l'événement POSTÉ (Qt l'envoie dans la pompe, entrée promettante) ;
  D. un QDialog par la boucle de ``QDialog::exec`` (``QEventLoop.exec_`` natif : ``QDialog.exec`` est virtuel, la
     doublure intercepte aussi ``exec_``) dans ``contextMenuEvent``, même entrée ;
  E1, E2. un menu ``exec_`` ouvert depuis un dialogue lui-même en exec (D), fermés dans l'ordre (B puis done(7)) ou
     par Échap (menu puis dialogue) ;
  B. ``menu.exec_`` dans ``mousePressEvent``, d'un VRAI clic de la sonde (``--pilote`` : l'entrée est le gestionnaire
     DOM de Qt, pas la pompe) ; hors navigateur, un clic posté.
Pendant chaque exec, une minuterie Python de 100 ms compte ses tics (la page vit-elle ?) ; une autre choisit l'action
« B » au clavier (Entrée sur l'action active) ou ferme le dialogue par ``done(7)``. Relevé par scénario : valeur
rendue, durée, tics pendant, compteurs ``qtpy6Suspension`` (suspensions, refus) avant/après.
Verdict « VERDICT exec_virtuelle : <scénario>=OK|ECHEC … », état « essai_fini ».

    $P -m qtpy6.web.construire page.py <site> --pyodide ./pyodide-qt/ --titre exec_virtuelle
    $P -m qtpy6.web.sonde <site>/index.html capture.png --racine <site> --delai 150 --etat essai_fini --pilote [--chromium]
"""

import sys
import time
import traceback

from qtpy6 import QtCore, QtGui, QtWidgets
from qtpy6.web import application

WEB = sys.platform == "emscripten"  # instrumentation : l'état de la page pour la sonde
if WEB:
    import js
T0 = time.monotonic()
ERREURS = []
RESULTATS = {}
Qt = QtCore.Qt


def note(texte):
    print(f"[{time.monotonic() - T0:6.2f}] {texte}", flush=True)


def crochet(type_, valeur, pile):
    ERREURS.append(f"{type_.__name__}: {valeur}")
    note("EXCEPTION :\n" + "".join(traceback.format_exception(type_, valeur, pile)))


sys.excepthook = crochet
app = application()
TICS = [0]
ticker = QtCore.QTimer()
ticker.timeout.connect(lambda: TICS.__setitem__(0, TICS[0] + 1))
ticker.start(100)


def compteurs():
    if not WEB:
        return "-"
    s = js.window.qtpy6Suspension
    return f"susp {s.suspensions} refus {s.refus} refus_sync {s.refus_sync}" if s else "pas de qtpy6Suspension"


def choisir_b(menu):
    """L'élève choisit « B » : action active, puis Entrée (exec rend l'action, comme au clavier sur le bureau)."""
    b = menu.actions()[1]
    menu.setActiveAction(b)
    for t in (QtCore.QEvent.Type.KeyPress, QtCore.QEvent.Type.KeyRelease):
        QtWidgets.QApplication.sendEvent(menu, QtGui.QKeyEvent(t, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))


def mesurer(nom, ouvrir, fermer, attendu, bloque=True):
    """``ouvrir()`` lance l'exec et rend sa valeur ; ``fermer`` part 800 ms après par une minuterie Python."""
    t, tics, avant = time.monotonic(), TICS[0], compteurs()
    QtCore.QTimer.singleShot(800, fermer)
    note(f"{nom} : exec lancé ({avant})")
    try:
        valeur = ouvrir()
    except Exception as e:  # noqa: BLE001
        valeur = f"exception {type(e).__name__}: {e}"
    duree, n = time.monotonic() - t, TICS[0] - tics
    texte = valeur.text() if isinstance(valeur, QtGui.QAction) else valeur
    ok = texte == attendu and (duree >= 0.7) == bloque
    RESULTATS[nom] = "OK" if ok else "ECHEC"
    note(f"{nom} : rendu {texte!r} (attendu {attendu!r}) en {duree:.2f} s, {n} tics pendant, {avant} -> {compteurs()}"
         f" : {RESULTATS[nom]}")


def menu_abc(parent):
    m = QtWidgets.QMenu(parent)
    for t in "ABC":
        m.addAction(t)
    return m


def dialogue_natif(d):
    """La boucle de QDialog::exec sans la doublure : QDialog.exec est virtuel, la doublure y passe même par exec_ ;
    QEventLoop.exec_ reste le natif, et la connexion par chaîne quitte par le slot C++ (quit est doublé en Python)."""
    d.setWindowModality(Qt.WindowModality.ApplicationModal)
    d.show()
    boucle = QtCore.QEventLoop()
    QtCore.QObject.connect(d, QtCore.SIGNAL("finished(int)"), boucle, QtCore.SLOT("quit()"))
    boucle.exec_()
    return d.result()


def touche(cible, cle):
    for t in (QtCore.QEvent.Type.KeyPress, QtCore.QEvent.Type.KeyRelease):
        QtWidgets.QApplication.sendEvent(cible, QtGui.QKeyEvent(t, cle, Qt.KeyboardModifier.NoModifier))


class Interne(QtWidgets.QLabel):
    """Dans le dialogue : son clic droit (posté pendant l'exec du dialogue) ouvre un menu par exec_ natif."""
    ordre, choisi = True, ["pas ouvert"]

    def contextMenuEvent(self, e):
        m = menu_abc(self)
        QtCore.QTimer.singleShot(400, lambda: choisir_b(m) if self.ordre else touche(m, Qt.Key.Key_Escape))
        a = m.exec_(e.globalPos())
        self.choisi[0] = a.text() if a else None
        note(f"  menu interne rendu {self.choisi[0]!r}, {compteurs()}")


def imbrique(parent, ordre):
    """Menu ouvert depuis un dialogue lui-même en exec : le menu se ferme d'abord (B ou Échap), le dialogue ensuite
    (done(7) ou Échap). Rend (choix du menu, résultat du dialogue)."""
    d = QtWidgets.QDialog(parent)
    d.setWindowTitle("dialogue imbriqué")
    interne = Interne("clic droit ici", d)
    interne.resize(200, 100)
    interne.ordre, interne.choisi = ordre, ["pas ouvert"]

    def clic_droit():
        pos = interne.rect().center()
        QtWidgets.QApplication.postEvent(interne, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, pos,
                                                                           interne.mapToGlobal(pos)))
    QtCore.QTimer.singleShot(300, clic_droit)
    QtCore.QTimer.singleShot(1200, lambda: d.done(7) if ordre else touche(d, Qt.Key.Key_Escape))
    r = dialogue_natif(d)
    return interne.choisi[0], r


class Zone(QtWidgets.QLabel):
    mode = None

    def contextMenuEvent(self, e):
        m = menu_abc(self)
        if self.mode == "R":
            mesurer("R (doublure exec)", lambda: m.exec(e.globalPos()), lambda: choisir_b(m), "B")
        elif self.mode == "RD":
            d = QtWidgets.QDialog(self)
            mesurer("RD (doublure QDialog.exec)", d.exec, lambda: d.done(7), 7)
        elif self.mode == "X":
            d1, d2 = QtWidgets.QDialog(self), QtWidgets.QDialog(self)
            RESULTATS["X2 (second dialogue rendu 8)"] = "ECHEC"

            def second():
                r = d2.exec()
                RESULTATS["X2 (second dialogue rendu 8)"] = "OK" if r == 8 else f"ECHEC {r!r}"
                note(f"X2 : second dialogue rendu {r!r}")
            QtCore.QTimer.singleShot(300, second)
            QtCore.QTimer.singleShot(1200, lambda: d2.done(8))
            mesurer("X (deux dialogues, désordre)", d1.exec, lambda: d1.done(7), 7)
        elif self.mode == "N":
            s = js.window.qtpy6Suspension if WEB else None
            garde = s.qt_peut if s else None
            if s:
                from pyodide.ffi import create_proxy
                s.qt_peut = create_proxy(lambda: False)
            try:
                mesurer("N (sans suspension, repli)", lambda: m.exec(e.globalPos()), lambda: m.close(), None,
                        bloque=not WEB)
            finally:
                if s:
                    s.qt_peut = garde
        elif self.mode == "F":  # Qt refuse la suspension DANS la boucle de _par_qt (qt_peut a dit oui) : repli
            s = js.window.qtpy6Suspension if WEB else None
            # refus à CHAQUE tentative, comme Safari (W929) : un refus unique, Qt le retente au tour suivant et réussit
            if s:
                s.refus_force = 10 ** 9
            d = QtWidgets.QDialog(self)
            try:
                mesurer("F (refus forcé, repli)", d.exec, lambda: d.done(7), 0 if WEB else 7, bloque=not WEB)
            finally:
                if s:
                    s.refus_force = 0
            QtCore.QTimer.singleShot(900, lambda: d.done(0))
        elif self.mode == "FD":  # même chose, refusé par decider (aucun état sauvé) au lieu de suspendre qui lève
            s = js.window.qtpy6Suspension if WEB else None
            if s:
                s.refus_decider = 10 ** 9
            d = QtWidgets.QDialog(self)
            try:
                mesurer("FD (refus de decider, repli)", d.exec, lambda: d.done(7), 0 if WEB else 7, bloque=not WEB)
            finally:
                if s:
                    s.refus_decider = 0
            QtCore.QTimer.singleShot(900, lambda: d.done(0))
        elif self.mode == "FX":  # deux boucles imbriquées, seule l'intérieure refusée : l'extérieure attend toujours
            s = js.window.qtpy6Suspension if WEB else None
            d1, d2 = QtWidgets.QDialog(self), QtWidgets.QDialog(self)
            RESULTATS["FX2 (intérieure refusée)"] = "ECHEC"

            def interieure():
                if s:
                    s.refus_force = 10 ** 9
                try:
                    r = d2.exec()
                finally:
                    if s:
                        s.refus_force = 0
                attendu = 0 if WEB else 8
                RESULTATS["FX2 (intérieure refusée)"] = "OK" if r == attendu else f"ECHEC {r!r}"
                note(f"FX2 : intérieure rendue {r!r} (attendu {attendu!r})")
            # timerEvent : appelé par la boucle native de Qt (pas par la pompe), d2.exec y passe par _par_qt ; une
            # minuterie Python passerait par la pompe, où Python suspend lui-même, et le refus irait à d1
            class Minuterie(QtCore.QObject):
                def timerEvent(self, ev):
                    self.killTimer(ev.timerId())
                    interieure()
            self._minuterie = Minuterie()
            self._minuterie.startTimer(300)
            QtCore.QTimer.singleShot(1200, lambda: d2.done(8))
            mesurer("FX (extérieure attend)", d1.exec, lambda: d1.done(7), 7)
        elif self.mode == "A":
            mesurer("A (exec_ natif, pompe)", lambda: m.exec_(e.globalPos()), lambda: choisir_b(m), "B")
        elif self.mode == "D":
            d = QtWidgets.QDialog(self)
            d.setWindowTitle("dialogue")
            mesurer("D (dialogue, QEventLoop.exec_ natif)", lambda: dialogue_natif(d), lambda: d.done(7), 7)
        elif self.mode in ("E1", "E2"):
            mesurer(f"{self.mode} (menu dans un dialogue, {'ordre' if self.mode == 'E1' else 'Échap'})",
                    lambda: imbrique(self, self.mode == "E1"), lambda: None, ("B", 7) if self.mode == "E1" else (None, 0))
        Zone.suite()

    def mousePressEvent(self, e):
        if self.mode != "B":
            return
        self.mode = None
        m = menu_abc(self)
        mesurer("B (exec_ natif, vrai clic)", lambda: m.exec_(e.globalPosition().toPoint()), lambda: choisir_b(m), "B")
        Zone.suite()


zone = Zone("zone d'essai : clic droit, clic")
zone.resize(600, 400)
zone.show()


def poster_contexte(mode, suite):
    zone.mode, Zone.suite = mode, lambda: QtCore.QTimer.singleShot(500, suite)
    pos = zone.rect().center()
    QtWidgets.QApplication.postEvent(zone, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, pos,
                                                                   zone.mapToGlobal(pos)))


def geste(nom, suite):
    js.window.etat = nom

    def attendre():
        if str(js.window.etat) == nom + "_fait":
            suite()
        else:
            QtCore.QTimer.singleShot(100, attendre)
    QtCore.QTimer.singleShot(100, attendre)


def clic_reel(suite):
    zone.mode, Zone.suite = "B", lambda: QtCore.QTimer.singleShot(500, suite)
    centre = zone.mapToGlobal(zone.rect().center())
    if WEB:
        js.window.clic = js.Array.of(centre.x(), centre.y())
        geste("cliquer", lambda: None)
    else:
        p = QtCore.QPointF(zone.rect().center())
        QtWidgets.QApplication.postEvent(zone, QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonPress, p, QtCore.QPointF(centre),
                                                                 Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                                 Qt.KeyboardModifier.NoModifier))


def fin():
    tics = TICS[0]

    def verdict():
        vivante = TICS[0] - tics >= 5
        ok = not ERREURS and vivante and all(v == "OK" for v in RESULTATS.values())
        note(f"VERDICT exec_virtuelle : {'OK' if ok else 'ECHEC'} {RESULTATS}, page vivante après {vivante} "
             f"({TICS[0] - tics} tics en 1 s), erreurs {ERREURS[:3]}, {compteurs()}")
        if WEB:
            js.window.etat = "essai_fini"
        app.quit()
    QtCore.QTimer.singleShot(1000, verdict)


QtCore.QTimer.singleShot(1500, lambda: poster_contexte(
    "R", lambda: poster_contexte("RD", lambda: poster_contexte("X", lambda: poster_contexte("N", lambda: poster_contexte("F", lambda: poster_contexte("FD", lambda: poster_contexte("FX", lambda: poster_contexte("A", lambda: poster_contexte("D", lambda: poster_contexte(
        "E1", lambda: poster_contexte("E2", lambda: clic_reel(fin)))))))))))))
app.exec()
