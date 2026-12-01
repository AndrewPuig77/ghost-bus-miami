"""The detection job: finalize every scheduled trip that ended over an hour ago.

For each service day it loads the schedule that was in effect, then works through due
trips in batches: pings, stops and path in, outcome and stop arrivals out. Bunching is
recomputed for each day that received new arrivals.
"""

import bisect
import itertools
import json
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg import sql

from app.detection.analyze import Ping, StopTime, TripTrack, analyze_trip, classify
from app.detection.geometry import Path
from app.service_days import VERSION_FOR_DAY, service_day_origin, services_cte

log = logging.getLogger(__name__)

VEHICLE_FEED = "gtfs-rt-vehicle-positions"

# A trip is judged this long after its scheduled end, so late buses can still finish.
FINALIZE_AFTER = timedelta(minutes=60)
# Pings this long before or after the schedule still count toward the trip.
PING_LEAD = timedelta(minutes=30)
PING_TRAIL = timedelta(minutes=90)
# A silence this long in our own polling during a trip means we can't call it a ghost.
MAX_COLLECTION_GAP_S = 300
GAP_MARGIN_S = 600
BATCH = 300

# Bunching: the follower's gap behind the leader is under this share of the scheduled gap,
# on routes scheduled at least MIN_HEADWAY_S apart, for MIN_BUNCHED_STOPS stops in a row.
BUNCH_RATIO = 0.25
MIN_HEADWAY_S = 300
MIN_BUNCHED_STOPS = 3


@dataclass(frozen=True)
class ScheduledTrip:
    trip_id: str
    route_id: str
    direction_id: int | None
    shape_id: str | None
    start: datetime
    end: datetime


@dataclass
class Outcome:
    trip: ScheduledTrip
    status: str
    track: TripTrack
    vehicle_id: str | None


TRIPS_FOR_DAY = """
WITH {services}
SELECT t.trip_id, t.route_id, t.direction_id, t.shape_id, b.start_s, b.end_s
FROM trips t
JOIN services USING (service_id)
JOIN routes r ON r.feed_version_id = t.feed_version_id AND r.route_id = t.route_id
JOIN LATERAL (
    SELECT min(coalesce(departure_secs, arrival_secs)) AS start_s,
           max(coalesce(arrival_secs, departure_secs)) AS end_s
    FROM stop_times st
    WHERE st.feed_version_id = t.feed_version_id AND st.trip_id = t.trip_id
) b ON b.start_s IS NOT NULL
WHERE t.feed_version_id = %(v)s
  AND r.route_type = 3          -- buses only; rail and people movers are tracked differently
  AND t.route_id = ANY(%(covered)s)
"""

# Routes the live feed actually tracks. The county schedule also lists city trolleys
# that Swiftly never reports; without this every one of their trips would look like a
# ghost. A route counts if any of its trips was tracked in the two weeks up to the day.
COVERED_ROUTES = """
SELECT DISTINCT route_id FROM vehicle_positions
WHERE service_date BETWEEN %s::date - 14 AND %s AND trip_id IS NOT NULL AND route_id IS NOT NULL
"""

# Pings from a trip's assigned bus that carry no trip ID: some buses run a trip without
# announcing it. Only used for trips with no pings of their own.
ASSIGNED_VEHICLE_PINGS = """
SELECT ts.trip_id, v.vehicle_id, extract(epoch FROM v.gps_ts)::float8, v.lon, v.lat
FROM trip_status ts
JOIN vehicle_positions v ON v.vehicle_id = ts.vehicle_id
WHERE ts.service_date = %s AND ts.trip_id = ANY(%s)
  AND v.trip_id IS NULL AND v.gps_ts BETWEEN %s AND %s
"""

# The same bus in the minutes after its last ping for a trip, whatever trip it reports.
# Buses often switch to their next trip just before reaching the last stop.
FOLLOW_VEHICLE = timedelta(minutes=10)
FOLLOW_PINGS = """
SELECT x.trip_id, v.vehicle_id, extract(epoch FROM v.gps_ts)::float8, v.lon, v.lat
FROM unnest(%s::text[], %s::text[], %s::float8[]) AS x(trip_id, vehicle_id, last_ts)
JOIN vehicle_positions v ON v.vehicle_id = x.vehicle_id
 AND v.gps_ts > to_timestamp(x.last_ts)
 AND v.gps_ts <= to_timestamp(x.last_ts) + %s
"""

STOPS_FOR_TRIPS = """
SELECT st.trip_id, st.stop_sequence, st.stop_id, ST_X(s.geom::geometry), ST_Y(s.geom::geometry),
       st.arrival_secs, st.departure_secs
FROM stop_times st
JOIN stops s USING (feed_version_id, stop_id)
WHERE st.feed_version_id = %s AND st.trip_id = ANY(%s)
ORDER BY st.trip_id, st.stop_sequence
"""

