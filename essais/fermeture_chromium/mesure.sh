#!/bin/bash
# MESURE (pas un test) : onglet Chromium quitté dès le print de l'écriture (≤ 50 ms), sans attendre la copie immédiate
# validée. Compte les essais où le fichier survit. Le 09/12/2026 (W1357, [CAD-7]) : 18 sur 20, charge 44 sur 20 cœurs ;
# les 2 pertes ont une copie immédiate commise puis abandonnée par Chromium à la destruction du document.
#   bash essais/fermeture_chromium/mesure.sh [N=20]
cd "$(dirname "$0")/../../tests" || exit 1
P=${PYTHON:-python}; N=${1:-20}; ok=0
for i in $(seq 1 "$N"); do
  QTPY6_FERMETURE_SANS_ATTENTE=1 $P -m pytest -q -p no:cacheprovider "test_nuage_navigateur.py::test_le_nuage_dans_le_navigateur[chromium]" >/dev/null 2>&1 && ok=$((ok + 1))
  echo "essai $i : $ok verts"
done
echo "$ok sur $N verts, charge $(cut -d' ' -f1 /proc/loadavg) sur $(nproc) cœurs"
