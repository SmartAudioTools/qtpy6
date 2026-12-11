# Suppression des doublures web : étude chiffrée (11/12/2026)

Demande du professeur (16/11/2026 20:05, via W712) : « j'aimerais supprimer toutes les doublures, pour vraiment avoir le
même comportement en natif et web » ; puis « oui » à une étude chiffrée, sans code. Item : `notes/TODO - Supprimer les
doublures web.md` § 1. Étude d'origine de W712 : `/DATA/Python/SmartTeacher_essais/lecteur/w712/ETAT.md` (vérifiée,
complétée ci-dessous). Rien n'a été compilé ni modifié ; lectures et petites commandes seulement.

Niveaux de preuve : **[M]** mesuré (commande, fichier ou cache de construction lu), **[S]** lu dans une source
(fichier:ligne), **[E]** estimé. Unité de coût : 1 point ≈ une heure de travail soutenu d'une session.

## 0. Ce que le Qt embarqué est réellement (faits communs)

- Qt **6.10.2**, PySide6 6.10.2, Pyodide 0.29.3, Python 3.13, emscripten 4.0.9 [S] `wasm/construire.sh:9`, `qtpy6/web/versions.json`.
  Sources Qt présentes dans `/DATA/Python/outils_wasm/pyside6/src/` : qtbase, qtsvg, qtdeclarative, qtmultimedia,
  qtcharts, qtgraphs, qtquick3d, qtshadertools, qtwebsockets, qtimageformats. **Ni qtwebengine ni qtpdf** [M] `ls src`.
- Configuration de qtbase : `-static -no-feature-thread -feature-wasm-exceptions` [S] `construire.sh:133-135`. Le cache
  CMake donne `FEATURE_thread=OFF`, `FEATURE_wasm_exceptions=ON`, **`FEATURE_wasm_jspi=OFF`**, `FEATURE_process=OFF`
  [M] `build/qtbase-wasm/CMakeCache.txt:1522, 1634, 1637, 1148`. Aucun drapeau ASYNCIFY ni JSPI dans `construire.sh`
  [M] `grep`.
- Qt 6.10 sait suspendre sa pile pour `QEventLoop::exec` : `QEventDispatcherWasm::useAsyncify()` ne teste que
  `typeof Asyncify !== "undefined"` à l'exécution [S] `qeventdispatcher_wasm.cpp:32-34`, `qstdweb.cpp:97-99` ;
  `exec` avec `DialogExec` sans asyncify = `qFatal` « not supported … Please build with asyncify support, or use an
  asynchronous API like QDialog::open() » [S] `qeventdispatcher_wasm.cpp:376-380`. L'option de compilation
  (`-feature-wasm-jspi`, ou `-device-option QT_EMSCRIPTEN_ASYNCIFY=1|2`) n'ajoute que `-sJSPI`, `QT_HAVE_EMSCRIPTEN_ASYNCIFY`
  et `emscripten::async()` sur `qtSendPendingEvents` [S] `cmake/QtWasmHelpers.cmake:75-91`,
  `qwasmsuspendresumecontrol.cpp:190`, `qstdweb_p.h:38-41`.
- **Notre build n'active pas la fonction, mais `qtpy6web.js` la simule à l'exécution** : `globalThis.Asyncify ??= …`
  fait croire à Qt qu'il est compilé avec JSPI, et `qtSuspendJs` est enveloppé à l'instanciation [S] `qtpy6web.js:443-495`.
  C'est ce chemin, déjà « le vrai Qt », qui sert `QDrag.exec`.
- Coûts de recompilation connus, pour mémoire : `qthote` + `qt` **871 s**, `pyside` + `pyodide` < 10 min, `dynamique`
  100 à 150 s [M] `notes/2026-10-10 - Modules Qt à la demande.md:215` (machine à 20 cœurs, `nproc`). Donc ≈ 0,5 h
  machine pour toute recompilation de Qt déjà patché ; l'arbre de construction pèse ≈ 40 Go [S] `construire.sh:4`.
