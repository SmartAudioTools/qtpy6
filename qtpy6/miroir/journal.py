"""Le journal d'un cache : ce que le synchroniseur sait de chaque fichier, rangé DANS le cache.

Rangé dans le cache, il disparaît avec lui (navigateur qui vide son stockage) : un journal absent veut alors dire
« première visite », jamais « tout a été supprimé » (règle 1 du § 5). Un journal illisible ou dont le contrôle est faux
vaut aussi première visite ; il est mis de côté, jamais effacé.

Écriture atomique : fichier voisin, fsync, puis os.replace (marche sous Pyodide, CONFORMITE.md) ; ni sqlite3 ni
verrou fcntl, absents du web.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DOSSIER = ".synchro"
NOM = "journal.json"


@dataclass
class EtatConnu:
    """Ce qu'on sait d'un fichier présent ici ET là-bas à la dernière synchronisation réussie."""
    revision: str        # révision du support à ce moment
    empreinte: str       # empreinte (sha256) du contenu local à ce moment


def empreinte(donnees: bytes) -> str:
    return hashlib.sha256(donnees).hexdigest()


def _controle(corps: dict[str, Any]) -> str:
    # surrogatepass : un nom non UTF-8 (« caf\udce9.txt », surrogateescape de os.walk) se contrôle aussi ; pour un nom
    # UTF-8, la somme est celle d'avant (les journaux déjà écrits restent valides)
    return empreinte(json.dumps(corps, sort_keys=True, ensure_ascii=False).encode("utf-8", "surrogatepass"))


def _temporaires_recuperes(texte: str | None) -> set[str]:
    """Les temporaires déclarés d'un journal mis de côté, s'ils se lisent encore. Les garder ne peut qu'empêcher un
    envoi (au pire, un vrai fichier reste ici, état « ignoré ») ; les perdre ferait partir un temporaire (règle 4)."""
    try:
        return {t for t in json.loads(texte or "")["corps"]["temporaires"] if isinstance(t, str)}
    except Exception:
        return set()


class Journal:
    def __init__(self, cache: Path) -> None:
        self.cache = Path(cache)
        self.fichiers: dict[str, EtatConnu] = {}
        self.a_traiter: set[str] = set()                   # la file : chemins à réconcilier, survit à l'arrêt
        self.curseur: str | None = None
        self.temporaires: set[str] = set()                 # temporaires déclarés (QSaveFile), jamais envoyés
        self.conflits: dict[str, str] = {}                 # copie de conflit -> fichier d'origine
        self.deplacements: list[tuple[str, str]] = []      # renommages locaux à tenter en déplacement distant
        # suppressions VUES (signalées par l'application) : chemin -> heure ; seules elles partent à la corbeille
        # distante. Une absence constatée sans intention n'est jamais une suppression (règle 1).
        self.supprimes: dict[str, str] = {}
        # renommage vu : ancien nom -> nom qui porte aujourd'hui son contenu ; l'ancien ne part à la corbeille qu'une
        # fois ce porteur parti (sinon, porteur disparu sans être vu : l'ancien est rapatrié)
        self.renommes: dict[str, str] = {}
        # absences constatées sans intention : le chemin n'est plus « connu ici » (retiré de `fichiers`), il attend
        # d'être rapatrié ; une écriture qui le recrée entre-temps est comparée au support, jamais envoyée par-dessus
        self.absents: dict[str, EtatConnu] = {}           # chemin -> dernier état connu (renommage vu au rescan)
        self.premiere_visite = True

    @property
    def dossier(self) -> Path:
        return self.cache / DOSSIER

    @classmethod
    def charger(cls, cache: str | Path) -> Journal:
        j = cls(Path(cache))
        fichier = j.dossier / NOM
        if not fichier.exists():
            return j
        texte = None
        try:
            texte = fichier.read_text(encoding="utf-8")
            contenu = json.loads(texte)
            corps = contenu["corps"]
            if contenu.get("controle") != _controle(corps):
                raise ValueError("contrôle faux")
            j.fichiers = {c: EtatConnu(e["revision"], e["empreinte"]) for c, e in corps["fichiers"].items()}
            j.a_traiter = set(corps["a_traiter"])
            j.curseur = corps["curseur"]
            j.temporaires = set(corps["temporaires"])
            j.conflits = dict(corps["conflits"])
            j.deplacements = [(a, b) for a, b in corps["deplacements"]]
            j.supprimes = {str(c): str(h) for c, h in corps.get("supprimes", {}).items()}
            j.renommes = {str(a): str(n) for a, n in corps.get("renommes", {}).items()}
            j.absents = {c: EtatConnu(e["revision"], e["empreinte"]) for c, e in corps.get("absents", {}).items()}
            j.premiere_visite = False
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # illisible (droit refusé, verrou) ou corrompu : première visite, rien n'est supprimé (règle 1)
            n = 1
            while (j.dossier / f"journal.corrompu-{n}.json").exists():
                n += 1
            os.replace(fichier, j.dossier / f"journal.corrompu-{n}.json")
            neuf = cls(Path(cache))
            neuf.temporaires = _temporaires_recuperes(texte)
            return neuf
        return j

    def enregistrer(self) -> None:
        corps = {
            "fichiers": {c: {"revision": e.revision, "empreinte": e.empreinte} for c, e in sorted(self.fichiers.items())},
            "a_traiter": sorted(self.a_traiter),
            "curseur": self.curseur,
            "temporaires": sorted(self.temporaires),
            "conflits": dict(sorted(self.conflits.items())),
            "deplacements": [list(d) for d in self.deplacements],
            "supprimes": dict(sorted(self.supprimes.items())),
            "renommes": dict(sorted(self.renommes.items())),
            "absents": {c: {"revision": e.revision, "empreinte": e.empreinte} for c, e in sorted(self.absents.items())},
        }
        # ensure_ascii : un nom non UTF-8 s'écrit « \udcXX » (UTF-8 strict le refuserait) et se relit à l'identique
        texte = json.dumps({"version": 1, "controle": _controle(corps), "corps": corps}, ensure_ascii=True)
        self.dossier.mkdir(parents=True, exist_ok=True)
        voisin = self.dossier / (NOM + ".nouveau")
        with open(voisin, "w", encoding="utf-8") as f:
            f.write(texte)
            f.flush()
            os.fsync(f.fileno())
        os.replace(voisin, self.dossier / NOM)
