"""Essai page (W1725, SmartTeacher [CAD-1]) : le gel de Firefox 162 sur un exec natif (essais/exec_virtuelle) est-il
propre à la piste 2b ? Taux de réussite sur 10 répétitions d'un même cas, le cas lu dans ``mode.txt`` du site :
  T. témoin : ``QDialog.exec()`` DOUBLÉ (bloquant), depuis un slot de minuterie (le chemin d'aujourd'hui) ;
  E. menu natif dans un dialogue natif (l'imbrication E1 de essais/exec_virtuelle) ;
  R. la doublure de QMenu.exec hors slot (menu laissé ouvert), puis D, dans le même événement ;
  F. R, le menu de la doublure refermé aussitôt ;
  D. dialogue par la boucle native (``QEventLoop.exec_``), dans ``contextMenuEvent`` posté ;
  A. ``QMenu.exec_`` natif, dans ``contextMenuEvent`` posté ;
  Q. une QTimer de 437 ms seule dans la boucle principale, N secondes (« Q 60 ») : la production d'aujourd'hui ;
  I. une minute au repos (« I 60 ») : les réveils natifs se comptent dans la trace.
Cause du gel (30/12/2026) : Qt-WASM ne réarme pas sa minuterie native quand elle tire avant l'échéance (Firefox tire
jusqu'à 1 ms en avance), wasm/patches/qtbase-wasm-minuterie-rearmee.patch.
Chaque répétition ferme par une minuterie à 600 ms ; un tour qui ne revient pas fige la page : la sonde le voit au délai.
Trace : chaque suspension et reprise de qtSuspendJs (le qtpy6web.js du site, instrumenté pour l'essai), erreurs JS et
promesses rejetées, sur la console. Verdict « VERDICT exec_gel <mode> : n/10 », état « essai_fini ».

    echo D > <site>/mode.txt
    $P -m qtpy6.web.sonde <site>/index.html capture.png --racine <site> --delai 120 --etat essai_fini [--chromium]
"""

import sys
import time

from qtpy6 import QtCore, QtGui, QtWidgets
from qtpy6.web import application

WEB = sys.platform == "emscripten"  # instrumentation : l'état de la page pour la sonde
if WEB:
    import js
T0 = time.monotonic()
Qt = QtCore.Qt
N = 10


def note(texte):
    print(f"[{time.monotonic() - T0:6.2f}] {texte}", flush=True)


def lire_mode():
    if not WEB:
        return sys.argv[1] if len(sys.argv) > 1 else "D"
    x = js.XMLHttpRequest.new()
    x.open("GET", "mode.txt", False)
    x.send()
    return str(x.responseText).strip()


app = application()
MODE, _, _n = lire_mode().partition(" ")  # « D 30 » : le cas et le nombre de tours
N = int(_n or N)
REUSSIS = []


def compteurs():
    s = js.window.qtpy6Suspension if WEB else None
    return f"susp {s.suspensions} refus {s.refus}" if s else "-"


def dialogue_natif(d):
    d.setWindowModality(Qt.WindowModality.ApplicationModal)
    d.show()
    boucle = QtCore.QEventLoop()
    QtCore.QObject.connect(d, QtCore.SIGNAL("finished(int)"), boucle, QtCore.SLOT("quit()"))
    boucle.exec_()
    return d.result()


def choisir_b(menu):
    menu.setActiveAction(menu.actions()[1])
    for t in (QtCore.QEvent.Type.KeyPress, QtCore.QEvent.Type.KeyRelease):
        QtWidgets.QApplication.sendEvent(menu, QtGui.QKeyEvent(t, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))


def un_tour(i, ouvrir, fermer, attendu):
    t = time.monotonic()
    note(f"{MODE}{i} ouvre ({compteurs()})")
    QtCore.QTimer.singleShot(600, fermer)
    v = ouvrir()
    v = v.text() if isinstance(v, QtGui.QAction) else v
    ok = v == attendu and time.monotonic() - t >= 0.5
    REUSSIS.append(ok)
    note(f"{MODE}{i} rendu {v!r} en {time.monotonic() - t:.2f} s ({compteurs()}) : {'OK' if ok else 'ECHEC'}")


