"""Detection results: trip outcomes, observed stop arrivals, bunching events.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = """
-- One row per scheduled trip per service day, written once the trip is over.
--   completed  tracked for at least half its stops
--   partial    tracked for some stops, then lost
--   canceled   announced as canceled in the trip updates feed, and never tracked
--   ghost      scheduled, never announced as canceled, never tracked
--   no_data    our own collection had a gap during the trip, so we can't judge it
CREATE TABLE trip_outcomes (
    service_date     date NOT NULL,
    trip_id          text NOT NULL,
    feed_version_id  int NOT NULL REFERENCES feed_versions,
    route_id         text NOT NULL,
    direction_id     smallint,
    vehicle_id       text,
    scheduled_start  timestamptz NOT NULL,
    scheduled_end    timestamptz NOT NULL,
    status           text NOT NULL
        CHECK (status IN ('completed', 'partial', 'canceled', 'ghost', 'no_data')),
    stops_total      int NOT NULL,
    stops_observed   int NOT NULL,
    stops_on_time    int NOT NULL,
    start_delay_s    int,   -- departure from the first stop, if observed
    end_delay_s      int,   -- arrival at the last stop, if observed
    median_delay_s   int,
    max_delay_s      int,
    ping_count       int NOT NULL,
    computed_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (service_date, trip_id)
);
CREATE INDEX trip_outcomes_route_idx ON trip_outcomes (route_id, service_date);

-- When each tracked trip actually reached each stop (interpolated between GPS pings).
-- Feeds lateness, bunching, report cards and arrival ranges. Monthly partitions are
-- created by the detection job.
CREATE TABLE stop_arrivals (
    service_date   date NOT NULL,
    trip_id        text NOT NULL,
    stop_sequence  int NOT NULL,
    stop_id        text NOT NULL,
    route_id       text NOT NULL,
    direction_id   smallint,
    vehicle_id     text,
    scheduled_at   timestamptz NOT NULL,
    observed_at    timestamptz NOT NULL,
    delay_s        int NOT NULL,
    PRIMARY KEY (service_date, trip_id, stop_sequence)
) PARTITION BY RANGE (service_date);
CREATE INDEX stop_arrivals_stop_idx ON stop_arrivals (stop_id, service_date);
CREATE INDEX stop_arrivals_line_idx
    ON stop_arrivals (service_date, route_id, direction_id, stop_id, observed_at);

-- A bus catching up with the one ahead of it on the same route and direction: the observed
-- gap was under a quarter of the scheduled gap for several stops in a row.
CREATE TABLE bunching_events (
    service_date         date NOT NULL,
    route_id             text NOT NULL,
    direction_id         smallint,
    lead_trip_id         text NOT NULL,
    trip_id              text NOT NULL,
    lead_vehicle_id      text,
    vehicle_id           text,
    first_stop_sequence  int NOT NULL,
    last_stop_sequence   int NOT NULL,
    stops                int NOT NULL,
    started_at           timestamptz NOT NULL,
    ended_at             timestamptz NOT NULL,
    min_gap_s            int NOT NULL,
    scheduled_gap_s      int NOT NULL,
    PRIMARY KEY (service_date, trip_id, first_stop_sequence)
);
CREATE INDEX bunching_events_route_idx ON bunching_events (route_id, service_date);
"""

DOWNGRADE = """
DROP TABLE bunching_events, stop_arrivals, trip_outcomes;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
