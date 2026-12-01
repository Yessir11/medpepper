"""Transcription locale — faster-whisper, aucun envoi vers le cloud.

Le modèle est chargé une seule fois, à la première requête : inutile de payer
le coût mémoire tant que personne ne parle au robot.
"""

from __future__ import annotations

import os
import threading

MODELE = os.environ.get("WHISPER_MODEL", "large-v3")
DEVICE = os.environ.get("WHISPER_DEVICE", "auto")
CALCUL = os.environ.get("WHISPER_COMPUTE", "int8")


class WhisperIndisponible(RuntimeError):
    """Levée quand faster-whisper ou le modèle ne sont pas disponibles."""


_verrou = threading.Lock()
_modele = None


def _charger():
    """Charge le modèle paresseusement, une seule fois, et le garde en mémoire."""
    global _modele
    if _modele is not None:
        return _modele
    with _verrou:
        if _modele is not None:
            return _modele
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - dépend de l'installation
            raise WhisperIndisponible("faster-whisper n'est pas installé") from exc
        try:
            _modele = WhisperModel(MODELE, device=DEVICE, compute_type=CALCUL)
        except Exception as exc:  # modèle absent, GPU indisponible, etc.
            raise WhisperIndisponible(f"modèle {MODELE} indisponible : {exc}") from exc
        return _modele


def etat_modele() -> dict:
    """État lisible par /health, sans charger le modèle si ce n'est pas nécessaire."""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return {"disponible": False, "modele": MODELE, "raison": "faster-whisper absent"}
    return {"disponible": True, "modele": MODELE}


def transcrire(chemin: str) -> tuple[str, str]:
    """Transcrit un fichier audio et renvoie (texte, langue détectée)."""
    modele = _charger()
    segments, info = modele.transcribe(
        chemin,
        language=None,          # détection automatique, mais on privilégie le français
        vad_filter=True,        # coupe les silences : utile sur un micro de robot
        beam_size=5,
    )
    texte = " ".join(segment.text.strip() for segment in segments).strip()
    return texte, (info.language or "fr")
