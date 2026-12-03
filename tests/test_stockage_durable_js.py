"""Le magasin IndexedDB de ``stockage._DURABLE_JS`` sous node, avec un faux ``indexedDB`` : une transaction interrompue
sans erreur (``transaction.error`` vaut null : page quittée, Safari qui abandonne les transactions en cours) ou une
requête refusée (l'événement remonte à la transaction avant que ``transaction.error`` soit posé) rejette par une vraie
erreur, jamais par null : un rejet par une non-erreur est la signature de [L-80] de SmartTeacher (W1216)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from qtpy6.web import stockage

HARNAIS = r"""
const SOURCE = %s;
const cas = process.argv[1];
const transaction = () => {
  const t = { error: null, objectStore: () => ({ get: () => requete, put: () => requete }) };
  const requete = { result: undefined, error: null };
  setTimeout(() => {
    if (cas === "abandon") t.onabort({ target: t });
    else { requete.error = new DOMException("disque plein", "QuotaExceededError"); t.onerror({ target: requete }); }
  });
  return t;
};
globalThis.indexedDB = { open() {
  const r = { result: { transaction } };
  setTimeout(() => r.onsuccess());
  return r;
} };
const magasin = eval(SOURCE);
magasin.lire("k").then(
  () => console.log(JSON.stringify({ resolue: true })),
  (e) => console.log(JSON.stringify({ erreur: e instanceof Error, nom: e?.name ?? null })));
"""


def rejet(cas: str) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node absent")
    sortie = subprocess.run(["node", "-e", HARNAIS % json.dumps(stockage._DURABLE_JS), cas], capture_output=True,
                            text=True, timeout=60, check=True).stdout
    return json.loads(sortie.strip().splitlines()[-1])


def test_transaction_interrompue_sans_erreur_rejette_par_une_erreur() -> None:
    assert rejet("abandon") == {"erreur": True, "nom": "AbortError"}


def test_requete_refusee_rejette_par_l_erreur_de_la_requete() -> None:
    assert rejet("refus") == {"erreur": True, "nom": "QuotaExceededError"}