class Interne(QtWidgets.QLabel):
    """E : le menu natif ouvert dans un dialogue natif lui-même en cours ; B choisi à 400 ms, le dialogue fermé à 1200 ms."""
    choisi = None

    def contextMenuEvent(self, e):
        m = QtWidgets.QMenu(self)
        for t in "ABC":
            m.addAction(t)
        QtCore.QTimer.singleShot(400, lambda: choisir_b(m))
        a = m.exec_(e.globalPos())
        self.choisi = a.text() if a else None


def imbrique(parent):
    d = QtWidgets.QDialog(parent)
    interne = Interne("menu ici", d)
    interne.resize(200, 100)

    def clic_droit():
        pos = interne.rect().center()
        QtWidgets.QApplication.postEvent(interne, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, pos,
                                                                           interne.mapToGlobal(pos)))
    QtCore.QTimer.singleShot(300, clic_droit)
    QtCore.QTimer.singleShot(1200, lambda: d.done(7))
    r = dialogue_natif(d)
    return (interne.choisi, r)


class Zone(QtWidgets.QLabel):
    def contextMenuEvent(self, e):
        i = len(REUSSIS)
        if MODE == "E":
            un_tour(i, lambda: imbrique(self), lambda: None, ("B", 7))
        elif MODE in ("R", "F"):  # R : la doublure de QMenu.exec (hors slot : rend tout de suite, menu laissé ouvert), puis D
            m = QtWidgets.QMenu(self)
            for t in "ABC":
                m.addAction(t)
            v = m.exec(e.globalPos())
            note(f"R{i} doublure rendue {v!r}, menu visible {m.isVisible()} ({compteurs()})")
            if MODE == "F":
                m.close()
            d = QtWidgets.QDialog(self)
            un_tour(i, lambda: dialogue_natif(d), lambda: d.done(7), 7)
        elif MODE == "D":
            d = QtWidgets.QDialog(self)
            un_tour(i, lambda: dialogue_natif(d), lambda: d.done(7), 7)
        else:
            m = QtWidgets.QMenu(self)
            for t in "ABC":
                m.addAction(t)
            un_tour(i, lambda: m.exec_(e.globalPos()), lambda: choisir_b(m), "B")
        QtCore.QTimer.singleShot(300, suivant)


zone = Zone("zone d'essai")
zone.resize(600, 400)
zone.show()


def temoin():
    i = len(REUSSIS)
    d = QtWidgets.QDialog(zone)
    un_tour(i, d.exec, lambda: d.done(7), 7)
    QtCore.QTimer.singleShot(300, suivant)


def suivant():
    if len(REUSSIS) >= N:
        note(f"VERDICT exec_gel {MODE} : {sum(REUSSIS)}/{N}, {compteurs()}")
        if WEB:
            js.window.etat = "essai_fini"
        app.quit()
    elif MODE == "T":
        temoin()
    else:
        pos = zone.rect().center()
        QtWidgets.QApplication.postEvent(zone, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, pos,
                                                                       zone.mapToGlobal(pos)))


def fin(texte):
    note(texte)
    if WEB:
        js.window.etat = "essai_fini"
    app.quit()


def minuterie_seule():
    """Q : une QTimer de 437 ms dans la boucle principale, sans dialogue ni exec imbriqué, N secondes ; chaque tic est
    noté. Un gel (minuterie native tirée trop tôt, non réarmée) arrête les tics : plus de note, pas de verdict."""
    t0, tics, prevu = time.monotonic(), [0], N * 1000 // 437
    m = QtCore.QTimer(interval=437)

    def tic():
        tics[0] += 1
        note(f"Q tic {tics[0]} à {time.monotonic() - t0:.2f} s")
        if tics[0] >= prevu:
            m.stop()
            fin(f"VERDICT exec_gel Q : {tics[0]}/{prevu} tics en {time.monotonic() - t0:.1f} s")
    m.timeout.connect(tic)
    m.start()


def repos():
    """I : rien que la minuterie de fin pendant N secondes, pour compter les réveils natifs au repos (trace JS)."""
    t0 = time.monotonic()
    QtCore.QTimer.singleShot(N * 1000, lambda: fin(f"VERDICT exec_gel I : repos de {time.monotonic() - t0:.1f} s"))


note(f"mode {MODE}")
QtCore.QTimer.singleShot(1500, {"Q": minuterie_seule, "I": repos}.get(MODE, suivant))
app.exec()
