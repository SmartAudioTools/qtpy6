"""Un faux Dropbox au niveau HTTP, branché à la place de ``qtpy6.miroir.dropbox.envoyer``, là où le client Dropbox fait ses
requêtes : le client réel (clé, jeton, 401 rejoué, en-tête Dropbox-API-Arg) parle à ce faux comme au vrai.

Fidèle aux réponses documentées de l'API v2 (https://www.dropbox.com/developers/documentation/http/documentation) :
  - erreurs 409 au corps ``{"error_summary": "path/not_found/..", "error": {...}}`` ; ``reset/`` sur un curseur oublié ;
  - insensible à la casse (``path_lower``), dossiers explicites, parents créés par l'envoi ;
  - files/upload : cible absente toujours écrite, contenu identique jamais en conflit, SAUF ``strict_conflict`` ;
  - files/delete_v2 avec ``parent_rev`` ; files/move_v2 sans révision ; un dossier effacé n'est signalé qu'une fois,
    sans ses fichiers, par list_folder/continue ; pages de ``LIMITE`` entrées (``has_more``).
Réseau simulé par appareil, reconnu à son jeton : coupure franche, coupure avant (rien n'est fait) ou après (fait, la
réponse se perd), lenteur (la main est rendue à la boucle). Une coupure rend ``(None, b"", {})``, comme ``requete``.
"""
from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

LIMITE = 3
HOTES = {"api": "https://faux-api.dropbox.test", "content": "https://faux-content.dropbox.test"}


def _sans_tag(meta: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in meta.items() if k != ".tag"}


@dataclass
class Reseau:
    """Le réseau d'un appareil ; mêmes noms que ceux de SupportMemoire, pour la suite au hasard."""
    coupe: bool = False
    p_coupure_avant: float = 0.0
    p_coupure_apres: float = 0.0
    pas_max: int = 0
    graine: int = 0
    rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.graine)

    async def attendre(self) -> None:
        if self.pas_max:
            for _ in range(self.rng.randint(1, self.pas_max)):
                await asyncio.sleep(0)


@dataclass
class _Noeud:
    chemin: str                    # path_display, « /Essais W1284/a.txt »
    dossier: bool
    donnees: bytes = b""
    rev: str = ""


