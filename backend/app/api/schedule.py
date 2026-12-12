"""Static schedule data from the active GTFS feed version: routes and their shapes."""

import re

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

router = APIRouter()

ACTIVE_VERSION = "(SELECT id FROM feed_versions WHERE is_active)"


def route_sort_key(route: dict) -> tuple:
    """Numeric routes in number order (2, 9, 11, 101), then lettered ones."""
    name = route["short_name"] or route["route_id"]
    match = re.match(r"\d+", name)
    return (0, int(match.group()), name) if match else (1, 0, name)


async def fetch_all(
    pool: AsyncConnectionPool, query: str | sql.Composable, params: tuple | dict = ()
) -> list[dict]:
    async with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(query, params)
        return await cur.fetchall()


@router.get("/api/routes")
async def routes(request: Request) -> list[dict]:
    rows = await fetch_all(
        request.app.state.pool,
        f"""
        SELECT route_id, short_name, long_name, route_type, color, text_color
        FROM routes
        WHERE feed_version_id = {ACTIVE_VERSION}
        """,
    )
    return sorted(rows, key=route_sort_key)


@router.get("/api/routes/{route_id}/shapes")
async def route_shapes(request: Request, route_id: str) -> dict:
    """Every path the route's trips follow, as GeoJSON, busiest first."""
    pool = request.app.state.pool
    exists = await fetch_all(
        pool,
        f"SELECT 1 FROM routes WHERE feed_version_id = {ACTIVE_VERSION} AND route_id = %s",
        (route_id,),
    )
    if not exists:
        raise HTTPException(404, "unknown route")

    rows = await fetch_all(
        pool,
        f"""
        WITH used AS (
            SELECT shape_id, direction_id,
                   mode() WITHIN GROUP (ORDER BY headsign) AS headsign,
                   count(*) AS trips
            FROM trips
            WHERE feed_version_id = {ACTIVE_VERSION}
              AND route_id = %s AND shape_id IS NOT NULL
            GROUP BY shape_id, direction_id
        )
        SELECT used.shape_id, used.direction_id, used.headsign, used.trips,
               ST_AsGeoJSON(s.geom, 5)::json AS geometry
        FROM used
        JOIN shapes s ON s.feed_version_id = {ACTIVE_VERSION} AND s.shape_id = used.shape_id
        ORDER BY used.trips DESC, used.shape_id
        """,
        (route_id,),
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": row.pop("geometry"),
                "properties": row,
            }
            for row in rows
        ],
    }


@router.get("/api/routes/{route_id}/stops")
async def route_stops(request: Request, route_id: str) -> list[dict]:
    """Every stop the route serves, with the directions that serve it."""
    rows = await fetch_all(
        request.app.state.pool,
        f"""
        WITH patterns AS (
            -- One trip per path is enough to list the stops.
            SELECT DISTINCT ON (shape_id, direction_id) trip_id, direction_id
            FROM trips
            WHERE feed_version_id = {ACTIVE_VERSION} AND route_id = %s
        )
        SELECT s.stop_id, s.name, s.code,
               round(ST_Y(s.geom::geometry)::numeric, 6)::float8 AS lat,
               round(ST_X(s.geom::geometry)::numeric, 6)::float8 AS lon,
               array_agg(DISTINCT p.direction_id) FILTER (WHERE p.direction_id IS NOT NULL)
                   AS directions
        FROM patterns p
        JOIN stop_times st ON st.feed_version_id = {ACTIVE_VERSION} AND st.trip_id = p.trip_id
        JOIN stops s ON s.feed_version_id = st.feed_version_id AND s.stop_id = st.stop_id
        GROUP BY s.stop_id, s.name, s.code, s.geom
        ORDER BY s.stop_id
        """,
        (route_id,),
    )
    if not rows:
        raise HTTPException(404, "unknown route")
    for row in rows:
        row["directions"] = row["directions"] or []
    return rows


NEARBY_RADIUS_M = 800  # about a 10-minute walk
NEARBY_LIMIT = 8


@router.get("/api/stops/nearby")
async def nearby_stops(
    request: Request,
    lat: float = Query(ge=-90, le=90),
    lon: float = Query(ge=-180, le=180),
) -> list[dict]:
    """The closest stops within walking distance, nearest first, with the routes serving each."""
    return await fetch_all(
        request.app.state.pool,
        f"""
        WITH here AS (SELECT ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography AS pt),
        near AS (
            SELECT s.stop_id, s.name, s.code, s.geom, ST_Distance(s.geom, here.pt) AS dist
            FROM stops s, here
            WHERE s.feed_version_id = {ACTIVE_VERSION}
              AND ST_DWithin(s.geom, here.pt, %(radius)s)
            ORDER BY s.geom <-> here.pt
            LIMIT %(limit)s
        )
        SELECT n.stop_id, n.name, n.code,
               round(ST_Y(n.geom::geometry)::numeric, 6)::float8 AS lat,
               round(ST_X(n.geom::geometry)::numeric, 6)::float8 AS lon,
               round(n.dist)::int AS distance_m,
               ARRAY(
                   SELECT DISTINCT t.route_id
                   FROM stop_times st
                   JOIN trips t ON t.feed_version_id = st.feed_version_id
                       AND t.trip_id = st.trip_id
                   WHERE st.feed_version_id = {ACTIVE_VERSION} AND st.stop_id = n.stop_id
               ) AS route_ids
        FROM near n
        ORDER BY n.dist
        """,
        {"lat": lat, "lon": lon, "radius": NEARBY_RADIUS_M, "limit": NEARBY_LIMIT},
    )