- Poids actuel : `pyodide-pyside6-0.29.3.10.zip` 26 586 632 o [M] ; le `pyodide.asm.wasm` du repli Pyodide-Qt
  33 652 901 o bruts, 10 403 277 o en gzip [M] `site/pyodide-qt/`.

## 1. QPdfDocument / QPdfView (aujourd'hui pdf.js, `qtpy6.web.pdf`)

1. **Le vrai Qt peut-il la remplacer ?** Pas tel quel : QtPdf est dans le dépôt qtwebengine, construit par gn avec le
   PDFium de l'arbre Chromium ; absent des modules pris en charge de Qt 6.10 et 6.12 [S] W712 (doc.qt.io/qt-6.10/wasm.html,
   lu le 16/11) ; ni qtwebengine ni qtpdf n'est dans nos sources [M]. Faisable en théorie : PDFium compile en wasm
   (`bblanchon/pdfium-binaries`, « experimental »), mais avec un autre emscripten ; il faut recompiler avec notre 4.0.9.
2. **Coût.** Cinq chantiers : (a) PDFium avec notre emsdk (depot_tools, gn, extrait Chromium de plusieurs Go) ; (b)
   patcher qtwebengine/qtpdf pour lier ce PDFium externe ; (c) télécharger la source qtwebengine 6.10.2 (taille non
   mesurée, plusieurs centaines de Mo [E]) ; (d) liaisons PySide6 QtPdf et QtPdfWidgets à la demande ; (e) reprise de
   `setPageLimit`, `setMasks`, sélection, liens (ajouts qtpy6, `web.md:114`). **10 à 20 points [E]** (W712 : 8 à 15 ; relevé
   à la hausse car qtwebengine n'est pas encore dans nos sources et que le patch de qtpdf vers un PDFium externe n'a
   aucun précédent chez nous, au contraire des modules Quick/Multimédia/Charts dont les 5 points de rallonge du 10/10
   étaient sur recette rodée). Machine : 1 à 3 h pour PDFium [E] + 0,5 h pour Qt/PySide/paquet [M pour cette part].
   Échec possible à l'étape (a). **Téléchargement par poste** : pdfium.wasm 4 632 999 o bruts [M W712 20:04,
   `@embedpdf/pdfium` 2.14.3], ≈ 2,7 Mo compressé [E, non vérifié] ; pdf.js retiré : 129 349 + 372 922 + 9 155 (pdf_vue.js)
   = **511 426 o en gzip -9** [M, relu aujourd'hui]. Net ≈ **+2,2 Mo compressé**, une fois par poste (cache de `sw.js`).
3. **Comportement.** Gagné : rendu identique au natif (même PDFium), une seule implémentation, fin de `pdf_vue.js`, des
   `<div>` calés (`calque.py`) et du piège ES2026 de pdf.js (`Map.getOrInsertComputed`). Perdu : couche de texte du
   navigateur (sélection native, Ctrl+F du navigateur) ; mais le natif de qtpy6 a déjà sa propre sélection/liens en
   Python (`web.md:114`), à vérifier qu'elle tourne sur PDFium-wasm. Risque : PDFium rend sur le fil unique de la page
   (pdf.js a son worker) : pages lourdes plus lentes, pas mesuré [E].
4. **Verdict : remplaçable à coût élevé (10 à 20 points, 1 à 3 h machine, +2,2 Mo), échec possible ; gain visible
   nul tant que pdf.js ne montre aucun défaut. Recommandation de W712 confirmée : garder.**

## 2. `exec()` : QDialog, QMenu, QEventLoop, QApplication, boîtes statiques (`qtpy6.web.bloquant`, 947 lignes)

1. **Le vrai Qt couvre-t-il ?** Oui pour la mécanique : `QDialog::exec`, `QMenu::exec`, `QEventLoop::exec` passent tous
   par `QEventLoop::exec` → `QEventDispatcherWasm::processEvents` → `asyncifyWait` → `qtSuspendJs` (EM_ASYNC_JS) [S]
   `qeventdispatcher_wasm.cpp:394-420`, `qwasmsuspendresumecontrol.cpp:57,155`. `QDrag.exec` = `QEventLoop::exec` dans
   `QWasmDrag::drag` seulement `if (qstdweb::haveJspi())` [S] `qwasmdrag.cpp:94-100` : c'est **déjà le vrai Qt** chez nous
   (via la cale `Asyncify` de `qtpy6web.js:443`, « une vraie boucle imbriquée de Qt », `web.md:17`). Notre build n'active
   pas `wasm-jspi` [M] mais la cale en tient lieu [S].
   Le reste de la doublure `bloquant` (Python `run_sync`) existe parce qu'une suspension exige une entrée « promettante »
   et une pile Python rétablie : le script principal, une tâche asyncio, la pompe. `web.md:182-190` : un `exec()` dans
   une méthode virtuelle (`contextMenuEvent`, `mousePressEvent`, `closeEvent`) n'attend pas et rend `Rejected`/None ;
   `showMenu()` d'un `QPushButton.setMenu` revient aussitôt.
2. **Coût de la suppression.** Deux pistes. **(a)** Recompiler avec `-feature-wasm-jspi` : ≈ 0,5 h machine [M, durées
   ci-dessus], 1 à 2 points ; effet : `qtSendPendingEvents` devient asynchrone, la cale JS pourrait en partie disparaître.
   Ne supprime pas par elle-même la doublure Python [E]. **(b)** Faire passer `QDialog.exec`/`QMenu.exec`/boîtes
   statiques par la boucle de Qt, comme `QDrag.exec`, et retirer `bloquant` : chantier entièrement JS/Python, sans
   recompilation. 6 à 12 points [E] (la suspension d'une pile Python/CPython par Qt, sous GIL et pystate, a déjà coûté
   des correctifs : W576, W579, W929 ; `qtEnTache` garde un risque ouvert « course possible », `web.md:430`). 0 Mo.
3. **Comportement.** Gagné en (b) : l'`exec()` des méthodes virtuelles et de `showMenu()` bloquerait comme en natif (la
   pompe est une entrée promettante), disparition de l'avertissement « rien ne peut suspendre ». Perdu : rien
   d'observable si réussi ; risque de blocages de la page (Aborted, SuspendError : mesurés sur Safari, W933).
