"""Settings loaded from config.yaml, with the TfL key taken from the environment / .env."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

SUPPORTED_MODES = ("tube", "overground", "elizabeth-line", "dlr", "tram")
INPUT_ACTIONS = (
    "page-next",
    "page-prev",
    "station-next",
    "station-prev",
    "line-next",
    "line-prev",
)


class StationConfig(BaseModel):
    id: str | None = None
    name: str | None = None
    label: str | None = None
    lines: list[str] | None = None

    @model_validator(mode="after")
    def _needs_id_or_name(self) -> "StationConfig":
        if not self.id and not self.name:
            raise ValueError("each station needs an 'id' or a 'name'")
        return self


class Settings(BaseModel):
    app_key: str | None = None
    base_url: str = "https://api.tfl.gov.uk"
    modes: list[str] = Field(default_factory=lambda: list(SUPPORTED_MODES))
    status_interval: int = Field(60, ge=10)
    arrivals_interval: int = Field(30, ge=10)
    arrivals_limit: int = Field(10, ge=1, le=50)
    host: str = "127.0.0.1"
    port: int = 8000
    state_file: Path | None = Path("state.json")
    # What was set up from the phone page (stations, home). Overrides `stations`.
    user_file: Path | None = Path("settings.json")
    weather: bool = True  # needs a home postcode or a selected station
    # Let the phone page change the Pi's Wi-Fi, and open a set-up hotspot when
    # there is no network. Off unless asked for: it takes over the Wi-Fi.
    wifi_setup: bool = False
    stations: list[StationConfig] = Field(default_factory=list)
    # Physical buttons on a Raspberry Pi: action -> BCM GPIO pin number.
    buttons: dict[str, int] = Field(default_factory=dict)
    # Hold a button this long (seconds) to trigger its opposite action,
    # e.g. hold "station-next" for the previous station. 0 disables.
    button_hold_time: float = Field(1.0, ge=0)

    @field_validator("buttons")
    @classmethod
    def _check_buttons(cls, buttons: dict[str, int]) -> dict[str, int]:
        unknown = sorted(set(buttons) - set(INPUT_ACTIONS))
        if unknown:
            raise ValueError(f"unknown button actions {unknown}; choose from {list(INPUT_ACTIONS)}")
        if len(set(buttons.values())) != len(buttons):
            raise ValueError("each button needs its own GPIO pin")
        return buttons

    @field_validator("modes")
    @classmethod
    def _check_modes(cls, modes: list[str]) -> list[str]:
        unknown = sorted(set(modes) - set(SUPPORTED_MODES))
        if unknown:
            raise ValueError(f"unsupported modes {unknown}; choose from {list(SUPPORTED_MODES)}")
        if not modes:
            raise ValueError("at least one mode is required")
        return modes


def load_settings(path: str | Path | None = None) -> Settings:
    """Load config.yaml (or $TUBEDISPLAY_CONFIG) and the TFL_APP_KEY from env/.env."""
    load_dotenv()
    config_path = Path(path or os.environ.get("TUBEDISPLAY_CONFIG", "config.yaml"))
    data: dict = {}
    if config_path.exists():
        data = yaml.safe_load(config_path.read_text()) or {}
    key = os.environ.get("TFL_APP_KEY", "").strip()
    if key:
        data["app_key"] = key
    return Settings(**data)