class FauxDropbox:
    """Le dossier d'application. ``racine_temoin`` : le dossier que regardent les accesseurs des tests."""

    def __init__(self, racine_temoin: str = "") -> None:
        self.racine_temoin = racine_temoin
        self._noeuds: dict[str, _Noeud] = {}             # path_lower → nœud
        self.seq = 0
        self._journal: list[tuple[int, str, dict[str, Any]]] = []   # (seq, path_lower, métadonnée ou deleted)
        self.oublie_avant = 0                              # curseurs plus anciens : 409 reset
        self.corbeille: list[tuple[str, bytes, str]] = []  # jamais vidée (Dropbox : 30 jours)
        self.noms_ecrits: set[str] = set()                 # relatifs à racine_temoin
        self.contenus_ecrits: set[bytes] = set()
        self.reseaux: dict[str, Reseau] = {}               # jeton de renouvellement → réseau
        self.expirer_apres: int | None = None              # jeton d'accès révoqué après N appels (401)
        self.panne = False                                 # 503 : le service ne répond pas
        self.appels: list[str] = []                        # routes reçues
        self._servis: dict[str, int] = {}
        self._jetons = 0
        self.sensible_casse = False

    # ---------------------------------------------------------------- accesseurs des tests
    def _relatif(self, chemin: str) -> str | None:
        r = self.racine_temoin
        if not r:
            return chemin[1:]
        return chemin[len(r) + 1:] if chemin.lower().startswith(r.lower() + "/") else None

    def contenus(self) -> dict[str, bytes]:
        """Fichiers vivants sous la racine témoin : chemin relatif (casse d'origine) → contenu."""
        sortie = {}
        for n in self._noeuds.values():
            rel = self._relatif(n.chemin)
            if not n.dossier and rel:
                sortie[rel] = n.donnees
        return sortie

    def tout(self) -> dict[str, bytes]:
        return {n.chemin: n.donnees for n in self._noeuds.values() if not n.dossier}

    def poser(self, chemin: str, donnees: bytes) -> str:
        """Dépose un fichier comme un autre appareil (hors du client). Rend sa révision."""
        return self._ecrire(chemin, donnees)["rev"]

    def effacer(self, chemin: str) -> None:
        """Efface hors du client (le professeur dans l'interface web), dossier compris."""
        self._effacer(chemin.lower())

    # ---------------------------------------------------------------- état
    def _meta(self, n: _Noeud) -> dict[str, Any]:
        nom = n.chemin.rsplit("/", 1)[1]
        if n.dossier:
            return {".tag": "folder", "name": nom, "path_display": n.chemin, "path_lower": n.chemin.lower(),
                    "id": "id:" + n.chemin.lower()}
        return {".tag": "file", "name": nom, "path_display": n.chemin, "path_lower": n.chemin.lower(),
                "rev": n.rev, "size": len(n.donnees), "server_modified": "2026-12-07T10:00:00Z",
                "id": "id:" + n.chemin.lower()}

    def _noter(self, lower: str, meta: dict[str, Any]) -> None:
        self.seq += 1
        self._journal.append((self.seq, lower, meta))

    def _creer_parents(self, chemin: str) -> str:
        """Crée les dossiers manquants ; rend le chemin avec la casse des dossiers existants (comme Dropbox)."""
        morceaux = chemin.strip("/").split("/")
        affiche = ""
        for m in morceaux[:-1]:
            k = (affiche + "/" + m).lower()
            n = self._noeuds.get(k)
            if n is None:
                n = self._noeuds[k] = _Noeud(affiche + "/" + m, True)
                self._noter(k, self._meta(n))
            affiche = n.chemin
        return affiche + "/" + morceaux[-1]

    def _ecrire(self, chemin: str, donnees: bytes) -> dict[str, Any]:
        k = chemin.lower()
        ancien = self._noeuds.get(k)
        affiche = ancien.chemin if ancien else self._creer_parents(chemin)
        self.seq += 1
        n = self._noeuds[k] = _Noeud(affiche, False, bytes(donnees), f"{self.seq:012x}")
        self._journal.append((self.seq, k, self._meta(n)))
        rel = self._relatif(affiche)
        if rel:
            self.noms_ecrits.add(rel)
        self.contenus_ecrits.add(n.donnees)
        return self._meta(n)

    def _effacer(self, k: str) -> None:
        n = self._noeuds.pop(k)
        if not n.dossier:
            self.corbeille.append((n.chemin, n.donnees, n.rev))
        else:
            for autre in [c for c in self._noeuds if c.startswith(k + "/")]:
                f = self._noeuds.pop(autre)
                if not f.dossier:
                    self.corbeille.append((f.chemin, f.donnees, f.rev))
        # un seul « deleted », même pour un dossier plein (comme Dropbox)
        self._noter(k, {".tag": "deleted", "name": n.chemin.rsplit("/", 1)[1], "path_display": n.chemin,
                        "path_lower": k})

    # ---------------------------------------------------------------- transport
    async def demander(self, url: str, methode: str = "GET", entetes: dict[str, str] | None = None,
                       corps: bytes | None = None, delai: int = 60_000, avec_entetes: bool = False) -> tuple:
        """Même signature et mêmes retours que ``qtpy6.web.requete.demander``."""
        entetes = {k.lower(): v for k, v in (entetes or {}).items()}
        reseau = self._reseau(entetes, corps or b"")
        if reseau is not None:
            await reseau.attendre()
            if reseau.coupe or (reseau.p_coupure_avant and reseau.rng.random() < reseau.p_coupure_avant):
                return (None, b"", {}) if avec_entetes else (None, b"")
        statut, octets, recus = self.repondre(url, entetes, corps or b"")
        if reseau is not None:
            perdue = reseau.p_coupure_apres and reseau.rng.random() < reseau.p_coupure_apres
            await reseau.attendre()
            if perdue or reseau.coupe:
                return (None, b"", {}) if avec_entetes else (None, b"")
        recus = {k.lower(): v for k, v in recus.items()}
        return (statut, octets, recus) if avec_entetes else (statut, octets)

    def _reseau(self, entetes: dict[str, str], corps: bytes) -> Reseau | None:
        auth = entetes.get("authorization", "")
        if auth.startswith("Bearer acces-"):
            return self.reseaux.get(auth[len("Bearer acces-"):].rsplit("#", 1)[0])
        if b"refresh_token=" in corps:
            return self.reseaux.get(parse_qs(corps.decode()).get("refresh_token", [""])[0])
        return None

    def repondre(self, url: str, entetes: dict[str, str], corps: bytes) -> tuple[int, bytes, dict[str, str]]:
        def js(d: Any, s: int = 200) -> tuple[int, bytes, dict[str, str]]:
            return s, json.dumps(d).encode(), {"Content-Type": "application/json"}

        def erreur(resume: str, s: int = 409) -> tuple[int, bytes, dict[str, str]]:
            return js({"error_summary": resume + "..", "error": {".tag": resume.split("/")[0]}}, s)

        hote = "content" if url.startswith(HOTES["content"]) else "api" if url.startswith(HOTES["api"]) else None
        if hote is None:
            return 404, b"hote inconnu", {}
        route = url[len(HOTES[hote]):].lstrip("/").removeprefix("2/")
        self.appels.append(route)
        if route == "oauth2/token":
            if hote != "api":
                return erreur("mauvais hote", 400)
            renouvellement = parse_qs(corps.decode()).get("refresh_token", [""])[0]
            if not renouvellement:
                return js({"error": "invalid_grant"}, 400)
            self._jetons += 1
            return js({"access_token": f"acces-{renouvellement}#{self._jetons}", "token_type": "bearer"})
        auth = entetes.get("authorization", "")
        if not auth.startswith("Bearer acces-"):
            return erreur("invalid_access_token/", 401)
        self._servis[auth] = self._servis.get(auth, 0) + 1
        if self.expirer_apres is not None and self._servis[auth] > self.expirer_apres:
            return erreur("expired_access_token/", 401)
        if self.panne:
            return 503, b"service indisponible", {"Content-Type": "text/plain"}
        contenu = route in ("files/upload", "files/download")
        if contenu != (hote == "content"):
            return 400, f"Error in call to API function \"{route}\": mauvais hote".encode(), {"Content-Type": "text/plain"}
        try:
            arg = json.loads(entetes["dropbox-api-arg"] if contenu else corps.decode())
        except (KeyError, ValueError):
            return 400, b"Error in call to API function: bad argument", {"Content-Type": "text/plain"}
        methode = getattr(self, "_r_" + route.replace("/", "_"), None)
        if methode is None:
            return 400, f"Unknown API function: \"{route}\"".encode(), {"Content-Type": "text/plain"}
        return methode(arg, corps, js, erreur)

    # ---------------------------------------------------------------- routes
    def _chemin(self, arg: dict[str, Any], cle: str = "path") -> str:
        chemin = arg[cle]
        if chemin and (not chemin.startswith("/") or chemin.endswith("/")):
            raise ValueError(chemin)
        return chemin

    def _r_files_get_metadata(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        n = self._noeuds.get(self._chemin(arg).lower())
        return erreur("path/not_found/") if n is None else js(self._meta(n))

    def _r_files_download(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        n = self._noeuds.get(self._chemin(arg).lower())
        if n is None:
            return erreur("path/not_found/")
        if n.dossier:
            return erreur("path/not_file/")
        return 200, n.donnees, {"Content-Type": "application/octet-stream", "Dropbox-API-Result": json.dumps(self._meta(n))}

    def _r_files_upload(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        chemin = self._chemin(arg)
        mode, strict = arg.get("mode", "add"), arg.get("strict_conflict", False)
        n = self._noeuds.get(chemin.lower())
        if n is not None and n.dossier:
            return erreur("path/conflict/folder/")
        parent = chemin.rsplit("/", 1)[0].lower()
        if parent and parent in self._noeuds and not self._noeuds[parent].dossier:
            return erreur("path/conflict/file_ancestor/")
        if isinstance(mode, dict):
            if (n is None and strict) or (n is not None and n.rev != mode["update"] and (strict or n.donnees != corps)):
                return erreur("path/conflict/file/")
        elif mode == "add" and n is not None and (strict or n.donnees != corps):
            if arg.get("autorename"):
                return erreur("autorename non simulé/", 400)
            return erreur("path/conflict/file/")
        if n is not None and n.donnees == corps and not strict:
            return js(_sans_tag(self._meta(n)))           # contenu identique : rien n'est écrit, pas de conflit
        return js(_sans_tag(self._ecrire(chemin, corps)))  # files/upload rend un FileMetadata SANS « .tag » (essai réel 07/12)

    def _r_files_delete_v2(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        k = self._chemin(arg).lower()
        n = self._noeuds.get(k)
        if n is None:
            return erreur("path_lookup/not_found/")
        if arg.get("parent_rev") is not None and (n.dossier or n.rev != arg["parent_rev"]):
            return erreur("path_lookup/not_found/" if n.dossier else "path_write/conflict/file/")
        meta = self._meta(n)
        self._effacer(k)
        return js({"metadata": meta})

    def _r_files_move_v2(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        source, cible = self._chemin(arg, "from_path"), self._chemin(arg, "to_path")
        ks, kc = source.lower(), cible.lower()
        n = self._noeuds.get(ks)
        if n is None:
            return erreur("from_lookup/not_found/")
        if n.dossier:
            return erreur("dossier non simulé/", 400)
        if source == cible:
            return erreur("duplicated_or_nested_paths/")
        if kc in self._noeuds:  # casse seule comprise : le vrai Dropbox refuse (« to/conflict », essai réel du 07/12)
            return erreur("to/conflict/file/" if not self._noeuds[kc].dossier else "to/conflict/folder/")
        del self._noeuds[ks]
        self._noter(ks, {".tag": "deleted", "name": n.chemin.rsplit("/", 1)[1], "path_display": n.chemin,
                         "path_lower": ks})
        affiche = self._creer_parents(cible) if kc != ks else n.chemin.rsplit("/", 1)[0] + "/" + cible.rsplit("/", 1)[1]
        nouveau = self._noeuds[kc] = _Noeud(affiche, False, n.donnees, n.rev)
        self._noter(kc, self._meta(nouveau))
        rel = self._relatif(affiche)
        if rel:
            self.noms_ecrits.add(rel)
        return js({"metadata": self._meta(nouveau)})

    def _r_files_create_folder_v2(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        chemin = self._chemin(arg)
        if chemin.lower() in self._noeuds:
            return erreur("path/conflict/folder/")
        affiche = self._creer_parents(chemin)
        n = self._noeuds[chemin.lower()] = _Noeud(affiche, True)
        self._noter(chemin.lower(), self._meta(n))
        return js({"metadata": self._meta(n)})

    def _dossier_valide(self, chemin: str, erreur):  # noqa: ANN001, ANN202
        if chemin == "":
            return None
        n = self._noeuds.get(chemin.lower())
        if n is None:
            return erreur("path/not_found/")
        return None if n.dossier else erreur("path/not_folder/")

    def _sous(self, k: str, dossier: str, recursif: bool, soi: bool) -> bool:
        if dossier == "":
            return recursif or "/" not in k[1:]
        if k == dossier:
            return soi
        return k.startswith(dossier + "/") and (recursif or "/" not in k[len(dossier) + 1:])

    def _r_files_list_folder(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        chemin = self._chemin(arg)
        refus = self._dossier_valide(chemin, erreur)
        if refus:
            return refus
        d, rec = chemin.lower(), bool(arg.get("recursive"))
        entrees = [self._meta(n) for k, n in sorted(self._noeuds.items()) if self._sous(k, d, rec, rec)]
        return self._page(entrees, 0, f"{d}|{int(rec)}|{self.seq}", js)

    def _page(self, entrees: list, debut: int, suite: str, js):  # noqa: ANN001, ANN202
        reste = debut + LIMITE < len(entrees)
        self._listes = getattr(self, "_listes", {})
        if reste:
            jeton = f"L{len(self._listes)}"
            self._listes[jeton] = (entrees, debut + LIMITE, suite)
            curseur = jeton
        else:
            curseur = "C|" + suite
        return js({"entries": entrees[debut:debut + LIMITE], "has_more": reste, "cursor": curseur})

    def _r_files_list_folder_get_latest_cursor(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        chemin = self._chemin(arg)
        refus = self._dossier_valide(chemin, erreur)
        if refus:
            return refus
        return js({"cursor": f"C|{chemin.lower()}|{int(bool(arg.get('recursive')))}|{self.seq}"})

    def _r_files_list_folder_continue(self, arg, corps, js, erreur):  # noqa: ANN001, ANN202
        curseur = arg["cursor"]
        if curseur.startswith("L"):
            liste = getattr(self, "_listes", {}).get(curseur)
            if liste is None:
                return erreur("reset/")
            return self._page(liste[0], liste[1], liste[2], js)
        try:
            _, d, rec, depuis = curseur.split("|")
            depuis_n = int(depuis)
        except ValueError:
            return erreur("reset/")
        if depuis_n < self.oublie_avant:
            return erreur("reset/")
        derniers: dict[str, tuple[int, dict[str, Any]]] = {}
        for seq, k, meta in self._journal:
            if seq > depuis_n and self._sous(k, d, rec == "1", True):
                derniers.pop(k, None)
                derniers[k] = (seq, meta)
        tries = sorted(derniers.values(), key=lambda x: x[0])
        page = tries[:LIMITE]
        reste = len(tries) > LIMITE
        jusqu = page[-1][0] if reste else self.seq
        return js({"entries": [m for _, m in page], "has_more": reste, "cursor": f"C|{d}|{rec}|{jusqu}"})


class brancher:
    """Branche ``faux`` là où le client fait ses requêtes (``qtpy6.miroir.dropbox.envoyer``) et ses hôtes sur des noms
    inexistants : sans le branchement, rien ne part vers le vrai Dropbox."""

    def __init__(self, faux: FauxDropbox) -> None:
        self.faux = faux

    def __enter__(self) -> FauxDropbox:
        from qtpy6.miroir import dropbox as module  # noqa: PLC0415
        self._hotes = dict(module.HOTES)
        self._envoyer = module.envoyer
        module.HOTES.update(HOTES)

        async def envoyer(url: str, entetes: dict[str, str], corps: bytes | None, delai: int = 60_000,
                          methode: str = "POST") -> tuple:
            return await self.faux.demander(url, methode, entetes, corps, delai, avec_entetes=True)
        module.envoyer = envoyer
        return self.faux

    def __exit__(self, *exc: object) -> None:
        from qtpy6.miroir import dropbox as module  # noqa: PLC0415
        module.HOTES.update(self._hotes)
        module.envoyer = self._envoyer


def cle_d_essai(appareil: str) -> str:
    """Une clé de page factice (« client renouvellement » en base64), un renouvellement par appareil."""
    import base64  # noqa: PLC0415
    return base64.b64encode(f"client-essai {appareil}".encode()).decode()
