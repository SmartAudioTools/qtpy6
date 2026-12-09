"""Outils communs aux tests : un « client » = un cache local + son synchroniseur, et l'application qui y écrit."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from qtpy6.miroir.support import Support
from qtpy6.miroir.synchroniseur import Synchroniseur
from qtpy6.miroir.temporaires import est_temporaire

HORLOGE = datetime(2026, 12, 6, 23, 5)
MARQUE_CONFLIT = " (conflit du 06-12 23h05)"


def arbre(dossier: Path, ignorer: Callable[[str], bool] | None = None) -> dict[str, bytes]:
    """Fichiers d'un cache (chemin relatif « / » → contenu), sans `.synchro` ni temporaires."""
    resultat: dict[str, bytes] = {}
    if not dossier.exists():
        return resultat
    for racine, dossiers, fichiers in os.walk(dossier):
        dossiers[:] = sorted(d for d in dossiers if d != ".synchro")
        for nom in fichiers:
            chemin = Path(racine, nom)
            relatif = chemin.relative_to(dossier).as_posix()
            if est_temporaire(relatif) or (ignorer is not None and ignorer(relatif)):
                continue
            resultat[relatif] = chemin.read_bytes()
    return resultat


class Client:
    """Un appareil : son cache, son synchroniseur, et les gestes de l'application (qui signale ce qu'elle fait)."""

    def __init__(self, cache: Path, support: Support, horloge: Callable[[], datetime] = lambda: HORLOGE) -> None:
        self.cache = cache
        self.support = support
        self.horloge = horloge
        cache.mkdir(parents=True, exist_ok=True)
        self.sync = Synchroniseur(cache, support, horloge=horloge)

    def relancer(self) -> None:
        """Arrêt puis redémarrage de l'application (ou rechargement de la page) : le journal est relu du disque."""
        self.sync = Synchroniseur(self.cache, self.support, horloge=self.horloge)

    def ecrire(self, chemin: str, donnees: bytes) -> None:
        cible = self.cache / chemin
        cible.parent.mkdir(parents=True, exist_ok=True)
        self.sync.signaler_ouverture(chemin)
        cible.write_bytes(donnees)
        self.sync.signaler_fermeture(chemin)

    def supprimer(self, chemin: str) -> None:
        (self.cache / chemin).unlink()
        self.sync.signaler_suppression(chemin)

    def renommer(self, ancien: str, nouveau: str) -> None:
        cible = self.cache / nouveau
        cible.parent.mkdir(parents=True, exist_ok=True)
        os.rename(self.cache / ancien, cible)
        self.sync.signaler_renommage(ancien, nouveau)

    def fichiers(self) -> dict[str, bytes]:
        return arbre(self.cache)

    def synchroniser(self) -> bool:
        return asyncio.run(self.sync.synchroniser())


def tout_synchroniser(clients: list[Client], tours: int = 10) -> None:
    """Fait tourner tous les clients jusqu'à ce que plus rien ne bouge."""
    for _ in range(tours):
        resultats = [c.synchroniser() for c in clients]
        if all(resultats):
            # un tour de plus pour que chacun voie ce que les autres viennent d'envoyer
            if all(c.synchroniser() for c in clients):
                return
    raise AssertionError("pas de convergence")
