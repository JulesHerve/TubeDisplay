from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tubedisplay.journeys import JourneyError, catalogue, find_station, parse_postcode
from tubedisplay.models import Home, Place
from tubedisplay.service import StationNotFound

from .conftest import load
from .test_api import api  # noqa: F401  (fixture)
from .test_extras import routes, svc  # noqa: F401  (fixtures)

HOME = Home(postcode="E14 5AB", lat=51.5, lon=-0.02)
FROM_HOME = "/Journey/JourneyResults/51.5,-0.02/to/"


@pytest.fixture
def morning(svc, routes, clock):
    """Tuesday 29 December 2026, 08:28, at home, with TfL answering."""
    clock.wall = datetime(2026, 12, 29, 8, 28, tzinfo=timezone.utc)
    svc.store.data.home = HOME
    routes[FROM_HOME] = load("journey_east_croydon.json")
    return svc


def test_every_station_is_listed_once():
    stations = catalogue()
    assert len(stations) > 400
    assert len({s["name"] for s in stations}) == len(stations)
    ids = [i for s in stations for i in (s["id"], *s["stops"])]
    assert len(set(ids)) == len(ids)
    assert find_station("940GZZLUKSX") is find_station("hubkgx")
    assert find_station("NOPE") is None


@pytest.mark.parametrize(
    "text, expected", [("n1c4tb", "N1C 4TB"), (" SW1A  1aa ", "SW1A 1AA"), ("E14", None), ("HUBKGX", None)]
)
def test_parse_postcode(text, expected):
    assert parse_postcode(text) == expected


async def test_plan(morning):
    plan = await morning.plan_journey("HUBECY")
    assert plan.name == "East Croydon"
    way = plan.options[0]
    assert (way.leave, way.arrive, way.day, way.leave_in, way.minutes, way.changes) == (
        "08:37", "09:42", None, 9, 65, 2,
    )
    assert [(s.kind, s.line_name, s.to, s.stops) for s in way.steps] == [
        ("walk", None, "Canary Wharf", None),
        ("train", "Jubilee", "Canada Water", 1),
        ("train", "Windrush", "West Croydon", 10),
        ("walk", None, "West Croydon", None),
        ("train", "Tram", "East Croydon", 2),
    ]
    assert way.steps[1].towards == "Wembley Park" and way.steps[1].from_ == "Canary Wharf"


async def test_journeys_that_have_gone_are_left_out(morning, clock):
    clock.wall += timedelta(minutes=15)
    assert [o.leave for o in (await morning.plan_journey("HUBECY")).options] == ["08:47"]


async def test_another_day_says_so(morning, clock):
    clock.wall = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    assert (await morning.plan_journey("HUBECY")).options[0].day == "tomorrow"
    clock.wall = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    assert (await morning.plan_journey("HUBECY")).options[0].day == "Tuesday"


async def test_looks_further_ahead_when_nothing_is_running(morning, routes):
    seen = []

    def reply(request):
        seen.append(dict(request.url.params))
        return load("journey_east_croydon.json") if "date" in seen[-1] else httpx.Response(404)

    routes[FROM_HOME] = reply
    assert (await morning.plan_journey("HUBECY")).options
    assert "walking" in seen[0]["mode"] and "bus" not in seen[0]["mode"]
    assert (seen[1]["date"], seen[1]["time"]) == ("20261229", "2028")
    routes[FROM_HOME] = lambda request: httpx.Response(404)
    with pytest.raises(JourneyError, match="no journeys to East Croydon"):
        await morning.plan_journey("HUBECY")


async def test_trouble_on_a_line_is_mentioned_only_if_leaving_soon(morning, fake, clock):
    for line in fake.status:
        if line["id"] == "jubilee":
            line["lineStatuses"] = [{"statusSeverity": 6, "statusSeverityDescription": "Severe Delays"}]
    steps = (await morning.plan_journey("HUBECY")).options[0].steps
    assert steps[1].problem == "Severe Delays"
    clock.wall -= timedelta(hours=5)
    assert (await morning.plan_journey("HUBECY")).options[0].steps[1].problem is None


async def test_needs_a_home(svc):
    with pytest.raises(JourneyError, match="home postcode"):
        await svc.plan_journey("HUBECY")
    with pytest.raises(StationNotFound):
        await svc.plan_journey("NOPE")


async def test_places(morning, routes, fake):
    routes["/Journey/JourneyResults/SW1A1AA/"] = {
        "journeys": [{"legs": [{"departurePoint": {"lat": 51.5, "lon": -0.14}}]}]
    }
    await morning.set_places([Place(name=" Work ", to="sw1a1aa"), Place(name="Gran", to="HUBECY")])
    assert [(p.name, p.to) for p in morning.store.data.places] == [("Work", "SW1A 1AA"), ("Gran", "HUBECY")]
    offered = await morning.destinations()
    assert [d.name for d in offered][:3] == ["Work", "Gran", "Stratford"]
    assert (await morning.plan_journey("place:gran")).name == "Gran"
    assert fake.calls[-1].endswith("/to/" + find_station("HUBECY")["ics"])
    # Home from a postcode ends with a walk to the place, by its own name.
    raw = load("journey_east_croydon.json")
    raw["journeys"][0]["legs"] = raw["journeys"][0]["legs"][:1]
    routes[FROM_HOME] = raw
    assert (await morning.plan_journey("place:Work")).options[0].steps[-1].to == "Work"
    for bad in ([Place(name="A", to="NOPE")], [Place(name="A", to="HUBECY"), Place(name="a", to="HUBKGX")]):
        with pytest.raises(ValueError):
            await morning.set_places(bad)
    assert len(morning.store.data.places) == 2
    with pytest.raises(StationNotFound):
        await morning.plan_journey("place:Nowhere")


async def test_show_puts_it_on_the_screen(morning):
    queue = morning.subscribe()
    plan = await morning.plan_journey("HUBECY")
    morning.publish({"type": "journey", "plan": plan.model_dump(mode="json", by_alias=True)})
    assert queue.get_nowait()["plan"]["options"][0]["steps"][1]["from"] == "Canary Wharf"


def test_api(api):
    assert [d["id"] for d in api.get("/api/journeys/destinations").json()] == ["HUBSRA", "940GZZLUSTD"]
    r = api.get("/api/journeys", params={"to": "HUBECY"})
    assert r.status_code == 409 and "home postcode" in r.json()["detail"]
    assert api.post("/api/journeys/show", json={"to": "NOPE"}).status_code == 404
    assert api.put("/api/settings/places", json=[{"name": "Work", "to": "HUBKGX"}]).json()["places"] == [
        {"name": "Work", "to": "HUBKGX"}
    ]
    assert api.put("/api/settings/places", json=[{"name": "", "to": "HUBKGX"}]).status_code == 422
    assert api.post("/api/voice", json={"state": "listening"}).status_code == 204
    assert api.post("/api/voice", json={"state": "singing"}).status_code == 422