PINGS_FOR_TRIPS = """
SELECT trip_id, vehicle_id, extract(epoch FROM gps_ts)::float8, lon, lat
FROM vehicle_positions
WHERE service_date = %s AND trip_id = ANY(%s) AND gps_ts BETWEEN %s AND %s
"""

UPSERT_OUTCOME = """
INSERT INTO trip_outcomes (
    service_date, trip_id, feed_version_id, route_id, direction_id, vehicle_id,
    scheduled_start, scheduled_end, status, stops_total, stops_observed, stops_on_time,
    start_delay_s, end_delay_s, median_delay_s, max_delay_s, ping_count
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (service_date, trip_id) DO UPDATE SET
    feed_version_id = EXCLUDED.feed_version_id, route_id = EXCLUDED.route_id,
    direction_id = EXCLUDED.direction_id, vehicle_id = EXCLUDED.vehicle_id,
    scheduled_start = EXCLUDED.scheduled_start, scheduled_end = EXCLUDED.scheduled_end,
    status = EXCLUDED.status, stops_total = EXCLUDED.stops_total,
    stops_observed = EXCLUDED.stops_observed, stops_on_time = EXCLUDED.stops_on_time,
    start_delay_s = EXCLUDED.start_delay_s, end_delay_s = EXCLUDED.end_delay_s,
    median_delay_s = EXCLUDED.median_delay_s, max_delay_s = EXCLUDED.max_delay_s,
    ping_count = EXCLUDED.ping_count, computed_at = now()
"""

INSERT_ARRIVAL = """
INSERT INTO stop_arrivals (
    service_date, trip_id, stop_sequence, stop_id, route_id, direction_id, vehicle_id,
    scheduled_at, observed_at, delay_s
) VALUES (%s, %s, %s, %s, %s, %s, %s, to_timestamp(%s), to_timestamp(%s), %s)
"""

# For each stop, pair every arrival with the arrival just before it on the same route and
# direction (the bus ahead). Runs of consecutive stops where the pair was far closer than
# scheduled become one event.
BUNCHING = """
WITH paired AS (
    SELECT a.*,
           lag(trip_id)      OVER w AS lead_trip_id,
           lag(vehicle_id)   OVER w AS lead_vehicle_id,
           lag(observed_at)  OVER w AS lead_observed,
           lag(scheduled_at) OVER w AS lead_scheduled
    FROM stop_arrivals a
    WHERE service_date = %(day)s
    WINDOW w AS (PARTITION BY route_id, direction_id, stop_id ORDER BY observed_at)
), measured AS (
    SELECT *,
           extract(epoch FROM observed_at - lead_observed)   AS gap_s,
           extract(epoch FROM scheduled_at - lead_scheduled) AS scheduled_gap_s,
           row_number() OVER (PARTITION BY trip_id ORDER BY stop_sequence) AS stop_rank
    FROM paired
), bunched AS (
    SELECT *,
           stop_rank - row_number() OVER (
               PARTITION BY trip_id, lead_trip_id ORDER BY stop_sequence
           ) AS run
    FROM measured
    WHERE lead_trip_id IS NOT NULL
      AND lead_vehicle_id IS DISTINCT FROM vehicle_id
      AND scheduled_gap_s >= %(min_headway)s
      AND gap_s < %(ratio)s * scheduled_gap_s
)
INSERT INTO bunching_events (
    service_date, route_id, direction_id, lead_trip_id, trip_id, lead_vehicle_id, vehicle_id,
    first_stop_sequence, last_stop_sequence, stops, started_at, ended_at, min_gap_s,
    scheduled_gap_s
)
SELECT service_date, route_id, direction_id, lead_trip_id, trip_id,
       min(lead_vehicle_id), min(vehicle_id), min(stop_sequence), max(stop_sequence), count(*),
       min(observed_at), max(observed_at), round(min(gap_s)), round(avg(scheduled_gap_s))
FROM bunched
GROUP BY service_date, route_id, direction_id, lead_trip_id, trip_id, run
HAVING count(*) >= %(min_stops)s
"""


def version_for_day(conn: psycopg.Connection, day: date) -> int | None:
    row = conn.execute(VERSION_FOR_DAY, {"day": day}).fetchone()
    return row[0] if row else None


