"""The `jobs` service: trip detection every five minutes.

python -m app.jobs
"""

import logging
import time
from datetime import datetime, timedelta

import psycopg

from app.config import get_settings
from app.detection.main import run_days
from app.service_days import TZ

log = logging.getLogger("jobs")

INTERVAL_S = 300
# Trips run past midnight and are judged an hour after they end, so look back two days.
LOOKBACK_DAYS = 2


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    log.info("jobs started: detection every %ds", INTERVAL_S)
    while True:
        started = time.monotonic()
        try:
            with psycopg.connect(settings.psycopg_dsn) as conn:
                today = datetime.now(TZ).date()
                days = [today - timedelta(days=n) for n in range(LOOKBACK_DAYS, -1, -1)]
                run_days(conn, days)
        except Exception:
            log.exception("detection run failed; retrying next cycle")
        time.sleep(max(0.0, INTERVAL_S - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
