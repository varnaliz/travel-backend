from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db import engine


@pytest.fixture
async def empty_tables(client):
    async with engine.begin() as connection:
        for table in ("trip_plans", "promo_redemptions", "bookings"):
            await connection.execute(text(f"DELETE FROM {table}"))


async def read(client, admin, query=""):
    response = await client.get(f"/metrics{query}", headers=admin)
    assert response.status_code == 200, response.text
    return response.json()


async def test_nothing_to_count_yet(client, admin, empty_tables):
    metrics = await read(client, admin)
    assert metrics["bookings"] == {
        "total": 0,
        "confirmed": 0,
        "failed": 0,
        "pending": 0,
        "successPercent": None,
        "failureReasons": {},
        "confirmedValueAed": 0,
    }
    assert metrics["tripPlans"]["aiCalls"] == 0
    assert metrics["tripPlans"]["averageSecondsToReady"] is None


async def test_booking_totals(client, admin, user1, new_departure, change_settings, empty_tables):
    departure = await new_departure()

    async def book(travellers):
        await client.post(
            "/bookings",
            json={"departureId": departure, "travellers": travellers},
            headers={**user1, "Idempotency-Key": str(uuid4())},
        )

    await book(1)
    await book(2)
    await change_settings(payment="decline")
    await book(5)

    bookings = (await read(client, admin))["bookings"]
    assert (bookings["total"], bookings["confirmed"], bookings["failed"]) == (3, 2, 1)
    assert bookings["successPercent"] == 66.7
    assert bookings["failureReasons"] == {"payment_declined": 1}
    assert bookings["confirmedValueAed"] == 300  # the declined AED 500 is not counted


async def test_trip_plan_totals_and_period(client, admin, empty_tables):
    async def add(status, attempts, hours_ago=0, seconds=0, reason=None):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """
                    INSERT INTO trip_plans (id, customer_id, request, status, plan, failure_reason,
                                            attempts, created_at, updated_at)
                    SELECT :id, 1, '{}', :status,
                           CASE WHEN :status = 'ready' THEN CAST('{}' AS jsonb) END,
                           :reason, :attempts, created, created + make_interval(secs => :seconds)
                    FROM (SELECT now() - make_interval(hours => :hours_ago) AS created) times
                    """
                ),
                {
                    "id": uuid4(),
                    "status": status,
                    "reason": reason,
                    "attempts": attempts,
                    "hours_ago": hours_ago,
                    "seconds": seconds,
                },
            )

    await add("ready", 1, seconds=2)
    await add("ready", 2, seconds=5)
    await add("failed", 3, seconds=20, reason="invalid_plan")
    await add("pending", 0)
    await add("ready", 1, hours_ago=48, seconds=11)

    today = (await read(client, admin, "?hours=24"))["tripPlans"]
    assert (today["total"], today["ready"], today["failed"], today["pending"]) == (4, 2, 1, 1)
    assert today["failureReasons"] == {"invalid_plan": 1}
    assert today["aiCalls"] == 6
    assert today["averageSecondsToReady"] == 3.5  # only the ready plans

    everything = (await read(client, admin))["tripPlans"]
    assert (everything["total"], everything["aiCalls"]) == (5, 7)
    assert everything["averageSecondsToReady"] == 6


async def test_only_admins_can_see_metrics(client, user1):
    assert (await client.get("/metrics")).status_code == 401
    assert (await client.get("/metrics", headers=user1)).status_code == 403


async def test_invalid_period_gets_422(client, admin):
    for hours in ("0", "-1", "abc", "8761"):
        assert (await client.get(f"/metrics?hours={hours}", headers=admin)).status_code == 422
