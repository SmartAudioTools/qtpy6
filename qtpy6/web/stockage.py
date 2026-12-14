"""Ce que le navigateur offre à l'application pour ses fichiers : ``localStorage`` (du texte, quelques Mio, propre à
l'origine de la page, qui survit au rechargement), un dossier rangé dans IndexedDB (``monter`` : des fichiers ordinaires,
binaires compris, sans autre limite que le quota de l'origine, que le navigateur recopie seul après chaque écriture) et le
téléchargement (le seul chemin vers le disque de l'utilisateur). Chaque fonction importe ``js`` à l'appel : le module
s'importe en natif, où rien ici n'a de sens. Une application n'a rien à importer d'ici pour ses fichiers :
``application(persistant=chemin)`` monte son dossier, et ``QFileDialog`` ouvre, télécharge."""

import hashlib
import json
import os
from pathlib import Path

_synchro = {"etat": None, "attente": []}  # etat : None, "en cours" ou "encore" (une écriture est venue pendant la copie)
_montes: set[str] = set()  # les dossiers montés par monter, dans IndexedDB ou sur le disque
_natifs: set[str] = set()  # ceux d'entre eux qui sont un dossier du disque autorisé par l'utilisateur (``disque``)
# Ce qui commence la ligne d'un refus dans la boîte noire (``_noter_refus``) : l'application qui envoie ses boîtes noires
# le cherche pour envoyer aussi celle d'une visite au stockage refusé, sans gel ([L-76] SmartTeacher, W1163).
SIGNE_DE_REFUS = "stockage refusé"
# Au-delà, ``monter`` avertit dans la console (une détection, pas une limite) : voir ``_mesurer``.
SEUIL_PERSISTANT = 100 * 2**20


def lire(cle):
    """Le texte rangé sous ``cle``, ou None (le ``null`` de JavaScript arrive en ``jsnull`` sous Pyodide, pas en None)."""
    if not _web():
        return _lire_fichier("local", cle)
    import js  # noqa: PLC0415

    texte = js.localStorage.getItem(cle)
    return texte if isinstance(texte, str) else None


def ecrire(cle, texte):
    """Range ``texte`` sous ``cle`` ; False si le navigateur refuse (stockage plein ou interdit : l'application continue).
    Le refus va dans la boîte noire avec ce qui le fait comprendre : l'erreur du navigateur (QuotaExceededError : plein ;
    SecurityError : interdit, navigation privée ou cookies refusés), la taille refusée, et ce que le stockage de la page
    tient déjà ([L-76] SmartTeacher : « copie non rangée » sans motif)."""
    if not _web():
        return _ecrire_fichier("local", cle, texte)
    import js  # noqa: PLC0415

    try:
        js.localStorage.setItem(cle, texte)
    except Exception as erreur:  # noqa: BLE001 - QuotaExceededError, SecurityError : l'application continue
        try:
            _noter_refus(cle, texte, erreur)
        except Exception:  # noqa: BLE001, S110 - noter le refus ne doit jamais changer ce que rend ecrire
            pass
        return False
    return True


def _noter_refus(cle: str, texte: str, erreur: BaseException) -> None:
    import js  # noqa: PLC0415

    from qtpy6 import boite_noire  # noqa: PLC0415

    try:
        n = js.localStorage.length
        tenu = sum(len(js.localStorage.key(i) or "") + len(js.localStorage.getItem(js.localStorage.key(i)) or "")
                   for i in range(n))
        occupe = f"{n} clés, {tenu} caractères"
    except Exception as e:  # noqa: BLE001 - stockage interdit : même le lire lève
        occupe = f"illisible ({e})"
    boite_noire.noter(f"{SIGNE_DE_REFUS} pour « {cle[:120]} » ({len(texte)} caractères) : {erreur} ; "
                      f"déjà tenu : {occupe}")


def effacer(cle):
    if not _web():
        _chemin("local", cle).unlink(missing_ok=True)
        return
    import js  # noqa: PLC0415

    js.localStorage.removeItem(cle)


def cles() -> list[str]:
    """Les clés de ``localStorage`` (celles de toute l'origine de la page) ; [] si le stockage est interdit."""
    if not _web():
        return _cles_fichiers("local")
    try:
        import js  # noqa: PLC0415

        return [str(js.localStorage.key(i)) for i in range(js.localStorage.length)]
    except Exception:  # noqa: BLE001 - SecurityError : stockage interdit ; hors navigateur, pas de ``js``
        return []


