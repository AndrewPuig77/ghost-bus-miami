"""One trip while it runs: how late the bus is, where it's headed, and how it usually does.

Used by the bus popup on the map. The live delay comes from the same linear referencing
the detection job uses (app.detection.analyze), run over the trip's pings so far, so the
popup and the report cards measure lateness the same way.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from redis.exceptions import RedisError

from app.api.live import current_vehicles, utcnow
from app.api.reliability import JUDGED, ROUTE_TOTALS, card, current_service_day, route_names
from app.api.schedule import fetch_all
from app.detection.analyze import Ping, StopTime, TripTrack, analyze_trip
from app.detection.geometry import Path
from app.detection.job import PING_LEAD, PING_TRAIL
from app.service_days import VERSION_FOR_DAY, service_day_origin

router = APIRouter()

HISTORY_DAYS = 30

# The service day the trip is running on: the one its newest ping was reported for. A
# trip just after midnight can still belong to yesterday's service day.
TRIP_DAY = """
SELECT service_date FROM vehicle_positions
WHERE trip_id = %s AND service_date BETWEEN %s AND %s
ORDER BY gps_ts DESC LIMIT 1
"""

TRIP = """
SELECT t.route_id, t.direction_id, t.headsign, ST_AsGeoJSON(sh.geom)::json AS shape
FROM trips t
LEFT JOIN shapes sh ON sh.feed_version_id = t.feed_version_id AND sh.shape_id = t.shape_id
WHERE t.feed_version_id = %s AND t.trip_id = %s
"""

TRIP_STOPS = """
SELECT st.stop_sequence, st.stop_id, s.name,
       ST_X(s.geom::geometry) AS lon, ST_Y(s.geom::geometry) AS lat,
       st.arrival_secs, st.departure_secs
FROM stop_times st
JOIN stops s USING (feed_version_id, stop_id)
WHERE st.feed_version_id = %s AND st.trip_id = %s
ORDER BY st.stop_sequence
"""

TRIP_PINGS = """
SELECT extract(epoch FROM gps_ts)::float8 AS ts, lon, lat
FROM vehicle_positions
WHERE service_date = %s AND trip_id = %s AND gps_ts BETWEEN %s AND %s
"""

# How the same scheduled trip did on earlier days (trip IDs are stable within a schedule).
TRIP_HISTORY = f"""
SELECT count(*) FILTER (WHERE {JUDGED}) AS judged,
       count(*) FILTER (WHERE status IN ('completed', 'partial')) AS showed_up,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY median_delay_s)
           FILTER (WHERE status IN ('completed', 'partial')) AS typical_delay_s
FROM trip_outcomes
WHERE trip_id = %s AND service_date > %s
"""


# Live lateness for every bus, for coloring the map. Each bus reports the stop it is at or
# heading to; its delay is roughly its GPS time minus that stop's scheduled time. Cheap
# enough for every bus at once, unlike the full linear referencing used per trip above.
STOP_SCHEDULE = """
SELECT v.vehicle_id, st.stop_sequence, st.arrival_secs, st.departure_secs,
       st.stop_sequence = (
           SELECT min(s2.stop_sequence) FROM stop_times s2
           WHERE s2.feed_version_id = st.feed_version_id AND s2.trip_id = st.trip_id
       ) AS is_first
FROM unnest(%(vehicles)s::text[], %(trips)s::text[], %(stops)s::text[])
    AS v(vehicle_id, trip_id, stop_id)
JOIN stop_times st ON st.feed_version_id = %(v)s
    AND st.trip_id = v.trip_id AND st.stop_id = v.stop_id
