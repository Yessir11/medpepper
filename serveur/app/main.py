"""API du projet MedPepper, lot serveur (Florian).

Rôle : c'est le seul service qui parle au robot. Il reçoit l'audio, le fait
transcrire par Whisper en local, interroge Hermes, et renvoie au robot la
phrase qu'il doit dire. Le robot ne décide de rien.

Trois portes, toutes en texte et JSON :

    POST /whisper        le .ogg de Pepper  ->  transcript          (format du POC)
    POST /api/hermes     du texte           ->  la phrase à dire    (gateway Hermes)
    POST /api/pepper     le .ogg de Pepper  ->  la phrase à dire    (Whisper + Hermes)

Compatibilité : la boîte Choregraphe du POC appelle POST /whisper en multipart
et lit ``results[0].transcript``. Ce format ne bouge pas. ``/api/pepper`` le
reprend d'ailleurs à l'identique et y ajoute ``say``, pour qu'une seule boîte
suffise côté robot. Tout changement passe par docs/contrats-api.md.
"""

from __future__ import annotations

import asyncio
import os
import time

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import hermes_client
from app.hermes_gateway import GatewayIndisponible
from app.transcribe import WhisperIndisponible, etat_modele, prechauffer, transcrire

app = FastAPI(
    title="MedPepper, API serveur",
    description="Réception audio, transcription locale (Whisper) et dialogue (Hermes).",
    version="0.2.0",
)

# Extension acceptée : la boîte Record de Choregraphe écrit .ogg si l'on choisit
# « Front head microphone only (.ogg) », sinon .wav. Whisper décode les deux.
EXTENSIONS = {".ogg", ".wav", ".opus", ".mp3", ".flac", ".m4a", ".oga", ".webm"}

