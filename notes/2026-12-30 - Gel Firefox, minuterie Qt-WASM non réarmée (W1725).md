# Gel Firefox : minuterie Qt-WASM non réarmée (W1725, SmartTeacher [CAD-1], 30/12/2026)

## Constat
Essai `essais/exec_gel_firefox/page.py`, Firefox 162.0.2 (dernière version), dist 0.29.3.11 :
- T (QDialog.exec doublé) : 230/230 ;
- D (dialogue par la boucle native, piste 2b) : 5 séries sur 9 gèlent (un tour sur 5 à 60) ;
- A, E, F : sans gel (10/10, 10/10, 20/20) ;
- Chromium : tout vert.
Aucune exception ni promesse rejetée : les suspensions et les reprises se suivent.

## Cause (4 gels tracés sur 4)
La dernière minuterie native tire 1 ms AVANT l'échéance de Qt (434 ms pour 435, 62 pour 63). La suite :
1. `QEventDispatcherWasm::updateNativeTimer()` tronque l'attente (`duration_cast<milliseconds>`), et Firefox peut tirer `setTimeout` en avance.
2. `sendTimerEvents()` n'appelle `updateNativeTimer()` que si `activateTimers() > 0`. Quand la minuterie native tire avant toute échéance Qt, aucune minuterie Qt n'est activée, donc rien n'est réarmé (`QWasmTimer` a remis son identifiant à 0 au tir).
3. L'instance se suspend de nouveau sans minuterie : la QTimer attend un événement natif sans rapport (souris, clavier).
Chromium tire en retard, il n'est donc pas touché.

Historique : la condition vient du commit qtbase 89d5b96 (« wasm: improve asyncify support », Morten Sørvig, écrit le 02/12/2024, intégré le 03/03/2025). Avant lui, `processTimers()` faisait `activateTimers(); updateNativeTimer();` sans condition. Aucun message ne justifie la condition, et elle est toujours présente dans la branche dev.

## Correctif
`wasm/patches/qtbase-wasm-minuterie-rearmee.patch` : `sendTimerEvents()` réarme toujours. `updateNativeTimer()` garde la minuterie armée si l'échéance n'a pas changé, ce qui évite une double minuterie.
Mesures : voir la section Résultats (sans patch, réarmement seul, réarmement + ceil).

## Résultats
Sans patch (dist 0.29.3.11, Firefox 162.0.2) :
- Q, une QTimer de 437 ms seule dans la boucle principale, 60 s : 137/137 tics, deux fois. Seulement 2 suspensions par essai : la boucle principale de qtpy6 ne passe pas par la suspension. **La production d'aujourd'hui n'est pas touchée** ; la déduction contraire est réfutée.
- Repos de 60 s (I) : 102 minuteries JS ≥ 1 ms tirées et 23 à 0 ms. La trace compte tous les `setTimeout` de la page (Qt et qtpy6web.js) : ce chiffre ne sert que de comparaison avant/après.
- Q : 224 et 215 minuteries tirées pour 137 tics.

Réarmement seul (`dist_rearmee`) :
- D×80 : 80/80 trois fois (676, 673, 701 suspensions, aucun refus) ; tirées 287, 290, 323 ; à 0 ms : environ 1 145 par série.
- Q 60 s : 137/137, 221 tirées, 19 à 0 ms ; I 60 s : 107 tirées, 22 à 0 ms. Ni boucle à 0 ms, ni réveils en plus.

Réarmement + ceil (`dist_ceil`, le patch final) :
- D×80 : 80/80 trois fois (673, 673, 675 suspensions, aucun refus) ; tirées 281, 282, 271 ; à 0 ms : environ 1 140.
- Q 60 s : 137/137, 197 tirées, 20 à 0 ms ; I 60 s : 101 tirées, 23 à 0 ms.
- Ceil est gardé : il coupe environ 10 % des réveils à vide (Q : 197 contre 221 et 224 ; D : 278 contre 300 en moyenne), et une minuterie native ne tire plus avant l'échéance que par l'avance du navigateur.

Test qui garde le cas : `tests/test_minuterie_rearmee.py` (harnais `minuterie_rearmee_harnais.mjs`). Sous node, quinze `QEventLoop.exec` en PreciseTimer, avec `setTimeout` en avance de 3 ms (node tire en retard et absorberait 1 ms). Sans le patch, le gel est constaté 5 fois sur 5 et le test échoue ; avec le patch, il passe. Une CoarseTimer accepte 5 % d'avance et masque le défaut : c'est pour cela que le test passe par PreciseTimer.

## Rapport pour Qt (texte prêt, NON envoyé : l'envoi revient au professeur, bugreports.qt.io, composant « Platform Plugins / WebAssembly »)

Title: wasm: QTimer never fires in a suspended event loop when the native timer fires early (Firefox)

Qt 6.10 / dev, WebAssembly, asyncify or JSPI. Firefox fires setTimeout up to 1 ms before the requested delay.

QEventDispatcherWasm::updateNativeTimer() truncates the wait with duration_cast<milliseconds>, and
sendTimerEvents() calls updateNativeTimer() only if activateTimers() > 0 (since 89d5b96b45 "wasm: improve asyncify
support"). When the native timer fires before the earliest Qt timer is due, no timer is activated, nothing is
re-armed, and QWasmTimer has already cleared its id: the instance suspends again with no native timer left. A
QEventLoop::exec() (or QDialog::exec()) waiting for a QTimer then hangs until an unrelated native event (mouse,
keyboard) arrives.

Reproduction: in a suspending event loop, start PreciseTimer single shots (37, 63, 141, 299, 435 ms) that quit the
loop. Under Firefox 162, 5 series out of 9 of 60-80 dialogs hung; tracing shows the last native timer firing at
434 ms for a 435 ms timer, every time. Chromium fires late and is not affected.

Fix (two lines): call updateNativeTimer() unconditionally in sendTimerEvents() (it keeps an armed timer with the same
target, so no double timer and no 0 ms loop), and round the wait up with std::chrono::ceil instead of
duration_cast. Measured under Firefox: 3 x 80/80 dialogs without hang, idle wake-ups unchanged (about 10 % fewer with
ceil). Patch attached: qtbase-wasm-minuterie-rearmee.patch.
