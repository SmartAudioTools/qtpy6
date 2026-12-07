// Harnais de test_stockage.py ([CAD-7], W1284) : le vrai IDBFS d'Emscripten (site/pyodide-qt) et le vrai
// qtpy6/web/stockage.py sous node, sur un faux indexedDB qui suit l'ordonnancement de la norme : une transaction en
// lecture seule court en même temps que les autres lectures, une transaction en écriture attend celles créées avant elle
// sur la même base et les suivantes l'attendent ; chaque requête répond dans sa propre tâche ; une écriture n'est vue
// qu'à la validation, d'un coup, et chaque validation garde une photographie de la base.
//   node stockage_idbfs_harnais.mjs <pyodide/> <stockage.py> ordre   : journal plus récent que les fichiers ?
//   node stockage_idbfs_harnais.mjs <pyodide/> <stockage.py> recharge : deux montages restaurés après un F5
// Écrit une ligne JSON.
import { readFileSync } from "node:fs";

const [, , dossier, source, cas] = process.argv;
const tache = (f) => setTimeout(f, 0);
const bases = {};  // nom -> { donnees: Map, file: [transactions], photos: [Map] }

function transaction(base, mode) {
  const tx = { mode, error: null, tampon: new Map(), requetes: [], active: false, finie: false, base,
    oncomplete: null, onerror: null, onabort: null };
  const requete = (faire) => {
    const r = { result: undefined, error: null, onsuccess: null, onerror: null };
    tx.requetes.push(() => {
      try { r.result = faire(); } catch (e) { r.error = e; r.onerror?.({ target: r, preventDefault() {} }); return; }
      r.onsuccess?.({ target: r });
    });
    return r;
  };
  const vue = () => { const m = new Map(base.donnees); for (const [k, v] of tx.tampon) v === undefined ? m.delete(k) : m.set(k, v); return m; };
  const store = {
    get: (k) => requete(() => { const v = vue().get(k); return v === undefined ? undefined : structuredClone(v); }),
    put: (v, k) => { if (mode !== "readwrite") throw new Error("ReadOnlyError"); const c = structuredClone(v); return requete(() => { tx.tampon.set(k, c); return k; }); },
    delete: (k) => requete(() => { tx.tampon.set(k, undefined); }),
    index: () => ({ openKeyCursor() {
      let liste = null, i = 0;
      const r = { result: undefined, onsuccess: null };
      const avancer = () => tx.requetes.push(() => {
        liste ??= [...vue()].sort((a, b) => a[1].timestamp - b[1].timestamp);
        r.result = i < liste.length ? { key: liste[i][1].timestamp, primaryKey: liste[i][0], continue() { i++; avancer(); } } : null;
        r.onsuccess?.({ target: r });
      });
      avancer();
      return r;
    } }),
  };
  tx.objectStore = () => store;
  tx.abort = () => { if (tx.finie) return; tx.finie = true; tx.tampon.clear(); tx.requetes = [];
    tx.error ??= new DOMException("abandon", "AbortError"); tache(() => { tx.onabort?.({ target: tx, preventDefault() {} }); planifier(base); }); };
  base.file.push(tx);
  tache(() => planifier(base));
  return tx;
}

function pas(tx) {  // une requête par tâche ; plus rien à faire : validation
  if (tx.finie) return;
  const f = tx.requetes.shift();
  if (f) { f(); tache(() => pas(tx)); return; }
  tx.finie = true;
  const base = tx.base;
  if (tx.mode === "readwrite" && tx.tampon.size) {
    for (const [k, v] of tx.tampon) v === undefined ? base.donnees.delete(k) : base.donnees.set(k, v);
    base.photos.push(new Map(base.donnees));
  }
  tx.oncomplete?.({ target: tx });
  planifier(base);
}

function planifier(base) {  // démarre ce que la norme permet : lectures ensemble, une écriture seule et dans l'ordre
  base.file = base.file.filter((t) => !t.finie);
  for (let i = 0; i < base.file.length; i++) {
    const t = base.file[i];
    if (t.active) continue;
    const avant = base.file.slice(0, i);
    if (t.mode === "readwrite" ? avant.length === 0 : avant.every((a) => a.mode === "readonly")) {
      t.active = true;
      tache(() => pas(t));
    }
  }
}

globalThis.indexedDB = { open(nom) {
  const r = { result: null, onsuccess: null, onerror: null, onupgradeneeded: null };
  tache(() => {
    let neuve = false;
    if (!bases[nom]) { bases[nom] = { donnees: new Map(), file: [], photos: [] }; neuve = true; }
    const base = bases[nom];
    const db = { name: nom, close() {}, transaction: (_, mode) => transaction(base, mode),
      objectStoreNames: { contains: () => !neuve },
      createObjectStore: () => ({ indexNames: { contains: () => false }, createIndex() {} }) };
    r.result = db;
    if (neuve) r.onupgradeneeded?.({ target: { result: db, transaction: { objectStore: db.createObjectStore } } });
    r.onsuccess?.();
  });
  return r;
} };
Object.assign(globalThis, { location: { pathname: "/page.html", search: "" }, window: globalThis,
  localStorage: { getItem: () => null, setItem() {} } });

const { loadPyodide } = await import(new URL("pyodide.mjs", dossier).href);
const QTPY6 = {
  "__init__.py": "",
  "web/__init__.py": "def navigateur():\n    return True\n",
  "web/bloquant.py": `
def _suspendre(brancher):
    import asyncio
    from pyodide.ffi import run_sync
    fut = asyncio.get_event_loop().create_future()
    brancher(lambda valeur=None: fut.done() or fut.set_result(valeur))
    return run_sync(fut)
`,
  "web/stockage.py": readFileSync(source, "utf8"),
};

