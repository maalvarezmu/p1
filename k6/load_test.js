// k6 load test for the seat reservation engine.
//
// Two scenarios in one run:
//   1. read_load   -> throughput/latency of the read path (movies, showtimes, seats)
//   2. contention  -> many VUs race for the SAME seat; exactly one must win,
//                     proving the pessimistic lock prevents overselling.
//
// Run the full stack first:
//   docker compose up -d
//   uv run uvicorn app.main:app
//   uv run python -m scripts.seed      # needs movies, showtimes, seats, users
//
// Then:
//   k6 run k6/load_test.js
//
// Override the target with: k6 run -e BASE_URL=http://127.0.0.1:8000 k6/load_test.js

import http from "k6/http";
import { check, fail } from "k6";
import { Counter } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";

// Range of seeded user ids the contention scenario rotates through.
const USER_ID_MIN = Number(__ENV.USER_ID_MIN || 2);
const USER_ID_MAX = Number(__ENV.USER_ID_MAX || 6);

// Custom metric: how many reservation attempts actually succeeded.
const reservationWins = new Counter("reservation_wins");
const reservationLosses = new Counter("reservation_losses");

export const options = {
  scenarios: {
    read_load: {
      executor: "ramping-vus",
      exec: "readScenario",
      startVUs: 0,
      stages: [
        { duration: "15s", target: 50 }, // ramp up
        { duration: "30s", target: 50 }, // hold
        { duration: "10s", target: 0 },  // ramp down
      ],
      gracefulRampDown: "5s",
    },
    contention: {
      executor: "per-vu-iterations",
      exec: "contentionScenario",
      vus: 100,
      iterations: 1, // each VU tries exactly once for the same seat
      startTime: "60s", // start after read_load finishes
      maxDuration: "30s",
    },
  },
  thresholds: {
    // Read path should stay fast and error-free.
    "http_req_duration{scenario:read_load}": ["p(95)<800", "p(99)<1200"],
    "http_req_failed{scenario:read_load}": ["rate<0.01"],
    // Core guarantee: at most ONE winner for the contested seat (no oversell).
    reservation_wins: ["count<=1"],
  },
};

// setup() runs once; it discovers a showtime, a contested seat, and a read
// target, then hands them to every VU.
// setup() runs once; it discovers an OPEN showtime, a contested seat, and a
// read target, then hands them to every VU. A showtime is only usable if its
// sales window is open right now, otherwise the reserve endpoint returns 403.
export function setup() {
  const now = Date.now();

  const moviesRes = http.get(`${BASE_URL}/api/movies`);
  check(moviesRes, { "movies listed": (r) => r.status === 200 });
  const movies = moviesRes.json();
  if (!movies || movies.length === 0) {
    fail("No movies; run the seed first.");
  }

  for (const movie of movies) {
    const stRes = http.get(`${BASE_URL}/api/movies/${movie.id}/showtimes`);
    if (stRes.status !== 200) continue;
    const showtimes = stRes.json();

    for (const st of showtimes) {
      // Skip showtimes whose sales window is not open right now.
      const opensAt = Date.parse(st.sales_open_at);
      const closesAt = Date.parse(st.sales_close_at);
      if (!(opensAt <= now && now < closesAt)) continue;

      const seatsRes = http.get(`${BASE_URL}/api/showtimes/${st.id}/seats`);
      if (seatsRes.status !== 200) continue;
      const seats = seatsRes.json();
      const available = seats.find((s) => s.status === "available");
      if (available) {
        console.log(
          `setup: using showtime ${st.id}, seat ${available.id} ` +
            `(movie ${movie.id})`,
        );
        return {
          movieId: movie.id,
          showtimeId: st.id,
          seatId: available.id,
        };
      }
    }
  }
  fail("No open showtime with an available seat; re-seed or reset seats.");
}


// Read scenario: exercise the read path with no state change.
export function readScenario(data) {
  http.get(`${BASE_URL}/api/movies`);
  http.get(`${BASE_URL}/api/movies/${data.movieId}/showtimes`);
  http.get(`${BASE_URL}/api/showtimes/${data.showtimeId}/seats`);
}

// Contention scenario: every VU attempts to hold the SAME seat once.
export function contentionScenario(data) {
  const userId = USER_ID_MIN + (__VU % (USER_ID_MAX - USER_ID_MIN + 1));
  const res = http.post(
    `${BASE_URL}/api/showtimes/${data.showtimeId}/reservations`,
    JSON.stringify({ seat_ids: [data.seatId] }),
    {
      headers: {
        "Content-Type": "application/json",
        "X-User-Id": String(userId),
      },
    },
  );

  // A win is 200/201; a loss is 409. Anything else is a real failure.
  const won = res.status === 200 || res.status === 201;
  if (won) {
    reservationWins.add(1);
  } else if (res.status === 409) {
    reservationLosses.add(1);
  }

  check(res, {
    "no server error": (r) => r.status < 500,
    "won or lost cleanly": (r) =>
      r.status === 200 || r.status === 201 || r.status === 409,
  });
}
