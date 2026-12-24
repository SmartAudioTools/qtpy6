// Harnais de test_rechargement_une_fois.py : UN chargement de page sous node, `preparer` (qtpy6web.js) avec un faux Pyodide
// dont pyodide.asm.js est refusé ou servi, et un sessionStorage gardé dans un fichier d'un chargement à l'autre (comme le
// navigateur le garde à travers location.reload). Avant `preparer`, la page peut appeler recharger_une_fois(cause, marque)
// comme le ferait SmartTeacher ([SE-32]). Écrit en JSON la mesure, sur la dernière ligne.
//   node rechargement_harnais.mjs <qtpy6web.js en file://> <faux Pyodide en file://> <stockage.json> <asm refusé 0|1> [cause marque]
import { readFileSync, writeFileSync, existsSync } from "node:fs";
const [, , chemin, dossier, fichier, refuse, cause, marque] = process.argv;
const memoire = existsSync(fichier) ? JSON.parse(readFileSync(fichier, "utf8")) : {};
let recharge = false;
const sessionStorage = fichier === "-" ? { getItem() { throw new Error("refusé"); }, setItem() { throw new Error("refusé"); } }
  : { getItem: k => memoire[k] ?? null, setItem: (k, v) => { memoire[k] = String(v); writeFileSync(fichier, JSON.stringify(memoire)); } };
Object.assign(globalThis, {
  location: { pathname: "/page.html", search: "", href: "https://hote/page.html", reload: () => { recharge = true; } },
  sessionStorage, asm_refuse: refuse === "1",
  HTMLCanvasElement: class { getContext() {} },
  localStorage: { getItem: () => null, setItem() {} },
  document: { visibilityState: "visible", fullscreenElement: null, addEventListener() {} },
  window: globalThis,
  addEventListener() {},
  fetch: async u => new Response(String(u).endsWith(".br") || String(u).endsWith(".gz") ? null : new Uint8Array(10),
                                 { status: String(u).endsWith(".br") || String(u).endsWith(".gz") ? 404 : 200 }),
});
Object.defineProperty(globalThis, "navigator", { value: { userAgent: "node", maxTouchPoints: 0 }, configurable: true });
const m = await import(chemin);
let mesure;
const avant = cause ? m.rechargerait(cause, marque) : undefined;  // la garde consultée sans rien marquer
if (cause && m.recharger_une_fois(cause, marque)) mesure = { issue: "rechargée", par: cause };
else mesure = await Promise.race([
  m.preparer({}, { indexURL: dossier, boucles: false }).then(() => ({ issue: "prêt" }),
    e => ({ issue: "erreur", nom: e.name, fichier: e.fichier, message: e.message })),
  new Promise(r => setTimeout(() => r({ issue: recharge ? "rechargée" : "bloqué", par: "import" }), 3000)),
]);
mesure.recharge = recharge;
mesure.avant = avant;
console.log(JSON.stringify(mesure));
process.exit(0);
