"""Contrat d'un support distant (nuage, dossier témoin).

Toutes les opérations sont des coroutines : les supports réels passeront par QtNetwork, asynchrone en natif comme
dans le navigateur. Le contrat n'a AUCUNE opération d'effacement définitif (règle 2 du § 5) : on ne peut que
mettre à la corbeille du service.

Chemins : relatifs à la racine du support, séparés par « / », sans « / » initial (voir `chemins.normaliser`).
Révision : chaîne opaque, change à chaque écriture du contenu ; seule l'égalité a un sens.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Entree:
    """Un fichier ou un dossier du support, tel que le service le décrit."""
    chemin: str          # nom tel que le service l'écrit (casse d'origine)
    revision: str        # "" pour un dossier
    taille: int = 0
    dossier: bool = False


@dataclass(frozen=True)
class Changement:
    """Ce qui a changé sur un chemin depuis un curseur ; `entree` None = n'existe plus (corbeille, déplacement)."""
    chemin: str
    entree: Entree | None


class ErreurSupport(Exception):
    """Toute erreur rendue par un support."""


class Coupure(ErreurSupport):
    """Réseau absent ou réponse perdue : l'opération a pu avoir lieu, ou non. Rien n'est à conclure."""


class Conflit(ErreurSupport):
    """La révision attendue n'est pas celle du support (ou la cible existe déjà) : RIEN n'a été écrit."""

    def __init__(self, chemin: str, actuelle: Entree | None) -> None:
        super().__init__(f"conflit sur {chemin!r} (actuelle : {actuelle})")
        self.chemin = chemin
        self.actuelle = actuelle


class Introuvable(ErreurSupport):
    """Le chemin n'existe pas sur le support."""


class CurseurPerime(ErreurSupport):
    """Le support ne sait plus rendre les changements depuis ce curseur : il faut tout relister."""


class Support(ABC):
    """Un support distant. Les supports réels (Dropbox, OneDrive, Google Drive) implémenteront ce contrat."""

    #: False pour Dropbox et OneDrive : « Notes.txt » et « notes.txt » y désignent le même fichier.
    sensible_casse: bool = True

    @abstractmethod
    async def info(self, chemin: str) -> Entree | None:
        """L'entrée de `chemin` (avec la casse du service), ou None s'il n'existe pas."""

    @abstractmethod
    async def lister(self, dossier: str = "", recursif: bool = False) -> list[Entree]:
        """Les entrées d'un dossier ; récursif : tous les fichiers en dessous (sans les dossiers)."""

    @abstractmethod
    async def lire(self, chemin: str) -> tuple[bytes, Entree]:
        """Contenu et entrée (dont la révision lue). Introuvable si absent."""

    @abstractmethod
    async def ecrire(self, chemin: str, donnees: bytes, revision_attendue: str | None) -> Entree:
        """Écrit si la révision actuelle est `revision_attendue` (None : le fichier ne doit pas exister).

        Sinon lève Conflit SANS rien écrire. Rend l'entrée nouvelle (révision nouvelle)."""

    @abstractmethod
    async def deplacer(self, source: str, cible: str, revision_attendue: str) -> Entree:
        """Déplace ou renomme un fichier. Conflit si la source a changé ou si la cible existe."""

    @abstractmethod
    async def mettre_a_la_corbeille(self, chemin: str, revision_attendue: str) -> None:
        """Met le fichier à la corbeille du service (récupérable). Conflit s'il a changé depuis la lecture."""

    @abstractmethod
    async def curseur(self) -> str:
        """Un curseur sur l'état présent, à donner plus tard à `changements`."""

    @abstractmethod
    async def changements(self, curseur: str) -> tuple[list[Changement], str]:
        """Les changements depuis `curseur` (le dernier par chemin) et le curseur suivant.

        Peut lever CurseurPerime."""
