from __future__ import annotations

import pytest

from tubedisplay.lines import severity_category, text_colour_for
from tubedisplay.service import InvalidLine, NoSelection, StationNotFound, TflService
from tubedisplay.tfl_client import TflError

from .conftest import make_arrival

# --------------------------------------------------------------------- status


def test_severity_categories():
    assert severity_category(10) == "good"
    assert severity_category(9) == "minor"
    assert severity_category(6) == "severe"
    assert severity_category(2) == "closed"
    assert severity_category(99) == "minor"


def test_text_colour_contrast():
    assert text_colour_for("#FFD300") == "#000000"  # Circle yellow -> black text
    assert text_colour_for("#003688") == "#FFFFFF"  # Piccadilly blue -> white text


async def test_status_parsing(service):
    status = await service.get_status()
    ids = [l.id for l in status.lines]
    assert len(ids) == 20
    assert ids[0] == "bakerloo" and ids[-1] == "tram"  # tube first, trams last
    northern = next(l for l in status.lines if l.id == "northern")
    assert northern.category == "severe"
    assert northern.status == "Severe Delays"
    assert "Mornington Crescent" in northern.reason
    assert northern.mode_name == "Underground"
    assert status.summary.total == 20
    assert status.summary.good + status.summary.disrupted == 20
    assert not status.stale


async def test_status_filters(service):
    disrupted = await service.get_status(disrupted_only=True)
    assert {l.id for l in disrupted.lines} == {"jubilee", "northern", "mildmay"}
    assert disrupted.summary.total == 20  # summary still covers every line
    overground = await service.get_status(mode="overground")
    assert len(overground.lines) == 6
    with pytest.raises(ValueError):
        await service.get_status(mode="bus")


async def test_worst_status_wins(service, fake):
    fake.status = [
        {
            "id": "district",
            "name": "District",
            "modeName": "tube",
            "lineStatuses": [
                {"statusSeverity": 9, "statusSeverityDescription": "Minor Delays", "reason": "a"},
                {"statusSeverity": 3, "statusSeverityDescription": "Part Suspended", "reason": "b"},
                {"statusSeverity": 9, "statusSeverityDescription": "Minor Delays", "reason": "a"},
            ],
        }
    ]
    line = await service.get_line("district")
    assert line.status == "Part Suspended"
    assert line.category == "severe"
    assert len(line.statuses) == 2  # duplicate removed


async def test_status_keeps_last_good_data_when_tfl_fails(service, fake):
    await service.refresh_status()
    fake.down = True
    await service.refresh_status()
    status = await service.get_status()
    assert len(status.lines) == 20
    assert status.stale and "could not reach" in status.error


async def test_status_unavailable_raises(service, fake):
    fake.down = True
    with pytest.raises(TflError):
        await service.get_status()


# ------------------------------------------------------------------- stations


async def test_hub_resolves_to_child_stations(service):
    station = await service.resolve_station("HUBSRA")
    assert station.name == "Stratford"
    assert set(station.stop_ids) == {"910GSTFD", "940GZZDLSTD", "940GZZLUSTD"}
    line_ids = [l.id for l in station.lines]
    assert "c2c" not in line_ids and "greater-anglia" not in line_ids
    assert line_ids == ["central", "jubilee", "elizabeth", "mildmay", "dlr"]


async def test_resolve_caches(service, fake):
    await service.resolve_station("HUBSRA")
    await service.resolve_station("hubsra")
    assert fake.count("/StopPoint/HUBSRA") == 1


async def test_unknown_station(service):
    with pytest.raises(StationNotFound):
        await service.resolve_station("NOPE")


async def test_favourites_apply_label_lines_and_search(service):
    favs = await service.favourites()
    assert [f.station.name for f in favs] == ["Stratford", "Stratford Tube", "Stratford"]
    assert [l.id for l in favs[1].station.lines] == ["jubilee"]
    assert favs[2].station.id == "HUBSRA"  # resolved via search


async def test_favourite_not_found_is_reported_not_retried(settings, client, clock, fake):
    from tubedisplay.config import StationConfig

    settings.stations = [StationConfig(name="Atlantis")]
    service = TflService(settings, client, monotonic=lambda: clock.mono)
    favs = await service.favourites()
    assert favs[0].station is None and "Atlantis" in favs[0].error
    await service.favourites()
    assert fake.count("/StopPoint/Search/") == 1


async def test_favourites_retry_after_outage(service, fake):
    fake.down = True
    favs = await service.favourites()
    assert all(f.station is None for f in favs)
    fake.down = False
    favs = await service.favourites()
    assert all(f.station is not None for f in favs)


# ------------------------------------------------------------------- arrivals


