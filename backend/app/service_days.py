"""Which schedule and which services apply on a given service day.

Shared by the detection job and the API. A GTFS service day starts at "noon minus 12
hours" local time (midnight, except on daylight saving days), and its trips can run past
midnight: 25:10:00 is 1:10am the next calendar day.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from psycopg import sql

TZ = ZoneInfo("America/New_York")


def service_day_origin(day: date) -> datetime:
    return datetime.combine(day, time(12), TZ) - timedelta(hours=12)


# A new schedule starts on the day its service change takes effect, so the one that
# started most recently wins; among re-published copies, the newest download.
VERSION_FOR_DAY = """
SELECT id FROM feed_versions
WHERE %(day)s BETWEEN start_date AND end_date
ORDER BY start_date DESC, id DESC
LIMIT 1
"""

# The service_ids running on %(day)s in schedule %(v)s: the weekly calendar plus added
# dates, minus removed dates (holidays).
_SERVICES = """
services AS (
    SELECT service_id FROM calendar
    WHERE feed_version_id = %(v)s AND %(day)s BETWEEN start_date AND end_date AND {weekday}
    UNION
    SELECT service_id FROM calendar_dates
    WHERE feed_version_id = %(v)s AND date = %(day)s AND exception_type = 1
    EXCEPT
    SELECT service_id FROM calendar_dates
    WHERE feed_version_id = %(v)s AND date = %(day)s AND exception_type = 2
)"""


def services_cte(day: date) -> sql.Composed:
    """`services AS (...)` for use after WITH; takes the %(v)s and %(day)s parameters."""
    return sql.SQL(_SERVICES).format(weekday=sql.Identifier(day.strftime("%A").lower()))
