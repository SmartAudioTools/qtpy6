# TODO - Supprimer les doublures web : même comportement en natif et dans le navigateur

Demande du professeur (16/11/2026 20:05, via Worker 712 SmartTeacher) : « j'aimerais supprimer toutes les doublures,
pour vraiment avoir le même comportement en natif et web » ; puis « oui » à une étude chiffrée, sans code.
Étude d'origine, sources et mesures : `/DATA/Python/SmartTeacher_essais/lecteur/w712/ETAT.md`. Liste des doublures :
`web.md`, table « Nom Qt / Dans le navigateur ». Rien n'est commencé ; le classement ci-dessous est À VÉRIFIER.

**Pas avant le vendredi 20/11/2026** : professeur, 16/11 20:17, « on verra ça après jeudi » (jeudi 19/11).

## 1. Étude chiffrée (à faire en premier, sans code)
Pour chacune des 7 doublures : le vrai Qt-WASM peut-il la remplacer, à quel coût (points de quota, heures machine,
Mo téléchargés), et que perd-on ? Rendu : une note `notes/AAAA-MM-JJ - Suppression des doublures, étude.md`.

## 2. Remplaçables a priori par le vrai Qt compilé
- [ ] **`QPdfDocument` / `QPdfView`** (aujourd'hui pdf.js, `qtpy6.web.pdf`). QtPdf = PDFium, absent de Qt-WASM 6.10
  et 6.12. Plan : compiler PDFium avec notre emsdk 4.0.9 (depot_tools, gn, sans V8 ni XFA, correctifs de
  bblanchon/pdfium-binaries), patcher qtwebengine pour lier ce PDFium externe, liaisons PySide6 QtPdf/QtPdfWidgets
  sur le modèle des modules à la demande (`notes/2026-10-10 - Modules Qt à la demande.md`), puis reprendre
  `setPageLimit`, `setMasks`, sélection et liens. Coût estimé 8 à 15 points, échec possible à la compilation de PDFium.
  Taille mesurée : pdfium.wasm 4,6 Mo bruts (≈ 2,7 Mo compressé, non vérifié) contre pdf.js 0,50 Mo gzip, une fois par
  poste (cache de `sw.js`). Perdu : la couche de texte de pdf.js (sélection, copie) à redessiner côté Qt.
  Recommandation de W712 : garder la doublure tant qu'aucun défaut d'affichage n'est constaté chez les élèves.
- [ ] **`exec()`** des dialogues, menus, boucles, `QDrag.exec` (aujourd'hui `qtpy6.web.bloquant`, `boucles_qt`) :
  vérifier si le mode JSPI/asyncify propre à Qt 6 pour WebAssembly couvre les mêmes cas, dont `QDrag.exec` et les
  sélecteurs de fichiers ; si oui, retirer notre couche.
- [ ] **`QFontDatabase.systemFont(FixedFont)`** : embarquer une police à chasse fixe dans Qt plutôt que prendre la
  première chargée par l'application.

## 3. Impossibles par nature dans un navigateur (à confirmer, puis l'écrire dans `web.md`)
- [ ] `QProcess` : aucun processus dans une page (reste `ProcessusWeb` sur Web Worker).
- [ ] `QThread`, `QThreadPool`, `QRunnable`, verrous, `time.sleep` : Pyodide est construit sans pthreads.
- [ ] `ThreadPoolExecutor`, `os.cpu_count()` : même raison.
- [ ] Sélecteurs de fichiers : le navigateur rend un contenu, pas un chemin.
Pour ceux-là, « même comportement » ne peut venir que de la doublure : l'objectif devient de réduire les écarts
observables, mesurés, et de les lister.

## 4. Limites connues des doublures existantes
- [ ] **`setVisible(True)` contourne les doublures de `QWidget.show*`** (`_plein_ecran`, W1284, 08/12/2026) : une
  fenêtre de premier plan montrée ainsi (ou par le C++ de Qt) garde le plein écran que Qt-WASM lui donne d'office,
  `isFullScreen()` vrai alors que le navigateur ne l'est pas ; seule la fenêtre principale est rattrapée (par son
  filtre). Piste : doubler aussi `setVisible` (appel Python par affichage de widget, à mesurer contre W577), ou
  corriger l'état par défaut dans Qt-WASM (`QWasmIntegration::defaultWindowState`, nom non vérifié dans les sources). Mesure : `essais/pile_fenetres`.
  Corrigé dans Qt-WASM par `wasm/patches/qtbase-wasm-maximisee-sans-cadre.patch` (W1544 puis W1525 de SmartTeacher,
  12/12/2026, [CAD-1]) : une `Qt.Window` de premier plan est maximisée par défaut, `isFullScreen()` faux, même
  montrée par le C++. Essai `essais/plein_ecran_qt/page.py` dans Firefox : servi, « plein écran menteur par_cpp » ;
  avec le patch, ce défaut a disparu. Les deux moitiés du patch sont nécessaires : sans `qwasmwindow.cpp`, la fenêtre
  maximisée garde un cadre périmé (992x784 au lieu de 1000x814). Le patch ne sert qu'après publication du dist
  (item suivant) ; la doublure `_plein_ecran` sera à réduire ensuite.
- [ ] **Publier le Qt-WASM patché (Pyodide-PySide6 0.29.3.11)** (W1525 de SmartTeacher, 12/12/2026, [CAD-1] ; décision
  du professeur le 11/12/2026 à 13:34, W1503, « Ordre recommandé » : plein écran d'abord). Reportée après le
  déploiement d'urgence du 12/12 au soir (Superviseur, 20:20 : pas de Qt changé sans essai en ligne ce soir-là).
  Fait : `dynamique/dist` reconstruit avec f96de9c (`construire.sh qt dynamique`, code 0, empreinte
  `(cd dist && sha256sum * | sha256sum | cut -c1-16)` = `d6b305a27bd77bbb`) ; `essais/plein_ecran_qt/page.py` dans
  Firefox sur ce dist : plus de « menteur », seul reste « setVisible sans cadre » (item suivant). Paquet (`construire.sh paquet`, 12/12 20:52) : `/DATA/Python/outils_wasm/pyside6/pyodide-pyside6-0.29.3.11.zip`, 26 586 365 octets, sha256
  `176cff24347f74491f31f8d55d314f6166ccd6466af61aa523ab22a1f7131c6b` ; le nom 0.29.3.10 était écrit en dur dans
  `wasm/construire.sh` (la copie locale du zip publié a été écrasée, puis renommée en .11) : passé à .11, non commité.
  Reste, dans l'ordre : 1. le professeur crée la release GitHub `pyodide-pyside6-0.29.3.11` de qtpy6 avec ce zip ;
  2. `qtpy6/web/versions.json`, `pyodide_pyside6` : `archive` et `sha256`, commit ; 3. recopier `dynamique/dist` dans
  `SmartTeacher/QCM/web/pyqt6/pyodide-qt/` ; 4. déploiement par la file de SmartTeacher, puis essai en ligne d'une
  page de TP (pas de fenêtre « plein écran » fausse, défilement inchangé).
- [ ] **Fenêtre normale sans cadre dans le navigateur** (W1525 de SmartTeacher, 12/12/2026, [CAD-1]) : une
  `QMainWindow` de premier plan montrée par `setVisible(True)`, ou rendue normale par `showNormal()`, a
  `frameGeometry() == geometry()` (400x300, aucun cadre), alors que `hasBorder()` de Qt-WASM est vrai pour elle. Une
  fenêtre `Qt.Tool` a son cadre. Défaut présent dans le servi comme avec le patch ci-dessus : écart « setVisible sans
  cadre par_visible » de `essais/plein_ecran_qt/page.py`. Piste : le cadre de QWidget (`fstrut`) est lu avant
  que la classe CSS `has-border` soit posée sur l'élément.
- [ ] **Session de l'onglet (`_session_de_l_onglet`, W1284, 08/12/2026) : deux cas non mesurés.** Onglet fermé puis
  restauré (Ctrl+Maj+T, le navigateur rend son sessionStorage, donc `isSessionRestored()` vrai et le dossier
  d'exécution revenu) : non simulable en sans-tête, non mesuré. Natif sous KDE Wayland réel : non mesuré depuis le bac
  (`isSessionRestored()` faux en offscreen, vrai seulement lancé avec `-session`) ; une restauration de session KDE
  relancerait le programme avec `-session`, et l'application relirait alors son état.
