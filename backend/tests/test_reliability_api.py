"""Reliability endpoints over the detection test's tiny schedule (see test_detection_job)."""

import json
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient

from app.api import live, reliability, trips
from app.api.main import create_app
from app.config import Settings
from app.detection.job import Detector
from app.service_days import service_day_origin
from app.worker.live_cache import LATEST_KEY
from tests.test_detection_job import DAY, loaded  # noqa: F401  (fixture)


@pytest.fixture(scope="module")
def judged(loaded):  # noqa: F811
    with psycopg.connect(loaded) as conn:
        Detector(conn).run_day(DAY, service_day_origin(DAY) + timedelta(hours=12))
    return loaded


@pytest.fixture
def client(judged, redis_url, monkeypatch):
    # A week after the judged day, just before the morning trips.
    now = datetime.fromisoformat("2026-12-07T07:55:00-05:00")
    monkeypatch.setattr(reliability, "utcnow", lambda: now)
    monkeypatch.setattr(reliability, "MIN_TRIPS_FOR_GRADE", 1)
    monkeypatch.setattr(reliability, "MIN_SAMPLES", 2)
    app = create_app(Settings(database_url=judged, redis_url=redis_url))
    with TestClient(app) as c:
        yield c


def test_today(client):
    body = client.get("/api/today").json()
    assert body["service_date"] == "2026-11-30"
    assert body["trips"] == {"completed": 2, "partial": 0, "canceled": 1, "ghost": 1, "no_data": 1}
    assert body["on_time_pct"] == 50.0  # T5's 4 stops on time, late T1's 4 not
    assert body["bunching_events"] == 1


def test_report_cards(client):
    [card] = client.get("/api/report-cards").json()["routes"]
    assert card["short_name"] == "1"
    assert card["judged"] == 4  # no_data trips don't count
    assert card["showed_up_pct"] == 50.0
    assert card["ghost_pct"] == 25.0
    assert (card["grade"], card["score"]) == ("F", 50.0)


def test_route_report(client):
    body = client.get("/api/routes/R1/report").json()
    assert body["long_name"] == "ONE"
    assert body["bunching_per_100_trips"] == 50.0  # 1 event over 2 trips that ran
    assert body["daily"] == [
        {"date": "2026-11-30", "judged": 4, "missed_pct": 50.0, "on_time_pct": 50.0}
    ]
    assert [h["hour"] for h in body["by_hour"]] == [8, 9]
    assert client.get("/api/routes/nope/report").status_code == 404


def test_route_stops(client):
    stops = client.get("/api/routes/R1/stops").json()
    assert [s["stop_id"] for s in stops] == ["S1", "S2", "S3", "S4"]
    assert stops[0]["directions"] == [0]


def test_departures_with_arrival_ranges(client):
    body = client.get("/api/stops/S2/departures").json()
    assert body["day_type"] == "weekday"
    first = body["departures"][0]
    # The trolley route R2 also stops here; its T4 runs at 08:05 like T1.
    assert {d["trip_id"] for d in body["departures"][:2]} == {"T1", "T4"}

    t1 = next(d for d in body["departures"] if d["trip_id"] == "T1")
    assert t1["scheduled_at"] == "2026-12-07T08:05:00-05:00"
    # No worker has reported (empty Redis): fallback mode, live status unknown.
    assert body["mode"] == "down"
    assert t1["live"]["status"] == "unknown"
    history = t1["history"]
    # Last Monday's comparable buses at S2 were 17 minutes late and on time.
    assert history["samples"] == 2
    early = datetime.fromisoformat(history["early"])
    late = datetime.fromisoformat(history["late"])
    assert early < late
    assert late - early > timedelta(minutes=10)
    assert first["history"]["trips_judged"] >= 0

    only_r1 = client.get("/api/stops/S2/departures", params={"route_id": "R1"}).json()
    assert all(d["route"]["route_id"] == "R1" for d in only_r1["departures"])
    assert client.get("/api/stops/nope/departures").status_code == 404


