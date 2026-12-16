"""Le cerveau du dialogue, appelé par l'API, jamais par le robot.

Deux chemins, le même contrat de sortie :

* ``gateway`` : l'agent Hermes, via son gateway (``app/hermes_gateway.py``), sur
  un profil dédié sans aucun outil ;
* ``rapide`` : appel direct au fournisseur configuré dans Hermes
  (``~/.hermes/config.yaml`` + ``~/.hermes/.env``). Sert aussi de secours si le
  gateway ne répond pas.

Il n'y a volontairement pas de mode ``hermes -z`` : il donne à l'agent le terminal
et les fichiers du poste sans demander d'approbation, ce qu'une API ouverte sur le
réseau ne doit jamais permettre.
"""

from __future__ import annotations

import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict

import httpx

from app.hermes_gateway import PROFIL, GatewayIndisponible, pont

# ---------------------------------------------------------------------------
# Configuration : on lit celle d'Hermes plutôt que d'en inventer une seconde.
# ---------------------------------------------------------------------------

HERMES_HOME = os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))
MODES = ("gateway", "rapide")

# Délai au-delà duquel on renonce et on fait parler le robot quand même.
TIMEOUT_RAPIDE = float(os.environ.get("HERMES_TIMEOUT", "12"))

# Une réponse de robot est courte : moins de jetons, moins d'attente.
MAX_TOKENS = int(os.environ.get("HERMES_MAX_TOKENS", "200"))
TEMPERATURE = float(os.environ.get("HERMES_TEMPERATURE", "0.4"))

# deepseek-flash raisonne avant de répondre, et ses jetons de réflexion sont
# facturés sur le même budget que la réponse : mesuré 160 jetons de réflexion,
# 1 727 ms, et une réponse vide parce que le budget était épuisé. Avec
# reasoning_effort=none : 0 jeton de réflexion, 629 ms, réponse complète.
# Pour un tour de parole de robot, la réflexion ne sert à rien. Mettre "auto"
# (ou vide) pour ne pas envoyer le champ, si le fournisseur le refuse.
RAISONNEMENT = os.environ.get("HERMES_RAISONNEMENT", "none").strip().lower()

# Mémoire de conversation : assez pour rester cohérent, assez peu pour rester rapide.
MAX_TOURS = int(os.environ.get("HERMES_MAX_TOURS", "8"))
TTL_SESSION = float(os.environ.get("HERMES_TTL_SESSION", "1800"))

# Nom de la variable qui porte la clé, par provider (cf. commentaires de config.yaml).
CLES_PROVIDER = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY", "OPENAI_API_KEY"),
    "nous-api": ("NOUS_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "zai": ("GLM_API_KEY",),
    "kimi-coding": ("KIMI_API_KEY",),
    "minimax": ("MINIMAX_API_KEY",),
    "huggingface": ("HF_TOKEN",),
    "nvidia": ("NVIDIA_API_KEY",),
    "deepinfra": ("DEEPINFRA_API_KEY",),
    "ai-gateway": ("AI_GATEWAY_API_KEY",),
    "lmstudio": ("LM_API_KEY",),
}

BASES_PROVIDER = {
    "deepseek": "https://api.deepseek.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "nous-api": "https://inference-api.nousresearch.com/v1",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "lmstudio": "http://127.0.0.1:1234/v1",
}

CONSIGNE = os.environ.get(
    "HERMES_CONSIGNE",
    "Tu es la voix d'un robot Pepper dans un cabinet médical. "
    "Tu parles français, à l'oral, à une personne qui t'écoute. "
    "Réponds en une ou deux phrases courtes, jamais plus de 40 mots. "
    "Pas de Markdown, pas de liste, pas d'emoji, pas de parenthèses : "
    "tout ce que tu écris sera prononcé tel quel par une synthèse vocale. "
    "Le texte reçu vient d'une transcription automatique : il peut être "
    "incomplet ou mal orthographié, interprète au mieux. Si tu n'as pas "
    "compris, demande simplement de répéter. "
    "Tu n'es pas médecin : tu ne poses aucun diagnostic et tu ne donnes aucun "
    "conseil de traitement ; sur ces sujets, tu renvoies au médecin. "
    "Tu n'as accès ni aux rendez-vous, ni aux dossiers, ni au plan du cabinet : "
    "n'invente jamais une information et ne prétends pas vérifier quelque chose ; "
    "dis que tu ne sais pas et oriente vers l'accueil.",
)

# Ce que dit le robot quand le cerveau ne répond pas : il ne se fige jamais.
REPLI = os.environ.get("HERMES_REPLI", "Désolé, je n'ai pas bien entendu. Peux-tu répéter ?")


