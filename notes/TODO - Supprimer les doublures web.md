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
  30/12/2026 (W1725, piste 2b) : là où Python ne peut pas suspendre mais où Qt le peut (`suspension.qt_peut`),
  exec passe par la boucle native de Qt (`bloquant._par_qt`) ; la doublure reste le repli sans suspension, et le chemin
  run_sync là où Python suspend. Reste : `QDrag.exec`, les sélecteurs de fichiers, et décider si le chemin run_sync
  peut céder la place à la boucle native partout où Qt suspend (essai `essais/exec_virtuelle`).
  Sortie au refus (piste (b)) : si Qt refuse finalement de suspendre (SuspendError, W929, Safari), `refuser` de
  qtpy6web.js appelle la sortie empilée par `_par_qt` dans `qtpy6Suspension.boucles` ; l'appel rend le repli d'avant.
  Risque restant (relecteur W1725, non reproduit) : la sortie va au sommet de la pile quelle que soit la pile wasm qui
  refuse (tâche dans un QDrag.exec pendant qu'une boucle de `_par_qt` est suspendue, frame JS sous cette boucle
  seulement) : repli à tort, sans gel. Piste : marquer chaque boucle avec l'état de suspension qui lui appartient.
- [ ] **`exec_` natif (QMenu.exec_, QDialog.exec_) appelé directement dans la pompe** (W1725, 30/12/2026, scénarios A
  et D de `essais/exec_virtuelle`) : Qt y ouvre sa propre boucle sans passer par `_par_qt` ; si Qt y refuse la
  suspension (SuspendError de W929, une frame JavaScript entre Qt et l'entrée promettante, Safari seul), rien de qtpy6
  ne peut la quitter et la page fige. Non reproduit hors refus forcé. Aucun appel de SmartTeacher n'y passe : `grep -rn -E "\.exec_\(" --include=*.py` sur `SmartTeacher/QCM/` (tout, correction comprise) et sur `qtpy6/` ne rend rien (W1725, 30/12/2026) ; le lecteur n'appelle que `exec`, doublé. Piste :
  faire passer aussi `exec_` par `_par_qt`, ou une sortie au refus dans Qt lui-même (rapport pour Qt).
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
- [ ] **Publier le Qt-WASM patché (Pyodide-PySide6 0.29.3.12)** (W1525 de SmartTeacher, 12/12/2026, [CAD-1] ; décision
  du professeur le 11/12/2026 à 13:34, W1503, « Ordre recommandé » : plein écran d'abord). La 0.29.3.11 (plein écran)
  a été publiée par le professeur le 30/12/2026. La 0.29.3.12 (même contenu, plus `qtbase-wasm-minuterie-rearmee.patch`)
  a été publiée le 30/12 à 11:57 : sha256 `b27a20bc192caad9b8d0a0ee5a0be6cf0d5fd0f2cd2bf79b2a73c051bc299d9d`,
  `versions.json` pointe dessus (W1725 ; note « 2026-12-30 - Gel Firefox »). Reste, dans l'ordre :
  1. push de qtpy6 par la file de SmartTeacher (les Pages servent la release) ;
  2. recopier le paquet dans `SmartTeacher/QCM/web/pyqt6/pyodide-qt/` (copie locale, même version que la publiée),
     puis `construire.py` ;
  3. essai en ligne d'une page de TP : pas de fenêtre « plein écran » fausse, défilement inchangé, dialogue sans gel
     sous Firefox.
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