# Le magasin durable : des textes sous des clés, comme ``localStorage``, mais dans IndexedDB (base ``qtpy6-valeurs``),
# sans les 5 M caractères par origine de ``localStorage`` ([L-76] SmartTeacher : une copie « Réviser » de 2,2 M
# caractères, refusée au 2e essai). Une clé par écriture (``put``) : deux onglets de la même origine ne s'effacent rien,
# au contraire d'un dossier IDBFS (``monter``), dont chaque recopie remplace la base par le dossier de SON onglet.
# Asynchrone : ``ecrire_durable`` rend la main tout de suite, ``lire_durable`` s'attend (coroutine).
_DURABLE_JS = r"""
(() => {
  let base = null;
  const ouvrir = () => base ??= new Promise((ok, ko) => {
    const r = indexedDB.open("qtpy6-valeurs", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("valeurs");
    r.onsuccess = () => {  // fermée par le navigateur (données du site effacées, autre version) : rouverte au besoin
      r.result.onclose = r.result.onversionchange = () => { r.result.close(); base = null; };
      ok(r.result);
    };
    r.onerror = () => ko(r.error);
  }).catch((e) => { base = null; throw e; });
  const requete = (mode, faire) => ouvrir().then((b) => new Promise((ok, ko) => {
    let t;
    try { t = b.transaction("valeurs", mode, { durability: "strict" }); } catch (e) { base = null; throw e; }
    const r = faire(t.objectStore("valeurs"));
    t.oncomplete = () => ok(r.result);
    // jamais ko(t.error) : null quand le navigateur interrompt la transaction (page quittée) et dans onerror, où
    // l'erreur est celle de la requête, pas encore posée sur la transaction ; un rejet par null, c'est [L-80] de SmartTeacher
    t.onerror = t.onabort = (e) => ko(e.target.error ?? new DOMException("transaction IndexedDB interrompue", "AbortError"));
  }));
  return {
    lire: (cle) => requete("readonly", (s) => s.get(cle)),
    // relue après l'écriture validée : vrai si la base tient exactement ce texte (pas d'écriture plus récente entre-temps)
    // sans IndexedDB (refusé, mode privé de certains navigateurs) : levée tout de suite, ``ecrire_durable`` rend False
    ecrire: (cle, texte) => { if (!globalThis.indexedDB) throw new Error("IndexedDB absent"); return requete("readwrite", (s) => s.put(texte, cle))
      .then(() => requete("readonly", (s) => s.get(cle))).then((relu) => relu === texte); },
  };
})()
"""
_durable: list = []  # [l'objet de _DURABLE_JS], créé au premier usage


def _magasin():
    if not _durable:
        from pyodide.code import run_js  # noqa: PLC0415

        _durable.append(run_js(_DURABLE_JS))
    return _durable[0]


def ecrire_durable(cle: str, texte: str, apres=None) -> bool:
    """Range ``texte`` sous ``cle`` dans IndexedDB, sans attendre. ``apres`` : appelé sans argument quand l'écriture est
    validée (``durability: "strict"`` : sur le disque) et que la base, relue, tient exactement ``texte`` ; jamais sur un
    refus, ni quand une écriture plus récente de la même clé est passée entre-temps (la sienne l'appellera). Un refus va
    dans la boîte noire (``SIGNE_DE_REFUS``, avec l'erreur du navigateur). False si IndexedDB manque dès l'appel."""
    if not _web():
        if not _ecrire_fichier("durable", cle, texte, sur_disque=True):
            return False
        if apres is not None and _lire_fichier("durable", cle) == texte:
            from qtpy6.QtCore import QTimer  # noqa: PLC0415

            QTimer.singleShot(0, apres)  # comme IndexedDB : jamais pendant l'appel
        return True
    from pyodide.ffi import create_once_callable  # noqa: PLC0415

    def fini(identique):
        if identique and apres is not None:
            apres()

    try:
        promesse = _magasin().ecrire(cle, texte)
    except Exception as erreur:  # noqa: BLE001 - pas d'IndexedDB (navigation privée de certains navigateurs)
        _noter_durable(cle, texte, erreur)
        return False
    promesse.then(create_once_callable(fini), create_once_callable(lambda e=None: _noter_durable(cle, texte, e)))
    return True


async def lire_durable(cle: str) -> str | None:
    """Le texte rangé sous ``cle`` par ``ecrire_durable``, ou None (absent, ou IndexedDB refusé : noté)."""
    if not _web():
        return _lire_fichier("durable", cle)
    try:
        texte = await _magasin().lire(cle)
    except Exception as erreur:  # noqa: BLE001
        _noter_durable(cle, "", erreur)
        return None
    return texte if isinstance(texte, str) else None


def _noter_durable(cle: str, texte: str, erreur) -> None:
    from qtpy6 import boite_noire  # noqa: PLC0415

    try:
        boite_noire.noter(f"{SIGNE_DE_REFUS} (IndexedDB) pour « {cle[:120]} » ({len(texte)} caractères) : {erreur}")
    except Exception:  # noqa: BLE001, S110 - noter ne doit jamais faire échouer l'écriture
        pass


def telecharger(nom, contenu, mime="application/octet-stream", lien=None):
    """Offre ``contenu`` (str ou bytes) au téléchargement sous le nom ``nom``. Sans ``lien``, le téléchargement part tout
    de suite ; avec un élément ``<a>`` de la page, celui-ci reçoit le fichier (href, download) et devient visible : c'est
    l'utilisateur qui clique, autant de fois qu'il veut, et un fichier suivant remplace le précédent."""
    import js  # noqa: PLC0415
    from pyodide.ffi import to_js  # noqa: PLC0415

    octets = contenu.encode("utf-8") if isinstance(contenu, str) else bytes(contenu)
    blob = js.Blob.new(to_js([to_js(octets)]), type=mime)
    a = js.document.createElement("a") if lien is None else lien
    if a.href and a.href.startswith("blob:"):
        js.URL.revokeObjectURL(a.href)
    a.href = js.URL.createObjectURL(blob)
    a.download = nom
    if lien is None:
        a.click()
    else:
        lien.hidden = False


