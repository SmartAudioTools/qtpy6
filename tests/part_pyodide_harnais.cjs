// [L-128] Le vrai Pyodide (celui du Worker) sous travailleur.js : un programme qui alloue sans fin lit MemoryError à la part
// de la page (self.qtpy6_part), et l'interpréteur vit encore après. Sans la part : 200 Mo alloués sans MemoryError.
const vm = require("vm"), fs = require("fs"), url = require("url");
const [js, index] = process.argv.slice(2);
globalThis.self = globalThis; globalThis.postMessage = () => {}; globalThis.close = () => {};
vm.runInThisContext(fs.readFileSync(js, "utf8"), { filename: js, importModuleDynamically: vm.constants.USE_MAIN_CONTEXT_DEFAULT_LOADER });
(async () => {
  const { loadPyodide } = await import(index + "pyodide.mjs");
  const py = await loadPyodide({ indexURL: url.fileURLToPath(index) });
  self.qtpy6_part = py._module.HEAPU8.buffer.byteLength + 64 * 1048576;  // 64 Mo de plus que le tas au départ
  const lu = py.runPython(`
try:
    L = [bytearray(1 << 20) for _ in range(200)]
    lu = "sans MemoryError"
except MemoryError as e:
    lu = type(e).__name__
lu`);
  console.log(JSON.stringify({ lu, vivant: py.runPython("sum(range(10))"),
                               depasse: py._module.HEAPU8.buffer.byteLength > self.qtpy6_part }));
})();
