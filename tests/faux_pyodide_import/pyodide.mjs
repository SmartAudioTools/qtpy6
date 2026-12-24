// Faux Pyodide de rechargement_harnais.mjs : comme le vrai, loadPyodide importe pyodide.asm.js ; le harnais dit
// (globalThis.asm_refuse) si le réseau le refuse, et l'erreur est alors celle de Firefox (« error loading dynamically
// imported module: <url> »). Servi, le faux rend un Pyodide vide.
export async function loadPyodide({ indexURL }) {
  if (globalThis.asm_refuse) throw new TypeError(`error loading dynamically imported module: ${indexURL}pyodide.asm.js`);
  return { servi: true };  // sans _api : `preparer` s'arrête juste après (« on_fatal »), sa garde déjà rendue
}
