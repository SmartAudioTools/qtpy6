// Harnais de test_stockage.py ([CAD-7], W1284) : le vrai IDBFS d'Emscripten (site/pyodide-qt) et le vrai
// qtpy6/web/stockage.py sous node, sur un faux indexedDB qui suit l'ordonnancement de la norme : une transaction en
// lecture seule court en même temps que les autres lectures, une transaction en écriture attend celles créées avant elle
// sur la même base et les suivantes l'attendent ; chaque requête répond dans sa propre tâche ; une écriture n'est vue
// qu'à la validation, d'un coup, et chaque validation garde une photographie de la base.
//   node stockage_idbfs_harnais.mjs <pyodide/> <stockage.py> ordre   : journal plus récent que les fichiers ?
//   node stockage_idbfs_harnais.mjs <pyodide/> <stockage.py> recharge : deux montages restaurés après un F5
//   node stockage_idbfs_harnais.mjs <pyodide/> <stockage.py> fermeture : onglet fermé dans la tâche de l'écriture
// Écrit une ligne JSON.
import { readFileSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { serialize, deserialize } from "node:v8";

const [, , dossier, source, cas, cliche] = process.argv;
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
    put: (v, k) => { if (mode !== "readwrite") throw new Error("ReadOnlyError"); if (globalThis.putLeve > 0) { globalThis.putLeve--; throw new Error("DataCloneError"); } const c = structuredClone(v); return requete(() => { tx.tampon.set(k, c); return k; }); },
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
  tx.commit = () => { tx.commise = true; };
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
const ecouteurs = {}, armee = { fois: 0 };  // beforeunload : armé combien de fois
Object.assign(globalThis, {
  addEventListener: (n, f) => { if (n === "beforeunload") armee.fois++; (ecouteurs[n] ??= []).push(f); },
  removeEventListener: (n, f) => { ecouteurs[n] = (ecouteurs[n] ?? []).filter((g) => g !== f); },
  document: { visibilityState: "visible", addEventListener() {} },
  partir: () => {  // onglet fermé : pagehide, puis le processus meurt ; seules les transactions commises (commit())
    for (const f of ecouteurs.pagehide ?? []) f({});  // arrivent à la base, comme dans Chromium
    for (const base of Object.values(bases)) for (const tx of base.file) {
      if (!tx.commise || tx.finie) continue;
      while (tx.requetes.length) tx.requetes.shift()();
      for (const [k, v] of tx.tampon) v === undefined ? base.donnees.delete(k) : base.donnees.set(k, v);
    }
    writeFileSync(cliche, serialize(Object.fromEntries(Object.entries(bases).map(([n, b]) => [n, b.donnees]))));
    process.exit(0);
  } });
const ls = new Map();  // localStorage : synchrone, survit à la page (cliché « __ls__ »)
const localStorage = { getItem: (k) => ls.has(k) ? ls.get(k) : null, setItem: (k, v) => { ls.set(k, String(v)); },
  removeItem: (k) => { ls.delete(k); }, key: (i) => [...ls.keys()][i] ?? null, get length() { return ls.size; } };
// node 26 a son propre localStorage, en accesseur : une simple affectation ne le remplace pas
Object.defineProperty(globalThis, "localStorage", { value: localStorage, writable: true, configurable: true });
Object.assign(globalThis, { location: { pathname: "/page.html", search: "" }, window: globalThis,
  detruire: () => {  // Chromium détruit la page : aucune transaction non finie n'arrive, localStorage reste
    writeFileSync(cliche, serialize({ ...Object.fromEntries(Object.entries(bases).map(([n, b]) => [n, b.donnees])), __ls__: ls }));
    process.exit(0);
  } });
const recharger = (fichier) => {  // page neuve : la base et localStorage du cliché
  for (const [n, donnees] of Object.entries(deserialize(readFileSync(fichier))))
    if (n === "__ls__") for (const [k, v] of donnees) ls.set(k, v);
    else bases[n] = { donnees, file: [], photos: [] };
};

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
  const py = await loadPyodide({ indexURL: new URL(dossier).pathname, stdout: (t) => { sortie.push(t); if (cas === "fermeture-page") console.log(t); }, stderr: (t) => sortie.push(t) });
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
  res.retenue = { armee: armee.fois, restante: (ecouteurs.beforeunload ?? []).length };
  res.final = lire(fin, "/home/pyodide/persist/A/journal.json") === py.FS.readFile("/home/pyodide/persist/A/journal.json", { encoding: "utf8" });
} else if (cas === "put-leve") {
  // le premier put de la copie immédiate puis celui de la copie complète lèvent (DataCloneError, base fermée) : la
  // page ne doit pas rester retenue par beforeunload, et la copie suivante écrit le fichier
  const py = await pyodide();
  res.erreur = await executer(py, `
import js
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
js.globalThis.putLeve = 2
with open(f"{A}/x.txt", "w") as f:
    f.write("après les erreurs")
try:
    stockage.synchroniser(attendre=True)
except Exception as e:
    erreur = str(e)
else:
    erreur = None
stockage.synchroniser(attendre=True)
return erreur
`);
  res.restant = globalThis.putLeve;
  res.retenue = (ecouteurs.beforeunload ?? []).length;
  res.ecrit = lire(new Map(bases["/home/pyodide/persist/A"].donnees), "/home/pyodide/persist/A/x.txt");
} else if (cas === "renommage") {
  // une écriture par fichier temporaire puis os.replace (ce que font QSaveFile et les enregistrements sûrs) : la copie
  // immédiate ne doit pas lever (ENOENT au milieu de FS.rename), et la base doit avoir le fichier final sans le temporaire
  const avertis = [], warn = console.warn;
  console.warn = (...a) => avertis.push(a.map(String).join(" "));
  const py = await pyodide();
  await executer(py, `
import os
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
with open(f"{A}/f.tmp", "w") as f:
    f.write("sûr")
os.replace(f"{A}/f.tmp", f"{A}/f.txt")
`);
  await new Promise((ok) => setTimeout(ok, 200));  // les transactions validées
  console.warn = warn;
  res.avertis = avertis.filter((t) => t.includes("qtpy6.web.stockage"));
  res.immediate = globalThis.qtpy6Stockage?.commises?.["/home/pyodide/persist/A/f.txt"] ?? 0;
  const photo = new Map(bases["/home/pyodide/persist/A"].donnees);
  res.final = lire(photo, "/home/pyodide/persist/A/f.txt");
  res.temporaire = photo.has("/home/pyodide/persist/A/f.tmp");
} else if (cas === "journal") {
  // l'application enregistre au moment où Chromium détruit la page : la transaction (même commise) n'arrive pas ; le
  // journal synchrone de localStorage, rejoué au montage suivant, rend le fichier, puis la copie le retire
  const fichier = `${process.env.TMPDIR ?? "/tmp"}/harnais-${process.pid}.v8`;
  spawnSync(process.execPath, [process.argv[1], dossier, source, "journal-page", fichier], { encoding: "utf8" });
  recharger(fichier);
  res.journal_avant = [...ls.keys()].filter((k) => k.startsWith("qtpy6.journal:"));
  const py2 = await pyodide();
  Object.assign(res, JSON.parse(await executer(py2, `
import json, os
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
lu = lambda n: open(f"{A}/{n}", "rb").read().decode() if os.path.exists(f"{A}/{n}") else None
return json.dumps({"relu": lu("f.txt"), "bin": list(open(f"{A}/d/b.bin", "rb").read()) if os.path.exists(f"{A}/d/b.bin") else None,
                   "ancien": lu("ancien.txt"), "efface": lu("efface.txt"), "tmp": lu("h.tmp"), "h": lu("h.txt")})
`)));
  await new Promise((ok) => setTimeout(ok, 300));  // la copie qui suit le rejeu
  const photo = new Map(bases["/home/pyodide/persist/A"].donnees);
  res.base = lire(photo, "/home/pyodide/persist/A/f.txt");
  res.journal_apres = [...ls.keys()].filter((k) => k.startsWith("qtpy6.journal:"));
} else if (cas === "journal-page") {
  const py = await pyodide();
  await executer(py, `
import js, os
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
with open(f"{A}/ancien.txt", "w") as f:
    f.write("copié")
stockage.synchroniser(attendre=True)
with open(f"{A}/ancien.txt", "w") as f:
    f.write("copié")
os.makedirs(f"{A}/d", exist_ok=True)
with open(f"{A}/d/b.bin", "wb") as f:
    f.write(bytes(range(256)))
with open(f"{A}/efface.txt", "w") as f:
    f.write("effacé ensuite")
os.remove(f"{A}/efface.txt")
with open(f"{A}/h.tmp", "w") as f:
    f.write("renommé")
os.replace(f"{A}/h.tmp", f"{A}/h.txt")
with open(f"{A}/f.txt", "w") as f:
    f.write("écrit pendant la destruction")
js.detruire()
`);
} else if (cas === "fermeture") {
  // l'application écrit un fichier (200 autres déjà copiés) ; la page part dans la même tâche, après la fermeture du
  // fichier : un processus enfant (la page) meurt à pagehide, rien de ce qu'il lancerait ensuite n'a lieu. Une page
  // neuve, ici, remonte le dossier par le montage ordinaire et doit le retrouver, contenu et date.
  const fichier = `${process.env.TMPDIR ?? "/tmp"}/harnais-${process.pid}.v8`;
  const enfant = spawnSync(process.execPath, [process.argv[1], dossier, source, "fermeture-page", fichier], { encoding: "utf8" });
  const r1 = JSON.parse(enfant.stdout.trim().split("\n").at(-1));
  recharger(fichier);
  const py2 = await pyodide();
  Object.assign(res, r1, JSON.parse(await executer(py2, `
import json, os
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
c = open(f"{A}/ferme.txt").read() if os.path.exists(f"{A}/ferme.txt") else None
return json.dumps({"relu": c, "mtime_relu": os.stat(f"{A}/ferme.txt").st_mtime if c else None, "n": len(os.listdir(A))})
`)));
} else if (cas === "fermeture-page") {
  const py = await pyodide();
  await executer(py, `
import js, json, os, time
from qtpy6.web import stockage
A = "/home/pyodide/persist/A"
stockage.monter(A)
for k in range(200):
    with open(f"{A}/r{k}.txt", "w") as f:
        f.write("r" * 1000)
stockage.synchroniser(attendre=True)
with open(f"{A}/r0.txt", "w") as f:  # une copie complète en vol (Chromium : celle d'une écriture précédente)
    f.write("r0 changé")
stockage.synchroniser()
t = time.perf_counter()
with open(f"{A}/ferme.txt", "w") as f:
    f.write("écrit puis onglet fermé")
duree = (time.perf_counter() - t) * 1000
print(json.dumps({"duree_ms": round(duree, 2), "mtime": os.stat(f"{A}/ferme.txt").st_mtime}))
js.partir()
`);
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
