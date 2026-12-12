"""Integration tests for the worker's Postgres writes (needs the scratch database)."""

import gzip
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from app.worker.parse import TripStatusUpdate, VehiclePing
from app.worker.store import Store, retention_cutoff

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 11, 13, 23, 59, 50, tzinfo=UTC)


def one(dsn: str, query: str):
    with psycopg.connect(dsn) as conn:
        return conn.execute(query).fetchone()


def all_rows(dsn: str, query: str):
    with psycopg.connect(dsn) as conn:
        return conn.execute(query).fetchall()


@pytest.fixture
async def store(dsn):
    async with AsyncConnectionPool(dsn, min_size=1, max_size=2, open=False) as pool:
        yield Store(pool)


async def test_pings_dedupe_and_daily_partitions(store, dsn):
    pings = [
        VehiclePing("21165", NOW, 25.7, -80.3, trip_id="6315472", service_date=date(2026, 11, 13)),
        VehiclePing("20213", NOW + timedelta(seconds=20), 25.8, -80.25),  # next UTC day
    ]
    assert await store.insert_pings(pings, NOW, None) == 2
    # The same GPS timestamps again (a frozen bus) add nothing.
    assert await store.insert_pings(pings, NOW + timedelta(seconds=15), None) == 0

    later = [VehiclePing("21165", NOW + timedelta(seconds=15), 25.71, -80.3)]
    assert await store.insert_pings(later, NOW + timedelta(seconds=15), None) == 1

    assert one(dsn, "SELECT count(*) FROM vehicle_positions")[0] == 3
    # NOW is 23:59:50 UTC, so the two later pings land in the next day's partition.
    assert one(dsn, "SELECT count(*) FROM vehicle_positions_20261113")[0] == 1
    assert one(dsn, "SELECT count(*) FROM vehicle_positions_20261114")[0] == 2


async def test_trip_status_remembers_cancellation(store, dsn):
    day = date(2026, 11, 13)

    async def report(status: str, vehicle: str | None, at: datetime) -> None:
        update = TripStatusUpdate(day, "T1", "31120", status, vehicle)
        await store.upsert_trip_statuses([update], at, None)

    await report("scheduled", "21165", NOW)
    await report("canceled", None, NOW + timedelta(minutes=1))
    await report("scheduled", None, NOW + timedelta(minutes=2))  # agency reinstated it

    status, vehicle, first, last, canceled = one(
        dsn,
        "SELECT status, vehicle_id, first_seen_at, last_seen_at, canceled_seen_at "
        "FROM trip_status WHERE trip_id = 'T1'",
    )
    assert status == "scheduled"
    assert vehicle == "21165"  # kept when later reports omit the vehicle
    assert first == NOW and last == NOW + timedelta(minutes=2)
    assert canceled == NOW + timedelta(minutes=1)


async def test_raw_payloads_runs_and_pruning(store, dsn):
    recent = datetime.now(UTC)
    old = recent - timedelta(days=4)
    await store.insert_raw_trip_updates(old, 1, b"old feed")
    await store.insert_raw_trip_updates(recent, 2, b"new feed")
    await store.record_run(
        "gtfs-rt-trip-updates", old - timedelta(days=30), 120, 200, True, 2, None
    )
    await store.record_run("gtfs-rt-trip-updates", recent, 95, 429, False, None, "rate limited")

    await store.prune(raw_retention_days=3)

    payload = one(dsn, "SELECT payload FROM trip_update_raw")[0]
    assert one(dsn, "SELECT count(*) FROM trip_update_raw")[0] == 1
    assert gzip.decompress(payload) == b"new feed"
    assert one(dsn, "SELECT count(*), bool_and(NOT ok) FROM ingest_runs") == (1, True)


def test_retention_cutoff_moves_a_month_at_a_time():
    assert retention_cutoff(date(2026, 12, 12), 11) == date(2026, 1, 1)
    assert retention_cutoff(date(2026, 12, 31), 11) == date(2026, 1, 1)
    # A new month: the oldest month (January 2026) goes as a whole.
    assert retention_cutoff(date(2027, 1, 1), 11) == date(2026, 2, 1)
    assert retention_cutoff(date(2026, 3, 5), 11) == date(2025, 4, 1)
    assert retention_cutoff(date(2026, 3, 5), 0) is None
    # Too short would starve re-judging, so at least 2 months are kept.
    assert retention_cutoff(date(2026, 3, 5), 1) == date(2026, 1, 1)


async def test_old_months_are_dropped(store, dsn):
    today = date(2027, 1, 1)  # cutoff: 2026-02-01
    days = {"jan": date(2026, 1, 31), "feb": date(2026, 2, 1), "now": today}
    for name, day in days.items():
        ts = datetime.combine(day, datetime.min.time(), UTC)
        await store.insert_pings([VehiclePing(name, ts, 25.7, -80.3)], ts, None)
    with psycopg.connect(dsn, autocommit=True) as conn:
        for name, day in days.items():
            conn.execute(
                "INSERT INTO trip_status (service_date, trip_id, status, first_seen_at, "
                "last_seen_at) VALUES (%s, %s, 'scheduled', now(), now())",
                (day, name),
            )
            start = day.replace(day=1)
            end = (start + timedelta(days=32)).replace(day=1)
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS stop_arrivals_{day:%Y%m} PARTITION OF stop_arrivals "
                f"FOR VALUES FROM ('{start}') TO ('{end}')"
            )

    await store.prune(raw_retention_days=3, retention_months=11, today=today)

    pings = {r[0] for r in all_rows(dsn, "SELECT vehicle_id FROM vehicle_positions")}
    assert {"feb", "now"} <= pings and "jan" not in pings
    statuses = {r[0] for r in all_rows(dsn, "SELECT trip_id FROM trip_status")}
    assert {"feb", "now"} <= statuses and "jan" not in statuses
    assert one(dsn, "SELECT to_regclass('stop_arrivals_202601')")[0] is None
    assert one(dsn, "SELECT to_regclass('stop_arrivals_202602')")[0] is not None

    # Pings can arrive for a dropped day again (a late fix); its partition comes back.
    ts = datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert await store.insert_pings([VehiclePing("late", ts, 25.7, -80.3)], ts, None) == 1


async def test_retention_zero_keeps_everything(store, dsn):
    ts = datetime(2020, 1, 1, tzinfo=UTC)
    await store.insert_pings([VehiclePing("ancient", ts, 25.7, -80.3)], ts, None)
    await store.prune(raw_retention_days=3, retention_months=0)
    assert one(dsn, "SELECT count(*) FROM vehicle_positions WHERE vehicle_id = 'ancient'")[0] == 1
