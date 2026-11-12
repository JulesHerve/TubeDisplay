from __future__ import annotations

from tubedisplay.buttons import _Press, opposite
from tubedisplay.diagram import build_window, locate_train

# District line around Earl's Court (outbound order, simplified IDs).
MAIN = ["BCT", "WKN", "ECT", "GRD", "SKN"]
EDGWARE = ["BCT", "WKN", "ECT", "HSK", "NHG"]
WIMBLEDON = ["FBY", "WBT", "ECT", "GRD", "SKN"]


def test_window_picks_most_common_neighbours():
    window = build_window([MAIN, EDGWARE, WIMBLEDON, MAIN], {"ECT"}, span=2)
    # Onward stations on top, like the mock-up: South Ken at the top.
    assert window.stations == ["SKN", "GRD", "ECT", "WKN", "BCT"]
    assert window.current_index == 2


def test_window_prefers_longer_chains_and_handles_termini():
    short = ["ECT", "GRD"]  # a short working starting at the station
    window = build_window([short, ["WKN", "ECT", "GRD"]], {"ECT"}, span=2)
    assert window.stations == ["GRD", "ECT", "WKN"]
    assert window.current_index == 1


def test_window_matches_any_child_stop_and_missing_line():
    assert build_window([MAIN], {"XXX", "GRD"}, span=1).stations == ["SKN", "GRD", "ECT"]
    assert build_window([MAIN], {"NOPE"}, span=2) is None


NAMES = ["South Kensington", "Gloucester Road", "Earl's Court", "West Kensington", "Barons Court"]


def test_locate_train_variants():
    assert locate_train("At Gloucester Road Platform 2", NAMES, 2) == 1
    assert locate_train("Between Barons Court and Earls Court", NAMES, 2) == 4
    assert locate_train("Between Gloucester Road and South Kensington", NAMES, 2) == 0
    assert locate_train("Left West Kensington", NAMES, 2) == 3
    assert locate_train("Approaching Earl's Court", NAMES, 2) is None  # the station itself
    assert locate_train("At Upminster", NAMES, 2) is None
    assert locate_train("", NAMES, 2) is None


def test_locate_train_prefers_longest_name():
    names = ["Wimbledon Park", "Southfields", "East Putney", "Wimbledon"]
    assert locate_train("At Wimbledon Park", names, 2) == 0
    assert locate_train("At Wimbledon Platform 1", names, 2) == 3
    assert locate_train("At King's Cross & St. Pancras", ["Kings Cross and St Pancras", "X"], 1) == 0


def test_button_press_and_hold():
    fired = []
    press = _Press("station-next", fired.append)
    press.pressed()
    press.released()
    press.pressed()
    press.hold()
    press.released()  # release after a hold must not also fire "next"
    assert fired == ["station-next", "station-prev"]
    assert opposite("page-prev") == "page-next"
