"""Reliability results from the detection job: how buses actually performed."""

from fastapi import APIRouter, Request

from app.api.schedule import fetch_all

router = APIRouter()

# Trips we could not judge (our own collection had a gap) are left out of every rate.
JUDGED = "status <> 'no_data'"
MIN_TRIPS_FOR_RANKING = 5


def pct(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole else None


@router.get("/api/today")
async def today(request: Request) -> dict:
    """The latest service day with judged trips: outcomes, on-time rate, worst routes."""
    pool = request.app.state.pool
    rows = await fetch_all(
        pool, f"SELECT max(service_date) AS day FROM trip_outcomes WHERE {JUDGED}"
    )
    day = rows[0]["day"]
    if day is None:
        return {"service_date": None}

    summary = (
        await fetch_all(
            pool,
            """
            SELECT count(*) FILTER (WHERE status = 'completed') AS completed,
                   count(*) FILTER (WHERE status = 'partial')   AS partial,
                   count(*) FILTER (WHERE status = 'canceled')  AS canceled,
                   count(*) FILTER (WHERE status = 'ghost')     AS ghost,
                   count(*) FILTER (WHERE status = 'no_data')   AS no_data,
                   sum(stops_on_time)  AS stops_on_time,
                   sum(stops_observed) AS stops_observed,
                   max(computed_at)    AS updated_at
            FROM trip_outcomes WHERE service_date = %s
            """,
            (day,),
        )
    )[0]
    bunching = await fetch_all(
        pool, "SELECT count(*) AS n FROM bunching_events WHERE service_date = %s", (day,)
    )
    worst = await fetch_all(
        pool,
        f"""
        SELECT o.route_id, r.short_name, r.long_name, r.color, r.text_color,
               count(*) AS trips,
               count(*) FILTER (WHERE status = 'ghost')    AS ghost,
               count(*) FILTER (WHERE status = 'canceled') AS canceled
        FROM trip_outcomes o
        JOIN routes r ON r.feed_version_id = o.feed_version_id AND r.route_id = o.route_id
        WHERE o.service_date = %s AND {JUDGED}
        GROUP BY o.route_id, r.short_name, r.long_name, r.color, r.text_color
        HAVING count(*) >= %s
           AND count(*) FILTER (WHERE status IN ('ghost', 'canceled')) > 0
        ORDER BY count(*) FILTER (WHERE status IN ('ghost', 'canceled'))::float / count(*) DESC,
                 count(*) DESC
        LIMIT 5
        """,
        (day, MIN_TRIPS_FOR_RANKING),
    )

    observed = summary.pop("stops_observed") or 0
    on_time = summary.pop("stops_on_time") or 0
    updated_at = summary.pop("updated_at")
    return {
        "service_date": day.isoformat(),
        "updated_at": updated_at.isoformat() if updated_at else None,
        "trips": summary,
        "on_time_pct": pct(on_time, observed),
        "bunching_events": bunching[0]["n"],
        "worst_routes": [
            {**r, "missed_pct": pct(r["ghost"] + r["canceled"], r["trips"])} for r in worst
        ],
    }
