"""Booking rules, including metrics M5 to M9 and M12."""

import asyncio
from collections import Counter
from uuid import uuid4

import pytest
from sqlalchemy import text

from app import payments
from app.booking_service import settle_unfinished_bookings
from app.db import engine
from app.payments import PaymentResult


async def book(client, headers, departure_id, travellers=1, promo=None, key=None):
    body = {"departureId": departure_id, "travellers": travellers, "promoCode": promo}
    headers = {**headers, "Idempotency-Key": key or str(uuid4())}
    return await client.post("/bookings", json=body, headers=headers)


def error_code(response):
    return response.json()["error"]["code"]


async def seats_left(departure_id):
    async with engine.connect() as connection:
        return await connection.scalar(
            text("SELECT seats_available FROM departures WHERE id = :id"), {"id": departure_id}
        )


async def bookings_for(departure_id):
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT * FROM bookings WHERE departure_id = :id"), {"id": departure_id}
        )
        return result.all()


async def charges_for(client, booking_id):
    calls = (await client.get("/test/calls")).json()
    return [c for c in calls["paymentCharges"] if c["bookingId"] == str(booking_id)]


async def make_older(booking_id, seconds):
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """UPDATE bookings SET created_at = created_at - make_interval(secs => :seconds)
                   WHERE id = :id"""
            ),
            {"id": booking_id, "seconds": seconds},
        )


async def test_booking_is_confirmed_and_charged(client, user1, new_departure):
    departure = await new_departure()
    response = await book(client, user1, departure, travellers=3)
    assert response.status_code == 201
    booking = response.json()
    assert booking["status"] == "confirmed"
    assert (booking["pricePerPerson"], booking["discount"], booking["total"]) == (100, 0, 300)
    assert await seats_left(departure) == 7
    assert [c["amount"] for c in await charges_for(client, booking["id"])] == [300]
    assert (await client.get(f"/bookings/{booking['id']}", headers=user1)).json() == booking


async def test_m5_ten_seats_are_never_oversold(client, login, new_departure):
    departure = await new_departure(seats=10)
    customers = [await login(number) for number in range(1, 6)]
    replies = await asyncio.gather(*(book(client, customers[n % 5], departure) for n in range(50)))
    assert Counter(r.status_code for r in replies) == {201: 10, 409: 40}
    assert {error_code(r) for r in replies if r.status_code == 409} == {"sold_out"}
    assert await seats_left(departure) == 0


async def test_group_larger_than_the_seats_left_gets_nothing(client, user1, new_departure):
    departure = await new_departure(seats=3)
    response = await book(client, user1, departure, travellers=4)
    assert (response.status_code, error_code(response)) == (409, "sold_out")
    assert await seats_left(departure) == 3
    assert await bookings_for(departure) == []


async def test_m6_same_key_books_and_charges_once(client, user1, new_departure, change_settings):
    await change_settings(payment="slow")
    departure, key = await new_departure(), str(uuid4())
    replies = await asyncio.gather(*(book(client, user1, departure, key=key) for _ in range(20)))
    assert Counter(r.status_code for r in replies) == {201: 1, 409: 19}
    [booking] = await bookings_for(departure)
    assert booking.status == "confirmed"
    assert len(await charges_for(client, booking.id)) == 1
    assert await seats_left(departure) == 9

    repeat = await book(client, user1, departure, key=key)
    assert (repeat.status_code, repeat.json()["id"]) == (200, str(booking.id))


async def test_m7_lost_payment_reply_charges_once(client, user1, new_departure, change_settings):
    await change_settings(payment="charge_then_timeout")
    departure, key = await new_departure(), str(uuid4())
    first = await book(client, user1, departure, travellers=2, key=key)
    assert (first.status_code, first.json()["status"]) == (201, "confirmed")
    for _ in range(5):
        repeat = await book(client, user1, departure, travellers=2, key=key)
        assert (repeat.status_code, repeat.json()["id"]) == (200, first.json()["id"])
    assert len(await charges_for(client, first.json()["id"])) == 1
    assert await seats_left(departure) == 8


async def test_m8_declined_payment_returns_the_seats(client, user1, new_departure, change_settings):
    await change_settings(payment="decline")
    departure, key = await new_departure(), str(uuid4())
    for _ in range(2):  # the repeat gets the same answer and must not return seats twice
        response = await book(client, user1, departure, travellers=2, key=key)
        assert (response.status_code, error_code(response)) == (402, "payment_declined")
        assert await seats_left(departure) == 10
    [booking] = await bookings_for(departure)
    assert booking.status == "failed"
    assert await charges_for(client, booking.id) == []


async def test_m9_flash50_works_once_per_customer(client, login, new_departure):
    customer, departure = await login(10), await new_departure()
    replies = await asyncio.gather(
        *(book(client, customer, departure, travellers=2, promo="flash50") for _ in range(10))
    )
    assert Counter(r.status_code for r in replies) == {201: 1, 422: 9}
    assert {error_code(r) for r in replies if r.status_code == 422} == {"promo_already_used"}
    [booking] = [r.json() for r in replies if r.status_code == 201]
    assert (booking["discount"], booking["total"]) == (100, 100)
    assert [c["amount"] for c in await charges_for(client, booking["id"])] == [100]
    assert await seats_left(departure) == 8


async def test_m9_flash50_is_refused_after_it_ends(client, login, new_departure, change_settings):
    await change_settings(flash50EndsAt="2020-01-01T00:00:00Z")
    departure = await new_departure()
    response = await book(client, await login(11), departure, promo="FLASH50")
    assert (response.status_code, error_code(response)) == (422, "promo_expired")
    assert await seats_left(departure) == 10


