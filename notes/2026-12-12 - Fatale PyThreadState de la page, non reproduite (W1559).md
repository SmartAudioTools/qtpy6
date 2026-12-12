# Fatale « PyThreadState_Get … GIL is released » de la page : non reproduite (W1559, traité le 12/12/2026)

## Demande
Brief W1559, [CAD-3] de SmartTeacher (« TODO - Portage de SmartPythonEditor.md (16/11/2026, professeur, demande de
l index : « citation introuvable, W845 ») »), un seul item : l'item 27 de `notes/TODO - Portage de SmartPythonEditor.md`.
Consigne du Superviseur (12/12, 16:49) : « reproduis d'abord (« k plantages sur N lancements p3 », conditions écrites
avant). La piste tstate temporaire / PyGILState ne vaut qu'une fois MESURÉE ».

## Fait
- Le banc de W1527 a été repris sans changer de code. Requête p3 : `script=spe_monkey.py&jeu=…ex02…&son=1&pompe=1&profil=0`.
  Les séries ont été lancées par `ram_verrou.sh`, sous une charge de 105 à 126.
- La série c tournait sur une copie du site dont `pyodide-qt/pyodide.asm.js` est instrumenté (`instrumenter.py`).
  Les fonctions `saveState` et `restoreState` de suspenders.c y sont enveloppées. À chaque bascule de pile JSPI, elles
  journalisent le tstate courant (`_PyThreadState_GetUnchecked`), le tstate lié au gilstate et le tstate gardé ou
  restauré, dans un anneau vidé au fatal. Résultat : 0 fatale sur 8, et ≈ 450 000 bascules sans aucun tstate NULL ni
  incohérent. Environ 40 % des reprises sont hors LIFO, ce qui est normal.
- Série d, même N, site non instrumenté : 0 fatale sur 8.
- Relecture de W1527 : seul p3 avait une vraie fatale (l.165, alors que la fermeture est l.50121). Les erreurs de
  i1 et i2 viennent APRÈS « Marionette Stopped listening », c'est-à-dire à la fermeture de Firefox. Ce n'étaient donc
  pas des reproductions. Le code de p3 est celui d'aujourd'hui, et pyodide-qt n'a pas changé depuis le 11/10.
- Bilan : 1 fatale sur 20 lancements, 0 sur les 19 suivants. L'item 27 est réécrit dans le TODO (statut non reproduit,
  mesures, rectification, banc, ce qu'il faut relever à la récidive). Aucun code n'a été écrit.

## Pourquoi ces choix
- Piste A, écartée : une série N=40 instrumentée, sous une charge plus basse, avec en plus le tstate autour de
  `PyGILState_Ensure/Release`. Avec un défaut à 5 % au plus, elle a plus d'une chance sur dix de ne rien rendre.
  Et même si elle reproduisait le défaut, « 0 sur N » est déjà vrai sans correctif, donc un correctif ne se
  prouverait pas.
- Piste B, retenue par le Superviseur (18:20) : l'item reste ouvert, avec le banc prêt et la liste de ce qu'il faut
  relever. La prochaine récidive servira ainsi de reproduction.
- L'hypothèse « tstate laissé incohérent par une bascule JSPI » est infirmée sur les 450 000 bascules mesurées. Elle
  n'est pas exclue pour le cas rare.

## Vérifié
- Comptes refaits sur les consoles : `SmartTeacher_essais/equipe/w1559/r/{c,d}*.console.log` et
  `qtpy6_essais/equipe/w1527/*.console.log`. Pour chaque console, la ligne de la fatale ou de l'oob est comparée à
  celle de « Marionette Stopped ».
- `node --check` passe sur l'asm.js instrumenté. Les conditions de chaque série sont écrites AVANT elle dans
  `SmartTeacher_essais/equipe/w1559/CONDITIONS.md`.