def test_departures_with_live_data(client, redis_url):
    r = redis.Redis.from_url(redis_url, decode_responses=True)
    real_now = datetime.now(UTC)
    r.hset("feed:gtfs-rt-vehicle-positions:status", mapping={"last_ok": real_now.isoformat()})
    bus = {"vehicle_id": "300", "gps_ts": real_now.isoformat(), "trip_id": "T1", "lat": 0}
    r.hset(LATEST_KEY, "300", json.dumps(bus))
    r.close()

    body = client.get("/api/stops/S2/departures", params={"route_id": "R1"}).json()
    assert body["mode"] == "live"
    by_trip = {d["trip_id"]: d["live"] for d in body["departures"]}
    assert by_trip["T1"] == {"status": "tracking", "vehicle_id": "300", "gps_ts": bus["gps_ts"]}
    assert by_trip["T5"]["status"] == "not_tracking"


def test_trip_while_running(client, monkeypatch):
    # 08:30 on the judged day: T1 left 17 minutes late and has passed stops 1-3.
    monkeypatch.setattr(
        trips, "utcnow", lambda: datetime.fromisoformat("2026-11-30T08:30:00-05:00")
    )
    body = client.get("/api/trips/T1").json()
    assert body["service_date"] == "2026-11-30"
    assert body["route"]["short_name"] == "1"
    assert body["route"]["grade"] == "F"
    assert body["shape"]["type"] == "LineString"
    assert body["progress"] == {"stops_total": 4, "stops_passed": 3}
    assert body["latest"]["stop_name"] == "Stop 3"
    assert body["latest"]["delay_s"] == pytest.approx(17 * 60, abs=30)
    assert body["next_stop"] == {
        "stop_id": "S4",
        "stop_name": "Stop 4",
        "scheduled_at": "2026-11-30T13:15:00+00:00",
    }
    # Its own record: the finished run of this same trip, 17 minutes late.
    assert body["history"]["judged"] == 1 and body["history"]["showed_up"] == 1
    assert body["history"]["typical_delay_s"] == pytest.approx(17 * 60, abs=30)


def test_trip_not_started_and_unknown(client, monkeypatch):
    monkeypatch.setattr(
        trips, "utcnow", lambda: datetime.fromisoformat("2026-11-30T08:30:00-05:00")
    )
    body = client.get("/api/trips/T2").json()  # scheduled 08:40, never showed up
    assert body["latest"] is None
    assert body["progress"]["stops_passed"] == 0
    assert body["next_stop"]["stop_id"] == "S1"
    assert body["history"]["judged"] == 1 and body["history"]["showed_up"] == 0
    assert client.get("/api/trips/nope").status_code == 404


def test_vehicle_delays(client, redis_url, monkeypatch):
    now = datetime.fromisoformat("2026-11-30T08:30:00-05:00")
    monkeypatch.setattr(trips, "utcnow", lambda: now)
    monkeypatch.setattr(live, "utcnow", lambda: now)
    monkeypatch.setitem(trips._delays_cache, "at", None)
    r = redis.Redis.from_url(redis_url, decode_responses=True)
    buses = {
        # Heading to stop 3 (scheduled 08:10) at 08:27: 17 minutes late.
        "d1": {"trip_id": "T1", "stop_id": "S3", "gps_ts": "2026-11-30T08:27:00-05:00"},
        # Waiting at the first stop before its 08:40 departure: on time, not early.
        "d2": {"trip_id": "T2", "stop_id": "S1", "gps_ts": "2026-11-30T08:30:00-05:00"},
        # Not reporting a stop: no estimate.
        "d3": {"trip_id": "T5", "stop_id": None, "gps_ts": "2026-11-30T08:30:00-05:00"},
    }
    for vid, b in buses.items():
        r.hset(LATEST_KEY, vid, json.dumps({"vehicle_id": vid, "lat": 0, "lon": 0, **b}))
    r.close()

    delays = client.get("/api/vehicles/delays").json()["delays"]
    assert delays["d1"] == 17 * 60
    assert delays["d2"] == 0
    assert "d3" not in delays


def test_nearby_stops(client):
    # About 100 m from Stop 2; the other stops are 2 km or more away.
    body = client.get("/api/stops/nearby", params={"lat": 25.77, "lon": -80.281}).json()
    assert [s["stop_id"] for s in body] == ["S2"]
    assert sorted(body[0]["route_ids"]) == ["R1", "R2"]
    assert 50 < body[0]["distance_m"] < 150
    assert client.get("/api/stops/nearby", params={"lat": 200, "lon": 0}).status_code == 422