def _charger_env() -> None:
    """Charge ~/.hermes/.env dans l'environnement, sans écraser ce qui est déjà posé."""
    chemin = os.path.join(HERMES_HOME, ".env")
    try:
        with open(chemin, encoding="utf-8") as f:
            lignes = f.read().splitlines()
    except OSError:
        return
    for ligne in lignes:
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, _, valeur = ligne.partition("=")
        cle, valeur = cle.strip(), valeur.strip().strip("'\"")
        if cle and valeur and cle not in os.environ:
            os.environ[cle] = valeur


def _lire_config() -> dict:
    """Lit model.provider / model.base_url / model.default dans la config d'Hermes."""
    chemin = os.path.join(HERMES_HOME, "config.yaml")
    conf: dict = {}
    try:
        import yaml  # dépendance d'Hermes, présente sur le poste
    except ImportError:
        yaml = None
    if yaml is not None:
        try:
            with open(chemin, encoding="utf-8") as f:
                charge = yaml.safe_load(f) or {}
            modele = charge.get("model") or {}
            if isinstance(modele, dict):
                conf = {
                    "provider": modele.get("provider"),
                    "base_url": modele.get("base_url"),
                    "modele": modele.get("default") or modele.get("model"),
                }
        except Exception:
            conf = {}
    return {k: v for k, v in conf.items() if v}


@dataclass
class Reglages:
    provider: str
    base_url: str
    modele: str
    cle: str

    @property
    def pret(self) -> bool:
        return bool(self.base_url and self.modele and self.cle)


def reglages() -> Reglages:
    """Réglages effectifs : variables d'environnement d'abord, config d'Hermes ensuite."""
    _charger_env()
    conf = _lire_config()
    provider = (os.environ.get("HERMES_PROVIDER") or conf.get("provider") or "deepseek").lower()
    base_url = (
        os.environ.get("HERMES_BASE_URL")
        or conf.get("base_url")
        or BASES_PROVIDER.get(provider, "")
    ).rstrip("/")
    modele = os.environ.get("HERMES_MODELE") or conf.get("modele") or "deepseek-chat"
    cle = os.environ.get("HERMES_API_KEY", "")
    if not cle:
        noms = CLES_PROVIDER.get(provider, (f"{provider.upper().replace('-', '_')}_API_KEY",))
        for nom in noms:
            if os.environ.get(nom):
                cle = os.environ[nom]
                break
    return Reglages(provider=provider, base_url=base_url, modele=modele, cle=cle)


# ---------------------------------------------------------------------------
# Mémoire de conversation : une file bornée par session, purgée au bout du TTL.
# ---------------------------------------------------------------------------


@dataclass
class Session:
    messages: Deque[dict] = field(default_factory=lambda: deque(maxlen=MAX_TOURS * 2))
    vue: float = field(default_factory=time.monotonic)


_sessions: Dict[str, Session] = {}


def _session(identifiant: str) -> Session:
    maintenant = time.monotonic()
    for cle in [k for k, s in _sessions.items() if maintenant - s.vue > TTL_SESSION]:
        _sessions.pop(cle, None)
    session = _sessions.get(identifiant)
    if session is None:
        session = Session()
        _sessions[identifiant] = session
    session.vue = maintenant
    return session


async def oublier(identifiant: str) -> bool:
    """Vide une session (nouveau patient), ici et dans la base locale de Hermes."""
    connue = _sessions.pop(identifiant, None) is not None
    await pont.oublier(identifiant)
    return connue


def sessions_actives() -> int:
    return len(_sessions)


