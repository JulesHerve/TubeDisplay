from __future__ import annotations

import asyncio

import pytest

from tubedisplay.wifi import HOTSPOT, WifiManager, split_terse


class FakePi:
    """Enough of nmcli, and of a Pi with one radio, to exercise the set-up."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.active: str | None = None  # active Wi-Fi connection
        self.ethernet = False
        self.radio = "ok"
        self.in_range = {"Home": "correct horse"}
        self.saved = {"home-profile": ("Home", "correct horse")}
        self.autoconnect = True
        self.broken = False
        self.log: list[tuple[str, ...]] = []

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        self._autoconnect()
        await asyncio.sleep(0)

    def _autoconnect(self) -> None:
        if self.active is None and self.autoconnect:
            for name, (ssid, password) in self.saved.items():
                if self.in_range.get(ssid) == password:
                    self.active = name

    async def run(self, *args: str) -> tuple[int, str]:
        self.log.append(args)
        if self.broken:
            return 8, "Error: NetworkManager is not running."
        a = list(args)
        if a[:3] == ["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
            state = {"off": "unavailable", "unmanaged": "unmanaged"}.get(self.radio)
            state = state or ("connected" if self.active else "disconnected")
            lines = [f"wlan0:wifi:{state}:{self.active or ''}", "lo:loopback:connected (externally):lo"]
            lines.append(f"eth0:ethernet:{'connected' if self.ethernet else 'unavailable'}:")
            return 0, "\n".join(lines)
        if "hotspot" in a:
            self.active = HOTSPOT
            return 0, ""
        if a[:2] == ["connection", "down"]:
            self.active = None
            return 0, ""
        if "connect" in a:
            ssid = a[a.index("connect") + 1]
            password = a[a.index("password") + 1] if "password" in a else ""
            if ssid not in self.in_range:
                return 10, f"Error: No network with SSID '{ssid}' found."
            name = a[a.index("name") + 1]
            self.saved[name] = (ssid, password)
            if self.in_range[ssid] != password:
                self.active = None
                return 4, "Error: Connection activation failed: Secrets were required, but not provided."
            self.active = name
            return 0, ""
        if a[:2] == ["connection", "delete"]:
            self.saved.pop(a[2], None)
            return 0, ""
        if "up" in a:
            self.active = a[-1]
            return 0, ""
        if "IN-USE,SIGNAL,SECURITY,SSID" in a:
            rows = [f" :{70 - i}:WPA2:{s}" for i, s in enumerate(self.in_range)]
            return 0, "\n".join([*rows, " :20:WPA2:Home", r" :50::Cafe\: free", " :90:WPA2:"])
        if "GENERAL.CONNECTION,IP4.ADDRESS" in a:
            return 0, "GENERAL.CONNECTION:x\nIP4.ADDRESS[1]:192.168.0.130/24"
        if "IN-USE,SSID" in a:
            return 0, f"*:{self.saved.get(self.active, ('',))[0]}\n :Cafe"
        if a[:3] == ["-t", "-f", "NAME"]:
            return 0, "\n".join(self.saved)
        if "802-11-wireless.ssid" in a:
            return 0, self.saved[a[-1]][0]
        return 0, ""


@pytest.fixture
def pi():
    return FakePi()


@pytest.fixture
async def wifi(pi):
    manager = WifiManager(
        lambda: "23456789", 8000, run=pi.run, available=True, monotonic=lambda: pi.now, sleep=pi.sleep
    )
    yield manager
    await manager.stop()


async def pass_time(wifi, pi, seconds):
    for _ in range(int(seconds // 15)):
        await pi.sleep(15)
        await wifi.check()


async def finish(wifi):
    while wifi._tasks:
        await asyncio.wait(set(wifi._tasks))


def test_split_terse():
    assert split_terse(r"*:70:WPA2:Caf\: the \\ bar") == ["*", "70", "WPA2", r"Caf: the \ bar"]


async def test_online_is_left_alone(wifi, pi):
    pi.active = "home-profile"
    await pass_time(wifi, pi, 3600)
    status = wifi.status()
    assert (status.mode, status.ssid) == ("online", "Home")
    assert status.setup_url == "http://192.168.0.130:8000/settings"
    assert wifi.for_screen() is None and status.hotspot_password is None
    assert not any("hotspot" in call or "down" in call for call in pi.log)


async def test_hotspot_opens_after_a_grace_period(wifi, pi):
    pi.in_range = {"New place": "password1"}
    await wifi.check()
    await pass_time(wifi, pi, 90)
    assert pi.active is None and wifi.for_screen() is None
    await pass_time(wifi, pi, 60)
    screen = wifi.for_screen()
    assert pi.active == HOTSPOT and screen.mode == "hotspot"
    assert (screen.hotspot_ssid, screen.hotspot_password) == ("TubeDisplay", "23456789")
    assert screen.setup_url == "http://10.42.0.1:8000/settings"
    assert [n.ssid for n in await wifi.networks()] == ["New place", "Cafe: free", "Home"]  # scanned before


@pytest.mark.parametrize("problem", ["broken", "off", "unmanaged", "ethernet"])
async def test_never_acts_when_unsure_or_wired(wifi, pi, problem):
    pi.in_range = {}
    if problem == "broken":
        pi.broken = True
    elif problem == "ethernet":
        pi.ethernet = True
    else:
        pi.radio = problem
    await pass_time(wifi, pi, 3600)
    assert pi.active is None and wifi.for_screen() is None


async def test_goes_back_when_the_router_does(wifi, pi):
    home, pi.in_range = pi.in_range, {}
    await pass_time(wifi, pi, 180)
    assert pi.active == HOTSPOT
    pi.in_range = home
    await pass_time(wifi, pi, 600)
    assert pi.active == "home-profile" and wifi.status().mode == "online"


async def test_hotspot_stays_while_a_phone_uses_it(wifi, pi):
    home, pi.in_range = pi.in_range, {}
    await pass_time(wifi, pi, 180)
    pi.in_range = home
    for _ in range(20):
        wifi.phone_seen()
        await pass_time(wifi, pi, 60)
    assert pi.active == HOTSPOT


async def test_connecting_from_the_hotspot(wifi, pi):
    pi.in_range = {"New place": "password1"}
    await pass_time(wifi, pi, 180)
    wifi.connect("New place", "password1")
    assert wifi.for_screen().mode == "connecting"
    await finish(wifi)
    assert pi.saved[pi.active] == ("New place", "password1")
    screen = wifi.for_screen()  # says so for a while
    assert (screen.mode, screen.ssid, screen.error) == ("online", "New place", None)
    pi.now += 60
    assert wifi.for_screen() is None


async def test_wrong_password_returns_to_the_hotspot(wifi, pi):
    pi.in_range = {"New place": "password1"}
    await pass_time(wifi, pi, 180)
    before = dict(pi.saved)
    wifi.connect("New place", "wrong-password")
    await finish(wifi)
    assert pi.active == HOTSPOT and pi.saved == before
    assert wifi.for_screen().error == "Wrong password?"


async def test_failed_change_returns_to_the_old_network(wifi, pi):
    pi.active = "home-profile"
    pi.in_range["Other"] = "password2"
    wifi.connect("Other", "wrong-password")
    await finish(wifi)
    assert pi.active == "home-profile"
    wifi.connect("Nowhere", "password3")
    await finish(wifi)
    assert pi.active == "home-profile" and wifi.status().error == "Nowhere wasn't found"


async def test_checks_before_connecting(wifi, pi):
    with pytest.raises(ValueError, match="8 characters"):
        wifi.connect("Home", "short")
    off = WifiManager(lambda: "", 8000, run=pi.run, available=False)
    with pytest.raises(ValueError):
        off.connect("Home", "password1")
    off.start()
    assert not off._tasks and off.status().available is False
