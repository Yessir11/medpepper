"""API du projet MedPepper — lot serveur (Florian).

Rôle : c'est le seul service qui parle au robot. Il reçoit l'audio, le fait
transcrire par Whisper en local, garde la trace en base, et renvoie au robot
ce qu'il doit dire.

Compatibilité : la boîte Choregraphe du POC (poc-pepper/) appelle
POST /whisper en multipart et lit `results[0].transcript`. On garde ce format
pour ne pas casser le POC ; tout changement passe par docs/contrats-api.md.
"""

from __future__ import annotations

import os
import tempfile
import uuid

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse

from app.transcribe import WhisperIndisponible, etat_modele, transcrire

app = FastAPI(
    title="MedPepper — API serveur",
    description="Réception audio, transcription locale, dialogue (Hermes) et pages tablette.",
    version="0.1.0",
)

# Extension acceptée : la boîte Record de Choregraphe écrit .ogg si l'on choisit
# « Front head microphone only (.ogg) », sinon .wav. Whisper décode les deux.
EXTENSIONS = {".ogg", ".wav", ".opus", ".mp3", ".flac", ".m4a"}


@app.get("/health")
def health() -> dict:
    """Sonde de disponibilité, utilisée par le robot et par les tests."""
    etat = etat_modele()
    return {"status": "ok", "whisper": etat["disponible"], "modele": etat["modele"]}


@app.post("/whisper")
async def whisper(file: UploadFile = File(...)) -> JSONResponse:
    """Reçoit un fichier audio et renvoie le transcript.

    Réponse (compatible POC) :
        {"results": [{"transcript": "..."}], "lang": "fr"}

    En cas d'échec de transcription, on répond quand même 200 avec un
    transcript vide : la boîte du robot demande alors de répéter au lieu de
    se figer (voir docs/contrats-api.md).
    """
    nom = file.filename or "audio.ogg"
    ext = os.path.splitext(nom)[1].lower()
    if ext not in EXTENSIONS:
        return JSONResponse(
            status_code=415,
            content={"erreur": f"format non pris en charge : {ext or 'inconnu'}"},
        )

    chemin = os.path.join(tempfile.gettempdir(), f"medpepper-{uuid.uuid4().hex}{ext}")
    try:
        with open(chemin, "wb") as tampon:
            while morceau := await file.read(1024 * 256):
                tampon.write(morceau)

        try:
            texte, langue = transcrire(chemin)
            erreur = None
        except WhisperIndisponible as exc:
            texte, langue, erreur = "", "fr", str(exc)

        corps = {"results": [{"transcript": texte}], "lang": langue}
        if erreur:
            corps["erreur"] = erreur
        return JSONResponse(status_code=200, content=corps)
    finally:
        # Aucun enregistrement conservé : le fichier disparaît, seul le texte reste.
        try:
            os.unlink(chemin)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# À brancher ensuite (voir docs/contrats-api.md) :
#   POST /api/evenement   pause, reprise, consentement, exercice terminé (journal)
#   GET  /tablette/{page} pages Jinja2/ES5 affichées par ALTabletService
#   POST /api/say         (ou GET /api/robot/commandes si on choisit le poll)
#                         ce que Pepper doit dire : {"say", "lang", "gesture"}
# ---------------------------------------------------------------------------
