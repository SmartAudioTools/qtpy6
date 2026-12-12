# TODO - Vitesse du rendu dans le navigateur

Reprise du travail du 10/11/2026 (nuit). Tout le contexte, les mesures et les scripts sont dans
`notes/2026-11-10 - Lenteur du rendu dans le navigateur, profil.md`. Décision de l'utilisateur (02 h 51) : déployer ce
qui a prouvé un gain, puis « reprendre les tests demain sur une machine moins chargée ».

## Fait et publié

- `scroll()` dans `QWasmBackingStore` (patch `wasm/patches/qtbase-wasm-defilement.patch`), Pyodide-PySide6 0.29.3.7 :
  commit 48e15d9, release GitHub créée, qtpy6 poussé par le professeur le 10/11 vers 02 h 56. Servi depuis par l'action
  Pages (releases 0.29.3.8 à 0.29.3.10, `versions.json`) ; copie locale de SmartTeacher faite par W515 (rév. 2655,
  refaite en 0.29.3.9 : DONE - Lecteur.txt de SmartTeacher).

## Reste à faire

3. **Remesurer machine au repos.** Le 10/11, la charge était de 28 à 35 sur 20 cœurs, et seul un gain du simple au
   double se serait vu. Les deux dist d'essai sont gardés :
   - `outils_wasm/pyside6/build/dist-simd` : SIMD ;
   - `outils_wasm/pyside6/build/dist-rapide` : -O3, sans motif de pile ni durcissement libc++.
   Les comparer à `build/dist-defilement` en alternance, avec
   `SmartTeacher_essais/profil_tableau/lecteur.sh` et `comparer.sh` (variable `VERSIONS="a:dist-x b:dist-y"`). Le
   SIMD est sans doute inutile, vérifié dans les sources : sur wasm32, Qt n'emploie pas ses chemins SSE2.
4. **Envoyer seulement la zone changée : essayé, SANS GAIN, abandonné** (12/12/2026, W1525 de SmartTeacher, [CAD-2]).
   La rustine (`putImageData` de la seule zone sale, `SmartTeacher_essais/w1525/point4/qtbase-wasm-zone-changee.patch`,
   jamais posée dans `wasm/patches/`) a été construite à part : `build/dist-zone`, avec son témoin de même base
   `build/dist-ref` (HEAD sans rustine). Construction par une racine d'ombre, pour ne pas toucher `dynamique/dist` :
   empreinte identique avant et après, sources remises et contrôlées par `cmp`.
   Mesure : `SmartTeacher_essais/equipe/w1525/point3_web.sh`, trois tours alternés, défilement rapide de 60 images,
   période médiane en ms, charge de 25 à 50 :

   | Sujet | servi | ref | zone |
   |---|---|---|---|
   | essais_types | 18,6 | 19,5 | 18,9 |
   | bac_nsi_2026_j1 | 20,1 | 20,0 | 21,2 |
   | python_tp | 74,0 | 63,0 | 70,3 |

   Les écarts restent dans le bruit d'un tour à l'autre (python_tp : de 46 à 95 ms pour une même variante).
   `putImageData` n'est donc pas le goulot, ce que confirme le point 6 : le repeint complet coûte moins de 0,5 ms.
   Les deux dist d'essai ne sont ni commités ni publiés ; ils partent à la corbeille une fois le point fermé.
5. **Lecteur de QCM : contenu opaque, FAIT** (qtpy6 4b19ebe, W1525 de SmartTeacher, [CAD-2]). Témoin et gain
   mesurés : `DONE - Lecteur.txt` de SmartTeacher (rév. 5423).
6. **Localiser vraiment le temps de dessin** : Python, liaisons PySide ou feuilles de style (`QStyleSheetStyle`).
   La conclusion « c'est Python » du 10/11 n'était qu'une déduction, faite sous charge. Profiler dans l'application
   appelante.

## Échecs préexistants, attribués ailleurs

- Scénario `escalade` de `sonde_lecteur.html` : il échoue avec l'ancien Qt comme avec le nouveau. W493 l'a inscrit au
  TODO Lecteur.
- Scénario `glisser` sous loupe 2 : il échoue des deux côtés. Attribué à W493, propriétaire du zoom.

## État des arbres de construction

`build/qtbase-wasm` a retrouvé les options de `construire.sh` (essai `options.sh retour` vérifié). `dynamique/dist`
est identique à `dist-defilement`, donc au contenu publié. Les scripts d'essai sont `outils_wasm/pyside6/simd.sh` et
`options.sh` ; leur sortie est dans `journaux/`.

Il reste aussi à ranger les données d'essai de `qtpy6/essais/profil_rendu/`. Elles ne sont pas commitées et ne doivent
pas l'être. Pour la même raison, ne pas commiter `essais/loupe/`, qui appartient à W493.
