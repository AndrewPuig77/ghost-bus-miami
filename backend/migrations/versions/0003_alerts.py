"""Commute alerts: browser push subscriptions, saved buses, and what was sent.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per browser that allowed notifications. The endpoint is a secret URL issued by
-- the browser's push service; knowing it is what lets a browser manage its own alerts.
CREATE TABLE push_subscriptions (
    id          bigserial PRIMARY KEY,
    endpoint    text NOT NULL UNIQUE,
    p256dh      text NOT NULL,
    auth        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    last_sent_at timestamptz
);

-- "Tell me about route X at stop Y, around this time, on these days."
CREATE TABLE commute_alerts (
    id              bigserial PRIMARY KEY,
    subscription_id bigint NOT NULL REFERENCES push_subscriptions ON DELETE CASCADE,
    route_id        text NOT NULL,
    stop_id         text NOT NULL,
    direction_id    smallint,
    window_start    time NOT NULL,
    window_end      time NOT NULL,
    weekdays        smallint[] NOT NULL,   -- ISO days: 1 = Monday ... 7 = Sunday
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (window_start <= window_end),
    CHECK (weekdays <@ ARRAY[1, 2, 3, 4, 5, 6, 7]::smallint[] AND cardinality(weekdays) > 0)
);
CREATE INDEX commute_alerts_subscription_idx ON commute_alerts (subscription_id);

-- Each alert fires at most once per trip and kind.
CREATE TABLE alert_log (
    alert_id      bigint NOT NULL REFERENCES commute_alerts ON DELETE CASCADE,
    service_date  date NOT NULL,
    trip_id       text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('canceled', 'not_tracking')),
    sent_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (alert_id, service_date, trip_id, kind)
);
"""

DOWNGRADE = """
DROP TABLE alert_log, commute_alerts, push_subscriptions;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
