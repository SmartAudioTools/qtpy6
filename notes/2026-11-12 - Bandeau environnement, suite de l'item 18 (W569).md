# Bandeau « Récupération des variables d'environnement », suite de l'item 18 (W569, 12/11/2026)

## Demande
Le professeur, 19:15, après avoir ouvert spe.py dans son Firefox (reçu par W566, réparti par le Superviseur à 19:20) :
« j'ai vu une petit zone en bas à droite grise avec une roue qui tournait disant qu'elle cherchait les variable
d'environemnet ». L'item 18 avait été marqué FAIT par W560 à 17:54 (a0cc393).

## Mesuré
- Construction vue par le professeur : `essais/spyder/site/app.zip` reconstruit à 19:04, après a0cc393 ; `psutil_web.py`
  et `sous_processus.py` y sont identiques au disque. Pas une construction périmée (cache de son Firefox non vérifié).
- Sonde `env18_spe.py` à HEAD, sur un site privé (`construire_site.py --sortie /DATA/Python/qtpy6_essais/equipe/w569/site`,
  pour ne pas toucher au site partagé), trois passages : environnement prêt (18 variables) en moins de 2 s ; la console
  du démarrage et la nouvelle console passent de la page « env » à « noyau », puis à la console prête (`W560 42`).
- Ce qui fait durer le bandeau : Spyder (`client.py`) garde la page « env » jusqu'à `connect_kernel`, donc pendant tout
  `get_cached_kernel`, qui lance le noyau (`start_kernel` → `Popen`). Mesuré : 5 s à 25 s selon la charge de la machine ;
  trois noyaux lancés à la suite (le noyau en cache compris), chaque `Popen` web bloque 2 à 3 s (création du Worker).
  En natif, le même texte s'affiche aussi, mais `Popen` rend tout de suite : on ne le voit pas.
- Une fois sur trois : « Le noyau a cessé de fonctionner, redémarrage en cours… » vers 61 s, puis prêt (non attribué).

## Hypothèse (supposé, à vérifier dans le Firefox du professeur)
Le bandeau n'attend pas l'environnement mais le lancement du noyau ; sous la charge de dix workers (sondes en parallèle),
ce lancement peut durer bien plus que dans la sonde. Piste de correctif, hors de mes fichiers : un `Popen` web qui rend
sans attendre la création du Worker (`sous_processus.py`/`travailleur.py`, à W564) — rien à changer dans `psutil_web.py`.

## Reste
- Vérification par le professeur (sonde `--visible` sur spe.py, journal `w569/prof.log`) : suspendue par la PAUSE CPU
  du Superviseur (19:54), à reprendre à « REPRISE ».
- Instrumentation ajoutée à `essais/spyder/env18_spe.py` : trace de `Popen`, `start_kernel`, `KernelHandler`, et de la
  console du démarrage.
