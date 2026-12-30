"""Trip plans, including the rules behind metrics M10, M12 and M13."""

import asyncio
import json
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from app import ai, trip_planner
from app.ai import AiError
from app.db import engine
from app.trip_planner import claim_plans, fail_overdue_plans, read_plan, start_due_plans

TRIP = {
    "destinations": ["Rome", "Venice"],
    "startDate": str(date.today() + timedelta(days=30)),
    "days": 3,
}


@pytest.fixture(autouse=True)
async def no_waiting_plans(client):
    """Start each test with no pending plans, so tests cannot pick up each other's."""
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM trip_plans"))


@pytest.fixture
async def worker():
    """Does what the worker process does, only checking more often."""

    async def loop():
        while True:
            await start_due_plans()
            await asyncio.sleep(0.05)

    task = asyncio.create_task(loop())
    yield
    task.cancel()
    await asyncio.gather(*trip_planner.running)


async def create(client, headers, **changes):
    response = await client.post("/trip-plans", json={**TRIP, **changes}, headers=headers)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"
    return response.json()["id"]


async def wait_for_result(client, headers, plan_id):
    async with asyncio.timeout(10):
        while True:
            plan = (await client.get(f"/trip-plans/{plan_id}", headers=headers)).json()
            if plan["status"] != "pending":
                return plan
            await asyncio.sleep(0.05)


async def ai_calls_for(client, plan_id):
    calls = (await client.get("/test/calls")).json()["aiCalls"]
    return sum(call["tripPlanId"] == plan_id for call in calls)


async def change_row(plan_id, assignments):
    async with engine.begin() as connection:
        await connection.execute(
            text(f"UPDATE trip_plans SET {assignments} WHERE id = :id"), {"id": plan_id}
        )


async def test_plan_becomes_ready(client, user1, worker):
    plan_id = await create(client, user1, notes="We like museums")
    plan = await wait_for_result(client, user1, plan_id)
    assert (plan["status"], plan["failureReason"]) == ("ready", None)
    assert plan["notes"] == "We like museums"
    assert [day["day"] for day in plan["plan"]["days"]] == [1, 2, 3]
    assert all(day["title"] and day["activities"] for day in plan["plan"]["days"])
    assert await ai_calls_for(client, plan_id) == 1


@pytest.mark.parametrize(
    ("mode", "reason"),
    [("error", "ai_unavailable"), ("malformed", "invalid_plan"), ("slow", "timed_out")],
)
async def test_m10_bad_ai_fails_after_three_calls(
    client, user1, worker, change_settings, monkeypatch, mode, reason
):
    monkeypatch.setattr(ai, "CALL_TIMEOUT_SECONDS", 0.5)  # real timing: acceptance.py
    await change_settings(ai=mode)
    plan_id = await create(client, user1)
    plan = await wait_for_result(client, user1, plan_id)
    assert (plan["status"], plan["failureReason"], plan["plan"]) == ("failed", reason, None)
    assert await ai_calls_for(client, plan_id) == 3


async def test_plan_recovers_when_the_ai_recovers(client, user1, worker, change_settings):
    await change_settings(ai="error")
    plan_id = await create(client, user1)
    async with asyncio.timeout(5):
        while await ai_calls_for(client, plan_id) == 0:
            await asyncio.sleep(0.05)
    await change_settings(ai="ok")
    assert (await wait_for_result(client, user1, plan_id))["status"] == "ready"


async def test_two_workers_never_take_the_same_plan(client, user1):
    created = {await create(client, user1) for _ in range(6)}
    first, second = await asyncio.gather(claim_plans(4), claim_plans(4))
    claimed = [str(plan.id) for plan in first + second]
    assert len(claimed) == len(set(claimed))
    claimed += [str(plan.id) for plan in await claim_plans(10)]
    assert sorted(claimed) == sorted(created)


