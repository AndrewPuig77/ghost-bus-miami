"""Commute alerts: endpoint checks, keys, the API, and the checker's decisions.

Uses the detection test's tiny schedule: route R1 calls at stop S2 at 08:05 (T1),
08:25 (T5), 08:45 (T2), 09:05 (T3) and 10:05 (T6) on weekdays. Nothing is really pushed;
a fake sender records what would have been.
"""

import json
from datetime import UTC, date, datetime

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from py_vapid import Vapid01

from app.alerts import keys
from app.alerts.checker import AlertChecker
from app.alerts.push import allowed_endpoint
from app.api import alerts as alerts_api
from app.api.main import create_app
from app.config import Settings
from tests.test_detection_job import loaded  # noqa: F401  (fixture)

MONDAY = date(2026, 12, 7)
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"


@pytest.mark.parametrize(
    ("endpoint", "ok"),
    [
        (ENDPOINT, True),
        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
        ("https://web.push.apple.com/QGx", True),
        ("https://db7.notify.windows.com/w/?token=x", True),
        ("http://fcm.googleapis.com/fcm/send/x", False),  # not https
        ("https://fcm.googleapis.com:8443/x", False),
        ("https://evil-fcm.googleapis.com.attacker.net/x", False),
        ("https://169.254.169.254/latest/meta-data", False),
        ("https://db:5432/", False),
    ],
)
def test_only_real_push_services(endpoint, ok):
    assert allowed_endpoint(endpoint) is ok


def test_generated_keys_load():
    public, private = keys.generate()
    assert len(keys.b64url(b"x" * 65)) == len(public)  # uncompressed P-256 point
    assert Vapid01.from_string(private).public_key is not None


class FakeSender:
    def __init__(self, gone: bool = False) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.gone = gone

    def __call__(self, subscription: dict, payload: dict) -> bool:
        self.sent.append((subscription["endpoint"], payload))
        return not self.gone


@pytest.fixture
def sender(monkeypatch):
    fake = FakeSender()
    monkeypatch.setattr(alerts_api, "make_sender", lambda settings: fake)
    return fake


@pytest.fixture
def client(loaded, redis_url):  # noqa: F811
    # Keys explicitly empty: a developer's .env may have real ones.
    settings = Settings(
        database_url=loaded, redis_url=redis_url, vapid_public_key="", vapid_private_key=""
    )
    with TestClient(create_app(settings)) as c:
        yield c
    with psycopg.connect(loaded) as conn:
        conn.execute("DELETE FROM push_subscriptions")


def new_alert(**overrides) -> dict:
    body = {
        "subscription": {"endpoint": ENDPOINT, "keys": {"p256dh": "pk", "auth": "au"}},
        "route_id": "R1",
        "stop_id": "S2",
        "direction_id": 0,
        "window_start": "08:00",
        "window_end": "09:30",
        "weekdays": [5, 1, 2, 3, 4],
    }
    return body | overrides


def test_alerts_off_without_keys(client):
    assert client.get("/api/alerts/key").status_code == 404
    assert client.post("/api/alerts", json=new_alert()).status_code == 404


def test_create_list_delete(client, sender):
    created = client.post("/api/alerts", json=new_alert())
    assert created.status_code == 201
    alert_id = created.json()["id"]
    [(endpoint, confirmation)] = sender.sent
    assert endpoint == ENDPOINT and "alerts are on" in confirmation["title"]

    [listed] = client.post("/api/alerts/list", json={"endpoint": ENDPOINT}).json()
    assert listed["id"] == alert_id
    assert (listed["window_start"], listed["window_end"]) == ("08:00", "09:30")
    assert listed["weekdays"] == [1, 2, 3, 4, 5]
    assert listed["stop_name"] == "Stop 2" and listed["short_name"] == "1"

    # Only the browser that owns an alert can delete it.
    other = {"endpoint": "https://fcm.googleapis.com/fcm/send/someone-else"}
    assert client.post(f"/api/alerts/{alert_id}/delete", json=other).status_code == 404
    owner = {"endpoint": ENDPOINT}
    assert client.post(f"/api/alerts/{alert_id}/delete", json=owner).status_code == 204
    assert client.post("/api/alerts/list", json=owner).json() == []


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        (
            {
                "subscription": {
                    "endpoint": "https://db:5432/",
                    "keys": {"p256dh": "a", "auth": "b"},
                }
            },
            422,
        ),
        ({"weekdays": [0]}, 422),
        ({"weekdays": []}, 422),
        ({"window_start": "10:00", "window_end": "09:00"}, 422),
        ({"stop_id": "nope"}, 404),
    ],
)
def test_create_rejects_bad_input(client, sender, overrides, status):
    assert client.post("/api/alerts", json=new_alert(**overrides)).status_code == status