"""

# Beyond this, the match is almost certainly the wrong service day or a bad report.
MAX_PLAUSIBLE_DELAY_S = 3 * 3600
DELAYS_CACHE_S = 15  # the positions feed is polled every 15 seconds

_delays_cache: dict = {"at": None, "body": None}


def estimate_delay(gps_ts: datetime, rows: list[dict], origins: list[datetime]) -> int | None:
    """Seconds late (negative: early) against the bus's current stop, or None if unknown.

    A stop can appear twice on a loop and a trip can belong to yesterday's service day,
    so the most plausible pairing (the smallest delay) wins.
    """
    best: int | None = None
    for r in rows:
        secs = r["departure_secs"] if r["is_first"] else r["arrival_secs"]
        secs = secs if secs is not None else r["arrival_secs"] or r["departure_secs"]
        if secs is None:
            continue
        for origin in origins:
            delay = round((gps_ts - origin).total_seconds() - secs)
            # Waiting at the first stop before departure is not "early".
            if r["is_first"] and delay < 0:
                delay = 0
            if abs(delay) <= MAX_PLAUSIBLE_DELAY_S and (best is None or abs(delay) < abs(best)):
                best = delay
    return best


@router.get("/api/vehicles/delays")
async def vehicle_delays(request: Request) -> dict:
    """Roughly how late each in-service bus is right now: {vehicle_id: seconds}."""
    now = utcnow()
    cached = _delays_cache["at"]
    if cached and (now - cached).total_seconds() < DELAYS_CACHE_S:
        return _delays_cache["body"]

    state = request.app.state
    try:
        vehicles = await current_vehicles(
            state.redis, timedelta(seconds=state.settings.vehicle_max_age_s)
        )
    except RedisError:
        vehicles = []
    vehicles = [v for v in vehicles if v.get("trip_id") and v.get("stop_id")]

    today = current_service_day(now)
    version = await fetch_all(state.pool, VERSION_FOR_DAY, {"day": today})
    rows: dict[str, list[dict]] = {}
    if vehicles and version:
        for r in await fetch_all(
            state.pool,
            STOP_SCHEDULE,
            {
                "v": version[0]["id"],
                "vehicles": [v["vehicle_id"] for v in vehicles],
                "trips": [v["trip_id"] for v in vehicles],
                "stops": [v["stop_id"] for v in vehicles],
            },
        ):
            rows.setdefault(r["vehicle_id"], []).append(r)

    origins = [service_day_origin(today), service_day_origin(today - timedelta(days=1))]
    delays = {}
    for v in vehicles:
        delay = estimate_delay(
            datetime.fromisoformat(v["gps_ts"]), rows.get(v["vehicle_id"], []), origins
        )
        if delay is not None:
            delays[v["vehicle_id"]] = delay

    body = {"server_time": now.isoformat(), "delays": delays}
    _delays_cache.update(at=now, body=body)
    return body


def at(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


@router.get("/api/trips/{trip_id}")
async def trip(request: Request, trip_id: str) -> dict:
    """A running trip's progress against the schedule, its path, and its track record."""
    pool = request.app.state.pool
    now = utcnow()
    today = current_service_day(now)
    found = await fetch_all(pool, TRIP_DAY, (trip_id, today - timedelta(days=1), today))
    day = found[0]["service_date"] if found else today

    version = await fetch_all(pool, VERSION_FOR_DAY, {"day": day})
    info = await fetch_all(pool, TRIP, (version[0]["id"], trip_id)) if version else []
    if not info:
        raise HTTPException(404, "unknown trip")
    info = info[0]
    rows = await fetch_all(pool, TRIP_STOPS, (version[0]["id"], trip_id))

    # Scheduled times as unix seconds; the first stop is judged on departure, the rest on
    # arrival, exactly as in detection.
    origin = service_day_origin(day).timestamp()
    stops: list[StopTime] = []
    names: dict[int, str] = {}
    for r in rows:
        arr, dep = r["arrival_secs"], r["departure_secs"]
        secs = dep if not stops and dep is not None else arr if arr is not None else dep
        if secs is None:
            continue
        stops.append(StopTime(r["stop_sequence"], r["stop_id"], r["lon"], r["lat"], origin + secs))
        names[r["stop_sequence"]] = r["name"]

    shape = info["shape"]
    coords = shape["coordinates"] if shape else []
    path = Path([tuple(c) for c in coords]) if len(coords) >= 2 else None

    track = TripTrack.for_stops(stops)
    if stops and path:
        lo = datetime.fromtimestamp(stops[0].scheduled, UTC) - PING_LEAD
        hi = min(now, datetime.fromtimestamp(stops[-1].scheduled, UTC) + PING_TRAIL)
        pings = [
            Ping(p["ts"], p["lon"], p["lat"])
            for p in await fetch_all(pool, TRIP_PINGS, (day, trip_id, lo, hi))
        ]
        track = analyze_trip(path, stops, pings)

    last = track.arrivals[-1] if track.arrivals else None
    passed = sum(s.sequence <= last.sequence for s in stops) if last else 0
    upcoming = stops[passed] if passed < len(stops) else None

    history = (await fetch_all(pool, TRIP_HISTORY, (trip_id, day - timedelta(days=HISTORY_DAYS))))[
        0
    ]
    typical = history["typical_delay_s"]

    route_id = info["route_id"]
    totals = await fetch_all(
        pool,
        ROUTE_TOTALS.format(route_filter="AND o.route_id = %(route)s"),
        {"since": today - timedelta(days=HISTORY_DAYS), "route": route_id},
    )
    report = card(totals[0], 0) if totals and totals[0]["judged"] else None
    route = (await route_names(pool, [route_id])).get(route_id, {"route_id": route_id})

    return {
        "trip_id": trip_id,
        "service_date": day.isoformat(),
        "headsign": info["headsign"],
        "direction_id": info["direction_id"],
        "route": {
            **route,
            "grade": report["grade"] if report else None,
            "on_time_pct": report["on_time_pct"] if report else None,
            "showed_up_pct": report["showed_up_pct"] if report else None,
        },
        "shape": shape,
        "progress": {"stops_total": len(stops), "stops_passed": passed},
        "latest": (
            {
                "stop_id": last.stop_id,
                "stop_name": names.get(last.sequence),
                "delay_s": last.delay_s,
                "at": at(last.observed),
            }
            if last
            else None
        ),
        "next_stop": (
            {
                "stop_id": upcoming.stop_id,
                "stop_name": names.get(upcoming.sequence),
                "scheduled_at": at(upcoming.scheduled),
            }
            if upcoming
            else None
        ),
        "history": {
            "days": HISTORY_DAYS,
            "judged": history["judged"],
            "showed_up": history["showed_up"],
            "typical_delay_s": round(typical) if typical is not None else None,
        },
    }