async def test_m13_plan_is_taken_over_after_a_crash(client, user1):
    plan_id = await create(client, user1)
    [first] = await claim_plans(10)  # this worker now "crashes"
    assert await claim_plans(10) == []  # the lease still protects the plan

    await change_row(plan_id, "lease_until = now() - interval '1 second'")
    [second] = await claim_plans(10)
    assert (first.attempts, second.attempts) == (1, 2)

    # A late result from the crashed worker's attempt is ignored.
    await trip_planner.save_failed(plan_id, 1, "late")
    plan = (await client.get(f"/trip-plans/{plan_id}", headers=user1)).json()
    assert plan["status"] == "pending"

    # After three crashes there is no fourth call.
    await change_row(plan_id, "lease_until = now() - interval '1 second', attempts = 3")
    assert await claim_plans(10) == []


async def test_m13_overdue_plan_fails(client, user1):
    old, new = await create(client, user1), await create(client, user1)
    await change_row(old, "created_at = now() - interval '26 seconds'")
    await fail_overdue_plans()
    plan = (await client.get(f"/trip-plans/{old}", headers=user1)).json()
    assert (plan["status"], plan["failureReason"]) == ("failed", "timed_out")
    assert (await client.get(f"/trip-plans/{new}", headers=user1)).json()["status"] == "pending"


async def test_m12_customers_cannot_see_each_others_plans(client, user1, user2):
    plan_id = await create(client, user1)
    assert (await client.get(f"/trip-plans/{plan_id}", headers=user2)).status_code == 404
    assert (await client.get("/trip-plans", headers=user2)).json()["items"] == []
    for method, path in [
        ("POST", "/trip-plans"),
        ("GET", "/trip-plans"),
        ("GET", f"/trip-plans/{plan_id}"),
    ]:
        assert (await client.request(method, path)).status_code == 401
    assert (await client.get(f"/trip-plans/{uuid4()}", headers=user1)).status_code == 404


async def test_plan_list_pages_newest_first(client, user1):
    created = [await create(client, user1) for _ in range(3)]
    first = (await client.get("/trip-plans?limit=2", headers=user1)).json()
    second = (
        await client.get(f"/trip-plans?limit=2&cursor={first['nextCursor']}", headers=user1)
    ).json()
    assert [plan["id"] for plan in first["items"] + second["items"]] == created[::-1]
    assert [(page["count"], page["totalCount"]) for page in (first, second)] == [(2, 3), (1, 3)]


@pytest.mark.parametrize(
    "changes",
    [
        {"destinations": []},
        {"destinations": [" "]},
        {"days": 0},
        {"days": 31},
        {"startDate": "2020-01-01"},
        {"startDate": None},
    ],
)
async def test_invalid_requests_get_422(client, user1, changes):
    response = await client.post("/trip-plans", json={**TRIP, **changes}, headers=user1)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_saved_plan_stays_readable_after_its_date(client, user1):
    plan_id = await create(client, user1)
    await change_row(plan_id, "request = jsonb_set(request, '{startDate}', '\"2020-01-01\"')")
    assert (await client.get(f"/trip-plans/{plan_id}", headers=user1)).status_code == 200


def day(number, **changes):
    return {"day": number, "title": "Rome", "activities": ["Walk"], **changes}


def test_read_plan_accepts_text_around_the_json():
    content = "Sure!\n```json\n" + json.dumps({"days": [day(1), day(2)]}) + "\n```\nEnjoy {Rome}!"
    assert len(read_plan(content, 2).days) == 2


@pytest.mark.parametrize(
    "content",
    [
        "",
        "no json here",
        '{"days": [',
        "{" * 5000,
        '{"a":' * 100_000,
        json.dumps({}),
        json.dumps({"days": None}),
        json.dumps({"days": [day(1)]}),  # too few days
        json.dumps({"days": [day(1), day(2), day(3)]}),  # too many days
        json.dumps({"days": [day(1), day(1)]}),  # repeated day
        json.dumps({"days": [day(2), day(1)]}),  # wrong order
        json.dumps({"days": [day(1), day(2, title=" ")]}),
        json.dumps({"days": [day(1), day(2, activities=[])]}),
        json.dumps({"days": [day(1), day(2, title="\x00")]}),  # PostgreSQL cannot store this
    ],
    ids=range(14),
)
def test_read_plan_refuses_anything_incomplete(content):
    with pytest.raises(AiError):
        read_plan(content, 2)
