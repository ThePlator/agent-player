"""Keys, server address and the few settings Vesper remembers between launches.

Keys come from the repository's `.env` (the same file the Mac app reads), or from the
environment. They are held in memory only: never logged, never written to settings.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = os.environ.get("AGENT_PLAYER_URL", "http://127.0.0.1:7777").rstrip("/")
KEY_NAMES = ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY")
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "vesper"
SETTINGS_FILE = CONFIG_DIR / "settings.json"

VOICES = {  # ElevenLabs voice ids, as in the Mac app
    "Ananya": "fG9s0SXJb213f4UxVHyG",
    "Gaurav (warm)": "3LeCGabFP6aWC1JfuN45",
    "Taksh (deep, calm)": "qDuRKMlYmrm8trt5QyBn",
    "Sarah": "EXAVITQu4vr4xnSDxMaL",
    "Alice": "Xb7hH8MSUJpSbSDYk0k2",
    "George (British)": "JBFqnCBsd6RMkjVDRZzb",
}

DEFAULTS = {
    "speak": True,  # read answers aloud
    "conversation": True,  # after a reply, listen for your next sentence without a click
    "voice": "Ananya",
    "announce": True,  # speak one line when an agent needs you, finishes or gets stuck
    "stt_language": "hi",  # Deepgram: "hi" handles Hinglish best; "en" or "multi" also work
    "whisper_model": "small",  # offline fallback: tiny, base, small, medium
    "orb": None,  # [x, y] once dragged
}


def env_file() -> Path:
    return Path(os.environ.get("VESPER_ENV_FILE") or ROOT / ".env")


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#") or "=" not in entry:
            continue
        name, value = entry.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name and value:
            values[name] = value
    return values


def keys() -> dict[str, str]:
    """Only the speech keys, from .env first and then the environment."""
    try:
        found = parse_env(env_file().read_text())
    except OSError:
        found = {}
    return {k: found.get(k) or os.environ.get(k, "") for k in KEY_NAMES if found.get(k) or os.environ.get(k)}


class Settings:
    def __init__(self, path: Path = SETTINGS_FILE):
        self.path = path
        self.data = dict(DEFAULTS)
        try:
            saved = json.loads(path.read_text())
            self.data.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str):
        return self.data[key]

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        self.data[key] = value
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=2))
        except OSError:
            pass
