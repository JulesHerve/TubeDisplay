"""Wi-Fi set-up from a phone, using NetworkManager's nmcli.

With no network for a couple of minutes, the Pi opens its own hotspot; the
screen shows how to join it, and the phone page then picks the real network.
A Pi has one radio, so while the hotspot is on it can't see whether the usual
Wi-Fi has come back: it stops the hotspot every few minutes to check, unless a
phone is using it.

If the state of the network can't be read for certain, nothing is changed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from .models import WifiNetwork, WifiStatus

log = logging.getLogger(__name__)

HOTSPOT = "tubedisplay-hotspot"  # NetworkManager's name for it
HOTSPOT_SSID = "TubeDisplay"
HOTSPOT_IP = "10.42.0.1"  # NetworkManager's default for a shared connection
OFFLINE_GRACE = 120.0
CHECK_EVERY = 15.0
HOTSPOT_RETRY = 300.0  # look for the usual Wi-Fi this often
RECONNECT_WAIT = 45.0
PHONE_ACTIVE = 180.0  # a phone on the page keeps the hotspot open
NOTICE = 45.0  # how long the screen shows "connected"

Runner = Callable[..., Awaitable[tuple[int, str]]]


async def run_nmcli(*args: str) -> tuple[int, str]:
    """Run nmcli; returns (exit code, output). Arguments are never logged: they
    can include a password."""
    process = await asyncio.create_subprocess_exec(
        "nmcli",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "LC_ALL": "C.UTF-8"},  # its messages are read, so in English
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 90)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        process.kill()
        await process.wait()
        raise
    return process.returncode or 0, output.decode(errors="replace")


def split_terse(line: str) -> list[str]:
    """Split a line of `nmcli -t` output, where ":" inside a value is "\\:"."""
    fields = re.split(r"(?<!\\):", line.replace("\\\\", "\0"))
    return [f.replace("\\:", ":").replace("\0", "\\") for f in fields]


@dataclass
class _Network:
    state: str  # online | offline | hotspot | unknown
    device: str | None = None  # the Wi-Fi device
    connection: str | None = None  # its active connection


class WifiManager:
    def __init__(
        self,
        password: Callable[[], str],
        port: int,
        run: Runner = run_nmcli,
        available: bool | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.available = shutil.which("nmcli") is not None if available is None else available
        self._password = password
        self._port = port
        self._run = run
        self._mono = monotonic
        self._sleep = sleep
        self._mode = "unknown"
        self._ssid: str | None = None
        self._error: str | None = None
        self._address: str | None = None
        self._offline_since: float | None = None
        self._hotspot_since: float | None = None
        self._phone_seen = float("-inf")
        self._notice_until = float("-inf")
        self._networks: list[WifiNetwork] = []
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    # -------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self.available:
            self._spawn(self._watch())

    async def stop(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _watch(self) -> None:
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Wi-Fi check failed: %s", exc.__class__.__name__)
            await self._sleep(CHECK_EVERY)

    # ----------------------------------------------------------------- status

    def phone_seen(self) -> None:
        self._phone_seen = self._mono()

    def status(self) -> WifiStatus:
        hotspot = self._mode == "hotspot"
        address = HOTSPOT_IP if hotspot else self._address
        return WifiStatus(
            available=self.available,
            mode=self._mode,
            ssid=self._ssid,
            error=self._error,
            hotspot_ssid=HOTSPOT_SSID if hotspot else None,
            hotspot_password=self._password() if hotspot else None,
            setup_url=f"http://{address}:{self._port}/settings" if address else None,
        )

    def for_screen(self) -> WifiStatus | None:
        """The status, only when the display should show it."""
        if not self.available:
            return None
        if self._mode in ("hotspot", "connecting") or self._mono() < self._notice_until:
            return self.status()
        return None

    async def _network(self) -> _Network:
        code, output = await self._run("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device")
        if code != 0:
            return _Network("unknown")
        wifi: list[str] | None = None
        online = False
        for line in output.splitlines():
            fields = split_terse(line)
            if len(fields) != 4 or fields[1] not in ("wifi", "ethernet"):
                continue
            _, kind, state, connection = fields
            if kind == "wifi" and wifi is None:
                wifi = fields
            if state.startswith("connected") and connection != HOTSPOT:
                online = True
        if wifi is None or wifi[2] == "unmanaged":
            return _Network("online" if online else "unknown")
        device, _, state, connection = wifi
        if online:
            return _Network("online", device, connection or None)
        if connection == HOTSPOT:
            return _Network("hotspot", device, connection)
        # "unavailable" is a radio that is switched off, or missing its country
        # setting: a hotspot wouldn't start either.
        return _Network("unknown" if state == "unavailable" else "offline", device)

    async def check(self) -> None:
        """Look at the network, and open or close the hotspot if need be."""
        if self._lock.locked():
            return  # busy connecting
        async with self._lock:
            network = await self._network()
            now = self._mono()
            if network.state == "unknown":
                self._mode, self._offline_since = "unknown", None
            elif network.state == "online":
                await self._online(network)
            elif network.state == "hotspot":
                self._mode = "hotspot"
                self._hotspot_since = self._hotspot_since or now
                quiet = now - self._phone_seen > PHONE_ACTIVE
                if quiet and now - self._hotspot_since > HOTSPOT_RETRY:
                    await self._look_for_usual_wifi(network)
            else:
                self._mode, self._ssid, self._address = "offline", None, None
                if self._offline_since is None:
                    self._offline_since = now
                elif now - self._offline_since >= OFFLINE_GRACE:
                    await self._open_hotspot(network)

    async def _online(self, network: _Network) -> None:
        self._mode, self._offline_since, self._hotspot_since = "online", None, None
        self._ssid = self._address = None
        if network.device:
            _, output = await self._run(
                "-t", "-f", "GENERAL.CONNECTION,IP4.ADDRESS", "device", "show", network.device
            )
            if match := re.search(r"^IP4\.ADDRESS\[1\]:([\d.]+)", output, re.MULTILINE):
                self._address = match.group(1)
            _, output = await self._run(
                "-t", "-f", "IN-USE,SSID", "device", "wifi", "list", "--rescan", "no"
            )
            for line in output.splitlines():
                fields = split_terse(line)
                if len(fields) == 2 and fields[0] == "*":
                    self._ssid = fields[1]

    # ---------------------------------------------------------------- hotspot

    async def _open_hotspot(self, network: _Network) -> None:
        # The radio can't scan once it is a hotspot, so list the networks first.
        await self._scan(network.device)
        code, _ = await self._run(
            "device", "wifi", "hotspot", "ifname", network.device or "wlan0", "con-name", HOTSPOT,
            "ssid", HOTSPOT_SSID, "password", self._password(),
        )  # fmt: skip
        now = self._mono()
        if code == 0:
            log.info("no network: opened the %s hotspot", HOTSPOT_SSID)
            # Never come back up by itself in place of the real network.
            await self._run("connection", "modify", HOTSPOT, "connection.autoconnect", "no")
            self._mode, self._hotspot_since = "hotspot", now
        else:
            log.warning("could not open the hotspot (nmcli exit code %s)", code)
            self._mode, self._offline_since = "offline", now  # try again later

    async def _look_for_usual_wifi(self, network: _Network) -> None:
        await self._run("connection", "down", HOTSPOT)
        waited = 0.0
        while waited < RECONNECT_WAIT:  # NetworkManager reconnects by itself
            await self._sleep(5)
            waited += 5
            found = await self._network()
            if found.state == "online":
                self._error = None
                await self._online(found)
                return
        self._hotspot_since = None
        await self._open_hotspot(network)

    # ------------------------------------------------------------ phone page

    async def _scan(self, device: str | None) -> None:
        args = ["-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list", "--rescan", "yes"]
        code, output = await self._run(*args, *(["ifname", device] if device else []))
        if code != 0:
            return
        best: dict[str, WifiNetwork] = {}
        for line in output.splitlines():
            fields = split_terse(line)
            if len(fields) != 4 or not fields[3] or fields[3] == HOTSPOT_SSID:
                continue
            in_use, signal, security, ssid = fields
            found = WifiNetwork(
                ssid=ssid,
                signal=int(signal or 0),
                secure=security not in ("", "--"),
                in_use=in_use == "*",
            )
            if ssid not in best or found.in_use or found.signal > best[ssid].signal:
                found.in_use = found.in_use or (ssid in best and best[ssid].in_use)
                best[ssid] = found
        self._networks = sorted(best.values(), key=lambda n: (not n.in_use, -n.signal))

    async def networks(self) -> list[WifiNetwork]:
        if not self._lock.locked():
            async with self._lock:
                network = await self._network()
                if network.state in ("online", "offline"):
                    await self._scan(network.device)
        return self._networks

    def connect(self, ssid: str, password: str) -> None:
        """Start connecting. This happens in the background: when it drops the
        hotspot, the phone that asked loses its connection too."""
        if not self.available:
            raise ValueError("Wi-Fi can't be set up from here")
        if self._mode == "connecting":
            raise ValueError("Already connecting")
        if password and not 8 <= len(password) <= 64:
            raise ValueError("Wi-Fi passwords have at least 8 characters")
        self._mode, self._ssid, self._error = "connecting", ssid, None
        self._spawn(self._connect(ssid, password))

    async def _connect(self, ssid: str, password: str) -> None:
        async with self._lock:
            self._mode, self._ssid = "connecting", ssid
            try:
                error = await self._try_connect(ssid, password)
            except Exception as exc:
                log.warning("connecting to Wi-Fi failed: %s", exc.__class__.__name__)
                error = "Something went wrong"
            self._error = error
            self._notice_until = self._mono() + NOTICE
            self._mode = "unknown"  # until the check below
        await self.check()

    async def _try_connect(self, ssid: str, password: str) -> str | None:
        """Returns what went wrong, or None. On failure the Pi goes back to how
        it was: the previous network, or the hotspot."""
        before = await self._network()
        device = before.device or "wlan0"
        known = any(n.ssid == ssid for n in self._networks)
        # A new, uniquely named profile, so a wrong password can't spoil a
        # working one.
        profile = f"tubedisplay-{int(time.time())}"
        if before.state == "hotspot":
            await self._sleep(2)  # let the phone get its reply
            await self._run("connection", "down", HOTSPOT)
        args = ["-w", "45", "device", "wifi", "connect", ssid]
        args += ["password", password] if password else []
        args += ["ifname", device, "name", profile] + ([] if known else ["hidden", "yes"])
        code, output = 1, ""
        for _ in range(3):
            # Right after being a hotspot the radio hasn't seen any networks yet.
            await self._run("device", "wifi", "rescan", "ifname", device)
            await self._sleep(4)
            code, output = await self._run(*args)
            if code == 0 or "No network with SSID" not in output:
                break
        if code == 0:
            await self._forget_old_profiles(keep=profile)
            log.info("connected to a new Wi-Fi network")
            return None
        await self._run("connection", "delete", profile)
        if before.state == "hotspot":
            await self._open_hotspot(before)
        elif before.connection:
            await self._run("-w", "45", "connection", "up", before.connection)
        if "No network with SSID" in output:
            return f"{ssid} wasn't found"
        if re.search(r"secrets|password|802-11|psk", output, re.IGNORECASE):
            return "Wrong password?"
        return f"Couldn't connect to {ssid}"

    async def _forget_old_profiles(self, keep: str) -> None:
        """Drop earlier profiles made here for the same network (an old password)."""
        async def ssid_of(name: str) -> str:
            _, output = await self._run("-g", "802-11-wireless.ssid", "connection", "show", name)
            return output.strip()

        _, output = await self._run("-t", "-f", "NAME", "connection", "show")
        names = [split_terse(line)[0] for line in output.splitlines()]
        old = [n for n in names if re.fullmatch(r"tubedisplay-\d+", n) and n != keep]
        if old:
            current = await ssid_of(keep)
            for name in old:
                if await ssid_of(name) == current:
                    await self._run("connection", "delete", name)
