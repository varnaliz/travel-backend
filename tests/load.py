"""Load check for M2 to M4: a fixed 100 requests per second over 50 connections.

Quick check:  docker compose run --rm --no-deps tests python tests/load.py
Full length:  docker compose run --rm --no-deps tests python tests/load.py 10 60
The numbers are the seconds of warm-up and of measuring, for each endpoint.
"""

import asyncio
import math
import sys
import time

import httpx

BASE_URL = "http://api:8000"
RATE = 100
CONNECTIONS = 50
# Our own extra check: many filters and a sort, over all 5,000 packages.
FILTERED = "/packages?category=family&maxPrice=9000&minDays=4&travellers=2&sort=priceLow"
# (path, slowest p95 allowed in milliseconds)
TARGETS = [
    ("/home", 300),
    ("/packages?destination=London", 300),
    (FILTERED, 300),
    ("/packages/{id}", 200),
]


async def run(client, path, seconds):
    """Return the times in milliseconds and the number of failed requests."""
    times, errors = [], 0

    async def send(number, due):
        nonlocal errors
        try:
            response = await client.get(path.format(id=number % 5000 + 1))
            errors += response.status_code != 200
        except httpx.HTTPError:
            errors += 1
        # Measured from when the request was due, so waiting for a connection counts.
        times.append((time.perf_counter() - due) * 1000)

    start = time.perf_counter()
    async with asyncio.TaskGroup() as tasks:
        for number in range(seconds * RATE):
            due = start + number / RATE
            await asyncio.sleep(max(0, due - time.perf_counter()))
            tasks.create_task(send(number, due))
    return sorted(times), errors


async def main():
    warm_up, measure = (int(value) for value in sys.argv[1:3]) if len(sys.argv) > 2 else (3, 14)
    limits = httpx.Limits(max_connections=CONNECTIONS, max_keepalive_connections=CONNECTIONS)
    passed = True
    async with httpx.AsyncClient(base_url=BASE_URL, limits=limits, timeout=10) as client:
        body = {"email": "user1@example.com", "password": "password123"}
        token = (await client.post("/auth/login", json=body)).json()["accessToken"]
        client.headers["Authorization"] = f"Bearer {token}"
        for path, allowed in TARGETS:
            await run(client, path, warm_up)
            times, errors = await run(client, path, measure)
            p95 = times[math.ceil(len(times) * 0.95) - 1]
            ok = p95 <= allowed and errors == 0
            passed = passed and ok
            print(
                f"{'PASS' if ok else 'FAIL'}  {path[:30]:30} p95 {p95:6.1f} ms (max {allowed})  "
                f"slowest {times[-1]:6.1f} ms  errors {errors}/{len(times)}",
                flush=True,
            )
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    asyncio.run(main())
