"""Physical push buttons on Raspberry Pi GPIO pins.

Each button is wired between a GPIO pin and GND; the Pi's internal pull-up
resistors are used, so no other parts are needed. A short press triggers the
configured action; holding it triggers the opposite one (next <-> prev).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .service import DisplayService

log = logging.getLogger(__name__)

_OPPOSITE = {"next": "prev", "prev": "next"}


def opposite(action: str) -> str:
    kind, direction = action.split("-")
    return f"{kind}-{_OPPOSITE[direction]}"


class _Press:
    """Tells a short press from a hold: fire on release unless it was held."""

    def __init__(self, action: str, fire) -> None:
        self.action = action
        self.fire = fire
        self.held = False

    def pressed(self) -> None:
        self.held = False

    def hold(self) -> None:
        self.held = True
        self.fire(opposite(self.action))

    def released(self) -> None:
        if not self.held:
            self.fire(self.action)


def start_buttons(
    service: DisplayService,
    loop: asyncio.AbstractEventLoop,
    pins: dict[str, int],
    hold_time: float = 1.0,
) -> list[Any]:
    """Attach gpiozero buttons; returns them so they stay alive."""
    from gpiozero import Button  # imported lazily: only exists on a Pi

    def fire(action: str) -> None:
        future = asyncio.run_coroutine_threadsafe(service.handle_input(action), loop)
        future.add_done_callback(
            lambda f: f.exception() and log.warning("button %s failed: %s", action, f.exception())
        )

    buttons = []
    for action, pin in pins.items():
        press = _Press(action, fire)
        button = Button(pin, pull_up=True, bounce_time=0.05, hold_time=hold_time or 1.0)
        button.when_pressed = press.pressed
        button.when_released = press.released
        if hold_time:
            button.when_held = press.hold
        buttons.append(button)
        log.info("button on GPIO%d -> %s", pin, action)
    return buttons