4. **Verdict : remplaçable à coût X (6 à 12 points, pas de compilation, risque de régression élevé) ; la mécanique de Qt est
   là, c'est la pile Python qui reste à raccorder. `QDrag.exec` : déjà le vrai Qt, la seule doublure restante
   (`glisser_rejoue`, le glisser HTML5 que le navigateur ne lance pas) est imposée par le navigateur.**

## 3. `QFontDatabase.systemFont(FixedFont)` (`qtpy6/QtGui.py:25-44`)

1. Qt-WASM a un `QWasmTheme::font(FixedFont)`, mais `fixedFont` est calculé **une seule fois, au constructeur du
   thème** : dernière famille à chasse fixe déjà présente (la boucle écrase à chaque tour) [S] `qwasmtheme.cpp:58-60,
   124-126`. À ce moment aucune police de l'application n'est chargée : `fixedFont` reste nul, d'où la doublure.
   Qt-WASM peut lire les polices locales par `queryLocalFonts` (Chromium seul, avec autorisation) [S] `qwasmfontdatabase.cpp:88-94,175`.
2. Coût : patch de ≈ 10 lignes de qtbase (calcul paresseux de `fixedFont`) + 0,5 h machine : **1 à 2 points [E]**,
   0 Mo supplémentaire (la police est déjà celle de l'application, `construire --police`).
3. Comportement : identique à la doublure actuelle (« première police fixe chargée »). Le natif rend la police
   mono du SYSTÈME de l'utilisateur ; aucune version web ne peut rendre la même, sauf à livrer la même police dans les
   deux : la différence n'est pas dans la doublure, elle est dans la police.
4. **Verdict : remplaçable à coût faible (1 à 2 points, ≈ 0,5 h machine), gain observable nul ; seulement un déplacement
   de la doublure de Python vers le C++ de Qt.**

## 4. `QProcess` (`ProcessusWeb`) et `subprocess.run`

1. Qt-WASM est compilé sans `process` (`FEATURE_process=OFF`) [M] `CMakeCache.txt:1148` ; un navigateur ne lance aucun programme.
2. Coût : sans objet. 3. Comportement : `ProcessusWeb` tient la surface de `QProcess` sur un Web Worker (≈ 1,4 s de
   démarrage par `start`, `web.md:158`, mesuré) ; seuls les scripts Python sont lançables.
4. **Verdict : impossible par nature dans un navigateur (aucun processus) ; la doublure reste, la liste des écarts se
   réduit en préchauffant le worker (déjà fait).**

## 5. `QThread`, `QThreadPool`, `QRunnable`, verrous, `time.sleep` (`qtpy6.web.fils`, 520 l.), `threading` (634 l.)

1. Qt est compilé `-no-feature-thread` [M] `CMakeCache.txt:1522` ; Pyodide 0.29.3 n'a pas de pthreads (dit par `web.md:208`
   et le TODO ; **non revérifié aujourd'hui** auprès de la doc Pyodide). Des fils réels exigeraient `SharedArrayBuffer`
   donc l'isolation COOP/COEP (un service worker peut la poser : `memoire_partagee.py` le fait déjà pour un cas) mais aussi
   Qt-WASM avec pthreads, Pyodide recompilé avec pthreads, et le mélange pthreads + JSPI d'emscripten (non établi
   [E]). Chantier de recherche, sans garantie.
