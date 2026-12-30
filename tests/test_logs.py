import io
import json
import logging
from uuid import uuid4

import pytest

from app import home
from app.logs import JsonFormatter


@pytest.fixture
def logs():
    """Returns a function that gives every log line so far, exactly as Docker would show it."""
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("app")
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield lambda: [json.loads(line) for line in output.getvalue().splitlines()]
    logger.removeHandler(handler)
    logger.setLevel(old_level)


async def book(client, headers, departure, **changes):
    body = {"departureId": departure, "travellers": 1, **changes}
    headers = {**headers, "Idempotency-Key": str(uuid4())}
    return await client.post("/bookings", json=body, headers=headers)


async def test_one_request_id_links_every_line_of_a_booking(client, user1, new_departure, logs):
    response = await book(client, user1, await new_departure())
    lines = logs()
    assert [line["event"] for line in lines] == [
        "booking_created",
        "payment_charge_finished",
        "booking_confirmed",
        "request_finished",
    ]
    assert {line["requestId"] for line in lines} == {response.headers["X-Request-ID"]}
    assert {line["bookingId"] for line in lines} == {response.json()["id"]}
    assert {line["customerId"] for line in lines} == {1}
    assert (lines[-1]["method"], lines[-1]["path"], lines[-1]["status"]) == (
        "POST",
        "/bookings",
        201,
    )
    assert lines[-1]["durationMs"] > 0


async def test_refused_request_says_why(client, user1, new_departure, logs):
    departure = await new_departure(seats=1)
    await book(client, user1, departure, travellers=2)
    [line] = logs()
    assert (line["status"], line["errorCode"]) == (409, "sold_out")
    assert (line["departureId"], line["travellers"]) == (departure, 2)


async def test_declined_payment_is_a_warning(client, user1, new_departure, change_settings, logs):
    await change_settings(payment="decline")
    await book(client, user1, await new_departure())
    [failed] = [line for line in logs() if line.get("event") == "booking_failed"]
    assert (failed["level"], failed["reason"]) == ("warning", "payment_declined")


async def test_unexpected_error_is_logged_once_with_its_cause(client, user1, monkeypatch, logs):
    async def broken():
        raise RuntimeError("something broke")

    monkeypatch.setattr(home.cache, "get", broken)
    response = await client.get("/home", headers=user1)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "something broke" not in response.text  # the customer does not see the cause
    [line] = logs()
    assert (line["level"], line["status"]) == ("error", 500)
    assert "RuntimeError: something broke" in line["exception"]
    assert line["requestId"] == response.headers["X-Request-ID"]


async def test_passwords_tokens_and_emails_are_never_logged(client, logs):
    new = {"name": "Mona", "email": "mona@example.com", "password": "very-secret-1"}
    await client.post("/auth/register", json=new)
    await client.post("/auth/register", json=new)
    await client.post("/auth/register", json={**new, "email": "mona@bad", "password": "secret"})
    await client.post("/auth/login", json={**new, "password": "wrong-secret"})
    token = (await client.post("/auth/login", json=new)).json()["accessToken"]
    await client.get("/home", headers={"Authorization": f"Bearer {token}"})
    await client.get("/home", headers={"Authorization": f"Bearer {token}x"})

    lines = logs()
    events = [line["event"] for line in lines]
    assert {"customer_registered", "login_failed", "login_succeeded"} <= set(events)
    everything = json.dumps(lines)
    for private in ("secret", "mona@", token, "argon2"):
        assert private not in everything


async def test_healthy_checks_are_not_logged(client, logs):
    assert (await client.get("/health")).status_code == 200
    assert logs() == []