def scheduled_trips(conn: psycopg.Connection, version: int, day: date) -> list[ScheduledTrip]:
    origin = service_day_origin(day)
    covered = [r[0] for r in conn.execute(COVERED_ROUTES, (day, day))]
    query = sql.SQL(TRIPS_FOR_DAY).format(services=services_cte(day))
    rows = conn.execute(query, {"v": version, "day": day, "covered": covered}).fetchall()
    return [
        ScheduledTrip(
            trip_id,
            route_id,
            direction_id,
            shape_id,
            origin + timedelta(seconds=start_s),
            origin + timedelta(seconds=end_s),
        )
        for trip_id, route_id, direction_id, shape_id, start_s, end_s in rows
    ]


def collection_runs(conn: psycopg.Connection, day: date) -> list[float]:
    """Unix times of successful vehicle polls around this service day, sorted."""
    origin = service_day_origin(day)
    rows = conn.execute(
        "SELECT extract(epoch FROM started_at)::float8 FROM ingest_runs "
        "WHERE feed = %s AND ok AND started_at BETWEEN %s AND %s ORDER BY started_at",
        (VEHICLE_FEED, origin - timedelta(hours=2), origin + timedelta(hours=32)),
    ).fetchall()
    return [r[0] for r in rows]


def had_collection_gap(runs: list[float], start: float, end: float) -> bool:
    """Whether our own polling went quiet for over 5 minutes around [start, end]."""
    start, end = start - GAP_MARGIN_S, end + GAP_MARGIN_S
    lo = max(0, bisect.bisect_left(runs, start) - 1)
    hi = min(len(runs), bisect.bisect_right(runs, end) + 1)
    window = runs[lo:hi]
    if not window or window[0] > start + MAX_COLLECTION_GAP_S:
        return True
    if window[-1] < end - MAX_COLLECTION_GAP_S:
        return True
    return any(b - a > MAX_COLLECTION_GAP_S for a, b in itertools.pairwise(window))