def monter(dossier: str | os.PathLike[str], disque: bool = False) -> None:
    """Range le dossier ``dossier`` dans IndexedDB (IDBFS d'Emscripten) et y remet ce qu'une visite précédente y avait
    laissé : l'application continue d'y lire et d'y écrire des fichiers ordinaires, et le navigateur les recopie seul
    dans IndexedDB après chaque écriture (``autoPersist`` d'Emscripten : à la fermeture d'un fichier écrit, à une
    création, une suppression, un renommage ; la copie part dans la tâche même de l'écriture, une transaction validée
    aussitôt, si bien qu'un onglet fermé juste après ne la perd pas ; une dernière part à ``pagehide`` et quand la page
    se cache ; tant qu'une copie est en vol, et seulement alors, ``beforeunload`` retient la page). ``synchroniser(attendre=True)`` reste là pour qui doit être sûr
    que tout est copié. Le dossier doit être vide ou absent (le montage cache ce qu'il contenait : les
    fichiers livrés avec l'application vont ailleurs, et l'application les recopie au premier lancement). Demande aussi
    au navigateur de ne pas effacer ce stockage quand la place manque (``navigator.storage.persist``, que Firefox
    soumet à l'utilisateur). Suspend jusqu'à la fin de la restauration : à appeler d'une entrée suspendable (le script
    lancé par ``lancer``, un slot) ; ``OSError`` si IndexedDB refuse (navigation privée de certains navigateurs).
    C'est ce que ``application(persistant=chemin)`` fait pour l'application.

    Avec ``disque`` et un navigateur qui sait ouvrir un dossier du disque (File System Access : Chrome, Edge), le dossier
    peut être, au choix de l'utilisateur, un dossier RÉEL de son disque, lisible par tout autre programme : la page lui
    propose « Choisir un dossier sur le disque » ou « Garder dans le navigateur » au premier lancement, puis retrouve le
    dossier choisi aux lancements suivants (sa poignée est gardée dans IndexedDB, base ``qtpy6``) ; Chrome oubliant
    l'autorisation à sa fermeture, un bouton « Réautoriser le dossier » la redemande d'un clic (mesuré au jalon 5 bis).
    Chaque écriture y est recopiée sur le disque, regroupée : une recopie 200 ms après la dernière (``_ecrit``). Refus,
    Échap, navigateur sans cette API (Firefox) : IndexedDB comme ci-dessus, sans rien demander."""
    import js  # noqa: PLC0415
    import pyodide_js  # noqa: PLC0415
    from pyodide.ffi import create_once_callable  # noqa: PLC0415

    from . import bloquant  # noqa: PLC0415

    fs = pyodide_js.FS
    if disque and getattr(js.window, "showDirectoryPicker", None) and _monter_sur_disque(str(dossier)):
        _mesurer(str(dossier))
        return
    os.makedirs(dossier, exist_ok=True)
    idbfs = _idbfs()
    options = js.Object.new()
    options.autoPersist = True
    fs.mount(fs.filesystems.IDBFS, options, str(dossier))
    _montes.add(str(dossier))
    if getattr(js.navigator, "storage", None) and getattr(js.navigator.storage, "persist", None):
        js.navigator.storage.persist()
    erreur = bloquant._suspendre(lambda resoudre: idbfs.restaurer(str(dossier), create_once_callable(
        lambda e=None: resoudre(e))))
    if erreur:
        raise OSError(f"IndexedDB : {erreur}")
    _mesurer(str(dossier))


