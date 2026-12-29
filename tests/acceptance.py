"""Check M5 to M12 against the running containers, over real HTTP.

It makes real bookings, so run it on a freshly seeded system that you can reset:
docker compose run --build --rm --no-deps tests python tests/acceptance.py
"""

import asyncio
import math
import sys
import time
from collections import Counter
from datetime import date, timedelta
from uuid import uuid4

import httpx
import load

api = httpx.AsyncClient(base_url="http://api:8000", timeout=30)
failures = 0


def check(name, passed, detail=""):
    global failures
    failures += not passed
    print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}", flush=True)


async def login(number):
    body = {"email": f"user{number}@example.com", "password": "password123"}
    token = (await api.post("/auth/login", json=body)).json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


async def book(customer, departure, key=None, promo=None):
    headers = {**customer, "Idempotency-Key": key or str(uuid4())}
    body = {"departureId": departure, "travellers": 1, "promoCode": promo}
    return await api.post("/bookings", json=body, headers=headers)


async def seats_left(customer, departure):
    package = (await api.get(f"/packages/{1 if departure <= 3 else 2}", headers=customer)).json()
    return next(d["seatsLeft"] for d in package["departures"] if d["id"] == departure)


async def charge_count(booking_id):
    calls = (await api.get("/test/calls")).json()["paymentCharges"]
    return sum(call["bookingId"] == booking_id for call in calls)


async def settings(**values):
    (await api.post("/test/settings", json=values)).raise_for_status()


async def make_plans(customer, count):
    """Ask for plans at the same moment. Return their ids and the slowest reply."""
    trip = {"destinations": ["Rome"], "startDate": str(date.today() + timedelta(30)), "days": 3}
    start = time.monotonic()
    replies = await asyncio.gather(
        *(api.post("/trip-plans", json=trip, headers=customer) for _ in range(count))
    )
    return [reply.json()["id"] for reply in replies], time.monotonic() - start


async def plan_statuses(customer, ids):
    replies = [await api.get(f"/trip-plans/{plan_id}", headers=customer) for plan_id in ids]
    return Counter(reply.json()["status"] for reply in replies)


async def check_plans(name, customer, count, expected):
    start = time.monotonic()
    ids, slowest = await make_plans(customer, count)
    while "pending" in (statuses := await plan_statuses(customer, ids)):
        if time.monotonic() - start > 35:
            break
        await asyncio.sleep(0.5)
    seconds = time.monotonic() - start
    calls = (await api.get("/test/calls")).json()["aiCalls"]
    most_calls = max(sum(call["tripPlanId"] == plan_id for call in calls) for plan_id in ids)
    ok = statuses == {expected: count} and seconds <= 30 and slowest <= 10 and most_calls <= 3
    detail = f"{dict(statuses)} in {seconds:.1f} s, at most {most_calls} calls"
    check(name, ok, detail)
    return ids


async def check_home_under_load(customer):
    limits = httpx.Limits(max_connections=50, max_keepalive_connections=50)
    async with httpx.AsyncClient(
        base_url=load.BASE_URL, headers=customer, limits=limits, timeout=10
    ) as client:
        times, errors = await load.run(client, "/home", 20)
    p95 = times[math.ceil(len(times) * 0.95) - 1]
    check("M11 Home while 20 plans wait", p95 <= 300 and errors == 0, f"p95 {p95:.1f} ms")


async def main():
    one, two = await login(1), await login(2)
    await settings(payment="ok")

    replies = await asyncio.gather(*(book(one, 1) for _ in range(50)))
    codes = Counter(r.status_code for r in replies)
    left = await seats_left(one, 1)
    check("M5 no overselling", codes == {201: 10, 409: 40} and left == 0, f"{dict(codes)}")

    await settings(payment="slow")
    key = str(uuid4())
    replies = await asyncio.gather(*(book(one, 2, key) for _ in range(20)))
    ids = {r.json()["id"] for r in replies if r.status_code < 300}
    codes = Counter(r.status_code for r in replies)
    ok = len(ids) == 1 and set(codes) <= {200, 201, 409} and await charge_count(*ids) == 1
    check("M6 same key", ok and await seats_left(one, 2) == 9, f"{dict(codes)}")

    await settings(payment="charge_then_timeout")
    key, start = str(uuid4()), time.monotonic()
    replies = [await book(one, 3, key) for _ in range(6)]
    booking = replies[0].json()
    status = (await api.get(f"/bookings/{booking['id']}", headers=one)).json()["status"]
    ok = status == "confirmed" and await charge_count(booking["id"]) == 1
    seconds = time.monotonic() - start
    check("M7 lost reply", ok and await seats_left(one, 3) == 9, f"{seconds:.1f} s")

    await settings(payment="decline")
    reply = await book(one, 4)
    check("M8 declined", reply.status_code == 402 and await seats_left(one, 4) == 10)

    await settings(payment="ok")
    replies = await asyncio.gather(*(book(one, 5, promo="FLASH50") for _ in range(10)))
    codes = Counter(r.status_code for r in replies)
    totals = [r.json()["total"] for r in replies if r.status_code == 201]
    check("M9 used once", codes == {201: 1, 422: 9} and totals == [50], f"{dict(codes)}")
    await settings(flash50EndsAt="2020-01-01T00:00:00Z")
    check("M9 after end", (await book(two, 5, promo="FLASH50")).status_code == 422)

    path = f"/bookings/{booking['id']}"
    ok = (await api.get(path)).status_code == 401
    ok = ok and (await api.get(path, headers=two)).status_code == 404
    check("M12 bookings", ok and (await api.get("/bookings", headers=two)).json()["items"] == [])

    await settings(ai="ok")
    [plan_id] = await check_plans("Trip plan, AI ok", one, 1, "ready")
    path = f"/trip-plans/{plan_id}"
    ok = (await api.get(path)).status_code == 401
    ok = ok and (await api.get(path, headers=two)).status_code == 404
    check("M12 plans", ok and (await api.get("/trip-plans", headers=two)).json()["items"] == [])
    await settings(ai="error")
    await check_plans("M10 AI error", one, 5, "failed")
    await settings(ai="malformed")
    await check_plans("M10 AI malformed", one, 5, "failed")
    # 20 slow plans instead of 5, so that M11 can be measured while they wait.
    await settings(ai="slow")
    await asyncio.gather(check_plans("M10 AI slow", one, 20, "failed"), check_home_under_load(two))
    sys.exit(1 if failures else 0)


asyncio.run(main())