def test_alert_limit(client, sender):
    for _ in range(alerts_api.MAX_ALERTS_PER_BROWSER):
        assert client.post("/api/alerts", json=new_alert()).status_code == 201
    assert client.post("/api/alerts", json=new_alert()).status_code == 409


@pytest.fixture
def saved_alert(loaded, redis_url):  # noqa: F811
    """One alert for R1 at S2, weekdays 08:00-09:30; T3 canceled that Monday."""
    with psycopg.connect(loaded) as conn:
        sub = conn.execute(
            "INSERT INTO push_subscriptions (endpoint, p256dh, auth) "
            "VALUES (%s, 'pk', 'au') RETURNING id",
            (ENDPOINT,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO commute_alerts (subscription_id, route_id, stop_id, direction_id, "
            "window_start, window_end, weekdays) "
            "VALUES (%s, 'R1', 'S2', 0, '08:00', '09:30', '{1,2,3,4,5}')",
            (sub,),
        )
        conn.execute(
            "INSERT INTO trip_status (service_date, trip_id, route_id, status, first_seen_at, "
            "last_seen_at, canceled_seen_at) VALUES (%s, 'T3', 'R1', 'canceled', now(), now(), "
            "now()) ON CONFLICT DO NOTHING",
            (MONDAY,),
        )
    r = redis.Redis.from_url(redis_url, decode_responses=True)
    yield r
    r.close()
    with psycopg.connect(loaded) as conn:
        conn.execute("DELETE FROM push_subscriptions")


def set_live(r: redis.Redis, tracked_trip: str | None = None) -> None:
    now = datetime.now(UTC).isoformat()
    r.hset("feed:gtfs-rt-vehicle-positions:status", mapping={"last_ok": now})
    if tracked_trip:
        bus = {"vehicle_id": "9", "gps_ts": now, "trip_id": tracked_trip}
        r.hset("vehicles:latest", "9", json.dumps(bus))


def at(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{MONDAY}T{hhmm}:00-05:00")


def check(dsn: str, r: redis.Redis, now: datetime, sender: FakeSender) -> list[str]:
    with psycopg.connect(dsn) as conn:
        AlertChecker(conn, r, sender).run(now)
    return [payload["title"] for _, payload in sender.sent]


def test_warns_when_no_bus_is_tracking(saved_alert, loaded):  # noqa: F811
    set_live(saved_alert)
    fake = FakeSender()
    # 08:04: T1 should have left the first stop at 08:00 and reach S2 at 08:05.
    assert check(loaded, saved_alert, at("08:04"), fake) == ["Route 1 at 8:05 AM may not come"]
    assert "Next: 8:25 AM" in fake.sent[0][1]["body"]
    # Once per trip, however often the checker runs.
    assert check(loaded, saved_alert, at("08:04"), fake) == ["Route 1 at 8:05 AM may not come"]


def test_quiet_when_the_bus_is_tracking(saved_alert, loaded):  # noqa: F811
    set_live(saved_alert, tracked_trip="T1")
    assert check(loaded, saved_alert, at("08:04"), FakeSender()) == []


def test_quiet_when_live_data_is_down(saved_alert, loaded):  # noqa: F811
    # No feed status at all: we can't tell a ghost from our own outage.
    assert check(loaded, saved_alert, at("08:04"), FakeSender()) == []


def test_warns_about_cancellations(saved_alert, loaded):  # noqa: F811
    # Cancellations come from the agency, so they're sent even while live data is down.
    titles = check(loaded, saved_alert, at("08:22"), FakeSender())
    assert titles == ["Route 1 at 9:05 AM is canceled"]


def test_outside_the_window_or_day(saved_alert, loaded):  # noqa: F811
    set_live(saved_alert)
    assert check(loaded, saved_alert, at("06:30"), FakeSender()) == []
    sunday = datetime.fromisoformat("2026-12-06T08:04:00-05:00")
    assert check(loaded, saved_alert, sunday, FakeSender()) == []


def test_gone_subscription_is_removed(saved_alert, loaded):  # noqa: F811
    set_live(saved_alert)
    check(loaded, saved_alert, at("08:04"), FakeSender(gone=True))
    with psycopg.connect(loaded) as conn:
        assert conn.execute("SELECT count(*) FROM push_subscriptions").fetchone() == (0,)