# ---------------------------------------------------------------------------
# Chemin rapide : appel direct au provider d'Hermes, connexion gardée ouverte.
# ---------------------------------------------------------------------------

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    """Client partagé : la poignée de main TLS n'est payée qu'une fois."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(TIMEOUT_RAPIDE, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=600.0),
            headers={"User-Agent": "medpepper-serveur"},
        )
    return _client


async def fermer() -> None:
    global _client
    await pont.fermer()
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


async def prechauffer_gateway() -> dict:
    """Prend le ticket et ouvre le WebSocket avant le premier tour de parole."""
    try:
        await pont.connecter()
        return {"connecte": True, "profil": PROFIL}
    except GatewayIndisponible as exc:
        return {"connecte": False, "profil": PROFIL, "raison": str(exc)}


async def prechauffer() -> dict:
    """Ouvre la connexion au provider au démarrage, pour que le premier tour du
    robot ne paie pas la poignée de main TLS."""
    r = reglages()
    if not r.pret:
        return {"prechauffe": False, "raison": "réglages incomplets"}
    try:
        await _http().get(
            f"{r.base_url}/models",
            headers={"Authorization": f"Bearer {r.cle}"},
            timeout=5.0,
        )
        return {"prechauffe": True}
    except Exception as exc:
        return {"prechauffe": False, "raison": str(exc)}


async def _repondre_rapide(texte: str, session: Session) -> str:
    r = reglages()
    if not r.pret:
        manque = "base_url" if not r.base_url else ("modèle" if not r.modele else "clé API")
        raise HermesIndisponible(f"configuration Hermes incomplète ({manque})")

    messages = [{"role": "system", "content": CONSIGNE}]
    messages.extend(session.messages)
    messages.append({"role": "user", "content": texte})

    charge = {
        "model": r.modele,
        "messages": messages,
        "max_tokens": MAX_TOKENS,
        "temperature": TEMPERATURE,
        "stream": False,
    }
    if RAISONNEMENT and RAISONNEMENT != "auto":
        charge["reasoning_effort"] = RAISONNEMENT

    reponse = await _http().post(
        f"{r.base_url}/chat/completions",
        headers={"Authorization": f"Bearer {r.cle}", "Content-Type": "application/json"},
        json=charge,
    )
    if reponse.status_code >= 400:
        detail = reponse.text[:200].replace("\n", " ")
        raise HermesIndisponible(f"{r.provider} a répondu {reponse.status_code} : {detail}")
    try:
        choix = reponse.json()["choices"][0]
        contenu = (choix["message"].get("content") or "").strip()
    except (KeyError, IndexError, ValueError) as exc:
        raise HermesIndisponible(f"réponse illisible de {r.provider}") from exc
    if not contenu:
        raise HermesIndisponible("réponse vide du modèle")
    if choix.get("finish_reason") == "length":
        # Plutôt que de faire prononcer un mot coupé, on s'arrête à la dernière
        # phrase complète.
        contenu = _derniere_phrase_complete(contenu)
    return contenu


# ---------------------------------------------------------------------------
# Entrée publique
# ---------------------------------------------------------------------------


class HermesIndisponible(RuntimeError):
    """Levée quand Hermes ou son provider ne répond pas."""


def _derniere_phrase_complete(texte: str) -> str:
    """Tronque à la dernière ponctuation forte, pour ne pas dire un mot à moitié."""
    coupe = max(texte.rfind(c) for c in ".!?…")
    return texte[: coupe + 1].strip() if coupe > 20 else texte.strip()


def _nettoyer(texte: str) -> str:
    """Rend la phrase prononçable : pas de Markdown, pas de tirets de liste."""
    texte = texte.replace("**", "").replace("*", "").replace("`", "")
    texte = texte.replace("—", ",").replace("–", ",")
    lignes = [l.strip(" -•\t") for l in texte.splitlines()]
    return " ".join(l for l in lignes if l).strip()


async def repondre(texte: str, session_id: str = "defaut", mode: str = "rapide") -> dict:
    """Donne à Pepper la phrase à dire. Ne lève jamais : le robot doit parler.

    Retour : ``{"say", "mode", "duree_ms", "erreur"?}``. ``mode`` est le chemin
    réellement emprunté : ``rapide`` avec une ``erreur`` signale un secours.
    """
    debut = time.monotonic()
    texte = (texte or "").strip()
    if not texte:
        return {
            "say": "Je n'ai rien entendu. Peux-tu répéter ?",
            "mode": mode,
            "duree_ms": 0,
            "erreur": "texte vide",
        }

    session = _session(session_id)
    erreurs = []
    brut = ""
    if mode == "gateway":
        try:
            brut = await pont.demander(texte, session_id)
        except GatewayIndisponible as exc:
            erreurs.append(f"gateway : {exc}")
            mode = "rapide"
    if not brut:
        try:
            brut = await _repondre_rapide(texte, session)
        except (HermesIndisponible, httpx.HTTPError) as exc:
            erreurs.append(f"rapide : {exc or type(exc).__name__}")

    phrase = _nettoyer(brut)
    if phrase:
        # Retenu quel que soit le chemin : le secours garde le fil de l'échange.
        session.messages.append({"role": "user", "content": texte})
        session.messages.append({"role": "assistant", "content": phrase})

    resultat = {
        "say": phrase or REPLI,
        "mode": mode,
        "duree_ms": int((time.monotonic() - debut) * 1000),
    }
    if erreurs:
        resultat["erreur"] = " ; ".join(erreurs)
    return resultat


def etat() -> dict:
    """État lisible par /health, sans appeler le fournisseur."""
    r = reglages()
    return {
        "gateway": {"connecte": pont.connecte, "profil": PROFIL},
        "raisonnement": RAISONNEMENT or "auto",
        "provider": r.provider,
        "modele": r.modele,
        "cle": bool(r.cle),
        "sessions": sessions_actives(),
    }
