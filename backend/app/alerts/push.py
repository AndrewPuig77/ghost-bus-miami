"""Send browser push notifications (Web Push with VAPID).

The server POSTs to whatever endpoint a browser registered, so endpoints are limited to
the real push services; otherwise anyone could make the server send requests to internal
addresses (server-side request forgery).
"""

import json
import logging
from collections.abc import Callable
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush

from app.config import Settings

log = logging.getLogger(__name__)

# Chrome/Edge/Android (FCM), Firefox (Mozilla), Safari and iOS (Apple), Windows (WNS).
PUSH_SERVICE_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)

# How long a push service keeps trying to deliver: a stale alert is worse than none.
TTL_S = 15 * 60

# Sends one payload to one subscription; returns False if the subscription is gone.
Sender = Callable[[dict, dict], bool]


def allowed_endpoint(endpoint: str) -> bool:
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and parts.port in (None, 443)
        and any(host == h or host.endswith("." + h) for h in PUSH_SERVICE_HOSTS)
    )


def subscription_info(row: dict) -> dict:
    return {"endpoint": row["endpoint"], "keys": {"p256dh": row["p256dh"], "auth": row["auth"]}}


def make_sender(settings: Settings) -> Sender | None:
    """A Web Push sender, or None while VAPID keys aren't configured."""
    if not (settings.vapid_public_key and settings.vapid_private_key):
        return None

    def send(subscription: dict, payload: dict) -> bool:
        if not allowed_endpoint(subscription["endpoint"]):
            return False
        try:
            webpush(
                subscription_info=subscription_info(subscription),
                data=json.dumps(payload),
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject},
                ttl=TTL_S,
                timeout=10,
            )
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                return False  # the browser unsubscribed or the subscription expired
            log.warning("push failed (%s): %s", status, exc)
        return True

    return send
