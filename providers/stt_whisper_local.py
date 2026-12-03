"""
Local Whisper STT provider using faster-whisper bindings for offline audio transcription.
Compliant with providers/base.py for STT capabilities.
"""
from __future__ import annotations

import numpy as np
from typing import Optional

from .base import DEFAULT_CAPS, Field


class WhisperLocalSTT:
    """Offline audio transcription provider using faster-whisper."""

    def __init__(self, cfg: dict):
        self.model_name = (cfg.get("model_size") or "base").strip()
        self.language = (cfg.get("language") or "").strip().lower()
        self.device = (cfg.get("device") or "auto").strip().lower()
        self.compute_type = (cfg.get("compute_type") or "int8").strip()
        self._model = None
        self.caps = dict(DEFAULT_CAPS)
        self.caps["audio_in"] = True

    def _load_model(self):
        if self._model is not None:
            return self._model

        from faster_whisper import WhisperModel
        import os

        dev = self.device
        if dev == "auto":
            try:
                import torch
                dev = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception:
                dev = "cpu"

        comp = self.compute_type
        if dev == "cpu" and comp == "float16":
            comp = "int8"

        print(f"[STT Local] Loading Whisper model '{self.model_name}' on {dev} ({comp})...")
        try:
            self._model = WhisperModel(self.model_name, device=dev, compute_type=comp)
        except Exception as _first_err:
            _e = str(_first_err).lower()
            _offline_keywords = (
                "offline", "not found", "cache", "localentry",
                "does not exist", "outgoing", "local_files_only",
            )
            if any(k in _e for k in _offline_keywords):
                print(f"[STT Local] Whisper '{self.model_name}' not in local cache — downloading (one-time, internet required)...")
                os.environ.pop("HF_HUB_OFFLINE", None)
                os.environ.pop("TRANSFORMERS_OFFLINE", None)
                os.environ.pop("HF_DATASETS_OFFLINE", None)
                try:
                    self._model = WhisperModel(self.model_name, device=dev, compute_type=comp)
                except Exception as _dl_err:
                    raise RuntimeError(
                        f"Whisper local model '{self.model_name}' download failed.\n"
                        f"Internet access is required the first time to download the speech model.\n"
                        f"Details: {_dl_err}"
                    ) from _dl_err
            else:
                raise
        return self._model

    def transcribe(self, audio: np.ndarray) -> str:
        """Transcribe a float32 mono 16 kHz numpy array into text."""
        model = self._load_model()
        lang = None if (not self.language or self.language == "auto") else self.language

        try:
            segments, _ = model.transcribe(
                audio,
                language=lang,
                beam_size=1,
                best_of=1,
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300},
            )
            return " ".join(s.text for s in segments).strip()
        except Exception as e:
            print(f"[STT Local] Transcription error: {e}")
            raise RuntimeError(f"Local Whisper transcription failed: {e}") from e

    def probe(self) -> tuple[bool, str]:
        """Probe local Whisper capability."""
        try:
            self._load_model()
            return True, f"Whisper local model '{self.model_name}' is loaded and ready."
        except Exception as e:
            return False, f"Could not initialize local Whisper model: {e}"


def _make(cfg: dict) -> WhisperLocalSTT:
    return WhisperLocalSTT(cfg)


PROVIDER = {
    "id": "stt_whisper_local",
    "kind": "stt",
    "label": "Whisper Local (Offline STT)",
    "hint": "Offline speech-to-text using faster-whisper bindings on local hardware",
    "requires": ("faster_whisper", "numpy"),
    "catalog": (
        {"id": "whisper_local", "label": "faster-whisper", "note": "Local offline STT engine", "local": True, "values": {}},
    ),
    "needs": (
        Field("model_size", "Model Size", default="base", required=True,
              hint="tiny, base, small, medium, large-v3"),
        Field("language", "Language", default="auto", required=False,
              hint="Language code (e.g. 'en', 'ta') or 'auto' for auto-detection"),
        Field("device", "Compute Device", default="auto", required=False,
              hint="auto, cpu, cuda"),
        Field("compute_type", "Compute Type", default="int8", required=False,
              hint="int8, float16, float32"),
    ),
    "caps": {"audio_in": True},
    "factory": _make,
}


def available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False
