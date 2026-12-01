"""Every minute: warn riders whose saved bus is canceled or looks like a ghost.

For each saved alert active right now, look at the matching scheduled buses at the
rider's stop over the next 45 minutes:

- canceled: the agency's trip updates feed marked the trip canceled.
- not_tracking: the trip should have started at least 3 minutes ago, the bus hasn't
  reached the rider's stop yet, and no bus is reporting itself on that trip. Only sent
  while live data is up; during an outage we can't tell.

Each alert fires at most once per trip and kind (alert_log).
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row
from redis import Redis

from app.alerts.push import Sender
from app.api.live import POSITIONS_FEED, live_mode
from app.service_days import TZ, VERSION_FOR_DAY, departures_query, service_day_origin
from app.worker.live_cache import LATEST_KEY, feed_status_key

log = logging.getLogger(__name__)

LOOKAHEAD = timedelta(minutes=45)
# An alert starts watching this long before its time window opens.
LEAD = timedelta(minutes=45)
# How late a trip's start can be before "no bus is tracking it" is worth a warning.
START_GRACE = timedelta(minutes=3)
TRACKING_MAX_AGE = timedelta(minutes=5)
MAX_TRIPS = 20

ACTIVE_ALERTS = """
SELECT a.id, a.route_id, a.stop_id, a.direction_id, a.window_start, a.window_end,
       s.id AS subscription_id, s.endpoint, s.p256dh, s.auth,
       r.short_name, st.name AS stop_name
FROM commute_alerts a
JOIN push_subscriptions s ON s.id = a.subscription_id
LEFT JOIN routes r
       ON r.feed_version_id = (SELECT id FROM feed_versions WHERE is_active)
      AND r.route_id = a.route_id
LEFT JOIN stops st
       ON st.feed_version_id = (SELECT id FROM feed_versions WHERE is_active)
      AND st.stop_id = a.stop_id
WHERE %(isodow)s = ANY(a.weekdays)
  AND %(time)s BETWEEN a.window_start - %(lead)s AND a.window_end
"""


@dataclass(frozen=True)
class Trip:
    service_date: object
    trip_id: str
    direction_id: int | None
    scheduled_at: datetime
    start: datetime


def clock(t: datetime) -> str:
    """7:45 PM, Miami time."""
    return t.astimezone(TZ).strftime("%I:%M %p").lstrip("0")


class AlertChecker:
    def __init__(self, conn: psycopg.Connection, redis: Redis, send: Sender) -> None:
        self.conn = conn
        self.redis = redis
        self.send = send

    def run(self, now: datetime) -> int:
        """Check every active alert once. Returns how many notifications were sent."""
        local = now.astimezone(TZ)
        with self.conn.cursor(row_factory=dict_row) as cur:
            alerts = cur.execute(
                ACTIVE_ALERTS,
                {"isodow": local.isoweekday(), "time": local.time(), "lead": LEAD},
            ).fetchall()
        if not alerts:
            return 0

        mode, tracked = self.live_state()
        sent = 0
        for alert in alerts:
            trips = self.upcoming(alert, now)
            for i, trip in enumerate(trips):
                local_time = trip.scheduled_at.astimezone(TZ).time()
                if not alert["window_start"] <= local_time <= alert["window_end"]:
                    continue
                kind = self.problem(trip, now, mode, tracked)
                if kind is None:
                    continue
                following = next((t for t in trips[i + 1 :] if t.trip_id != trip.trip_id), None)
                if self.claim(alert["id"], trip, kind):
                    sent += self.notify(alert, trip, kind, following)
        self.conn.commit()
        return sent

    def live_state(self) -> tuple[str, set[str]]:
        """The live mode, and the trips some bus is reporting right now."""
        feeds = {POSITIONS_FEED: self.redis.hgetall(feed_status_key(POSITIONS_FEED))}
        mode = live_mode(feeds)
        cutoff = datetime.now(TZ) - TRACKING_MAX_AGE
        tracked = set()
        for raw in self.redis.hgetall(LATEST_KEY).values():
            v = json.loads(raw)
            if v.get("trip_id") and datetime.fromisoformat(v["gps_ts"]) >= cutoff:
                tracked.add(v["trip_id"])
        return mode, tracked

    def upcoming(self, alert: dict, now: datetime) -> list[Trip]:
        trips: list[Trip] = []
        local_today = now.astimezone(TZ).date()
        for day in (local_today - timedelta(days=1), local_today):
            version = self.conn.execute(VERSION_FOR_DAY, {"day": day}).fetchone()
            if not version:
                continue
            origin = service_day_origin(day)
            rows = self.conn.execute(
                departures_query(day, by_route=True),
                {
                    "v": version[0],
                    "day": day,
                    "stop": alert["stop_id"],
                    "route": alert["route_id"],
                    "lo": int((now - origin).total_seconds()),
                    "hi": int((now + LOOKAHEAD - origin).total_seconds()),
                    "limit": MAX_TRIPS,
                },
            ).fetchall()
            for trip_id, _route, direction, _headsign, _seq, secs, start_secs in rows:
                if alert["direction_id"] is not None and direction != alert["direction_id"]:
                    continue
                trips.append(
                    Trip(
                        day,
                        trip_id,
                        direction,
                        origin + timedelta(seconds=secs),
                        origin + timedelta(seconds=start_secs),
                    )
                )
        trips.sort(key=lambda t: t.scheduled_at)
        return trips

    def problem(self, trip: Trip, now: datetime, mode: str, tracked: set[str]) -> str | None:
        row = self.conn.execute(
            "SELECT status FROM trip_status WHERE service_date = %s AND trip_id = %s",
            (trip.service_date, trip.trip_id),
        ).fetchone()
        if row and row[0] == "canceled":
            return "canceled"
        if (
            mode == "live"
            and trip.start + START_GRACE <= now < trip.scheduled_at
            and trip.trip_id not in tracked
        ):
            return "not_tracking"
        return None

    def claim(self, alert_id: int, trip: Trip, kind: str) -> bool:
        """Record the notification; False if this one was already sent."""
        row = self.conn.execute(
            "INSERT INTO alert_log (alert_id, service_date, trip_id, kind) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING 1",
            (alert_id, trip.service_date, trip.trip_id, kind),
        ).fetchone()
        return row is not None

    def notify(self, alert: dict, trip: Trip, kind: str, following: Trip | None) -> int:
        route = alert["short_name"] or alert["route_id"]
        at = clock(trip.scheduled_at)
        stop = alert["stop_name"] or alert["stop_id"]
        then = f" Next: {clock(following.scheduled_at)}." if following else ""
        if kind == "canceled":
            title = f"Route {route} at {at} is canceled"
            body = f"At {stop}.{then}"
        else:
            title = f"Route {route} at {at} may not come"
            body = f"No bus is tracking this trip yet. At {stop}.{then}"
        payload = {
            "title": title,
            "body": body,
            "tag": f"{alert['id']}:{trip.trip_id}",
            "url": f"/?route={alert['route_id']}",
        }
        if not self.send(alert, payload):
            log.info("subscription %s is gone; removing it", alert["subscription_id"])
            self.conn.execute(
                "DELETE FROM push_subscriptions WHERE id = %s", (alert["subscription_id"],)
            )
            return 0
        self.conn.execute(
            "UPDATE push_subscriptions SET last_sent_at = now() WHERE id = %s",
            (alert["subscription_id"],),
        )
        return 1
