"""Transcription locale avec faster-whisper, aucun envoi vers le cloud.

Le modèle est chargé une seule fois. ``prechauffer()`` le charge au démarrage du
serveur pour que le premier tour de parole du robot ne paie pas le chargement.

L'audio n'est jamais écrit sur le disque : le ``.ogg`` envoyé par Pepper est
décodé depuis la mémoire, puis le tampon est libéré. Seul le texte subsiste.

Le décodage passe par ffmpeg plutôt que par PyAV : faster-whisper 1.2.1 appelle
``av.open(metadata_errors=...)``, argument retiré de PyAV 19, et PyAV < 15 n'a pas
de roue pour Python 3.14. ffmpeg est de toute façon installé par
``hermes/install-hermes.sh``, il décode l'Opus du robot nativement, et le signal
lui est transmis par un tube : l'audio ne touche jamais le disque.

Réglages (variables d'environnement) :
    WHISPER_MODEL    base (défaut) · small si l'on préfère la précision
                     · large-v3 sur la machine à GPU
    WHISPER_DEVICE   auto · cpu · cuda
    WHISPER_COMPUTE  int8 (défaut CPU) · float16 (GPU)
    WHISPER_LANG     fr (défaut) · vide pour laisser détecter, plus lent
    WHISPER_BEAM     1 (défaut, le plus rapide) · 5 pour plus de précision
    WHISPER_THREADS  0 (défaut ctranslate2) · un entier pour forcer
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from typing import BinaryIO

# base par défaut : mesuré 665 ms contre 2 224 ms pour small sur le même extrait,
# pour une transcription très proche. WHISPER_MODEL=small privilégie la précision.
# La machine à GPU (T1000) passe WHISPER_MODEL=large-v3 et WHISPER_COMPUTE=float16.
MODELE = os.environ.get("WHISPER_MODEL", "base")
DEVICE = os.environ.get("WHISPER_DEVICE", "auto")
CALCUL = os.environ.get("WHISPER_COMPUTE", "int8")

# Le projet est francophone : fixer la langue évite la passe de détection.
LANGUE = (os.environ.get("WHISPER_LANG", "fr") or "").strip() or None
BEAM = int(os.environ.get("WHISPER_BEAM", "1"))
# 0 laisse ctranslate2 décider : mesuré aussi rapide que 6 ou 12 threads forcés.
THREADS = int(os.environ.get("WHISPER_THREADS", "0"))


class WhisperIndisponible(RuntimeError):
    """Levée quand faster-whisper ou le modèle ne sont pas disponibles."""


_verrou = threading.Lock()
_modele = None
_charge_ms: int | None = None


def _charger():
    """Charge le modèle paresseusement, une seule fois, et le garde en mémoire."""
    global _modele, _charge_ms
    if _modele is not None:
        return _modele
    with _verrou:
        if _modele is not None:
            return _modele
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - dépend de l'installation
            raise WhisperIndisponible("faster-whisper n'est pas installé") from exc
        debut = time.monotonic()
        try:
            # D'abord le cache local : pas d'attente réseau si le modèle est déjà là.
            try:
                _modele = WhisperModel(
                    MODELE, device=DEVICE, compute_type=CALCUL,
                    cpu_threads=THREADS, local_files_only=True,
                )
            except Exception:
                _modele = WhisperModel(
                    MODELE, device=DEVICE, compute_type=CALCUL, cpu_threads=THREADS
                )
        except Exception as exc:  # modèle absent, GPU indisponible, etc.
            raise WhisperIndisponible(f"modèle {MODELE} indisponible : {exc}") from exc
        _charge_ms = int((time.monotonic() - debut) * 1000)
        return _modele


def prechauffer() -> dict:
    """Charge le modèle au démarrage. Ne lève pas : l'API doit pouvoir démarrer
    même sans Whisper, /health dira ce qui manque."""
    try:
        _charger()
        return {"prechauffe": True, "modele": MODELE, "charge_ms": _charge_ms}
    except WhisperIndisponible as exc:
        return {"prechauffe": False, "modele": MODELE, "raison": str(exc)}


def etat_modele() -> dict:
    """État lisible par /health, sans charger le modèle si ce n'est pas nécessaire."""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return {"disponible": False, "modele": MODELE, "raison": "faster-whisper absent"}
    return {
        "disponible": True,
        "modele": MODELE,
        "charge": _modele is not None,
        "charge_ms": _charge_ms,
        "device": DEVICE,
        "calcul": CALCUL,
        "langue": LANGUE or "détection",
        "beam": BEAM,
        "threads": THREADS or "auto",
        "ffmpeg": FFMPEG,
    }


FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")

# Whisper travaille en 16 kHz mono.
ECHANTILLONNAGE = 16000


def _decoder(contenu: bytes):
    """Décode des octets audio en signal mono 16 kHz, via ffmpeg et un tube.

    Renvoie un tableau numpy float32, celui qu'attend faster-whisper ; en lui
    donnant déjà le signal, on contourne son propre décodeur PyAV.
    """
    if not FFMPEG:
        raise WhisperIndisponible("ffmpeg introuvable : impossible de décoder l'audio du robot")
    try:
        import numpy as np
    except ImportError as exc:  # installé avec faster-whisper
        raise WhisperIndisponible("numpy absent") from exc

    acheve = subprocess.run(
        [
            FFMPEG, "-nostdin", "-loglevel", "error",
            "-i", "pipe:0",
            "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", str(ECHANTILLONNAGE),
            "pipe:1",
        ],
        input=contenu,
        capture_output=True,
        timeout=float(os.environ.get("FFMPEG_TIMEOUT", "30")),
    )
    if acheve.returncode != 0 or not acheve.stdout:
        detail = (acheve.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise ValueError(f"audio illisible par ffmpeg : {detail[-1] if detail else 'sortie vide'}")
    return np.frombuffer(acheve.stdout, dtype="<f4").copy()


def transcrire(source: str | bytes | BinaryIO) -> tuple[str, str]:
    """Transcrit un chemin, des octets ou un flux, et renvoie (texte, langue).

    Pepper envoie le contenu du fichier : on passe les octets directement, sans
    passer par le disque.
    """
    modele = _charger()
    if isinstance(source, bytes):
        audio = _decoder(source)
    elif isinstance(source, str):
        with open(source, "rb") as f:
            audio = _decoder(f.read())
    else:
        audio = _decoder(source.read())

    segments, info = modele.transcribe(
        audio,
        language=LANGUE,              # fr par défaut : pas de passe de détection
        vad_filter=True,              # coupe les silences : utile sur un micro de robot
        beam_size=BEAM,
        condition_on_previous_text=False,  # chaque tour est indépendant, et c'est plus rapide
    )
    texte = " ".join(segment.text.strip() for segment in segments).strip()
    return texte, (getattr(info, "language", None) or LANGUE or "fr")