# L'IDBFS d'Emscripten, corrigé à deux endroits ([CAD-7], W1284, prouvé par trace dans Firefox) :
#  - sa copie vers IndexedDB prend la liste des fichiers et leurs dates (getLocalSet), attend la lecture de la base, puis
#    seulement lit les contenus : un fichier réécrit entre-temps, absent de la liste, garde son ancien contenu, à côté
#    d'un journal lu dans son état neuf (journal plus récent que les fichiers qu'il décrit, validé, F5 ou non). Ici, la
#    base est lue d'abord, puis liste, contenus, mises et effacements se font dans la même tâche JS, une seule
#    transaction, annulée à la première erreur : chaque copie validée est l'état du dossier à un instant.
#  - toutes ses opérations d'un montage passent par une file : une copie lancée par autoPersist pendant la restauration
#    (chaque fichier remis en lance une) prenait une liste partielle et effaçait de la base ce qui n'était pas encore
#    remis ; et FS.syncfs(true), appelé pour le montage suivant, restaurait de nouveau TOUS les montages, lisait des clés
#    que cette copie effaçait (« entry is undefined »). Ici chaque montage restaure le sien seul (``restaurer``), et rien
#    ne se copie avant la fin de sa restauration. ``FS.syncfs(false)`` de ``synchroniser`` passe par la même file.
# Une date égale à l'instant de la copie précédente est recopiée : une écriture dans la même milliseconde, après elle,
# n'aurait pas changé la date.
_IDBFS_JS = r"""
(FS) => {
  const I = FS.filesystems.IDBFS;
  if (I.qtpy6) return I.qtpy6;
  const restaurerTout = I.syncfs;  // getLocalSet, getRemoteSet, reconcile : sûr dans la file, sur un dossier neuf
  // Copies en vol, toutes bases : la page n'est retenue (beforeunload) que pendant l'une d'elles, jamais une fois tout écrit.
  let vol = 0;
  const retenir = (e) => { e.preventDefault(); e.returnValue = ""; };
  const enVol = (n) => {
    vol += n;
    if (n > 0 && vol === 1) addEventListener("beforeunload", retenir);
    if (vol === 0) removeEventListener("beforeunload", retenir);
  };
  // Journal de la dernière écriture de chaque fichier, dans localStorage : synchrone, il survit à une page que Chromium
  // détruit avant que la transaction arrive à la base, même commise. Noté dans la tâche de la copie, retiré quand elle est
  // validée, rejoué au montage suivant si le fichier restauré est plus ancien. Plafonné sous les ~5 M caractères de
  // l'origine, partagés avec stockage.lire/ecrire : au-delà, un fichier n'est pas noté (la copie reste son seul chemin).
  const JOURNAL = "qtpy6.journal:", PLAFOND = 1 << 20;
  let tenu = null;  // caractères du journal dans localStorage, comptés une fois
  const notes = new Set();  // chemins notés par cette page et pas encore retirés
  const journalTenu = () => {
    if (tenu === null) {
      tenu = 0;
      for (let i = 0; i < localStorage.length; i++) {
        const c = localStorage.key(i);
        if (c.startsWith(JOURNAL)) tenu += c.length + localStorage.getItem(c).length;
      }
    }
    return tenu;
  };
  const oublier = (k, t) => {  // la copie de la version t (ou l'effacement : t null) est dans la base
    const c = JOURNAL + k;
    try {
      const v = localStorage.getItem(c);
      if (v === null || (t !== null && +v.slice(0, v.indexOf("|")) > t)) return;
      localStorage.removeItem(c);
      notes.delete(k);
      if (tenu !== null) tenu -= c.length + v.length;
    } catch (e) {}
  };
  // Dans la tâche de la copie : un fichier noté qui n'existe plus (effacé, renommé) perd sa note tout de suite, qu'il
  // soit dans la base ou non ; à la validation, une note plus récente (réécrit depuis) ne serait plus distinguable.
  const purger = (mount, local) => {
    for (const k of [...notes]) if (k.startsWith(mount.mountpoint + "/") && !local.entries[k]) oublier(k, null);
  };
  const noter = (k, entree) => {
    if (!entree.contents) return;  // un dossier : recréé au rejeu
    const c = JOURNAL + k;
    try {
      const x = entree.contents, o = new Uint8Array(x.buffer, x.byteOffset, x.byteLength);  // MEMFS peut rendre un Int8Array
      const ancien = localStorage.getItem(c), avant = ancien === null ? 0 : c.length + ancien.length;
      // taille connue avant l'encodage : un gros fichier n'est pas encodé pour rien ; l'ancienne version ne revient pas
      if (journalTenu() - avant + c.length + 40 + Math.ceil(o.length / 3) * 4 > PLAFOND) return oublier(k, null);
      let s = "";
      for (let i = 0; i < o.length; i += 0x8000) s += String.fromCharCode.apply(null, o.subarray(i, i + 0x8000));
      const v = entree.timestamp.getTime() + "|" + entree.mode + "|" + btoa(s);
      localStorage.setItem(c, v);
      notes.add(k);
      tenu += c.length + v.length - avant;
    } catch (e) { oublier(k, null); }  // stockage interdit ou plein
  };
  const rejouer = (mount) => {  // après la restauration : les versions notées plus récentes que le fichier restauré
    const cles = [];
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const c = localStorage.key(i);
        if (c.startsWith(JOURNAL + mount.mountpoint + "/")) cles.push(c);
      }
    } catch (e) { return; }
    for (const c of cles) {
      const v = localStorage.getItem(c), k = c.slice(JOURNAL.length);
      const i = v.indexOf("|"), j = v.indexOf("|", i + 1), t = +v.slice(0, i);
      let actuel = -1;
      try { actuel = new Date(FS.stat(k).mtime).getTime(); } catch (e) {}
      if (actuel >= t) { oublier(k, t); continue; }  // la base avait cette version ou une plus récente
      try {
        FS.mkdirTree(k.slice(0, k.lastIndexOf("/")));
        const s = atob(v.slice(j + 1)), o = new Uint8Array(s.length);
        for (let n = 0; n < s.length; n++) o[n] = s.charCodeAt(n);
        FS.writeFile(k, o);
        FS.chmod(k, +v.slice(i + 1, j));
        FS.utime(k, t, t);
        notes.add(k);
      } catch (e) { console.warn("qtpy6.web.stockage : journal non rejoué", k, e); }
    }
  };
  const enfiler = (mount, travail) => {
    const file = (mount.qtpy6File ??= []);
    const suivant = () => { if (file.length) file[0](() => { file.shift(); suivant(); }); };
    file.push(travail);
    if (file.length === 1) suivant();
  };
  const copier = (mount, fini) => I.getRemoteSet(mount, (err, remote) => {
    if (err) return fini(err);
    let tx = null;
    try {
      let local = null;
      I.getLocalSet(mount, (e, l) => { if (e) throw e; local = l; });  // synchrone, comme loadLocalEntry
      purger(mount, local);
      const avant = mount.qtpy6Instant ?? 0;
      mount.qtpy6Instant = Date.now();
      const mises = [], effaces = Object.keys(remote.entries).filter((k) => !local.entries[k]);
      for (const [k, e] of Object.entries(local.entries)) {
        const r = remote.entries[k], t = e.timestamp.getTime();
        if (!r || r.timestamp.getTime() !== t || t >= avant)
          I.loadLocalEntry(k, (e2, entree) => { if (e2) throw e2; mises.push([k, entree]); });
      }
      const cles = new Set(Object.keys(local.entries));
      if (!mises.length && !effaces.length) { mount.qtpy6Cles = cles; return fini(null); }
      tx = remote.db.transaction([I.DB_STORE_NAME], "readwrite");
      const store = tx.objectStore(I.DB_STORE_NAME);
      tx.onerror = (e) => e.preventDefault();  // l'annulation suit, onabort la dit
      tx.onabort = () => { enVol(-1); fini(tx.error || new Error("copie IndexedDB annulée")); };
      tx.oncomplete = () => { enVol(-1); mount.qtpy6Cles = cles; valider(mises); fini(null); };
      for (const [k, entree] of mises) { noter(k, entree); store.put(entree, k); }  // clonées ici même : l'état de cet instant
      for (const k of effaces) store.delete(k);
      enVol(+1);  // après les put : un put qui lève (catch ci-dessous) ne laisse pas beforeunload armé
    } catch (e) {
      if (tx) { tx.onabort = null; tx.oncomplete = null; try { tx.abort(); } catch (x) {} }
      return fini(e);
    }
  });
  const valider = (mises) => { for (const [k, entree] of mises) oublier(k, entree.timestamp.getTime()); };
  const copierSeul = (mount, populate, cb) => copier(mount, cb);
  const restaurer = (mount, populate, cb) => restaurerTout(mount, true, (err) => {
    mount.qtpy6Instant = Date.now();
    if (!err) rejouer(mount);  // ses écritures passent par la copie complète qui suit (qtpy6Cles encore vide)
    if (!err) I.getLocalSet(mount, (e, l) => { if (!e) mount.qtpy6Cles = new Set(Object.keys(l.entries)); });
    cb(err);
  });
  // La copie dans la tâche même de l'écriture : la base est ouverte, ses clés connues (restauration ou copie complète
  // finie) ; liste, contenus (loadLocalEntry : l'enregistrement qu'IDBFS relit, date comprise), mises et effacements
  // dans une transaction créée tout de suite et validée (commit) : rien n'attend un tour de boucle, un onglet fermé
  // aussitôt ne la perd plus (Chromium abandonnait la copie différée, [CAD-7] W1357). Une annulation rend la main à la
  // copie complète, qui relit la base.
  const immediate = (mount) => {
    const db = I.dbs[mount.mountpoint], cles = mount.qtpy6Cles;
    if (!db || !cles) return false;
    let local = null;
    I.getLocalSet(mount, (e, l) => { if (e) throw e; local = l; });
    purger(mount, local);
    const avant = mount.qtpy6Instant ?? 0, mises = [];
    for (const [k, e] of Object.entries(local.entries))
      if (!cles.has(k) || e.timestamp.getTime() >= avant)
        I.loadLocalEntry(k, (e2, entree) => { if (e2) throw e2; mises.push([k, entree]); });
    const effaces = [...cles].filter((k) => !local.entries[k]);
    mount.qtpy6Instant = Date.now();
    if (!mises.length && !effaces.length) return true;
    const tx = db.transaction([I.DB_STORE_NAME], "readwrite"), store = tx.objectStore(I.DB_STORE_NAME);
    mount.qtpy6Cles = new Set(Object.keys(local.entries));
    enVol(+1);
    tx.onerror = (e) => e.preventDefault();
    tx.onabort = () => {
      enVol(-1);
      console.warn("qtpy6.web.stockage : copie IndexedDB annulée", tx.error);
      mount.qtpy6Cles = null;           // la copie complète relira la base
      differee(mount);
    };
    tx.oncomplete = () => {
      enVol(-1);
      // signal observable (tests, sondes) : chemin -> nombre de copies immédiates validées qui l'ont écrit
      valider(mises);
      const s = (globalThis.qtpy6Stockage ??= { commises: {} });
      for (const [k] of mises) s.commises[k] = (s.commises[k] ?? 0) + 1;
    };
    try {
      for (const [k, entree] of mises) { noter(k, entree); store.put(entree, k); }
      for (const k of effaces) store.delete(k);
    } catch (e) { tx.abort(); throw e; }  // onabort : beforeunload retiré, copie complète
    if (tx.commit) tx.commit();
    return true;
  };
  const differee = (mount) => {  // la copie complète : une prévue à la fois, prise à son départ
    if (mount.qtpy6Prevue) return;
    mount.qtpy6Prevue = true;
    setTimeout(() => enfiler(mount, (libre) => {
      mount.qtpy6Prevue = false;
      copier(mount, (err) => { if (err) console.warn("qtpy6.web.stockage : copie IndexedDB refusée", err); libre(); });
    }), 0);
  };
  const montes = new Set();
  I.syncfs = (mount, populate, cb) => enfiler(mount, (libre) =>
    (populate ? restaurer : copierSeul)(mount, populate, (err) => { libre(); cb(err); }));
  // IDBFS appelle queuePersist depuis node_ops.rename, AVANT que FS.rename ait remis le nœud dans sa table des noms : la
  // copie immédiate y relisait le nouveau nom et levait ENOENT (errno 44). Elle part donc à la fin de FS.rename, dans
  // la même tâche ([CAD-7], W1503).
  let renommage = 0;
  const apresRenommage = new Set(), renommer = FS.rename;
  FS.rename = (...args) => {
    renommage++;
    try { return renommer(...args); } finally {
      if (--renommage === 0) {
        const attente = [...apresRenommage];
        apresRenommage.clear();
        for (const m of attente) I.queuePersist(m);
      }
    }
  };
  I.queuePersist = (mount) => {  // autoPersist : tout de suite si possible, sinon la copie complète
    montes.add(mount);
    if (renommage) { apresRenommage.add(mount); return; }
    // une copie en vol a pris sa liste et ses contenus avant cette écriture : la copie immédiate ne l'attend pas (la page
    // peut partir avant elle), et une copie complète la suit quand même
    const enVolSurCeMontage = !!(mount.qtpy6File && mount.qtpy6File.length);
    let fait = false;
    try { fait = immediate(mount); } catch (e) { console.warn("qtpy6.web.stockage : copie immédiate impossible", e); }
    if (!fait || enVolSurCeMontage) differee(mount);
  };
  // Page quittée ou cachée (mobile : beforeunload n'y part pas) : une dernière copie, dans la tâche même.
  const partir = () => { for (const m of montes) I.queuePersist(m); };
  addEventListener("pagehide", partir);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") partir(); });
  I.qtpy6 = { restaurer: (chemin, cb) => I.syncfs(FS.lookupPath(chemin).node.mount, true, (err) => cb(err ? String(err) : null)) };
  return I.qtpy6;
}
"""
_idbfs_js: list = []  # [l'objet de _IDBFS_JS], une fois IDBFS corrigé


