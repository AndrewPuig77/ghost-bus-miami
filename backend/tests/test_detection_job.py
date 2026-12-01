"""Integration test: a tiny schedule and fake pings through the whole detection job.

Route R1 has six trips on Monday 2026-11-30:
  T1 tracked, 17 minutes late        → completed
  T5 tracked, on time, 20 min behind → completed, and bunched behind late T1
  T2 never tracked                   → ghost
  T3 announced canceled              → canceled
  T6 during a gap in our polling     → no_data
Route R2 is in the schedule but never tracked (like the city trolleys), so its trip is
left out entirely.
"""

from datetime import date, datetime, timedelta

import psycopg
import pytest

from app.detection.job import Detector
from app.gtfs.loader import load_gtfs
from app.service_days import service_day_origin
from tests.test_gtfs_loader import make_zip

DAY = date(2026, 11, 30)
LAT = 25.77
STOP_LONS = [-80.30, -80.28, -80.26, -80.24]


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def stop_times(trip: str, start_min: int) -> str:
    return "".join(
        f"{trip},{hhmm(start_min + 5 * i)},{hhmm(start_min + 5 * i)},S{i + 1},{i + 1}\n"
        for i in range(4)
    )


STARTS = {"T1": 8 * 60, "T5": 8 * 60 + 20, "T2": 8 * 60 + 40, "T3": 9 * 60, "T6": 10 * 60}

FILES = {
    "routes.txt": "route_id,route_short_name,route_long_name,route_type\n"
    "R1,1,ONE,3\nR2,TROLLEY,CITY TROLLEY,3\n",
    "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\n"
    + "".join(f"S{i + 1},Stop {i + 1},{LAT},{lon}\n" for i, lon in enumerate(STOP_LONS)),
    "trips.txt": "route_id,service_id,trip_id,direction_id,shape_id\n"
    + "".join(f"R1,WK,{t},0,SH1\n" for t in STARTS)
    + "R2,WK,T4,0,SH1\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
    + "".join(stop_times(t, m) for t, m in STARTS.items())
    + stop_times("T4", 8 * 60),
    "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
    f"SH1,{LAT},-80.31,1\nSH1,{LAT},-80.23,2\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
    "start_date,end_date\nWK,1,1,1,1,1,0,0,20261101,20261231\n",
}


def pings_for(trip: str, vehicle: str, delay_min: int) -> list[tuple]:
    """A ping every 15 s: waiting at the first stop, driving 15 minutes, then parked."""
    start = service_day_origin(DAY) + timedelta(minutes=STARTS[trip] + delay_min)
    rows = []
    for step in range(-8, 70):
        ts = start + timedelta(seconds=15 * step)
        progress = min(max(step * 15 / 900, 0.0), 1.0)
        lon = STOP_LONS[0] + progress * (STOP_LONS[-1] - STOP_LONS[0])
        rows.append((vehicle, ts, ts, LAT, lon, trip, "R1", DAY))
    return rows


@pytest.fixture(scope="module")
def loaded(dsn):
    load_gtfs(make_zip(FILES), "test://detection", dsn)
    origin = service_day_origin(DAY)
    with psycopg.connect(dsn) as conn:
        for name, lo in (("20261130", "2026-11-30"), ("20261201", "2026-12-01")):
            hi = (date.fromisoformat(lo) + timedelta(days=1)).isoformat()
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS vehicle_positions_{name} PARTITION OF "
                f"vehicle_positions FOR VALUES FROM ('{lo} 00:00+00') TO ('{hi} 00:00+00')"
            )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO vehicle_positions (vehicle_id, gps_ts, fetched_at, lat, lon, "
                "trip_id, route_id, service_date) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                pings_for("T1", "100", 17) + pings_for("T5", "200", 0),
            )
            # Polling every minute from 07:00 to 09:45, then silence.
            cur.executemany(
                "INSERT INTO ingest_runs (feed, started_at, duration_ms, ok) "
                "VALUES ('gtfs-rt-vehicle-positions', %s, 100, true)",
                [(origin + timedelta(hours=7, minutes=m),) for m in range(0, 166)],
            )
        conn.execute(
            "INSERT INTO trip_status (service_date, trip_id, route_id, status, first_seen_at, "
            "last_seen_at, canceled_seen_at) VALUES (%s, 'T3', 'R1', 'canceled', now(), now(), "
            "now())",
            (DAY,),
        )
    return dsn


def test_detection_day(loaded):
    now = service_day_origin(DAY) + timedelta(hours=12)
    with psycopg.connect(loaded) as conn:
        detector = Detector(conn)
        assert detector.run_day(DAY, now) == 5
        assert detector.run_day(DAY, now) == 0  # already judged

        outcomes = dict(
            conn.execute("SELECT trip_id, status FROM trip_outcomes ORDER BY trip_id").fetchall()
        )
        assert outcomes == {
            "T1": "completed",
            "T2": "ghost",
            "T3": "canceled",
            "T5": "completed",
            "T6": "no_data",
        }

        late = conn.execute(
            "SELECT stops_observed, stops_on_time, median_delay_s, vehicle_id, start_delay_s, "
            "end_delay_s FROM trip_outcomes WHERE trip_id = 'T1'"
        ).fetchone()
        assert late[:2] == (4, 0)
        assert late[2] == pytest.approx(17 * 60, abs=15)
        assert late[3] == "100"
        assert None not in late[4:]
        assert conn.execute(
            "SELECT stops_on_time FROM trip_outcomes WHERE trip_id = 'T5'"
        ).fetchone() == (4,)
        assert conn.execute("SELECT count(*) FROM stop_arrivals").fetchone() == (8,)

        # T5 ran 3 minutes behind T1 although they were scheduled 20 minutes apart.
        event = conn.execute(
            "SELECT lead_trip_id, trip_id, stops, scheduled_gap_s, min_gap_s FROM bunching_events"
        ).fetchall()
        assert len(event) == 1
        lead, follower, n, scheduled_gap, gap = event[0]
        assert (lead, follower, n, scheduled_gap) == ("T1", "T5", 4, 1200)
        assert gap == pytest.approx(180, abs=15)


def test_recompute_replaces_results(loaded):
    now = datetime.fromisoformat("2026-11-30T12:00:00-05:00")
    with psycopg.connect(loaded) as conn:
        detector = Detector(conn)
        detector.run_day(DAY, now)
        assert detector.run_day(DAY, now, recompute=True) == 5
        assert conn.execute("SELECT count(*) FROM stop_arrivals").fetchone() == (8,)
        assert conn.execute("SELECT count(*) FROM bunching_events").fetchone() == (1,)