class Detector:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self._paths: dict[tuple[int, str], Path | None] = {}
        self._partitions: set[str] = set()

    def paths(self, version: int, shape_ids: set[str]) -> None:
        missing = [s for s in shape_ids if (version, s) not in self._paths]
        if not missing:
            return
        rows = self.conn.execute(
            "SELECT shape_id, ST_AsGeoJSON(geom) FROM shapes "
            "WHERE feed_version_id = %s AND shape_id = ANY(%s)",
            (version, missing),
        ).fetchall()
        found = {shape_id: json.loads(geojson)["coordinates"] for shape_id, geojson in rows}
        for shape_id in missing:
            coords = found.get(shape_id)
            self._paths[version, shape_id] = (
                Path([tuple(c) for c in coords]) if coords and len(coords) >= 2 else None
            )

    def ensure_partition(self, day: date) -> None:
        name = f"stop_arrivals_{day:%Y%m}"
        if name in self._partitions:
            return
        first = day.replace(day=1)
        following = (first + timedelta(days=32)).replace(day=1)
        self.conn.execute(
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} PARTITION OF stop_arrivals "
                "FOR VALUES FROM ({}) TO ({})"
            ).format(sql.Identifier(name), sql.Literal(first), sql.Literal(following))
        )
        self._partitions.add(name)

    def run_day(self, day: date, now: datetime, recompute: bool = False) -> int:
        """Finalize this service day's due trips. Returns how many were written."""
        version = version_for_day(self.conn, day)
        if version is None:
            log.warning("no schedule covers %s", day)
            return 0
        trips = scheduled_trips(self.conn, version, day)
        done = set()
        if recompute:
            self.conn.execute("DELETE FROM stop_arrivals WHERE service_date = %s", (day,))
            self.conn.execute("DELETE FROM trip_outcomes WHERE service_date = %s", (day,))
        else:
            done = {
                r[0]
                for r in self.conn.execute(
                    "SELECT trip_id FROM trip_outcomes WHERE service_date = %s", (day,)
                )
            }
        due = [t for t in trips if t.trip_id not in done and t.end + FINALIZE_AFTER <= now]
        if not due:
            return 0

        self.ensure_partition(day)
        runs = collection_runs(self.conn, day)
        due.sort(key=lambda t: t.start)
        for i in range(0, len(due), BATCH):
            outcomes = self.analyze_batch(version, day, due[i : i + BATCH], runs)
            self.save(version, day, outcomes)
        self.recompute_bunching(day)
        self.conn.commit()
        return len(due)

    def analyze_batch(
        self, version: int, day: date, trips: list[ScheduledTrip], runs: list[float]
    ) -> list[Outcome]:
        ids = [t.trip_id for t in trips]
        origin = service_day_origin(day).timestamp()

        stops: dict[str, list[StopTime]] = {}
        for trip_id, seq, stop_id, lon, lat, arr, dep in self.conn.execute(
            STOPS_FOR_TRIPS, (version, ids)
        ):
            trip_stops = stops.setdefault(trip_id, [])
            # The first stop is judged on departure, the rest on arrival.
            first = not trip_stops
            secs = dep if first and dep is not None else arr if arr is not None else dep
            if secs is not None:
                trip_stops.append(StopTime(seq, stop_id, lon, lat, origin + secs))

        pings: dict[str, list[tuple[str, Ping]]] = {}
        window = (min(t.start for t in trips) - PING_LEAD, max(t.end for t in trips) + PING_TRAIL)
        for trip_id, vehicle_id, ts, lon, lat in self.conn.execute(
            PINGS_FOR_TRIPS, (day, ids, *window)
        ):
            pings.setdefault(trip_id, []).append((vehicle_id, Ping(ts, lon, lat)))
        unlabeled = [i for i in ids if i not in pings]
        if unlabeled:
            for trip_id, vehicle_id, ts, lon, lat in self.conn.execute(
                ASSIGNED_VEHICLE_PINGS, (day, unlabeled, *window)
            ):
                pings.setdefault(trip_id, []).append((vehicle_id, Ping(ts, lon, lat)))

        follow = [
            (trip_id, *max(((v, p.ts) for v, p in own), key=lambda vp: vp[1]))
            for trip_id, own in pings.items()
        ]
        if follow:
            trip_ids, vehicles, last = (list(col) for col in zip(*follow, strict=True))
            for trip_id, vehicle_id, ts, lon, lat in self.conn.execute(
                FOLLOW_PINGS, (trip_ids, vehicles, last, FOLLOW_VEHICLE)
            ):
                pings[trip_id].append((vehicle_id, Ping(ts, lon, lat)))

        canceled = {
            r[0]
            for r in self.conn.execute(
                "SELECT trip_id FROM trip_status WHERE service_date = %s AND trip_id = ANY(%s) "
                "AND canceled_seen_at IS NOT NULL",
                (day, ids),
            )
        }
        self.paths(version, {t.shape_id for t in trips if t.shape_id})

        outcomes = []
        for trip in trips:
            lo = (trip.start - PING_LEAD).timestamp()
            hi = (trip.end + PING_TRAIL).timestamp()
            own = [(v, p) for v, p in pings.get(trip.trip_id, []) if lo <= p.ts <= hi]
            path = self._paths.get((version, trip.shape_id)) if trip.shape_id else None
            trip_stops = stops.get(trip.trip_id, [])
            if path is None:
                track = TripTrack.for_stops(trip_stops)
            else:
                track = analyze_trip(path, trip_stops, [p for _, p in own])
            gap = had_collection_gap(runs, trip.start.timestamp(), trip.end.timestamp())
            status = classify(track, trip.trip_id in canceled, gap)
            vehicle = Counter(v for v, _ in own).most_common(1)
            outcomes.append(Outcome(trip, status, track, vehicle[0][0] if vehicle else None))
        return outcomes

    def save(self, version: int, day: date, outcomes: list[Outcome]) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM stop_arrivals WHERE service_date = %s AND trip_id = ANY(%s)",
                (day, [o.trip.trip_id for o in outcomes]),
            )
            outcome_rows = []
            arrival_rows = []
            for o in outcomes:
                t, track = o.trip, o.track
                outcome_rows.append(
                    (
                        day,
                        t.trip_id,
                        version,
                        t.route_id,
                        t.direction_id,
                        o.vehicle_id,
                        t.start,
                        t.end,
                        o.status,
                        track.stops_total,
                        len(track.arrivals),
                        track.on_time,
                        track.start_delay_s,
                        track.end_delay_s,
                        track.median_delay_s,
                        track.max_delay_s,
                        track.pings_used,
                    )
                )
                arrival_rows.extend(
                    (
                        day,
                        t.trip_id,
                        a.sequence,
                        a.stop_id,
                        t.route_id,
                        t.direction_id,
                        o.vehicle_id,
                        a.scheduled,
                        a.observed,
                        a.delay_s,
                    )
                    for a in track.arrivals
                )
            cur.executemany(UPSERT_OUTCOME, outcome_rows)
            if arrival_rows:
                cur.executemany(INSERT_ARRIVAL, arrival_rows)

    def recompute_bunching(self, day: date) -> None:
        self.conn.execute("DELETE FROM bunching_events WHERE service_date = %s", (day,))
        self.conn.execute(
            BUNCHING,
            {
                "day": day,
                "min_headway": MIN_HEADWAY_S,
                "ratio": BUNCH_RATIO,
                "min_stops": MIN_BUNCHED_STOPS,
            },
        )
