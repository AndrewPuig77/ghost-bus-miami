"""Run detection once for a service day (the `jobs` service runs it continuously).

python -m app.detection.main --date 2026-11-30              # judge trips not yet judged
python -m app.detection.main --date 2026-11-30 --recompute  # redo the whole day
"""

import argparse
import logging
import sys
import time
from datetime import UTC, date, datetime, timedelta

import psycopg

from app.config import get_settings
from app.detection.job import Detector
from app.service_days import TZ

log = logging.getLogger("detection")

# Detection needs the poll log (ingest_runs, kept 30 days) to tell ghosts from our own
# collection gaps. Older days would come out as all no_data.
MAX_RECOMPUTE_AGE = timedelta(days=25)


def run_days(conn: psycopg.Connection, days: list[date], recompute: bool = False) -> None:
    detector = Detector(conn)
    for day in days:
        started = time.monotonic()
        written = detector.run_day(day, datetime.now(UTC), recompute)
        if written:
            log.info("%s: judged %d trips in %.1fs", day, written, time.monotonic() - started)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", type=date.fromisoformat, required=True, help="service day")
    parser.add_argument("--recompute", action="store_true", help="redo trips already judged")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if args.recompute and datetime.now(TZ).date() - args.date > MAX_RECOMPUTE_AGE:
        sys.exit(f"refusing to recompute {args.date}: its poll log has been pruned")
    with psycopg.connect(get_settings().psycopg_dsn) as conn:
        run_days(conn, [args.date], args.recompute)


if __name__ == "__main__":
    main()
