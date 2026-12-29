// Harnais de test_noyau_web.py : le plafond du tas (RLIMIT_AS) de travailleur.js sous node. Importe le worker comme
// module (self = globalThis, onmessage ignoré), puis fait grandir une mémoire WebAssembly sous et au-delà du plafond.
const [, , chemin] = process.argv;
globalThis.self = globalThis; globalThis.onmessage = null;  // module strict : onmessage doit exister
await import(chemin);
const m = new WebAssembly.Memory({ initial: 1, maximum: 64 });
const essai = n => { try { m.grow(n); return "ok"; } catch (e) { return e.constructor.name; } };
const sans = essai(1);                    // plafond infini par défaut : 2 pages
self.qtpy6_plafond = 4 * 65536;
const sous = essai(2);                    // 4 pages : au plafond, permis
const au_dela = essai(1);                 // 5 pages : refusé
const taille = m.buffer.byteLength / 65536;
self.qtpy6_plafond = Infinity;
const leve = essai(1);
self.qtpy6_part = 6 * 65536;            // [L-128] la part de la page, plus petite que le plafond : elle borne seule
self.qtpy6_plafond = 64 * 65536;
const part_sous = essai(1);             // 6 pages : à la part, permis
const part_au_dela = essai(1);          // 7 pages : refusé
console.log(JSON.stringify({ sans, sous, au_dela, taille, leve, part_sous, part_au_dela }));