2. Coût : > 30 points [E], recompilation complète de CPython, Pyodide, Qt, PySide (≥ 1 h machine) ; la page devrait être
   isolée (contraintes pour les iframes tierces et les hébergeurs statiques).
3. Comportement : natif et web auraient de vrais fils ; mais un calcul long gèlerait quand même moins l'écran. Le
   pool coopératif n'a aujourd'hui qu'une limite : un `run()` sans point de cession fige la page (`web.md:208`).
4. **Verdict : impossible à coût raisonnable (pas de pthreads dans Pyodide) ; la doublure est le seul chemin.**

## 6. `ThreadPoolExecutor`, `os.cpu_count()` (`fils.py`)

Même raison que § 5 (pas de pthreads). Particularité : chaque tâche relayée peut lancer un `subprocess.run`, donc un
Web Worker réel, de sorte que N tâches tournent bien en parallèle (`web.md:19`, mesuré par W712/W700). `os.cpu_count()`
rend `navigator.hardwareConcurrency` : valeur fidèle au natif.
**Verdict : impossible par nature (même que § 5) ; écart observable déjà réduit au calcul Python pur, qui reste sur le
fil de la page.**

## 7. Sélecteurs de fichiers (`QFileDialog.getOpenFileName`…, `bloquant.py:795-830`)

1. Qt-WASM n'a pas de sélecteur natif rendant un chemin : son `QFileDialog` est le dialogue Qt sur le système de
   fichiers virtuel de Pyodide ; les accès au disque réel sont les API **asynchrones** `getOpenFileContent` et
   `saveFileContent` (rendent un contenu, par rappel) [S] `qfiledialog.cpp:2301-2310, 2370-2374`, `qwasmlocalfileaccess_p.h`.
   Aucun chemin n'est jamais rendu, parce que le navigateur ne le donne pas (File System Access API : Chromium seul).
2. Coût de remplacer la doublure par le vrai Qt : 0 point (rien à compiler), mais l'application perdrait l'accès au disque
   de l'utilisateur. Garder `getOpenFileContent` suppose de changer le code des applications (contre la règle de
   `CLAUDE.md`).
3. Comportement : doublure = téléversement dans le disque virtuel puis chemin rendu, enregistrement = téléchargement
   déclenché à l'écriture (`_telecharger_quand_ecrit`). Écart restant : un « enregistrer » n'écrit pas où l'utilisateur a
   choisi (dossier de téléchargements du navigateur).