def _stratford_arrivals(fake):
    fake.arrivals = {
        "940GZZLUSTD": [
            make_arrival("940GZZLUSTD", "jubilee", "tube", 300, towards="Stanmore"),
            make_arrival("940GZZLUSTD", "central", "tube", 60, towards="Check Front of Train",
                         destination="Ealing Broadway Underground Station"),
        ],
        "910GSTFD": [
            make_arrival("910GSTFD", "elizabeth", "elizabeth-line", 120,
                         destination="Shenfield Rail Station", platform="Platform 8"),
            make_arrival("910GSTFD", "greater-anglia", "national-rail", 30),
        ],
        "940GZZDLSTD": [make_arrival("940GZZDLSTD", "dlr", "dlr", 20, destination="Lewisham DLR Station",
                                     platform="null")],
    }


async def test_arrivals_merge_filter_and_sort(service, fake):
    _stratford_arrivals(fake)
    station = await service.resolve_station("HUBSRA")
    result = await service.get_arrivals(station)
    assert [a.line_id for a in result.arrivals] == ["dlr", "central", "elizabeth", "jubilee"]
    dlr, central, elizabeth, jubilee = result.arrivals
    assert dlr.destination == "Lewisham" and dlr.platform is None and dlr.due
    assert central.destination == "Ealing Broadway"  # "Check Front of Train" falls back
    assert elizabeth.destination == "Shenfield" and elizabeth.minutes == 2
    assert jubilee.destination == "Stanmore" and jubilee.seconds == 300


async def test_arrivals_line_filter_and_limit(service, fake):
    _stratford_arrivals(fake)
    station = await service.resolve_station("HUBSRA")
    only = await service.get_arrivals(station, line="elizabeth")
    assert [a.line_id for a in only.arrivals] == ["elizabeth"]
    limited = await service.get_arrivals(station, limit=2)
    assert len(limited.arrivals) == 2
    with pytest.raises(InvalidLine):
        await service.get_arrivals(station, line="victoria")


async def test_countdown_uses_monotonic_clock_and_cache(service, fake, clock):
    _stratford_arrivals(fake)
    station = await service.resolve_station("HUBSRA")
    await service.get_arrivals(station)
    clock.advance(15)
    result = await service.get_arrivals(station)
    assert fake.count("/StopPoint/940GZZLUSTD/Arrivals") == 1  # served from cache
    jubilee = next(a for a in result.arrivals if a.line_id == "jubilee")
    assert jubilee.seconds == 285
    # Past the 30s arrivals interval the cache expires and TfL is asked again.
    clock.advance(45)
    result = await service.get_arrivals(station)
    assert fake.count("/StopPoint/940GZZLUSTD/Arrivals") == 2  # cache expired, refetched


async def test_departed_trains_dropped(service, fake, clock):
    _stratford_arrivals(fake)
    station = await service.resolve_station("HUBSRA")
    await service.get_arrivals(station)
    fake.down = True  # so the refetch fails and the old data is reused
    clock.advance(100)
    result = await service.get_arrivals(station)
    assert "dlr" not in [a.line_id for a in result.arrivals]
    assert result.stale


async def test_duplicate_predictions_collapsed(service, fake):
    dup = make_arrival("910GSTFD", "mildmay", "overground", 7, destination="Richmond (London) Rail Station")
    fake.arrivals = {"910GSTFD": [dup, dict(dup), make_arrival("910GSTFD", "mildmay", "overground", 300)]}
    station = await service.resolve_station("HUBSRA")
    result = await service.get_arrivals(station)
    assert [a.seconds for a in result.arrivals] == [7, 300]


async def test_partial_arrivals_failure(service, fake):
    _stratford_arrivals(fake)
    fake.failing.add("/StopPoint/910GSTFD/Arrivals")
    station = await service.resolve_station("HUBSRA")
    result = await service.get_arrivals(station)
    assert "elizabeth" not in [a.line_id for a in result.arrivals]
    assert result.stale and result.error.startswith("partial data")


# ------------------------------------------------------------------ selection


async def test_default_selection_is_first_favourite(service):
    sel = await service.get_selection()
    assert sel.station.name == "Stratford"
    assert sel.favourite_index == 0 and sel.favourite_count == 3
    assert sel.line is None


async def test_cycle_stations_wraps_and_resets_line(service):
    await service.cycle_line(1)
    sel = await service.cycle_station(1)
    assert sel.favourite_index == 1 and sel.line is None
    await service.cycle_station(1)
    sel = await service.cycle_station(1)
    assert sel.favourite_index == 0
    sel = await service.cycle_station(-1)
    assert sel.favourite_index == 2


async def test_cycle_lines(service):
    seen = []
    for _ in range(6):
        sel = await service.cycle_line(1)
        seen.append(sel.line.id if sel.line else None)
    assert seen == ["central", "jubilee", "elizabeth", "mildmay", "dlr", None]
    sel = await service.cycle_line(-1)
    assert sel.line.id == "dlr"


