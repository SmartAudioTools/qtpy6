// Harnais de test_boite_noire_js.py : la boîte noire de qtpy6web.js sous node, horloges et page simulées. Rejoue les
// scénarios des boîtes noires des élèves (06-09/11/2026) et écrit en JSON les lignes notées par chacun.
const [, , chemin] = process.argv;
let maintenant = 1_000_000, intervalle = null;
const ecoutes = { document: {}, window: {} };
const ecouter = cible => (nom, f) => { (ecoutes[cible][nom] ||= []).push(f); };
const emettre = (cible, nom, e = {}) => (ecoutes[cible][nom] || []).forEach(f => f(e));
const stockage = new Map();
Object.assign(globalThis, {
  location: { pathname: "/page.html", search: "" },
  HTMLCanvasElement: class { getContext() {} },
  localStorage: { getItem: k => stockage.get(k) ?? null, setItem: (k, v) => stockage.set(k, v) },
  document: { visibilityState: "visible", fullscreenElement: null, addEventListener: ecouter("document") },
  window: { addEventListener: ecouter("window") },
  setInterval: f => { intervalle = f; return 1; },
});
Object.defineProperty(globalThis, "performance", { value: { now: () => maintenant, memory: { usedJSHeapSize: 50 * 1048576, jsHeapSizeLimit: 4096 * 1048576 } }, configurable: true });
Date.now = () => maintenant;
const m = await import(chemin);
m.ouvrir_boite_noire();
const avancer = (s, { qt = true, tics = true } = {}) => {  // s secondes ; Qt bat chaque seconde si qt, la page tique si tics
  for (let i = 0; i < s; i++) { maintenant += 1000; if (qt) m.battement_qt(); if (tics) intervalle(); }
};
const montrer = vu => { document.visibilityState = vu ? "visible" : "hidden"; emettre("document", "visibilitychange"); };
const lignes = () => { const b = JSON.parse(stockage.get("qtpy6.boite_noire:/page.html")); return [b.lignes.map(l => l.replace(/^\S+ /, "")), b.fin]; };
const resultat = {};
const scenario = (nom, f) => { const debut = lignes()[0].length; f(); const [l, fin] = lignes(); resultat[nom] = { lignes: l.slice(debut), fin }; };

avancer(5);
// Onglet caché, page figée AVANT le tic suivant (aucun tic ni battement de Qt pendant 300 s), puis montré.
scenario("onglet_cache", () => { montrer(false); avancer(300, { qt: false, tics: false }); montrer(true); avancer(1, { qt: false }); avancer(5); });
// Retour arrière : pagehide, page figée 300 s dans le cache, pageshow persisted.
scenario("cache_navigateur", () => {
  emettre("window", "pagehide"); montrer(false); avancer(300, { qt: false, tics: false });
  montrer(true); emettre("window", "pageshow", { persisted: true }); avancer(1, { qt: false }); avancer(5);
});
// Retour du cache sans aucun visibilitychange (seuls pagehide et pageshow persisted).
scenario("cache_sans_visibilite", () => {
  emettre("window", "pagehide"); avancer(300, { qt: false, tics: false });
  emettre("window", "pageshow", { persisted: true }); avancer(1, { qt: false }); avancer(5);
});
// Un vrai gel, onglet visible : le fil bloqué 10 s (aucun tic, aucun battement), puis la page repart.
scenario("fil_bloque", () => { avancer(10, { qt: false, tics: false }); avancer(5); });
// La boucle de Qt arrêtée seule, la page tique toujours : 10 s sans battement, puis Qt repart.
scenario("qt_arretee", () => { avancer(10, { qt: false }); avancer(2); });
// Un message très long (chemin de sujet, puis la cause) : son début et sa fin restent.
scenario("message_long", () => { m.print("bilan " + "x".repeat(1500) + " : Error: chemin refusé : la cause"); avancer(1); });
// [L-80] : une promesse rejetée nomme le type et la valeur de son rejet (texte, fonction, erreur avec sa pile).
scenario("rejet_texte", () => { emettre("window", "unhandledrejection", { reason: "invalid exception object" }); avancer(1); });
scenario("rejet_fonction", () => { emettre("window", "unhandledrejection", { reason: function lire_fichier() { return 1; } }); avancer(1); });
scenario("rejet_erreur", () => { const e = new TypeError("invalid exception object"); e.stack = "TypeError: invalid exception object\n    at set_exception (_future_helper.py:7)"; emettre("window", "unhandledrejection", { reason: e }); avancer(1); });
// [L-79] : une ligne de l'application est scellée sans attendre le tic (la page meurt souvent avant lui).
scenario("note_application", () => { window.qtpy6BoiteNoire.noter("feuille 1 : soumise"); });
// [L-77] : le tas et la pile C d'un module Emscripten simulé (64 Mo, pile de 5 Mo dont 1 Mo utilisé).
resultat.wasm = m.etat_wasm({ HEAP8: { length: 64 * 1048576 }, _emscripten_stack_get_base: () => 6 * 1048576,
                              _emscripten_stack_get_end: () => 1048576, stackSave: () => 5 * 1048576 });
// Visite suivante (B4) : la boîte laissée par une page morte sans pagehide, relue par un module neuf. Cachée : libérée par
// le navigateur pendant qu'elle était cachée (onglet caché, puis plus rien) ; visible : vraiment tuée (fil bloqué).
const visite_suivante = async (nom, f) => {
  f(); const laissee = stockage.get("qtpy6.boite_noire:/page.html");
  const n = await import(chemin + "?" + nom);
  stockage.set("qtpy6.boite_noire:/page.html", laissee); n.ouvrir_boite_noire();
  const texte = n.boite_noire_precedente();
  resultat[nom] = { precedente: texte.split("\n")[0], texte };
};
await visite_suivante("morte_cachee", () => { montrer(false); avancer(20, { tics: false }); });
await visite_suivante("morte_visible", () => { montrer(true); avancer(3); });
// Figée par le navigateur (Page Lifecycle « freeze »), puis libérée sans autre événement.
await visite_suivante("morte_figee", () => { montrer(true); emettre("document", "freeze"); avancer(5, { tics: false }); });
console.log(JSON.stringify(resultat));
