"""Persistent app settings (folder paths), stored as JSON next to the app."""

from __future__ import annotations

import json
from pathlib import Path

SETTINGS_PATH = Path(__file__).with_name("settings.json")

DEFAULTS = {"left_path": "", "right_path": ""}


def load() -> dict[str, str]:
    """Return saved paths, falling back to defaults on missing/corrupt file."""
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    return {key: str(data.get(key, "")) for key in DEFAULTS}


def save(left_path: str, right_path: str) -> None:
    payload = {"left_path": left_path, "right_path": right_path}
    SETTINGS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