# Pepper poste en « application/octet-stream » avec un nom de fichier bricolé :
# on reconnaît aussi le format à ses premiers octets.
SIGNATURES = (b"OggS", b"RIFF", b"ID3", b"fLaC", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")

# Un tour de parole fait quelques centaines de kilo-octets : au-delà, on refuse.
TAILLE_MAX = int(os.environ.get("AUDIO_TAILLE_MAX", str(25 * 1024 * 1024)))

# Chemin pris par /api/pepper : "rapide" (direct) ou "gateway" (agent Hermes).
MODE_PEPPER = os.environ.get("HERMES_MODE_PEPPER", "rapide").strip().lower()


@app.on_event("startup")
async def demarrage() -> None:
    """Précharge le modèle et ouvre la connexion au provider : le premier tour de
    parole du robot ne doit pas payer le démarrage."""
    whisper = await asyncio.to_thread(prechauffer)
    cerveau = await hermes_client.prechauffer()
    gateway = await hermes_client.prechauffer_gateway()
    print(f"[medpepper] whisper : {whisper}")
    print(f"[medpepper] direct  : {cerveau}")
    print(f"[medpepper] gateway : {gateway}", flush=True)


@app.on_event("shutdown")
async def extinction() -> None:
    await hermes_client.fermer()


def _audio_recevable(nom: str, contenu: bytes) -> str | None:
    """Renvoie None si l'audio est recevable, sinon la raison du refus."""
    if not contenu:
        return "fichier vide"
    if len(contenu) > TAILLE_MAX:
        return f"fichier trop volumineux ({len(contenu)} octets)"
    ext = os.path.splitext(nom)[1].lower()
    if ext in EXTENSIONS:
        return None
    if contenu[:4].startswith(SIGNATURES) or contenu[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return None
    return f"format non pris en charge : {ext or 'inconnu'}"


async def _transcrire(fichier: UploadFile) -> tuple[str, str, str | None, int]:
    """Lit le fichier reçu et le transcrit en mémoire.

    Renvoie ``(texte, langue, erreur, duree_ms)``. L'audio n'est jamais écrit sur
    le disque et le tampon est relâché dès la transcription faite.
    """
    debut = time.monotonic()
    contenu = await fichier.read()
    refus = _audio_recevable(fichier.filename or "audio.ogg", contenu)
    if refus:
        return "", "fr", refus, int((time.monotonic() - debut) * 1000)
    try:
        # Dans un thread : la transcription est bloquante, la boucle doit rester libre.
        texte, langue = await asyncio.to_thread(transcrire, contenu)
        erreur = None
    except WhisperIndisponible as exc:
        texte, langue, erreur = "", "fr", str(exc)
    except Exception as exc:  # audio illisible, codec inattendu
        texte, langue, erreur = "", "fr", f"audio illisible : {exc}"
    finally:
        del contenu
    return texte, langue, erreur, int((time.monotonic() - debut) * 1000)


# ---------------------------------------------------------------------------
# Santé
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict:
    """Sonde de disponibilité, utilisée par le robot, l'autre PC et les tests."""
    etat = etat_modele()
    return {
        "status": "ok",
        "whisper": etat["disponible"],
        "modele": etat["modele"],
        "detail_whisper": etat,
        "hermes": hermes_client.etat(),
    }


# ---------------------------------------------------------------------------
# 1. Whisper seul, inchangé pour le POC
# ---------------------------------------------------------------------------


@app.post("/whisper")
async def whisper(file: UploadFile = File(...)) -> JSONResponse:
    """Reçoit un fichier audio et renvoie le transcript.

    Réponse (compatible POC) :
        {"results": [{"transcript": "..."}], "lang": "fr"}

    En cas d'échec de transcription, on répond quand même 200 avec un transcript
    vide : la boîte du robot demande alors de répéter au lieu de se figer.
    """
    texte, langue, erreur, duree = await _transcrire(file)
    if erreur and erreur.startswith("format non pris en charge"):
        return JSONResponse(status_code=415, content={"erreur": erreur})

    corps: dict = {"results": [{"transcript": texte}], "lang": langue, "duree_ms": duree}
    if erreur:
        corps["erreur"] = erreur
    return JSONResponse(status_code=200, content=corps)


# ---------------------------------------------------------------------------
# 2. Hermes seul : l'autre PC envoie du texte, reçoit du JSON
# ---------------------------------------------------------------------------


class Demande(BaseModel):
    texte: str
    session_id: str = "defaut"


@app.post("/api/hermes")
async def hermes(demande: Demande) -> JSONResponse:
    """Texte en entrée, phrase à dire en sortie, via le gateway Hermes.

    Entrée : {"texte": "j'ai mal au dos", "session_id": "12"}
    Sortie : {"say": "...", "lang": "fr", "gesture": "explain",
              "attendre_fin": true, "mode": "gateway", "duree_ms": 700}

    Si le gateway ne répond pas, le chemin direct prend le relais : ``mode``
    vaut alors ``rapide`` et ``erreur`` dit pourquoi.
    """
    reponse = await hermes_client.repondre(demande.texte, demande.session_id, mode="gateway")
    return JSONResponse(status_code=200, content=_enveloppe(reponse, demande.texte))


# ---------------------------------------------------------------------------
# 3. La chaîne complète : le .ogg de Pepper, la phrase en retour
# ---------------------------------------------------------------------------


@app.post("/api/pepper")
async def pepper(
    file: UploadFile = File(...),
    session_id: str = Form("defaut"),
    mode: str = Form(MODE_PEPPER),
) -> JSONResponse:
    """Pepper envoie son enregistrement, le serveur renvoie ce qu'il doit dire.

    Whisper transcrit, Hermes répond, une seule requête HTTP pour le robot.
    La réponse contient à la fois ``results[0].transcript`` (le format que la
    boîte du POC sait déjà lire) et ``say`` (la phrase à prononcer).
    """
    if mode not in hermes_client.MODES:
        raise HTTPException(422, f"mode inconnu, attendu : {', '.join(hermes_client.MODES)}")
    debut = time.monotonic()
    texte, langue, erreur, duree_whisper = await _transcrire(file)
    if erreur and erreur.startswith("format non pris en charge"):
        return JSONResponse(status_code=415, content={"erreur": erreur})

    if not texte:
        # Rien de compris : le robot demande de répéter, il ne se fige pas.
        corps = {
            "results": [{"transcript": ""}],
            "transcript": "",
            "lang": langue,
            "say": "Je n'ai pas bien entendu. Peux-tu répéter ?",
            "gesture": "explain",
            "attendre_fin": True,
            "duree_ms": {"whisper": duree_whisper, "hermes": 0, "total": duree_whisper},
        }
        if erreur:
            corps["erreur"] = erreur
        return JSONResponse(status_code=200, content=corps)

    reponse = await hermes_client.repondre(texte, session_id=session_id, mode=mode)
    corps = _enveloppe(reponse, texte, langue=langue)
    corps["results"] = [{"transcript": texte}]
    corps["duree_ms"] = {
        "whisper": duree_whisper,
        "hermes": reponse["duree_ms"],
        "total": int((time.monotonic() - debut) * 1000),
    }
    return JSONResponse(status_code=200, content=corps)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


@app.delete("/api/session/{session_id}")
async def oublier_session(session_id: str) -> dict:
    """Vide la mémoire de conversation : nouveau patient, nouveau bilan."""
    try:
        return {"oubliee": await hermes_client.oublier(session_id), "session_id": session_id}
    except GatewayIndisponible as exc:
        raise HTTPException(503, f"conversation non supprimée côté Hermes : {exc}") from exc


def _enveloppe(reponse: dict, texte: str, langue: str = "fr") -> dict:
    """Forme de sortie commune, conforme à docs/contrats-api.md §3."""
    corps = {
        "say": reponse["say"],
        "lang": langue,
        "gesture": "explain",
        "attendre_fin": True,
        "transcript": texte,
        "mode": reponse["mode"],
        "duree_ms": reponse["duree_ms"],
    }
    if reponse.get("erreur"):
        corps["erreur"] = reponse["erreur"]
    return corps