def _idbfs():
    if not _idbfs_js:
        import pyodide_js  # noqa: PLC0415
        from pyodide.code import run_js  # noqa: PLC0415

        _idbfs_js.append(run_js(_IDBFS_JS)(pyodide_js.FS))
    return _idbfs_js[0]


def _mesurer(dossier: str) -> None:
    """Dit dans la console la taille de ce que le montage vient de remettre dans ``dossier`` : IDBFS (comme le dossier du
    disque) le relit EN ENTIER, à chaque visite, dans la mémoire de la page, et chaque copie vers IndexedDB repasse sur
    tous ses fichiers ; un cache ou un journal qui y grossit sans fin finit en ouverture lente, puis en onglet tué faute
    de mémoire. Au-delà de ``SEUIL_PERSISTANT``, un avertissement : la page ne fait rien d'autre, c'est à l'application
    de ranger."""
    octets = fichiers = 0
    for racine, _, noms in os.walk(dossier):
        for nom in noms:
            try:
                octets += os.lstat(os.path.join(racine, nom)).st_size
            except OSError:
                continue
            fichiers += 1
    taille = f"{octets / 2**20:.1f}".replace(".", ",")
    print(f"qtpy6.web.stockage : dossier persistant {dossier} : {fichiers} fichiers, {taille} Mio", flush=True)
    if octets > SEUIL_PERSISTANT:
        print(f"qtpy6.web.stockage : attention, {dossier} dépasse {SEUIL_PERSISTANT // 2**20} Mio : il est relu en entier "
              "en mémoire à chaque ouverture (ouverture lente, mémoire de l'onglet) ; ranger ou alléger ce qui s'y "
              "accumule", flush=True)


