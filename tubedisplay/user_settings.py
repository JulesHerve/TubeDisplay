"""What the phone page saves: stations, home and the set-up hotspot's password.

Kept apart from config.yaml, so that file (which people edit by hand, and which
git tracks) is never rewritten by the app.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .config import StationConfig
from .models import Home, Place

log = logging.getLogger(__name__)


class UserSettings(BaseModel):
    stations: list[StationConfig] | None = None  # None = use config.yaml's
    home: Home | None = None
    places: list[Place] = []
    hotspot_password: str | None = None


class SettingsStore:
    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path else None
        self.data = self._load()

    def _load(self) -> UserSettings:
        if not self.path or not self.path.exists():
            return UserSettings()
        try:
            return UserSettings.model_validate_json(self.path.read_text())
        except (OSError, ValueError, ValidationError) as exc:
            log.warning("ignoring unreadable settings file %s: %s", self.path, exc.__class__.__name__)
            return UserSettings()

    def save(self) -> None:
        if not self.path:
            return
        tmp = Path(f"{self.path}.tmp")
        # Readable by the owner only: it holds a home postcode and a password.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.data.model_dump(mode="json", exclude_none=True), f, indent=2)
        tmp.replace(self.path)

    def hotspot_password(self) -> str:
        if not self.data.hotspot_password:
            # Digits, so it is easy to read off the screen and type on a phone.
            self.data.hotspot_password = "".join(secrets.choice("23456789") for _ in range(8))
            self.save()
        return self.data.hotspot_password
