# Interruption en plein bytecode dans une page isolée (W564, fini par W1167 le 02/12/2026)

Demande : item 11 de `TODO - Portage de SmartPythonEditor.md` (« Interruption d'un calcul qui ne dort jamais »), chantier
de W564 (12/11) resté non commité ; repris par W1167 sur l'item [L-85] de SmartTeacher (test rouge relevé le 28/11 par
W1089 : « ça ne doit plus arrivé qu'un bug soit détécté sans etre corrigé »).

## Fait
  - `travailleur.py` : `ProcessusWeb.start` donne au Worker un octet partagé (`Uint8Array` sur `SharedArrayBuffer`)
    quand la page est isolée (`crossOriginIsolated`, `service_worker(…, { isoler: true })`) ; `signaler` y écrit le
    signal, sinon poste `{signal}` comme avant (livré au prochain `time.sleep`, a4ee0c6). Le code ne pose pas
    l'isolation : une page non isolée garde le comportement d'avant.
  - `js/travailleur.js` : `lancer({…, interruption})` → `py.setInterruptBuffer(interruption)`.
  - `preambule.py` : `_doubler_signal` (relais) : Pyodide appelle le gestionnaire de SIGINT dans le fil qui exécute du
    bytecode, souvent un fil d'ipykernel qui veille ; le relais l'appelle dans le fil qui a posé le gestionnaire, sinon
    le garde pour son prochain `time.sleep` (`_livrer_signaux`). Les deux traces `W564DBG` (qui faisaient échouer le
    démarrage du noyau, W572 16/11) sont retirées.
  - Au passage (W564) : `_reserve_morte` (un Pyodide de réserve mort au chargement quitte la réserve) et
    `ProcessusWeb.waitForStarted` (greffon `spyder_code_analysis`).
  - Tests (`tests/test_noyau_web.py`) : `test_page_isolee_interrompt_en_plein_bytecode` (réparé le 01/12 par W1139 :
    il posait `js.SharedArrayBuffer` sans le retirer, les balayages de `memoire_partagee` croyaient la page isolée),
    `test_page_non_isolee_signal_au_prochain_sleep`, `test_reserve_morte_n_est_pas_consommee`,
    `test_wait_for_started_comme_qprocess`, et `test_preambule_sigint_relaye_au_fil_qui_a_pose_le_gestionnaire` (W1167).
    Les cinq échouent sur le code de HEAD (archive `git archive HEAD`), passent avec le chantier.

## Mesuré (sonde Firefox 158, site `essais/spyder` construit avec `--sortie`, isolé, `interruption_brut.py`)
`tampon True` ; enfant Python pur qui boucle sans dormir, SIGINT écrit 1,5 s après chaque « go » :
  - direct : interrompu à 1,78 s (ligne 9, la boucle) ;
  - après un `time.sleep` : 1,89 s ;
  - **dans une tâche asyncio exécutée pendant un `time.sleep`** (pile suspendue par JSPI) : PAS interrompu pendant la
    boucle (8,0 s = son plafond), le gestionnaire passe juste après. Limite restante, notée à l'item 11 ; pas une
    régression (avant : jamais interrompu non plus).

## Pourquoi ces choix
  - Octet partagé plutôt que `{signal}` en page isolée : `{signal}` ne passe qu'à un `time.sleep`, un `while True: pass`
    ne le voit jamais ; on n'envoie pas les deux (le signal serait livré deux fois).
  - L'isolation reste une option de la page (`isoler`), pas un défaut : SmartTeacher arrête ses programmes par `kill()`
    (`console_code.py`), sans signal, et n'a pas besoin d'en-têtes COOP/COEP.
