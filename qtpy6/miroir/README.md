# qtpy6.miroir

Ce paquet est la pièce B du chantier [CAD-7] de SmartTeacher (plan : `SmartTeacher_essais/equipe/w1284/PLAN_CAD-7.md`). Il tient un cache local de fichiers à jour avec un support distant (le « nuage »), sans jamais perdre de version. L'application ne voit que les fichiers du cache : elle les rapatrie avant de s'en servir et les envoie après les avoir fermés. Le cœur est en Python pur, en asyncio, et n'emploie rien qui manque sous Pyodide : ni sqlite3, ni fcntl.flock, ni os.link.

Écrit dans `SmartTeacher_essais/cad7/`, déplacé ici le 09/12/2026 (Worker 1357) ; aucune clé ni aucun secret ici : la clé est donnée par l'appelant.

## Contenu

- `support.py` : le contrat async d'un support. Il offre lister, info, lire, écrire avec la révision attendue, déplacer, mettre à la corbeille, et les changements depuis un curseur. Un conflit ne remplace jamais rien, et le contrat n'a aucune opération d'effacement.
- `support_dossier.py` : un support témoin sur un dossier local. Les révisions et le curseur sont simulés. Une modification faite hors du support est vue.
- `support_memoire.py` : un support témoin en mémoire. Il peut être partagé entre plusieurs appareils, et simuler une coupure, une réponse perdue, de la lenteur et l'insensibilité à la casse.
- `support_dropbox.py` : le support Dropbox en mode « clé d'application » (dossier du propriétaire, fermé sur une racine). Son client est `dropbox.py` (`Client` : clé, jeton renouvelé, transport sur QtNetwork, même code en natif et dans la page, en-tête Dropbox-API-Arg échappé), dont hérite aussi `dropbox_eleve.Professeur` du lecteur de SmartTeacher, et n'ajoute que la traduction du contrat : upload `strict_conflict` sur la révision, `delete_v2` avec `parent_rev`, `move_v2` après lecture de la révision, curseur récursif, `reset` → CurseurPerime. `tests/miroir/faux_dropbox.py` est le faux Dropbox HTTP qui remplace `dropbox.envoyer` ; l'essai réel (`essai_dropbox.py`, `--faux` : contre le faux) est resté dans `SmartTeacher_essais/cad7/`.
- `journal.py` : le journal, dans `.synchro/journal.json`. Pour chaque fichier, il garde la révision connue et l'empreinte locale. Il garde aussi la file d'envoi et le curseur. Il est écrit de façon atomique (fichier voisin, fsync, os.replace) avec une somme de contrôle. Un journal corrompu est gardé de côté, et la synchronisation suivante est traitée comme une première visite.
- `synchroniseur.py` : il réconcilie, pour chaque chemin, trois états : le local, le journal et le distant. La file survit à un arrêt. Chaque fichier a un état visible : à jour, en attente d'envoi ou en conflit. Une copie de conflit est nommée « nom (conflit du JJ-MM HHhMM).ext ». Un fichier supprimé ici part à la corbeille du support seulement si l'application a signalé la suppression (`signaler_suppression`, ou un renommage) : le journal note l'intention (`supprimes`, chemin et heure) AVANT toute action. Un fichier connu qui manque sans intention (purge du cache, plantage entre l'unlink et le signal, geste fait application fermée) n'est jamais supprimé : il est rapatrié, et son état est « absent ici, présent dans le nuage » (`ABSENT_ICI`) en attendant. Un renommage vu ne met l'ancien nom à la corbeille qu'une fois son contenu parti sous le nouveau (`renommes`) ; si ce nouveau nom disparaît sans être vu avant, l'ancien est rapatrié (un porteur absent ne compte jamais comme parti : son entrée au journal peut être celle du contenu qu'il a remplacé). Un aller-retour de renommage efface l'intention. Un fichier supprimé là-bas va dans `.synchro/corbeille/`. Un chemin signalé disparu fait reprendre aussi tous les fichiers connus en dessous : Dropbox ne signale qu'une fois un dossier effacé d'un bloc, sans ses fichiers.
- `temporaires.py` reconnaît les fichiers temporaires (QSaveFile, Office, LibreOffice, etc.) et fabrique les noms de conflit. `chemins.py` normalise les chemins et gère la casse.

## Tests

    P=/DATA/Python/SmartPython/CachyOS/versions/SmartPython/bin/python
    cd /DATA/Python/qtpy6 && QT_QPA_PLATFORM=offscreen $P -m pytest -q -p no:cacheprovider tests/miroir

La suite compte 98 tests (73 avant le support Dropbox ; les journaux rouges puis verts sont restés dans `SmartTeacher_essais/cad7/`) :

- le contrat, joué sur les quatre supports (dont Dropbox contre le faux), et `test_dropbox.py` ;
- les quatre règles anti-perte du § 5 (`test_regles.py`) ;
- les défauts relevés par la relecture indépendante (`test_relecture.py`, sortie rouge dans `relecture_rouges.log`) : fichier illisible, temporaire déclaré et journal corrompu, fichier ouvert puis renommé, renommage de casse, nom non UTF-8, journal illisible, purge partielle du cache (20 fichiers purgés : 0 suppression distante, 20 rapatriés), suppression vue en session qui part même après un redémarrage, plantage entre l'unlink et l'intention (rien ne part, le fichier revient), renommage sur un nom connu puis effacé hors session (graines 123 et 171 : rien ne part), aller-retour de renommage (graine 102 : convergence), absence non vue sous une autre casse que celle du support (graine 194 : convergence) ;
- une suite au hasard (`test_aleatoire.py`) : deux caches et un support, avec des coupures, des redémarrages, des caches vidés et des suppressions faites application fermée (le fichier doit revenir ; la version n'est excusée que si aucune autre copie n'existait). Elle est rejouable, et ses variables sont `MIROIR_GRAINES="1,2,3"` et `MIROIR_OPS=3000`. Une graine paire joue un support insensible à la casse. Chaque graine joue aussi le support Dropbox contre le faux (`MIROIR_SUPPORTS="memoire,dropbox"`).

Deux journaux de tests sont gardés dans `SmartTeacher_essais/cad7/` :

- `tests_rouges_avant.log` : la sortie rouge, quand les tests étaient écrits mais pas encore le code ;
- `tests_verts_apres.log` : la sortie verte, avec les graines 1 à 200 à 3000 opérations, puis les graines 1 à 6 à 20000 opérations.

## Ce qui reste

- L'essai réel de Dropbox (`essai_dropbox.py`, par le compte du professeur). Le mode OAuth PKCE (compte personnel). OneDrive, Google Drive. Google Drive n'a pas d'écriture conditionnelle atomique (voir le § 11 du plan).
- L'intégration dans le reste de qtpy6 :
  - une doublure de QSaveFile qui déclare son temporaire (`signaler_temporaire`) ;
  - les signaux d'ouverture et de fermeture ;
  - un regroupement des événements du watcher ;
  - en natif, une boucle asyncio intégrée à Qt.
- Un essai sous Pyodide, avec la boucle webloop et le système de fichiers persistant du navigateur.

## Limites connues

- Un fichier tronqué par un plantage pendant son écriture part au redémarrage. Les fichiers ouverts (`ouverts`) ne vivent qu'en mémoire, et rien ne distingue ce fichier d'une édition légitime faite application fermée (un autre logiciel, une copie à la main) : sur un bureau, ces éditions doivent partir, et c'est l'usage de Dropbox. Retenir les ouverts au journal bloquerait à jamais un fichier que l'application ne rouvre pas. La protection est en amont : un enregistrement par QSaveFile écrit un temporaire déclaré puis le renomme, et un temporaire ne part jamais.
- Un temporaire déclaré survit à un journal corrompu tant que la liste `temporaires` de ce journal se lit encore ; si le fichier est illisible au point que le JSON ne se relit pas, seuls les temporaires reconnus à leur nom restent protégés.

- En natif, une suppression faite application fermée (gestionnaire de fichiers, `rm`) ne se propage pas : le fichier revient au démarrage suivant. Seule une suppression vue par l'application part.

## Choix jugés par le Superviseur (06/12/2026 22 h 09)
  - Règle 1 refaite à sa source : une suppression ne part que si elle a été VUE se faire, jamais parce qu'une absence
    est constatée. Alternative écartée : un seuil de suppressions retenues, parce qu'il décide à la place de la cause
    et laisse passer une purge de 3 fichiers.
  - Une modification distante l'emporte sur une suppression locale : aucune donnée ne se perd, le fichier revient dans
    le cache ; l'inverse effacerait le travail fait sur un autre appareil.
  - En conflit, la version distante garde le nom et la locale devient « nom (conflit du JJ-MM HHhMM).ext » : c'est le
    nom que voient déjà les autres appareils, et c'est l'usage de Dropbox.
