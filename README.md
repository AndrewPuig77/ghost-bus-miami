# Ghost Bus Miami

[![CI](https://github.com/AndrewPuig77/ghost-bus-miami/actions/workflows/ci.yml/badge.svg)](https://github.com/AndrewPuig77/ghost-bus-miami/actions/workflows/ci.yml)

> Transit apps show where your bus is. This shows whether you can count on it.

A live map of every Miami-Dade bus that also keeps a record of what actually happened. Every
GPS ping is stored, and that history is used to measure reliability: **ghost buses** (trips
that were scheduled but never showed up), lateness, bunching, and arrival estimates with honest
ranges instead of a single minute.

**Live:** https://andrew-puig-ideapad-flex-5-16iau7.tail036940.ts.net

**Status:** complete: live map, ghost bus detection, report cards, arrival ranges, fallback
mode and commute alerts. The site is self-hosted on a home server (an Ubuntu laptop running
the Docker Compose stack, published over HTTPS with Tailscale Funnel), collecting 24/7.
See [docs/self-hosting.md](docs/self-hosting.md).

## Demo

Recorded on December 1, 2026, running locally against real Miami-Dade data
([MP4 version](docs/demo/ghost-bus-miami-demo.mp4)):

![Ghost Bus Miami demo](docs/demo/ghost-bus-miami-demo.gif)

1. The live map, with every bus colored by how fresh its position is.
2. How the previous day's buses actually did: of 2,566 trips checked, 92% showed up, 6% were
   ghosts, 3% were canceled, and 41% of stops were reached on time.
3. A route's report card: Route 601 gets an F, typically 16 minutes late.
4. A stop's upcoming buses, each with the range it usually arrives in.
5. Every route's grade, worst first.
6. Fallback mode. For the recording, the live data outage is simulated in the browser.

| Arrival ranges at a stop | Fallback mode | On a phone |
|---|---|---|
| ![Upcoming buses at a stop with arrival ranges](docs/demo/04-arrival-ranges.png) | ![Banner shown when live data is down](docs/demo/06-fallback-mode.png) | ![Route report card on a phone](docs/demo/07-phone.png) |

## Features

| | Feature |
|---|---|
| ✅ | **Live map.** Every bus, updated over a WebSocket as new positions arrive |
| ✅ | **Live lateness.** Each bus is colored by how late it is right now, or by how old its GPS fix is |
| ✅ | **Route view.** Search routes by number or place, star favorites, and share a link to any route |
| ✅ | **Ghost bus detection.** Scheduled trips that were never canceled and never appeared |
| ✅ | **Lateness and bunching**, measured at every stop from the GPS history |
| ✅ | **Route report cards.** A letter grade per route, with on-time rates by hour |
| ✅ | **Arrival ranges.** "Usually 7:44–7:53", from how that bus has actually run |
| ✅ | **Fallback mode.** When live data is down, the site says so and leans on the schedule and history |
| ✅ | **Bus details.** Click a bus to see which way it's heading, how late it is, its next stop, its route drawn on the map, and how that trip usually does |
| ✅ | **Near me.** Shows where you are and the stops within a 10-minute walk, with their next buses |
| ✅ | **Phones and dark mode.** The panel minimizes to a bar on small screens, and the site follows the device's dark mode |
| ✅ | **Commute alerts.** A browser notification if your bus is canceled or no bus is tracking it |

## How it works

```mermaid
flowchart LR
    S[Swiftly GTFS-realtime<br/>vehicle positions, trip updates] -->|poll 15s / 30s| W[Ingestion worker]
    G[Miami-Dade static GTFS<br/>schedule] -->|daily| W
    W --> P[(Postgres + PostGIS<br/>full history)]
    W --> R[(Redis<br/>latest positions, pub/sub)]
    R --> A[FastAPI<br/>REST + WebSocket]
    P --> A
    P <--> J[Jobs<br/>detection every 5 min<br/>alerts every minute]
    R --> J
    J -->|Web Push| N[Riders' browsers]
    A --> C[Caddy] --> B[React + Leaflet map]
```

- **Ingestion worker** (Python, asyncio): polls vehicle positions every 15s and trip updates
  every 30s. Every request shares one rolling budget that stays under the provider's rate
  limit; failures back off exponentially and a `429` pauses everything. Each poll is logged.
- **History** (Postgres + PostGIS): pings go into daily partitions; each static schedule is
  stored as its own version (identified by its SHA-256), so old history still joins to the
  schedule that was in effect at the time.
- **Live path** (Redis): the worker writes each bus's latest position and publishes what moved.
  The API holds one subscription and fans it out to every browser, dropping any client that
  falls behind instead of letting it slow the others.
- **Map** (React, TypeScript, Leaflet): a snapshot on connect, then streamed updates.
  Ages are measured against the server's clock, so a wrong device clock can't make data look
  fresher than it is.
- **Jobs**: every 5 minutes, judge each trip that ended over an hour ago; every minute, check
  riders' saved buses and send push notifications.

### How reliability is measured

Each finished trip gets one outcome:

| Outcome | Meaning |
|---|---|
| completed | Seen at at least half its stops |
| partial | Seen at some stops, then lost |
| canceled | Announced as canceled by the agency, and never seen |
| **ghost** | Scheduled, never announced as canceled, never seen |
| no_data | Our own collection had a gap during the trip, so it isn't judged |

- **When a bus reached each stop:** pings and stops are both placed along the route's path as
  "metres from the start" (linear referencing), and the time the bus passed each stop is
  interpolated between pings. Pings may only move forward a plausible distance, so loops and
  GPS noise can't jump a bus around. A stop counts as **on time** from 1 minute early to 5
  minutes late.
- **Bunching:** a bus arriving less than a quarter of the scheduled gap behind the one ahead,
  for 3 or more stops in a row.
- **Fairness checks**, each found in the real data: routes the live feed never tracks (city
  trolleys in the county schedule) are left out instead of counted as ghosts; a bus running a
  trip without announcing it still gets credit; a bus that switches to its next trip just
  before the last stop is followed for a few more minutes.
- **Report card grade:** the average of "trips that showed up" and "stops on time" (A ≥ 90,
  F < 60), shown once a route has 20 judged trips.
- **Arrival ranges:** the 10th to 90th percentile of past arrivals at that stop, for the same
  route and direction, on the same kind of day, within an hour of the same time.

### Engineering notes

- **Rate limits as a hard constraint:** a rolling-window budget (150 of the 180 allowed
  requests per 15 minutes) is enforced in one place for every request.
- **Bulk loading:** the ~1M-row schedule loads through `COPY` into staging tables in a single
  transaction; a new version becomes active only once it has loaded completely.
- **Data quality:** pings with impossible timestamps or `(0, 0)` positions are dropped, a
  repeated GPS timestamp is stored once, and canceled trips keep when they were first seen
  canceled.
- **Bounded storage:** the last 11 whole months of history are kept (raw pings are about
  0.5 GB a day). On the 1st of each month the oldest month is removed: ping days and
  monthly arrival partitions are dropped whole, which is instant and frees the disk at once.
- **Never blaming the agency for our outages:** if the worker missed more than 5 minutes of
  polls during a trip, the trip is `no_data`, not `ghost`.
- **Push alerts without accounts:** a browser is identified by its push endpoint, which only
  travels in request bodies. Endpoints are limited to the real push services, so the server
  can't be pointed at internal addresses.
- **Self-hosted:** the same Compose stack runs on a home laptop. Tailscale Funnel gives it a
  public HTTPS address without opening router ports or exposing the home IP; Postgres, Redis
  and the API listen only on localhost, and every service restarts on its own after a reboot.
- **CI:** GitHub Actions runs lint, tests against a real PostGIS database, a frontend
  type-check and image builds on every pull request; `main` only accepts changes that pass.
- **Runs on x86 and ARM:** the Postgres + PostGIS image is built from `db/Dockerfile` because
  the common PostGIS image is x86-only.

## Tech stack

- **Backend:** Python 3.13, FastAPI, asyncio, psycopg 3, Alembic
- **Data:** PostgreSQL 17 + PostGIS, Redis
- **Frontend:** React, TypeScript, Vite, Leaflet
- **Infrastructure:** Docker Compose, Caddy, Tailscale Funnel, GitHub Actions

## Run it locally

You need Docker and your own [Swiftly](https://www.goswift.ly/) API key for Miami-Dade
real-time data. No key is included in this repository.

```sh
cp .env.example .env    # set SWIFTLY_API_KEY and a Postgres password
docker compose up --build
docker compose run --rm api python -m app.gtfs.loader   # load the schedule (safe to re-run)
```

- Map: http://localhost:8080
- API: http://localhost:8000/health

Database migrations run automatically on startup. The worker reloads the schedule daily.

Commute alerts need a VAPID key pair (alerts stay off without one):

```sh
docker compose run --rm api python -m app.alerts.keys >> .env
docker compose up -d
```

To judge a past day again after changing the detection logic:

```sh
docker compose run --rm api python -m app.detection.main --date 2026-11-30 --recompute
```

### Tests

The tests run against real Postgres and Redis (a scratch database and Redis db 15):

```sh
docker compose run --rm -v ./backend:/src -w /src \
  -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy \
  -e TEST_ADMIN_DSN=postgresql://ghostbus:change-me@db:5432/ghostbus \
  -e TEST_REDIS_URL=redis://redis:6379/15 \
  api uv run pytest
```

### Developing without containers

Backend, with [uv](https://docs.astral.sh/uv/):

```sh
cd backend
uv sync
uv run pytest
uv run ruff check .
uv run uvicorn app.api.main:app --reload
```

Frontend, with Node 22+ (Vite forwards `/api` and `/ws` to the API on port 8000):

```sh
cd frontend
npm install
npm run dev    # http://localhost:5173
```

## API

| Endpoint | Returns |
|---|---|
| `GET /api/vehicles` | Every bus heard from in the last 30 minutes, with `server_time` |
| `WS /ws/vehicles` | A snapshot on connect, then each poll's moved buses as they arrive |
| `GET /api/status` | Last attempt, success and error for each live feed |
| `GET /api/routes` | Routes from the active schedule, in number order |
| `GET /api/routes/{id}/shapes` | GeoJSON of every path the route's trips follow |
| `GET /api/routes/{id}/stops` | The route's stops, with the directions that serve each |
| `GET /api/today` | The latest day's outcomes, on-time rate, bunching and worst routes |
| `GET /api/report-cards` | Every route's grade over the last 30 days, worst first |
| `GET /api/routes/{id}/report` | One route's report card, by day and by hour |
| `GET /api/trips/{id}` | A running trip: how late it is now, next stop, path, and its track record |
| `GET /api/vehicles/delays` | Roughly how late each bus is right now, from its next stop |
| `GET /api/stops/nearby?lat=&lon=` | The closest stops within walking distance, with the routes serving them |
| `GET /api/stops/{id}/departures` | Upcoming buses at a stop, with arrival ranges and live status |
| `GET /api/alerts/key` | The push public key (404 while alerts are off) |
| `POST /api/alerts` | Save a commute alert for this browser |
| `POST /api/alerts/list`, `POST /api/alerts/{id}/delete` | Manage this browser's alerts |

`/api/status` also reports the overall `mode`: `live`, `delayed`, or `down` (fallback mode).

## Repository layout

```
backend/
  app/
    api/         FastAPI routes and WebSocket
    worker/      live feed polling, parsing and storage
    gtfs/        static schedule loader
    detection/   trip outcomes, stop arrivals and bunching
    alerts/      commute alert checks and Web Push
    jobs.py      the jobs service loop
    service_days.py  which schedule and services run on a given day
    config.py    settings from environment variables
  migrations/    database migrations (Alembic)
  tests/
frontend/        React app, and the Caddy config that serves it
db/              Postgres + PostGIS image (x86 and ARM)
docs/            demo recording, and how the live site is self-hosted
.github/         CI workflow
docker-compose.yml
```

How the live site is hosted is described in [docs/self-hosting.md](docs/self-hosting.md).

## Data and attribution

- Real-time vehicle positions and trip updates: [Swiftly](https://www.goswift.ly/) GTFS-realtime
  API.
- Schedule: [Miami-Dade Transit](https://www.miamidade.gov/global/transportation/home.page)
  public GTFS feed.
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.

This is an independent project. It is not affiliated with or endorsed by Miami-Dade County,
Miami-Dade Transit, or Swiftly.