async def test_flash50_can_be_used_again_if_payment_failed(
    client, login, new_departure, change_settings
):
    customer, departure = await login(12), await new_departure()
    await change_settings(payment="decline")
    assert (await book(client, customer, departure, promo="FLASH50")).status_code == 402
    await change_settings(payment="ok")
    assert (await book(client, customer, departure, promo="FLASH50")).status_code == 201


async def test_invalid_bookings_are_refused(client, user1, new_departure):
    departure, past = await new_departure(), await new_departure(days_ahead=-1)

    async def refused(*args, **options):
        response = await book(client, user1, *args, **options)
        return response.status_code, error_code(response)

    assert await refused(departure, travellers=0) == (422, "validation_error")
    assert await refused(departure, promo="NOPE") == (422, "promo_invalid")
    assert await refused(past) == (422, "departure_closed")
    assert await refused(999999) == (404, "not_found")
    no_key = await client.post(
        "/bookings", json={"departureId": departure, "travellers": 1}, headers=user1
    )
    assert (no_key.status_code, error_code(no_key)) == (400, "idempotency_key_missing")
    assert await seats_left(departure) == 10


async def test_key_cannot_be_reused_for_a_different_booking(client, user1, user2, new_departure):
    departure, key = await new_departure(), str(uuid4())
    assert (await book(client, user1, departure, key=key)).status_code == 201
    changed = await book(client, user1, departure, travellers=2, key=key)
    assert (changed.status_code, error_code(changed)) == (422, "idempotency_key_reused")
    # Another customer who happens to choose the same key is not affected.
    assert (await book(client, user2, departure, key=key)).status_code == 201


async def test_m12_customers_cannot_see_each_others_bookings(client, user1, user2, new_departure):
    booking = (await book(client, user1, await new_departure())).json()
    assert (await client.get(f"/bookings/{booking['id']}", headers=user2)).status_code == 404
    others = (await client.get("/bookings?limit=50", headers=user2)).json()["items"]
    assert booking["id"] not in [item["id"] for item in others]
    for method, path in [("GET", "/bookings"), ("GET", f"/bookings/{booking['id']}")]:
        assert (await client.request(method, path)).status_code == 401
    assert (await book(client, {}, booking["departureId"])).status_code == 401


async def test_booking_list_pages_newest_first(client, login, new_departure):
    customer, departure = await login(13), await new_departure()
    created = [(await book(client, customer, departure)).json()["id"] for _ in range(3)]
    first = (await client.get("/bookings?limit=2", headers=customer)).json()
    second = (
        await client.get(f"/bookings?limit=2&cursor={first['nextCursor']}", headers=customer)
    ).json()
    assert [b["id"] for b in first["items"] + second["items"]] == created[::-1]
    assert second["nextCursor"] is None
    assert [(page["count"], page["totalCount"]) for page in (first, second)] == [(2, 3), (1, 3)]


# --- Bookings left pending, settled by the worker ---


@pytest.fixture
async def pending_booking(client, login, new_departure, monkeypatch):
    """A booking whose request got no answer at all from the payment provider."""

    async def no_answer(*args):
        return PaymentResult.UNKNOWN

    departure, customer, key = await new_departure(), await login(14), str(uuid4())
    with monkeypatch.context() as patch:
        patch.setattr(payments, "charge", no_answer)
        patch.setattr(payments, "find_charge", no_answer)
        response = await book(client, customer, departure, travellers=2, promo="FLASH50", key=key)
        assert (response.status_code, response.json()["status"]) == (202, "pending")
        repeat = await book(client, customer, departure, travellers=2, promo="FLASH50", key=key)
        assert (repeat.status_code, error_code(repeat)) == (409, "booking_in_progress")
    [booking] = await bookings_for(departure)
    yield booking
    async with engine.begin() as connection:  # let the next test use FLASH50 again
        await connection.execute(
            text("DELETE FROM promo_redemptions WHERE booking_id = :id"), {"id": booking.id}
        )


async def test_worker_confirms_a_booking_that_was_charged(client, pending_booking):
    await payments.charge(pending_booking.id, pending_booking.total_fils)
    await settle_unfinished_bookings()
    [booking] = await bookings_for(pending_booking.departure_id)
    assert booking.status == "pending"  # too new: its request may still be running

    await make_older(booking.id, 11)
    await settle_unfinished_bookings()
    [booking] = await bookings_for(pending_booking.departure_id)
    assert booking.status == "confirmed"
    assert await seats_left(booking.departure_id) == 8
    assert len(await charges_for(client, booking.id)) == 1


async def test_worker_fails_a_booking_that_was_never_charged(client, pending_booking):
    await make_older(pending_booking.id, 11)
    await settle_unfinished_bookings()
    [booking] = await bookings_for(pending_booking.departure_id)
    assert booking.status == "pending"  # the charge might still arrive

    await make_older(booking.id, 20)
    # Two workers at once must not return the seats twice.
    await asyncio.gather(settle_unfinished_bookings(), settle_unfinished_bookings())
    [booking] = await bookings_for(pending_booking.departure_id)
    assert (booking.status, booking.failure_reason) == ("failed", "payment_not_completed")
    assert await seats_left(booking.departure_id) == 10
    assert await charges_for(client, booking.id) == []


async def test_worker_keeps_waiting_if_the_provider_is_down(pending_booking, monkeypatch):
    async def no_answer(*args):
        return PaymentResult.UNKNOWN

    monkeypatch.setattr(payments, "find_charge", no_answer)
    await make_older(pending_booking.id, 3600)
    await settle_unfinished_bookings()
    [booking] = await bookings_for(pending_booking.departure_id)
    assert booking.status == "pending"
    monkeypatch.undo()
    await settle_unfinished_bookings()  # leave nothing pending for other tests
