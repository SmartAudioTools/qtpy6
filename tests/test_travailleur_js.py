"""``travailleur.js`` sous node, avec un faux Pyodide : un Pyodide mort dans le Worker (``fatal_error`` → ``_api.on_fatal``)
doit finir le processus ({fin}) avec sa cause sur stderr, et fermer le Worker. Sans cela (12/11/2026, professeur, %runfile) :
le noyau meurt en silence et la WebLoop enchaîne « Cannot enter a promising task from inside another running promising
task » à chaque minuterie (W568)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent.parent / "qtpy6" / "web" / "js" / "travailleur.js"

FAUX_PYODIDE = """
export async function loadPyodide() {
  const py = { _api: {}, setStdout() {}, setStderr() {}, loadPackage: async () => {}, unpackArchive() {},
               runPython: () => () => null, pyimport: () => ({}) };
  globalThis.fauxPy = py;
  return py;
}
"""

HARNAIS = """
const vm = require("vm"), fs = require("fs"), url = require("url");
const [js, index, mode] = process.argv.slice(2);
const messages = [];
let ferme = false;
globalThis.self = globalThis;
globalThis.postMessage = m => messages.push(m);
globalThis.close = () => { ferme = true; };
vm.runInThisContext(fs.readFileSync(js, "utf8"), { filename: js, importModuleDynamically: vm.constants.USE_MAIN_CONTEXT_DEFAULT_LOADER });
onmessage({ data: mode === "init" ? { init: { indexURL: index, archives: [], module: "m", cwd: "/" } }
                                  : { prechauffer: { indexURL: index } } });
setTimeout(() => {
  const on_fatal = globalThis.fauxPy && globalThis.fauxPy._api.on_fatal;
  if (on_fatal) on_fatal(new Error("index out of bounds"));
  setTimeout(() => console.log(JSON.stringify({ charge: !!globalThis.fauxPy, pose: !!on_fatal, messages, ferme })), 50);
}, 200);
"""


@pytest.fixture(scope="module", params=["prechauffer", "init"])
def resultat(request, tmp_path_factory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node absent")
    d = tmp_path_factory.mktemp("travailleur")
    (d / "pyodide.mjs").write_text(FAUX_PYODIDE, encoding="utf-8")
    (d / "harnais.cjs").write_text(HARNAIS, encoding="utf-8")
    sortie = subprocess.run(["node", str(d / "harnais.cjs"), str(JS), d.as_uri() + "/", request.param], capture_output=True, text=True,
                            timeout=60, check=True).stdout
    return dict(json.loads(sortie.strip().splitlines()[-1]), mode=request.param)


def test_pyodide_mort_finit_le_processus(resultat: dict) -> None:
    assert resultat["charge"], "le faux Pyodide n'a pas été chargé (harnais)"
    assert resultat["pose"], "on_fatal n'est pas posé sur le Pyodide du Worker"
    if resultat["mode"] == "init":  # mode appels, hors de tout appel : {erreur} SANS id (« le worker est tombé »)
        erreurs = [m for m in resultat["messages"] if "erreur" in m]
        assert erreurs and "id" not in erreurs[-1] and "index out of bounds" in erreurs[-1]["erreur"]
        assert resultat["ferme"]
        return
    fins = [m["fin"] for m in resultat["messages"] if "fin" in m]
    assert fins and fins[0] != 0
    erreurs = "".join(m.get("sortie_erreur", "") for m in resultat["messages"])
    assert "index out of bounds" in erreurs and "mort" in erreurs
    assert resultat["ferme"]


FAUX_PYODIDE_WASM = """
export async function loadPyodide() {  // comme Pyodide 0.29 (pyodide-base.mjs, getInstantiateWasmFunc) : son propre fetch
  const reponse = {};
  await WebAssembly.instantiateStreaming(Promise.resolve(reponse), { env: {} });
  return { _api: {}, setStdout() {}, setStderr() {}, loadPackage: async () => {}, unpackArchive() {},
           runPython: () => () => null, pyimport: () => ({}) };
}
"""

HARNAIS_WASM = """
const vm = require("vm"), fs = require("fs");
const [js, index, mode] = process.argv.slice(2);
const compte = globalThis.compte = { compile: 0, module: 0, avertis: 0 };
globalThis.self = globalThis;
globalThis.postMessage = () => {};
globalThis.close = () => {};
WebAssembly.instantiateStreaming = async () => { compte.compile++; return { instance: {}, module: {} }; };
WebAssembly.instantiate = async m => { if (m && m.partage) compte.module++; return {}; };
console.warn = () => { compte.avertis++; };
vm.runInThisContext(fs.readFileSync(js, "utf8"), { filename: js, importModuleDynamically: vm.constants.USE_MAIN_CONTEXT_DEFAULT_LOADER });
onmessage({ data: { prechauffer: { indexURL: index } } });
onmessage({ data: { wasm: mode === "module" ? { partage: true } : null } });
setTimeout(() => console.log(JSON.stringify(compte)), 300);
"""


@pytest.mark.parametrize("mode", ["module", "repli"])
def test_pyodide_instancie_le_module_compile_par_la_page(mode: str, tmp_path: Path) -> None:
    """SmartTeacher [SE-37] (W1713) : chaque Worker compilait pyodide.asm.wasm pour lui seul, code gardé par le
    processus de rendu après sa fin (plancher de la page 0,5 → 1,2 Go en 149 Workers). Le module compilé par la page
    est instancié sans recompilation ; sans module (null), le chemin de Pyodide,
    dit dans la console."""
    if shutil.which("node") is None:
        pytest.skip("node absent")
    (tmp_path / "pyodide.mjs").write_text(FAUX_PYODIDE_WASM, encoding="utf-8")
    (tmp_path / "harnais.cjs").write_text(HARNAIS_WASM, encoding="utf-8")
    sortie = subprocess.run(["node", str(tmp_path / "harnais.cjs"), str(JS), tmp_path.as_uri() + "/", mode],
                            capture_output=True, text=True, timeout=60, check=True).stdout
    compte = json.loads(sortie.strip().splitlines()[-1])
    if mode == "module":
        assert compte == {"compile": 0, "module": 1, "avertis": 0}
    else:
        assert compte == {"compile": 1, "module": 0, "avertis": 1}
