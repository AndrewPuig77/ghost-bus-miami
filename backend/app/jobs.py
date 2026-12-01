"""The `jobs` service: commute alerts every minute, trip detection every five.

python -m app.jobs
"""

import logging
import time
from datetime import UTC, datetime, timedelta

import psycopg
from redis import Redis

from app.alerts.checker import AlertChecker
from app.alerts.push import make_sender
from app.config import get_settings
from app.detection.main import run_days
from app.service_days import TZ

log = logging.getLogger("jobs")

TICK_S = 60
DETECTION_EVERY_S = 300
# Trips run past midnight and are judged an hour after they end, so look back two days.
LOOKBACK_DAYS = 2


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    sender = make_sender(settings)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    if sender is None:
        log.info("VAPID keys not set; commute alerts are off")
    log.info("jobs started: alerts every %ds, detection every %ds", TICK_S, DETECTION_EVERY_S)

    last_detection = float("-inf")
    while True:
        started = time.monotonic()
        try:
            with psycopg.connect(settings.psycopg_dsn) as conn:
                if sender is not None:
                    sent = AlertChecker(conn, redis, sender).run(datetime.now(UTC))
                    if sent:
                        log.info("sent %d alerts", sent)
                if started - last_detection >= DETECTION_EVERY_S:
                    last_detection = started
                    today = datetime.now(TZ).date()
                    days = [today - timedelta(days=n) for n in range(LOOKBACK_DAYS, -1, -1)]
                    run_days(conn, days)
        except Exception:
            log.exception("jobs cycle failed; retrying next tick")
        time.sleep(max(0.0, TICK_S - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
