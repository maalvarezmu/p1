# Seat Reservation Engine: selling a limited set of seats without overselling

![Python](https://img.shields.io/badge/Python%203.13-3776AB?style=flat&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL%2016-4169E1?style=flat&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis%207-DC382D?style=flat&logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?style=flat&logo=githubactions&logoColor=white)
![k6](https://img.shields.io/badge/k6-7D64FF?style=flat&logo=k6&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat)

> A cinema seat booking service built around one hard problem: thousands of buyers racing for the same seat, with exactly one winner, no double charges, and holds that expire on their own.

## The problem

Selling a fixed number of seats is a classic concurrency trap. When many requests reach the same seat at the same moment, a naive check-then-write oversells it. This service treats PostgreSQL as the single source of truth and locks each contested seat pessimistically, so a thousand simultaneous attempts on one seat still produce a single reservation. Redis handles only the things that must not touch transactional integrity: replaying retried payments. Holds that are never paid return to the pool on their own.

| At a glance | |
|---|---|
| **Type** | Backend engineering project, high-concurrency transactions |
| **Core guarantee** | No overselling under concurrent load; exactly one winner per seat |
| **Authentication** | Simulated via an `X-User-Id` header, resolved to a real user |
| **Interface** | REST API with OpenAPI docs, plus a minimal HTML booking flow |
| **Verified** | 1,000-request concurrency tests and a k6 load run, both with zero oversells |

## Preview

![Picking seats and paying through the booking flow](./docs/img/demo.gif)

Browse the listing, pick seats on the map, and confirm payment.

## Architecture

```mermaid
flowchart LR
    user(["Browser / API client"])
    api["<b>FastAPI app</b><br/>REST API + Jinja pages"]
    sweeper["<b>Hold sweeper</b><br/>background task"]
    db[("<b>PostgreSQL 16</b><br/>source of truth")]
    redis[("<b>Redis 7</b><br/>idempotency keys")]

    user -->|HTTPS| api
    api -->|"SELECT ... FOR UPDATE"| db
    api -->|"Idempotency-Key replay"| redis
    sweeper -->|"release expired holds"| db
```

The API and the hold sweeper run inside the same process: the sweeper is an asyncio background task started on boot and cancelled cleanly on shutdown.

### Holding a seat under contention

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as PostgreSQL
    C->>A: POST /showtimes/{id}/reservations {seat_ids}
    A->>D: SELECT seats ... ORDER BY id FOR UPDATE
    Note over D: competing requests block here
    A->>A: all seats still available?
    alt all available
        A->>D: mark held, create reservation, COMMIT
        A-->>C: 200 reservation held
    else any seat taken
        A->>D: ROLLBACK
        A-->>C: 409 with the offending seat ids
    end
```

Seats are always locked in a stable id order so two overlapping requests cannot deadlock. The whole set is validated before anything is held: a reservation is all-or-nothing.

### Reservation lifecycle

```mermaid
flowchart LR
    H[held] -->|pay| C[confirmed]
    H -->|cancel| X[cancelled]
    H -->|10 min pass| E[expired]
    E -.->|seat returns to pool| AV([available seat])
    X -.->|seat returns to pool| AV
```

A hold lasts ten minutes. Confirming it sells the seats and records an order; cancelling or letting it expire returns the seats to the pool.

## Engineering decisions

| Decision | Benefit |
|---|---|
| PostgreSQL as the single source of truth | Correctness never depends on Redis being up |
| Pessimistic `SELECT ... FOR UPDATE` on the contested seats | Overselling is impossible even under heavy contention |
| Seats locked in a stable id order | Two overlapping requests cannot deadlock each other |
| All-or-nothing validation per reservation | A multi-seat booking either holds every seat or none |
| Holds expire with a background sweeper (conditional bulk `UPDATE` on the DB clock) | Abandoned carts free their seats without a human |
| `Idempotency-Key` on payment, stored in Redis | A retried confirm replays the first result instead of charging twice |
| Payment revalidated under the lock | A hold the sweeper just expired cannot be confirmed in a race |
| Ownership checked on every reservation action | A user cannot confirm or cancel someone else's reservation |
| Simulated auth via `X-User-Id` header | Keeps the focus on concurrency, not on an auth stack |
| Frozen total stored on the reservation | The price a buyer sees at hold time is the price they pay |

### A note on the no-oversell guarantee

The guarantee comes from the pessimistic lock and the status check inside one transaction, not from a database constraint. The unique constraint on `reservation_seats` only prevents the same seat appearing twice within a single reservation; it does not stop two different reservations from claiming the same seat. That is the lock's job. This is a deliberate trade-off and the concurrency tests exist to prove it holds.

## API

Authentication is simulated: send `X-User-Id: <id>` and it is resolved to a real user, or rejected with 401. The seeded demo users have ids 2 through a handful more.

| Method | Route | Description |
|---|---|---|
| `GET` | `/api/movies` | List movies |
| `GET` | `/api/movies/{id}` | One movie |
| `GET` | `/api/movies/{id}/showtimes` | Showtimes for a movie |
| `GET` | `/api/showtimes/{id}/seats` | Seat map with per-seat status and price |
| `POST` | `/api/showtimes/{id}/reservations` | Hold a set of seats (auth) |
| `POST` | `/api/reservations/{id}/confirm` | Pay and confirm a hold (auth, `Idempotency-Key` honored) |
| `POST` | `/api/reservations/{id}/cancel` | Cancel a hold and release its seats (auth) |
| `GET` | `/api/reservations/{id}` | Current state of a reservation (auth) |
| `GET` | `/api/reservations/orders` | The user's orders, newest first (auth) |
| `GET` | `/health`, `/health/db` | Liveness and database checks |

Interactive OpenAPI docs are served at `/docs`. The HTML booking flow (`/`, `/movies/{id}`, `/showtimes/{id}`, summary, payment, success, `/orders`) runs on the same app.

### Reserving a seat

```bash
curl -X POST http://localhost:8000/api/showtimes/1/reservations \
  -H "X-User-Id: 2" -H "Content-Type: application/json" \
  -d '{"seat_ids": [16528]}'
```

A successful hold returns `200` with the reservation and its seats; a lost race returns `409` with `unavailable_seat_ids` so a client can highlight them.

## Seat pricing

When an auditorium is seeded, seats are scored by view quality (a vertical sweet spot about 70% of the way back, weighted toward the center) and split into `premium`, `standard` and `economy` tiers. The scoring lives in `app/services/seating.py` as pure, testable functions.

## Running it

### Prerequisites
Docker and Docker Compose. For local development without containers: [uv](https://docs.astral.sh/uv/), PostgreSQL 16 and Redis 7.

### With Docker Compose

```bash
cp .env.example .env          # set POSTGRES_PASSWORD and a TMDB_ACCESS_TOKEN
docker compose up -d
docker compose exec api python -m scripts.seed   # pull movies from TMDB and build showtimes
```

The API is then at `http://localhost:8000` (`/docs` for the API, `/` for the booking pages). Migrations run automatically on container start.

### Locally with uv

```bash
uv sync --all-groups
uv run alembic upgrade head
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload
```

The seed script fetches popular movies, cast and genres from TMDB, so it needs a `TMDB_ACCESS_TOKEN` in your environment.

## Testing and CI

The suite runs against a real PostgreSQL and a real Redis; nothing is mocked that matters.

```bash
uv run pytest -m "not e2e"    # the CI suite
uv run pytest                 # include the HTTP end-to-end concurrency test
```

- **`test_concurrency_service.py`** fires 1,000 coroutines, each in its own session, at the same seat and asserts exactly one wins and the seat is held once in the database.
- **`test_concurrency.py`** (marked `e2e`) does the same over real HTTP against a running server.
- **`test_payment.py`** covers the confirm/cancel state machine: double confirm, non-owner, expired hold and double cancel are all rejected.
- **`test_holds.py`** proves the sweeper reclaims only expired holds and leaves live ones alone.
- **`test_idempotency.py`** checks that a stored response is replayed and that keys are scoped per user and per operation.

GitHub Actions runs on every push and pull request to `main`: it spins up Postgres and Redis service containers, applies the migrations, lints with `ruff`, and runs the non-e2e suite.

### Load test

`k6/load_test.js` runs a read-throughput scenario followed by a contention scenario where 100 virtual users race for one seat. A representative run (`k6/results.txt`):

| Metric | Result |
|---|---|
| Read path p95 / p99 | 438 ms / 505 ms |
| Read path error rate | 0.00% |
| Winners for the contested seat | 1 (99 clean `409` losses) |
| Request throughput | ~117 req/s |

```bash
docker compose up -d
uv run uvicorn app.main:app
uv run python -m scripts.seed
k6 run k6/load_test.js
```

## Project structure

```text
app/core/          Config, database, Redis, idempotency, simulated auth
app/models/        SQLAlchemy models (movies, showtimes, seats, reservations, orders)
app/schemas/       Pydantic request/response models
app/services/      Reservation concurrency logic and seat scoring
app/routers/       REST endpoints
app/templates/     Jinja pages for the booking flow
app/static/        CSS and client-side JavaScript
alembic/           Database migrations
scripts/seed.py    Demo data from TMDB
tests/             Concurrency, payment, holds and idempotency tests
k6/                Load test and recorded results
.github/workflows/ CI pipeline
```

## Known limitations

- Authentication is simulated; there is no password or token flow by design.
- The `/orders` HTML page uses a fixed demo user id; the JSON API resolves the user from the `X-User-Id` header.
- Payment confirmation is a state transition, not a real payment integration.

## Credits and attributions

- The site icon ([`app/static/img/icon.png`](app/static/img/icon.png)) is a [movie icon](https://www.flaticon.com/free-icon/movie_4831203) from [Flaticon](https://www.flaticon.com/), used under the Flaticon Free License with attribution.
- Movie data (titles, overviews, posters, cast and genres) is fetched from [The Movie Database (TMDB)](https://www.themoviedb.org/) by the seed script. This product uses the TMDB API but is not endorsed or certified by TMDB.

## License

Released under the MIT License. See [LICENSE](LICENSE).