async function pyodide() {
  const sortie = [];
  const py = await loadPyodide({ indexURL: new URL(dossier).pathname, stdout: (t) => sortie.push(t), stderr: (t) => sortie.push(t) });
  const site = py.runPython("import sysconfig; sysconfig.get_paths()['purelib']");
  for (const [chemin, texte] of Object.entries(QTPY6)) {
    py.FS.mkdirTree(`${site}/qtpy6/${chemin}`.replace(/\/[^/]*$/, ""));
    py.FS.writeFile(`${site}/qtpy6/${chemin}`, texte);
  }
  py.sortie = sortie;
  return py;
}
const executer = async (py, code) => {
  const f = py.runPython(`async def _f():\n${code.split("\n").map((l) => "    " + l).join("\n")}\n_f`);
  return await f.callPromising();
};
const lire = (photo, cle) => { const e = photo.get(cle); return e && e.contents ? new TextDecoder().decode(e.contents) : null; };

const res = {};
if (cas === "ordre") {
  // l'application écrit un fichier d{k} puis le journal qui le décrit (temporaire, fsync, os.replace). La course est
  // provoquée à chaque tour, sans dépendre de l'horloge ni de la charge : tout est copié ; seul le journal change (date
  // posée par os.utime, distincte à chaque tour) ; une copie part (synchroniser, sans attendre) ; DANS LA MÊME TÂCHE,
  // avant que la copie ait lu la base, d{k} puis le journal qui le cite sont écrits ; puis on attend que tout soit
  // copié. L'IDBFS d'origine a pris sa liste au départ (d{k} inchangé, journal changé) et lit les contenus plus tard :
  // il valide le journal neuf avec l'ancien d{k}, à chaque tour. Chaque état validé doit avoir journal[k] <= d{k}.
  const py = await pyodide();
  res.copies = await executer(py, `
import json, os
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
def journal(tour, vus):
    with open(f"{A}/.journal.tmp", "w") as f:
        f.write(json.dumps({"tour": tour, "vus": vus}))
        f.flush()
        os.fsync(f.fileno())
    os.replace(f"{A}/.journal.tmp", f"{A}/journal.json")
vus = {}
for k in range(8):
    with open(f"{A}/d{k}.txt", "w") as f:
        f.write("0")
    vus[k] = 0
journal(0, vus)
stockage.synchroniser(attendre=True)
N = 20
for i in range(1, N + 1):
    k = i % 8
    journal(i, vus)
    os.utime(f"{A}/journal.json", (i, i))  # une date que la base n'a pas : le journal seul a changé
    stockage.synchroniser()  # la copie part ; sa liste, chez Emscripten, est prise ici
    with open(f"{A}/d{k}.txt", "w") as f:
        f.write(str(i))
    vus[k] = i
    journal(i, vus)
    stockage.synchroniser(attendre=True)
return N
`);
  const photos = bases["/home/pyodide/persist/A"].photos;
  res.etats = photos.length;
  res.incoherents = 0;
  for (const p of photos) {
    const j = lire(p, "/home/pyodide/persist/A/journal.json");
    if (!j) continue;
    for (const [k, v] of Object.entries(JSON.parse(j).vus)) {
      const d = Number(lire(p, `/home/pyodide/persist/A/d${k}.txt`));
      if (!(d >= v)) { res.incoherents++; res.exemple ??= { journal: JSON.parse(j), [`d${k}`]: d }; break; }
    }
  }
  const fin = photos.at(-1);
  res.final = lire(fin, "/home/pyodide/persist/A/journal.json") === py.FS.readFile("/home/pyodide/persist/A/journal.json", { encoding: "utf8" });
} else {
  // premier passage : A et B remplis (sous-dossiers compris) puis copiés ; F5 : une page neuve sur la même base, qui
  // remonte A puis B, comme l'application qui en monte deux
  const remplir = `
import os
from qtpy6.web import stockage
for d in ("A", "B"):
    stockage.monter(f"/home/pyodide/persist/{d}")
for d in ("A", "B"):
    for k in range(30):
        os.makedirs(f"/home/pyodide/persist/{d}/sous{k % 3}", exist_ok=True)
        with open(f"/home/pyodide/persist/{d}/r{k}.txt", "w") as f:
            f.write("a" * 100)
        with open(f"/home/pyodide/persist/{d}/sous{k % 3}/s{k}.txt", "w") as f:
            f.write("s" * 100)
stockage.synchroniser(attendre=True)
`;
  await executer(await pyodide(), remplir);
  const avant = Object.fromEntries(Object.entries(bases).map(([n, b]) => [n.split("/").at(-1), b.donnees.size]));
  const py = await pyodide();
  res.montages = JSON.parse(await executer(py, `
import json, os
from qtpy6.web import stockage
r = {}
for d in ("A", "B"):
    try:
        stockage.monter(f"/home/pyodide/persist/{d}")
        r[d] = "ok"
    except OSError as e:
        r[d] = str(e)
return json.dumps(r)
`));
  await new Promise((ok) => setTimeout(ok, 200));  // les copies qui suivent la restauration
  await executer(py, "from qtpy6.web import stockage\nstockage.synchroniser(attendre=True)");
  res.fichiers = Object.fromEntries(["A", "B"].map((d) => [d, py.runPython(
    `import os\nsum(len(f) + len(r) for _, r, f in os.walk("/home/pyodide/persist/${d}"))`)]));
  res.cles = { avant, apres: Object.fromEntries(Object.entries(bases).map(([n, b]) => [n.split("/").at(-1), b.donnees.size])) };
}
console.log(JSON.stringify(res));
process.exit(0);