# Le choix du dossier, côté page : une fonction asynchrone qui rend la poignée du dossier autorisé, ou null pour rester
# dans IndexedDB. Les boutons sont des éléments HTML par-dessus le canevas de Qt : showDirectoryPicker et
# requestPermission exigent un geste réel de l'utilisateur dans la page. Un « Garder dans le navigateur » est mémorisé
# (localStorage) : la question ne revient pas à chaque lancement.
_DISQUE_JS = r"""
async (chemin) => {
  const cle = "qtpy6.disque:" + chemin;
  const bd = () => new Promise((ok, ko) => {
    const r = indexedDB.open("qtpy6", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("dossiers");
    r.onsuccess = () => ok(r.result); r.onerror = () => ko(r.error);
  });
  const requete = async (mode, faire) => { const b = await bd(); return new Promise((ok, ko) => {
    const r = faire(b.transaction("dossiers", mode).objectStore("dossiers"));
    r.onsuccess = () => ok(r.result); r.onerror = () => ko(r.error); }); };
  const choix = (texte, boutons) => new Promise((ok) => {
    const voile = document.createElement("div");
    voile.style.cssText = "position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;" +
      "justify-content:center;background:rgba(0,0,0,.35);font:15px sans-serif";
    const boite = document.createElement("div");
    boite.style.cssText = "background:#fff;color:#000;padding:20px;border-radius:8px;max-width:440px;text-align:center";
    const p = document.createElement("p"); p.textContent = texte; boite.append(p);
    for (const [libelle, valeur] of boutons) {
      const b = document.createElement("button"); b.textContent = libelle; b.dataset.qtpy6Disque = valeur;
      b.style.cssText = "margin:6px;padding:8px 14px;font:inherit;cursor:pointer";
      b.onclick = () => { voile.remove(); ok(valeur); }; boite.append(b);
    }
    voile.append(boite); document.body.append(voile);
  });
  let h = null;
  try { h = await requete("readonly", (s) => s.get(chemin)); } catch (e) { h = null; }
  let c;
  if (h) {
    if (await h.queryPermission({ mode: "readwrite" }) === "granted") return h;
    c = await choix(`Vos fichiers sont dans le dossier « ${h.name} » de votre disque.`,
      [["Réautoriser le dossier", "reautoriser"], ["Choisir un autre dossier", "choisir"],
       ["Garder dans le navigateur", "navigateur"]]);
    if (c === "reautoriser") {
      try { if (await h.requestPermission({ mode: "readwrite" }) === "granted") return h; } catch (e) {}
      return null;
    }
  } else {
    try { if (localStorage.getItem(cle) === "navigateur") return null; } catch (e) {}
    c = await choix("Où ranger vos fichiers ?",
      [["Choisir un dossier sur le disque", "choisir"], ["Garder dans le navigateur", "navigateur"]]);
  }
  if (c === "navigateur") {
    try { localStorage.setItem(cle, "navigateur"); } catch (e) {}
    try { await requete("readwrite", (s) => s.delete(chemin)); } catch (e) {}
    return null;
  }
  try { h = await showDirectoryPicker({ mode: "readwrite", id: "qtpy6" }); } catch (e) { return null; }
  try { await requete("readwrite", (s) => s.put(h, chemin)); } catch (e) {}
  try { localStorage.removeItem(cle); } catch (e) {}
  return h;
}
"""