async def test_set_selection(service):
    sel = await service.set_selection(favourite=1, line="jubilee")
    assert sel.station.name == "Stratford Tube" and sel.line.id == "jubilee"
    sel = await service.set_selection(station_id="hubsra")  # matches favourite 0
    assert sel.favourite_index == 0 and sel.line is None
    sel = await service.set_selection(station_id="940GZZDLSTD")  # ad-hoc station
    assert sel.favourite_index is None and sel.station.id == "940GZZDLSTD"
    sel = await service.set_selection(line="dlr")  # just change the line
    assert sel.station.id == "940GZZDLSTD" and sel.line.id == "dlr"
    with pytest.raises(InvalidLine):
        await service.set_selection(line="victoria")
    with pytest.raises(StationNotFound):
        await service.set_selection(favourite=9)


async def test_selection_persists(settings, client, clock, service):
    await service.set_selection(favourite=0, line="elizabeth")
    again = TflService(settings, client, monotonic=lambda: clock.mono)
    again.load_state()
    sel = await again.get_selection()
    assert sel.favourite_index == 0 and sel.line.id == "elizabeth"


async def test_no_stations_configured(settings, client):
    settings.stations = []
    service = TflService(settings, client)
    sel = await service.get_selection()
    assert sel.station is None
    with pytest.raises(NoSelection):
        await service.cycle_station(1)
    display = await service.get_display()
    assert display.arrivals is None and display.arrivals_error == "no station selected"


# ------------------------------------------------------- diagrams and input


async def test_display_includes_diagram_with_trains(service, fake):
    fake.arrivals = {
        "940GZZLUSTD": [
            make_arrival("940GZZLUSTD", "central", "tube", 90, towards="Epping",
                         location="Between Mile End and Stratford"),
            make_arrival("940GZZLUSTD", "central", "tube", 200, towards="West Ruislip",
                         location="At Leytonstone Platform 1"),
            make_arrival("940GZZLUSTD", "central", "tube", 400, towards="Epping", location="At Mile End"),
            make_arrival("940GZZLUSTD", "jubilee", "tube", 30, towards="Stanmore"),
        ]
    }
    await service.set_selection(favourite=0, line="central")
    display = await service.get_display(limit=2)
    assert len(display.arrivals.arrivals) == 2
    diagram = display.diagrams["central"]
    assert [s.name for s in diagram.stations] == ["Leytonstone", "Leyton", "Stratford", "Mile End", "Bethnal Green"]
    assert diagram.current_index == 2 and diagram.stations[2].current
    # Soonest train per station; trains below move up, trains above move down.
    assert [(t.station_index, t.direction, t.seconds) for t in diagram.trains] == [(0, "down", 200), (3, "up", 90)]


async def test_display_survives_missing_route(service, fake):
    fake.arrivals = {"940GZZLUSTD": [make_arrival("940GZZLUSTD", "jubilee", "tube", 30)]}
    display = await service.get_display()
    assert display.diagrams == {}  # no route data for jubilee in the fake
    assert display.arrivals.arrivals[0].line_id == "jubilee"


async def test_route_sequence_cached(service, fake):
    station = await service.resolve_station("HUBSRA")
    await service.get_diagram(station, "central", [])
    await service.get_diagram(station, "central", [])
    assert fake.count("/Line/central/Route") == 1


async def test_input_actions_and_events(service):
    queue = service.subscribe()
    await service.handle_input("page-next")
    assert queue.get_nowait() == {"type": "page", "step": 1}
    await service.handle_input("station-next")
    assert queue.get_nowait() == {"type": "selection"}
    assert (await service.get_selection()).favourite_index == 1
    await service.handle_input("line-prev")
    assert (await service.get_selection()).line.id == "jubilee"
    assert queue.get_nowait() == {"type": "selection"}
    await service.handle_input("view-next")
    assert queue.get_nowait() == {"type": "view", "step": 1}
    with pytest.raises(ValueError):
        await service.handle_input("explode")
    service.unsubscribe(queue)
    await service.handle_input("page-prev")
    assert queue.empty()


def test_button_config_validation():
    from pydantic import ValidationError

    from tubedisplay.config import Settings

    assert Settings(buttons={"page-next": 6}).buttons == {"page-next": 6}
    with pytest.raises(ValidationError):
        Settings(buttons={"launch": 6})
    with pytest.raises(ValidationError):
        Settings(buttons={"page-next": 6, "page-prev": 6})


def test_clean_station_name():
    from tubedisplay.service import clean_station_name

    assert clean_station_name("Oxford Circus Underground Station") == "Oxford Circus"
    assert clean_station_name("Paddington (H&C Line)-Underground") == "Paddington (H&C Line)"
    assert clean_station_name("Cambridge Heath (London) Rail Station") == "Cambridge Heath"
    assert clean_station_name("Edgware Road (Circle Line)") == "Edgware Road (Circle Line)"
