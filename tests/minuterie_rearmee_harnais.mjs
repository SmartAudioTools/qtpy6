// Harnais de test_minuterie_rearmee.py (le Pyodide-Qt de construire.sh, sous node, JSPI de V8). Firefox tire setTimeout
// jusqu'à 1 ms AVANT l'échéance ; Qt-WASM (sendTimerEvents) ne réarmait sa minuterie native que si une QTimer était
// échue : tirée trop tôt, elle n'en laissait aucune, et un QEventLoop.exec suspendu attendait un événement qui ne vient
// pas. Ici setTimeout tire toujours 1 ms en avance ; une singleShot doit quand même finir la boucle.
// Écrit en JSON : fini (les quinze boucles sont sorties avant 15 s), duree (ms).
//   node minuterie_rearmee_harnais.mjs <url de qtpy6web.js> <url du dist/>
// Arguments : l'URL de qtpy6web.js, l'URL du dossier du Pyodide-Qt dynamique (finie par « / »).
const [, , chemin_js, dossier] = process.argv;
const vraiSetTimeout = globalThis.setTimeout;
Object.assign(globalThis, {
  location: { pathname: "/page.html", search: "", href: "file:///" },
  document: { visibilityState: "visible" },
  HTMLCanvasElement: class { getContext() {} },
  localStorage: { getItem: () => null, setItem() {} },
  window: globalThis,
  // en avance de 3 ms (Firefox : jusqu'à 1 ms, mais node tire en retard) ; posé avant boucles_qt, qui enveloppe ce setTimeout
  setTimeout: (f, ms, ...a) => vraiSetTimeout(f, ms >= 4 ? ms - 3 : ms, ...a),
});
const { readFile } = await import("node:fs/promises");
globalThis.fetch = async url => readFile(new URL(String(url))).then(o => new Response(o), () => new Response(null, { status: 404 }));
delete globalThis.DecompressionStream;
const m = await import(chemin_js);
m.boucles_qt();
const { loadPyodide } = await import(new URL("pyodide.mjs", dossier).href);
const py = await loadPyodide({ indexURL: new URL(dossier).pathname, stdout: () => {}, stderr: () => {} });
m.suspension.M = py._module;
const f = py.runPython(`
from PySide6 import QtCore
app = QtCore.QCoreApplication([])
def f():
    # PreciseTimer : une CoarseTimer accepte jusqu'à 5 % d'avance et masquerait le défaut
    for ms in (37, 63, 141, 299, 435) * 3:
        boucle = QtCore.QEventLoop()
        t = QtCore.QTimer(singleShot=True, interval=ms, timerType=QtCore.Qt.TimerType.PreciseTimer)
        t.timeout.connect(boucle.quit)
        t.start()
        boucle.exec()
    return True
f`);
const t0 = performance.now();
m.suspension.promettant = true;  // comme la pompe de bloquant : une entrée où Qt a le droit de suspendre
const boucle = f.callPromising().catch(e => "erreur " + String(e && e.message).slice(0, 200));
const fini = await Promise.race([boucle, new Promise(r => vraiSetTimeout(() => r(false), 15000))]);
console.log(JSON.stringify({ fini, duree: Math.round(performance.now() - t0), suspensions: m.suspension.suspensions,
                             refus: m.suspension.refus }));
process.exit(0);
