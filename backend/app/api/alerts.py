"""Commute alerts API: save, list and delete a browser's alerts.

There are no accounts. A browser proves who it is by its push endpoint, a long secret
URL only it and the push service know, so endpoints travel in request bodies (never in
URLs, which end up in logs).
"""

from datetime import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app.alerts.push import allowed_endpoint, make_sender
from app.api.schedule import ACTIVE_VERSION, fetch_all

router = APIRouter()

MAX_ALERTS_PER_BROWSER = 10


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class PushSubscription(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def known_push_service(cls, value: str) -> str:
        if not allowed_endpoint(value):
            raise ValueError("not a recognised browser push service")
        return value


class Owner(BaseModel):
    endpoint: str = Field(max_length=1000)


class NewAlert(BaseModel):
    subscription: PushSubscription
    route_id: str = Field(max_length=64)
    stop_id: str = Field(max_length=64)
    direction_id: int | None = Field(default=None, ge=0, le=1)
    window_start: time
    window_end: time
    weekdays: list[int] = Field(min_length=1, max_length=7)

    @field_validator("weekdays")
    @classmethod
    def iso_days(cls, value: list[int]) -> list[int]:
        if any(d < 1 or d > 7 for d in value):
            raise ValueError("weekdays are 1 (Monday) to 7 (Sunday)")
        return sorted(set(value))

    @model_validator(mode="after")
    def ordered_window(self) -> "NewAlert":
        if self.window_start > self.window_end:
            raise ValueError("window_start must not be after window_end")
        return self


def sender_or_404(request: Request):
    send = make_sender(request.app.state.settings)
    if send is None:
        raise HTTPException(404, "alerts are not configured")
    return send


LIST_ALERTS = f"""
SELECT a.id, a.route_id, a.stop_id, a.direction_id,
       to_char(a.window_start, 'HH24:MI') AS window_start,
       to_char(a.window_end, 'HH24:MI') AS window_end,
       a.weekdays, r.short_name, r.long_name, r.color, r.text_color, s.name AS stop_name
FROM commute_alerts a
JOIN push_subscriptions p ON p.id = a.subscription_id
LEFT JOIN routes r ON r.feed_version_id = {ACTIVE_VERSION} AND r.route_id = a.route_id
LEFT JOIN stops s ON s.feed_version_id = {ACTIVE_VERSION} AND s.stop_id = a.stop_id
WHERE p.endpoint = %s
ORDER BY a.window_start, a.id
"""


@router.get("/api/alerts/key")
async def public_key(request: Request) -> dict:
    """The key browsers subscribe with; 404 when alerts are switched off."""
    sender_or_404(request)
    return {"public_key": request.app.state.settings.vapid_public_key}


@router.post("/api/alerts", status_code=201)
async def create_alert(request: Request, alert: NewAlert) -> dict:
    send = sender_or_404(request)
    pool = request.app.state.pool
    found = await fetch_all(
        pool,
        f"""
        SELECT
          EXISTS (SELECT 1 FROM routes WHERE feed_version_id = {ACTIVE_VERSION}
                  AND route_id = %(route)s) AS route,
          EXISTS (SELECT 1 FROM stops WHERE feed_version_id = {ACTIVE_VERSION}
                  AND stop_id = %(stop)s) AS stop
        """,
        {"route": alert.route_id, "stop": alert.stop_id},
    )
    if not (found[0]["route"] and found[0]["stop"]):
        raise HTTPException(404, "unknown route or stop")

    sub = alert.subscription
    async with pool.connection() as conn:
        sub_id = (
            await (
                await conn.execute(
                    """
                    INSERT INTO push_subscriptions (endpoint, p256dh, auth)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (endpoint) DO UPDATE
                        SET p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth
                    RETURNING id
                    """,
                    (sub.endpoint, sub.keys.p256dh, sub.keys.auth),
                )
            ).fetchone()
        )[0]
        count = (
            await (
                await conn.execute(
                    "SELECT count(*) FROM commute_alerts WHERE subscription_id = %s", (sub_id,)
                )
            ).fetchone()
        )[0]
        if count >= MAX_ALERTS_PER_BROWSER:
            raise HTTPException(409, f"at most {MAX_ALERTS_PER_BROWSER} alerts per browser")
        alert_id = (
            await (
                await conn.execute(
                    """
                    INSERT INTO commute_alerts (subscription_id, route_id, stop_id,
                        direction_id, window_start, window_end, weekdays)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        sub_id,
                        alert.route_id,
                        alert.stop_id,
                        alert.direction_id,
                        alert.window_start,
                        alert.window_end,
                        alert.weekdays,
                    ),
                )
            ).fetchone()
        )[0]

    # A confirmation push shows right away that notifications reach this device.
    confirmation = {
        "title": "Ghost Bus Miami alerts are on",
        "body": "You'll hear from us if your bus is canceled or isn't tracking.",
        "tag": f"confirm:{alert_id}",
        "url": "/",
    }
    await run_in_threadpool(send, sub.model_dump() | sub.keys.model_dump(), confirmation)
    return {"id": alert_id}


@router.post("/api/alerts/list")
async def list_alerts(request: Request, owner: Owner) -> list[dict]:
    return await fetch_all(request.app.state.pool, LIST_ALERTS, (owner.endpoint,))


@router.post("/api/alerts/{alert_id}/delete", status_code=204)
async def delete_alert(request: Request, alert_id: int, owner: Owner) -> None:
    async with request.app.state.pool.connection() as conn:
        deleted = await (
            await conn.execute(
                """
                DELETE FROM commute_alerts a USING push_subscriptions p
                WHERE a.id = %s AND p.id = a.subscription_id AND p.endpoint = %s
                RETURNING a.id
                """,
                (alert_id, owner.endpoint),
            )
        ).fetchone()
    if deleted is None:
        raise HTTPException(404, "no such alert for this browser")
