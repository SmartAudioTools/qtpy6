# Workers suspendus du 13 et du 17/11 soldés : « TODO - Workers en cours, fermeture et reprise » retiré (W1528, 11/12/2026)

## Demande
Le professeur, 13/11/2026 00:24 : « stocker les références/chemins de tout le travail de tes workers en cours dans un
TODO, pour qu'on puisse les fermer et les relancer plus tard ». Index SmartTeacher [CAD-6] (16/11). Le 11/12 à 13:47,
le professeur, sur la question du fork Pyxel : « cette tache est plus liée à SmartPythonEditor et qtpy6 » ; [CAD-6]
sort du TODO SmartTeacher, et ses restes vivent ici.

## Fait
- Le fichier de reprise est retiré : ses sessions n'existent plus et la pause CPU du 12/11 est levée depuis longtemps.
  L'historique reste dans git (04d1e53, 7c527c7, df0eeaa).
- W564 : fini par W1167 (df0eeaa, 02/12). W568 : item 1 CLOS (2e60039), site reconstruit depuis HEAD le 17/11 (W583).
  W572-W585 : fermés, avec leurs commits.
- W565 (clavier et cadre de focus, cadence visible) : déjà au TODO Portage, item 8 (« Reste : vérification par le professeur »).
- W569 : la sonde `essais/spyder/env18_spe.py` et la note `2026-11-12 - Bandeau environnement, suite de l'item 18 (W569).md`,
  jamais commitées depuis le 12/11, sont commitées ; le reste (vérification du professeur) est au TODO Portage, item 18.
- Items 23 et 24 : déjà au TODO Portage. La décision « publier le fork Pyxel qtpy6-vsync ou le garder local » y est
  ajoutée, item 24.
- Diffs d'autrui cités le 17/11 : `preambule.py` et `travailleur.js` ne sont plus modifiés ; `travailleur.py` et
  `tests/test_noyau_web.py` sont modifiés le 11/12 par une session vivante, travail neuf sans lien.
- Erreur « pompe : A value of type undefined … was thrown as an error » (w577, 17/11, 15,6 s, site construit AVANT
  796dfde ; une fois sur sept passes, `w577/m_site_avant_3`, zéro sur le site d'après) : rejouée le 11/12 sur un site
  construit depuis HEAD e18e5d3 (archive git, Pyodide actuel `exemple/pyodide`), démarrage de spe.py dans la sonde
  Firefox hors écran, `--delai 800 --etat ouvert`, comme `w577/mesurer.sh` ; 5 passes, charge 39 à 59 pour 20 cœurs :
  0 « pompe », 5 démarrages complets (21,7 à 32,5 s). Classée sans suite. La preuve est faible : à 1 sur 7, cinq passes
  propres arrivent par hasard environ une fois sur deux. Mais la cause probable, la pile C non rendue par la pompe, est
  corrigée par 796dfde. Si l'erreur revient, ouvrir un item avec sa pile. Journaux : `qtpy6_essais/equipe/w1528/passe_*`,
  script `rejouer_pompe.sh`.
- `essais/spyder/construire_site.py` ne construisait plus : `FileNotFoundError …/FORKS/SmartPythonEditor/spyder.egg-info/PKG-INFO`
  (`w1528/construire_rouge_avant.log`). `spyder.egg-info` est un artefact ignoré du fork (`.gitignore`) ; il existait au
  17/11 et a disparu depuis, et ni git ni `.Corbeille-claude` ne disent qui l'a retiré. Correctif : les métadonnées de
  spyder sont lues par `importlib.metadata.distribution("spyder")`, qui trouve l'egg-info du fork s'il existe, sinon le
  dist-info installé depuis le fork (`direct_url.json` → `file:///DATA/Python/FORKS/SmartPythonEditor`). Construction
  à code 0 après le correctif (`site/app.zip` 51 655 Kio).

## Pourquoi ces choix
- Les restes sont dans le TODO Portage plutôt que dans un fichier de reprise : un seul endroit par sujet. Les numéros de
  session ne servent plus, la règle étant désormais un item toujours fini, sans passation.
- Écarté : un chemin dist-info en dur. Il casserait au prochain changement de version et doublerait ce que sait importlib.