# Après chaque écriture sous un dossier du disque : une recopie, différée de 200 ms après la DERNIÈRE écriture (un
# programme qui écrit cent fichiers ne paie qu'une recopie de 30 à 70 ms, pas cent). Les fonctions de FS d'Emscripten
# sont enveloppées : les appels système de Python passent par elles (fd_close → FS.close, unlink, rename…).
_ENVELOPPE_JS = r"""
(FS, natifs, recopier) => {  // natifs : un tableau JS que Python complète à chaque montage
  let minuterie = null;
  const sous = (p) => typeof p === "string" && natifs.some((d) => p === d || p.startsWith(d + "/"));
  const prevenir = () => { clearTimeout(minuterie); minuterie = setTimeout(recopier, 200); };
  for (const nom of ["close", "unlink", "rename", "mkdir", "rmdir", "symlink"]) {
    const avant = FS[nom];
    FS[nom] = function (...a) {
      const r = avant.apply(this, a);
      if (nom === "close" ? (a[0] && (a[0].flags & 3) && sous(a[0].path)) : a.some(sous)) prevenir();
      return r;
    };
  }
}
"""
_enveloppe: list = []  # [tableau JS des dossiers du disque, rappel gardé en vie], une fois les fonctions de FS enveloppées


def _monter_sur_disque(dossier: str) -> bool:
    """Le dossier autorisé de l'utilisateur monté sous ``dossier`` (``pyodide.mountNativeFS``), ses fichiers déjà lus ;
    False s'il a choisi le navigateur, refusé, ou si le montage a échoué (``dossier`` non vide, poignée perdue)."""
    import js  # noqa: PLC0415
    import pyodide_js  # noqa: PLC0415
    from pyodide.code import run_js  # noqa: PLC0415
    from pyodide.ffi import create_once_callable, create_proxy  # noqa: PLC0415

    from . import bloquant  # noqa: PLC0415

    def attendre(promesse):
        return bloquant._suspendre(lambda resoudre: promesse.then(
            create_once_callable(lambda v=None: resoudre((True, v))),
            create_once_callable(lambda e=None: resoudre((False, e)))))

    ok, poignee = attendre(run_js(_DISQUE_JS)(dossier))
    if not ok or not poignee:
        return False
    ok, erreur = attendre(pyodide_js.mountNativeFS(dossier, poignee))
    if not ok:
        print(f"qtpy6.web.stockage : dossier du disque non monté ({erreur}), fichiers gardés dans le navigateur")
        return False
    _montes.add(dossier)
    _natifs.add(dossier)
    if not _enveloppe:  # le tableau est lu par JavaScript seul : aucun appel de Python au milieu d'un appel système
        _enveloppe.extend([js.Array.new(), create_proxy(lambda: synchroniser())])
        run_js(_ENVELOPPE_JS)(pyodide_js.FS, *_enveloppe)
    _enveloppe[0].push(os.path.normpath(os.path.abspath(dossier)))  # absolu : ce que FS reçoit (stream.path, calculateAt)
    return True


