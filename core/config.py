"""
Configuration & Environment Settings for AIRWRITE Ultimate.

- Loads optional external AI API keys strictly from environment variables or user-configured
  local settings (never hardcodes secrets).
- Manages runtime paths (SQLite DB, saved notes, autosave, recordings, models).
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any, Dict


BASE_DIR = Path(__file__).resolve().parent.parent
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
WRITABLE_ROOT = Path("/tmp/airwrite") if IS_VERCEL else BASE_DIR

DATA_DIR = WRITABLE_ROOT / "data"
SAVED_NOTES_DIR = WRITABLE_ROOT / "saved_notes"
RECORDINGS_DIR = DATA_DIR / "recordings"
AUTOSAVE_DIR = DATA_DIR / "autosave"
MODEL_DIR = WRITABLE_ROOT / "models"
SETTINGS_FILE = DATA_DIR / "app_settings.json"
DB_PATH = DATA_DIR / "airwrite.db"

for _d in (DATA_DIR, SAVED_NOTES_DIR, RECORDINGS_DIR, AUTOSAVE_DIR, MODEL_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def get_flask_secret_key() -> str:
    env_key = os.environ.get("AIRWRITE_SECRET_KEY")
    if env_key:
        return env_key
    secret_file = DATA_DIR / ".flask_secret"
    if secret_file.exists():
        val = secret_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    generated = secrets.token_hex(32)
    secret_file.write_text(generated, encoding="utf-8")
    return generated


DEFAULT_APP_SETTINGS: Dict[str, Any] = {
    "workspace_mode": "studio",  # studio | classroom | office
    "ocr_language": "en",        # en | hi
    "autosave_enabled": True,
    "autosave_interval_sec": 15,
    "shape_autocorrect": False,
    "voice_language": "en-US",
    "gesture_shortcuts": {
        "DRAW": "draw",
        "PAUSE": "pause",
        "ERASER": "eraser",
        "POINTER": "pointer",
        "SWIPE_LEFT": "next_slide",
        "SWIPE_RIGHT": "prev_slide",
        "THREE_FINGERS": "undo",
        "ROCK_ON": "toggle_theme",
    },
    "ai_provider": "local",      # local | openai | gemini (via env var or runtime key)
}


class SettingsStore:
    """Persists non-secret application preferences; API keys stay in env or memory-only runtime override."""

    def __init__(self, path: Path = SETTINGS_FILE) -> None:
        self._path = path
        self._runtime_api_key: str = ""
        self._settings: Dict[str, Any] = json.loads(json.dumps(DEFAULT_APP_SETTINGS))
        self.load()

    def load(self) -> Dict[str, Any]:
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    if k == "gesture_shortcuts" and isinstance(v, dict):
                        self._settings["gesture_shortcuts"].update(v)
                    elif k in self._settings:
                        self._settings[k] = v
            except (OSError, json.JSONDecodeError):
                pass
        return self.get_all()

    def save(self) -> Dict[str, Any]:
        self._path.write_text(json.dumps(self._settings, indent=2), encoding="utf-8")
        return self.get_all()

    def get_all(self) -> Dict[str, Any]:
        out = json.loads(json.dumps(self._settings))
        out["has_external_api_key"] = bool(self.get_ai_api_key())
        return out

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        if "ai_api_key" in patch:
            key = str(patch.pop("ai_api_key") or "").strip()
            self._runtime_api_key = key
        for k, v in patch.items():
            if k == "gesture_shortcuts" and isinstance(v, dict):
                self._settings["gesture_shortcuts"].update(v)
            elif k in self._settings:
                self._settings[k] = v
        return self.save()

    def get_ai_api_key(self) -> str:
        return (
            self._runtime_api_key
            or os.environ.get("AIRWRITE_AI_API_KEY", "")
            or os.environ.get("OPENAI_API_KEY", "")
            or os.environ.get("GEMINI_API_KEY", "")
        ).strip()