4. **Verdict : impossible par nature (le navigateur rend un contenu, pas un chemin) ; la doublure se garde.**

## 8. QWebEngine (`QWebEngineView`, `QWebEnginePage`, `qtpy6.web.moteur_web`)

1. Chromium ne se compile pas en WebAssembly ; le navigateur EST le moteur : la page est une `<iframe>` calée sur le widget
   [S] `moteur_web.py:1-3`. Absente de la table de `web.md` mais c'est la même nature de doublure.
2. Coût : sans objet. 3. Écarts : une page d'une autre origine est opaque (`toPlainText`, `runJavaScript`, `findText`
   vides, `moteur_web.py:12-16`), clavier et souris vont au navigateur, `QWebEngineProfile`/`QWebEngineScript` vides.
4. **Verdict : impossible par nature (le moteur est le navigateur) ; écarts limités à ceux listés.**

## 9. Autres doublures de la table et du dépôt

| Doublure | Preuve | Verdict |
|---|---|---|
| `QNetworkInformation` moteur `navigateur` | `web.md:102` (Qt-WASM n'a pas de moteur) | remplaçable en C++ de Qt (plugin `QNetworkInformationBackend` sur `navigator.onLine`) : 1 à 2 points [E], gain nul, déplacement |
| `applicationState`, `aboutToQuit`, `closeEvent` à la fermeture d'onglet (`_etat_de_la_page`) | `web.md:102` : aucun `emscripten_set_visibilitychange_callback` dans `pyodide.asm.wasm` [M, 08/12] | remplaçable par un patch de `QWasmIntegration` : 2 à 3 points [E] + 0,5 h machine ; gain nul |
| `QWidget.show*` plein écran (`_plein_ecran`) | TODO § 4 ; `QWasmIntegration::defaultWindowState` nom non vérifié [E] | remplaçable par un patch de qtbase : 1 à 2 points [E] ; **gain réel** (fin du `setVisible` contourné) |
| `QFile.moveToTrash` (`corbeille.py`) | `corbeille.py:1` : Qt-WASM rend False | patchable en C++ (corbeille freedesktop dans le disque virtuel) : 2 points [E] ; gain nul |
| `ZoneDefilante` (défilement par bande) | `defilement.py:1` ; patch `qtbase-wasm-defilement.patch` existe déjà (10/11) | à vérifier : le patch qtbase de `scroll()` rend la doublure peut-être caduque, non relevé ici [E] |
| `QTcpServer`/`QTcpSocket` (`reseau_web.py`), `socket`, `select`, `zmq`, `psutil`, `keyring`, `multiprocessing.shared_memory` | docstrings des modules | impossibles par nature (aucune socket TCP, aucune table des processus ni trousseau dans une page) |
| `chardet` (`chardet_web.py`) | docstring : évite 63 Mio | optimisation de poids, pas de comportement : supprimable si l'on accepte 63 Mio [S] |
| `son_web`, `pyxel_web` | docstrings | contournements de bibliothèques tierces dans un Worker (SDL, AudioContext absent) : par nature |
| `QNetworkAccessManager` + `qtpy6.web.requete` | `web.md:107` | pas une doublure : Qt-WASM a déjà QNAM sur fetch |
| `stockage` (IndexedDB, localStorage) | `web.md:106` | sans équivalent Qt ; non une doublure |

## 10. Tableau récapitulatif

| Doublure | Verdict | Coût | Ce qu'on perd / gagne | Preuve |
|---|---|---|---|---|
| QPdfDocument / QPdfView | remplaçable à coût élevé | 10 à 20 points, 1 à 3 h machine, +2,2 Mo gzip | gagne rendu identique ; perd la sélection native du navigateur ; échec possible | [S][M] pour Mo, [E] pour points |
| `exec()` dialogues, menus, boucles, boîtes statiques | remplaçable à coût X | 6 à 12 points, 0 machine, 0 Mo (+ option 1 à 2 points, 0,5 h) | gagne `exec` bloquant dans les méthodes virtuelles ; risque de blocages | [S] mécanique Qt, [E] coût |
| `QDrag.exec` | déjà le vrai Qt | 0 | reste `glisser_rejoue` (imposé par le navigateur) | [S] |
| `systemFont(FixedFont)` | remplaçable à coût faible | 1 à 2 points, 0,5 h | gain observable nul | [S] ; [E] coût |
| `QProcess`, `subprocess.run` | impossible par nature (aucun processus) | — | worker, 1,4 s par `start` | [M] `FEATURE_process=OFF` |
| `QThread` & co, `threading`, `time.sleep` | impossible à coût raisonnable (pas de pthreads) | > 30 points [E] | fils coopératifs ; `run()` sans cession fige | [M] `-no-feature-thread` ; Pyodide non revérifié |
| `ThreadPoolExecutor`, `os.cpu_count` | impossible par nature (idem) | — | parallélisme réel par Workers | [S] |
| Sélecteurs de fichiers | impossible par nature (contenu, pas chemin) | — | téléverser/télécharger | [S] |
| QWebEngine | impossible par nature (moteur = navigateur) | — | iframe, pages tierces opaques | [S] |
| Cycle de vie, plein écran, QNetworkInformation, corbeille | remplaçables | 1 à 3 points chacun [E] | gain nul sauf plein écran | [S] ; [E] coût |
| socket, zmq, psutil, keyring, shared_memory | impossibles par nature | — | — | [S] docstrings |

## 11. Ordre recommandé

1. **Rien de lourd d'abord, et rien qui ne supprime pas un écart observable** : le professeur veut « le même
   comportement » ; seules quatre doublures ont un écart visible qu'on peut réduire : l'`exec()` dans les méthodes
   virtuelles, le plein écran, le PDF, et les sélecteurs de fichiers (par nature).
2. **Plein écran (`setVisible`/`defaultWindowState`)** : 1 à 2 points, supprime une limite connue (TODO § 4). À faire.
3. **`exec` par la boucle de Qt (piste 2b)** : 6 à 12 points ; la plus utile pour « même comportement » (méthodes
   virtuelles). À faire derrière une sonde de non-régression (`test_boucle_de_qt_ouverte_par_une_minuterie`, W576/W929).
   Précéder d'un essai de 2 points : un seul `QMenu.exec` en `contextMenuEvent` via la boucle de Qt.
4. **Cycle de vie, `QNetworkInformation`, `FixedFont`, corbeille** : à regrouper dans UNE recompilation de qtbase
   (0,5 h machine pour tout, 6 à 9 points au total [E]) : intérêt seulement de rangement, pas de comportement.
5. **PDF (PDFium)** : en dernier, et seulement si un défaut de pdf.js est constaté chez les élèves.
6. **Ne pas entreprendre** : fils réels, `QProcess`, sélecteurs, QWebEngine : les écrire dans `web.md` comme
   « impossibles par nature » avec les mesures de ce document (TODO § 3).

## 12. Points où la preuve n'est qu'une estimation

- Tous les coûts en points et en heures de PDFium ([E]) ; la taille de qtwebengine et de pdfium.wasm compressé
  (≈ 2,7 Mo, lu dans un résumé par W712) ; la perf de PDFium sur le fil de la page.
- Qu'`exec()` dans une méthode virtuelle puisse suspendre via la pompe actuelle (déduit de la lecture de `qtpy6web.js` et
  de `web.md:416-440`, non essayé).
- Que `-feature-wasm-jspi` suffise à retirer la cale `Asyncify` de `qtpy6web.js` (non essayé ; EM_ASYNC_JS dans un
  module secondaire inconnu).
- L'absence de pthreads de Pyodide 0.29.3 et l'incompatibilité JSPI + pthreads d'emscripten (non revérifiées).
- `ZoneDefilante` caduque ou non (non lu).