def synchroniser(attendre: bool = False) -> None:
    """Recopie tout de suite dans IndexedDB les dossiers montés par ``monter``, sans attendre la copie que le navigateur
    fait seul après chaque écriture. La copie part et l'application continue ; une écriture qui arrive pendant une copie
    en relance une seule à sa fin. Avec ``attendre``, suspend jusqu'à ce que tout soit copié (entrée suspendable) : pour
    qui doit en être sûr avant de poursuivre. Un refus d'IndexedDB est écrit au journal."""
    from . import bloquant  # noqa: PLC0415

    if _synchro["etat"]:
        _synchro["etat"] = "encore"
    else:
        _copier()
    if attendre:
        bloquant._suspendre(_synchro["attente"].append)


def _copier():
    import pyodide_js  # noqa: PLC0415
    from pyodide.ffi import create_once_callable  # noqa: PLC0415

    _synchro["etat"] = "en cours"
    pyodide_js.FS.syncfs(False, create_once_callable(_copie_finie))


def _copie_finie(erreur=None):
    if erreur:
        print(f"qtpy6.web.stockage : IndexedDB a refusé la copie ({erreur})")
    if _synchro["etat"] == "encore":
        _copier()
        return
    _synchro["etat"] = None
    attente, _synchro["attente"] = _synchro["attente"], []
    for reprendre in attente:
        reprendre()


# Sur un bureau, les mêmes appels rangent des fichiers sous ``DOSSIER`` (par défaut ``stockage`` dans le dossier de
# données de l'application, ``QStandardPaths.AppDataLocation``) : ``local/`` tient ce que le navigateur met dans
# localStorage, ``durable/`` ce qu'il met dans IndexedDB ; un fichier par clé, nommé par la clé échappée. Le code appelant
# écrit la même ligne des deux côtés (lecteur natif de SmartTeacher, [DAP-33], W1284).
DOSSIER: str | None = None


def _web() -> bool:
    from . import navigateur  # noqa: PLC0415

    return navigateur()


def _dossier() -> str:
    if DOSSIER is not None:
        return DOSSIER
    from qtpy6.QtCore import QStandardPaths  # noqa: PLC0415

    return os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation), "stockage")


def _chemin(magasin: str, cle: str) -> Path:
    """Le fichier d'une clé : nommé par l'empreinte de la clé (ni longueur, ni point, ni caractère interdit) ; il tient
    ``[clé, texte]`` en JSON, d'où ``cles`` relit la clé et où un ``\\r`` passe intact."""
    return Path(_dossier(), magasin, hashlib.sha256(cle.encode("utf-8", "surrogatepass")).hexdigest())


def _lu(chemin: Path) -> list | None:
    try:
        contenu = json.loads(chemin.read_bytes())
    except (OSError, ValueError):  # absent, illisible : comme une clé absente
        return None
    return contenu if isinstance(contenu, list) and len(contenu) == 2 else None


def _lire_fichier(magasin: str, cle: str) -> str | None:
    contenu = _lu(_chemin(magasin, cle))
    return contenu[1] if contenu and contenu[0] == cle else None


def _cles_fichiers(magasin: str) -> list[str]:
    dossier = Path(_dossier(), magasin)
    if not dossier.is_dir():
        return []
    return sorted(c[0] for p in dossier.iterdir() if not p.name.startswith(".") and (c := _lu(p)))


def _ecrire_fichier(magasin: str, cle: str, texte: str, sur_disque: bool = False) -> bool:
    """Écrit à côté puis renomme : une coupure laisse l'ancien texte ou le nouveau, jamais un mélange. ``sur_disque`` :
    attendu jusqu'au disque, fichier puis dossier (``fsync``), comme ``durability: "strict"`` d'IndexedDB. False sur un
    refus (disque plein, droits, texte inencodable), noté dans la boîte noire comme dans la page, sans temporaire laissé."""
    chemin = _chemin(magasin, cle)
    temporaire = chemin.with_name(f".{chemin.name}.{os.getpid()}")
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        octets = json.dumps([cle, texte], ensure_ascii=False).encode("utf-8")
        with open(temporaire, "wb") as fichier:
            fichier.write(octets)
            if sur_disque:
                fichier.flush()
                os.fsync(fichier.fileno())
        os.replace(temporaire, chemin)
        if sur_disque:
            dossier = os.open(chemin.parent, os.O_RDONLY)
            try:
                os.fsync(dossier)
            finally:
                os.close(dossier)
    except (OSError, ValueError) as erreur:  # UnicodeEncodeError est une ValueError
        try:
            temporaire.unlink(missing_ok=True)
            from qtpy6 import boite_noire  # noqa: PLC0415

            boite_noire.noter(f"{SIGNE_DE_REFUS} (bureau, {magasin}) pour « {cle[:120]} » ({len(texte)} caractères) : {erreur}")
        except Exception:  # noqa: BLE001, S110 - noter ne doit jamais changer ce que rend l'écriture
            pass
        return False
    return True
