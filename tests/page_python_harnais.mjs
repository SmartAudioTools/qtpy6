// page_python (qtpy6.web) sous le vrai Pyodide : un objet JS de page vu en Python. Arguments : l'URL du dossier de
// Pyodide, le chemin de qtpy6/web/__init__.py. Écrit en JSON la mesure, sur la dernière ligne.
import { readFileSync } from "node:fs";

const [dossier, source] = process.argv.slice(2);
const { loadPyodide } = await import(new URL("pyodide.mjs", dossier).href);
const py = await loadPyodide({ indexURL: new URL(dossier).pathname, stdout: () => {}, stderr: () => {} });
const site = py.runPython("import sysconfig; sysconfig.get_paths()['purelib']");
py.FS.mkdirTree(`${site}/qtpy6/web`);
py.FS.writeFile(`${site}/qtpy6/__init__.py`, "");
py.FS.writeFile(`${site}/qtpy6/web/__init__.py`, readFileSync(source, "utf8"));

class Element { constructor() { this.href = ""; } }
const page = {
  lien: new Element(),
  echeances: "texte",
  vide: null,
  indefini: undefined,
  identites: { texte: "{}", rev: "r1", sous: { n: 3, rien: null } },
  liste: [1, null, "a"],
  octets: new Uint8Array([1, 2, 255]),
  statut: (texte, erreur) => { page.recu = [texte, erreur]; return null; },
  lire: async (chemin) => (chemin === "absent" ? null : { copie: "c", date: 12, octets: new Uint8Array([7]) }),
  rejet: async () => { throw new Error("refus"); },
};
const f = py.runPython(`
from qtpy6.web import page_python
async def f(objet):
    p = page_python(objet)
    r = {}
    r["echeances"] = p.echeances
    r["vide"] = p.vide
    r["indefini"] = p.indefini
    r["absent"] = p.absent
    r["getattr"] = getattr(p, "absent", "defaut")
    r["identites"] = [p.identites.texte, p.identites.rev, p.identites.sous.n, p.identites.sous.rien]
    r["liste"] = p.liste
    r["octets"] = [type(p.octets).__name__, list(p.octets)]
    r["lien"] = type(p.lien).__name__ + ":" + str(p.lien.href == "")
    r["statut"] = p.statut("t", True)
    lu = await p.lire("x")
    r["lire"] = [lu.copie, lu.date, type(lu.octets).__name__, type(lu).__name__]
    r["lire_absent"] = await p.lire("absent")
    try:
        await p.rejet()
        r["rejet"] = "rien"
    except Exception as e:
        r["rejet"] = "refus" in str(e)
    objet.ajoute = "tard"
    r["ajoute"] = p.ajoute
    import json
    return json.dumps(r)
f
`);
const res = JSON.parse(await f.callPromising(page));
res.recu = page.recu;
console.log(JSON.stringify(res));
