"""Booking rules: reserve seats, take payment, and settle the result.

The three steps are separate so that no transaction is open while we wait for
the payment provider. See "Creating a booking" in docs/design.md.

Every transaction locks rows in the same order (booking, promo redemption,
departure), so two of them can never deadlock.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text

from app import payments
from app.db import engine
from app.errors import ApiError, not_found
from app.logs import log_event
from app.payments import PaymentResult
from app.schemas import fils_to_aed

# The worker leaves newer bookings alone, because their request is still running.
CHECK_AFTER_SECONDS = 10
# If the provider still has no charge by this age, the charge was never made.
GIVE_UP_AFTER_SECONDS = 30


@dataclass(frozen=True)
class BookingRequest:
    customer_id: int
    idempotency_key: str
    departure_id: int
    travellers: int
    promo_code: str | None

    def fingerprint(self) -> str:
        """Tells a true repeat from a different request that reuses the same key."""
        content = json.dumps([self.departure_id, self.travellers, self.promo_code])
        return hashlib.sha256(content.encode()).hexdigest()


async def create_booking(request: BookingRequest) -> tuple[UUID, bool]:
    """Return the booking's id, and whether this request created it."""
    booking_id, total_fils, created = await reserve(request)
    if not created:
        log_event("booking_repeated", booking_id=booking_id)
    else:
        log_event(
            "booking_created",
            booking_id=booking_id,
            departure_id=request.departure_id,
            travellers=request.travellers,
            total_aed=fils_to_aed(total_fils),
            promo_code=request.promo_code,
        )
        result = await payments.charge(booking_id, total_fils)
        if result is PaymentResult.UNKNOWN:
            result = await payments.find_charge(booking_id)
        # Still unknown or not found: stay pending, and the worker will settle it.
        await settle(booking_id, result)
    return booking_id, created


async def reserve(request: BookingRequest) -> tuple[UUID, int, bool]:
    """Save a pending booking and take its seats: all of it, or nothing.

    Raising ApiError inside the block rolls everything back.
    """
    async with engine.begin() as connection:
        existing = await find_by_key(connection, request)
        if existing:
            return existing.id, existing.total_fils, False

        unit_price_fils = await get_bookable_price(connection, request.departure_id)
        full_price_fils = unit_price_fils * request.travellers
        discount_fils = 0
        if request.promo_code:
            percent_off = await get_percent_off(connection, request.promo_code)
            discount_fils = full_price_fils * percent_off // 100

        # If an identical request is running, this waits for it, then inserts nothing.
        booking_id = uuid4()
        inserted = await connection.execute(
            text(
                """
                INSERT INTO bookings (id, customer_id, departure_id, travellers, unit_price_fils,
                                      discount_fils, total_fils, promo_code,
                                      idempotency_key, request_hash)
                VALUES (:id, :customer_id, :departure_id, :travellers, :unit_price_fils,
                        :discount_fils, :total_fils, :promo_code,
                        :idempotency_key, :request_hash)
                ON CONFLICT (customer_id, idempotency_key) DO NOTHING
                """
            ),
            {
                "id": booking_id,
                "customer_id": request.customer_id,
                "departure_id": request.departure_id,
                "travellers": request.travellers,
                "unit_price_fils": unit_price_fils,
                "discount_fils": discount_fils,
                "total_fils": full_price_fils - discount_fils,
                "promo_code": request.promo_code,
                "idempotency_key": request.idempotency_key,
                "request_hash": request.fingerprint(),
            },
        )
        if inserted.rowcount == 0:
            existing = await find_by_key(connection, request)
            return existing.id, existing.total_fils, False

        if request.promo_code:
            await redeem_promo(connection, request, booking_id)
        await take_seats(connection, request)
        return booking_id, full_price_fils - discount_fils, True


async def find_by_key(connection, request: BookingRequest):
    result = await connection.execute(
        text(
            """
            SELECT id, total_fils, request_hash FROM bookings
            WHERE customer_id = :customer_id AND idempotency_key = :key
            """
        ),
        {"customer_id": request.customer_id, "key": request.idempotency_key},
    )
    booking = result.one_or_none()
    if booking and booking.request_hash != request.fingerprint():
        raise ApiError(
            422,
            "idempotency_key_reused",
            "This Idempotency-Key was already used for a different booking.",
        )
    return booking


async def get_bookable_price(connection, departure_id: int) -> int:
    result = await connection.execute(
        text(
            """
            SELECT p.price_fils,
                   d.start_date > (now() AT TIME ZONE 'Asia/Dubai')::date AS is_open
            FROM departures d
            JOIN packages p ON p.id = d.package_id
            WHERE d.id = :id
            """
        ),
        {"id": departure_id},
    )
    departure = result.one_or_none()
    if departure is None:
        raise not_found("Departure")
    if not departure.is_open:
        raise ApiError(422, "departure_closed", "This departure can no longer be booked.")
    return departure.price_fils


async def get_percent_off(connection, code: str) -> int:
    result = await connection.execute(
        text(
            "SELECT percent_off, now() < ends_at AS is_active FROM promo_codes WHERE code = :code"
        ),
        {"code": code},
    )
    promo = result.one_or_none()
    if promo is None:
        raise ApiError(422, "promo_invalid", "This promo code does not exist.")
    if not promo.is_active:
        raise ApiError(422, "promo_expired", "This promo code has ended.")
    return promo.percent_off


async def redeem_promo(connection, request: BookingRequest, booking_id: UUID) -> None:
    """The primary key (promo_code, customer_id) allows one booking per customer."""
    result = await connection.execute(
        text(
            """
            INSERT INTO promo_redemptions (promo_code, customer_id, booking_id)
            VALUES (:code, :customer_id, :booking_id)
            ON CONFLICT (promo_code, customer_id) DO NOTHING
            """
        ),
        {
            "code": request.promo_code,
            "customer_id": request.customer_id,
            "booking_id": booking_id,
        },
    )
    if result.rowcount == 0:
        raise ApiError(422, "promo_already_used", "You have already used this promo code.")


async def take_seats(connection, request: BookingRequest) -> None:
    """Check and subtract in one statement, so two customers cannot take the same seat."""
    result = await connection.execute(
        text(
            """
            UPDATE departures SET seats_available = seats_available - :travellers
            WHERE id = :id AND seats_available >= :travellers
            """
        ),
        {"id": request.departure_id, "travellers": request.travellers},
    )
    if result.rowcount == 0:
        raise ApiError(409, "sold_out", "Not enough seats left on this departure.")


async def settle(booking_id: UUID, result: PaymentResult) -> None:
    """Move a pending booking to its final state, if the payment result is certain."""
    if result is PaymentResult.SUCCEEDED:
        await confirm(booking_id)
    elif result is PaymentResult.DECLINED:
        await fail(booking_id, "payment_declined")


async def confirm(booking_id: UUID) -> None:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE bookings SET status = 'confirmed', updated_at = now()
                WHERE id = :id AND status = 'pending'
                """
            ),
            {"id": booking_id},
        )
    if result.rowcount:
        log_event("booking_confirmed", booking_id=booking_id)


async def fail(booking_id: UUID, reason: str) -> None:
    """Fail the booking, and give back its promo code and seats."""
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE bookings
                SET status = 'failed', failure_reason = :reason, updated_at = now()
                WHERE id = :id AND status = 'pending'
                RETURNING departure_id, travellers
                """
            ),
            {"id": booking_id, "reason": reason},
        )
        booking = result.one_or_none()
        if booking is None:
            return  # already settled by someone else, who also returned the seats
        await connection.execute(
            text("DELETE FROM promo_redemptions WHERE booking_id = :id"), {"id": booking_id}
        )
        await connection.execute(
            text(
                """
                UPDATE departures SET seats_available = seats_available + :travellers
                WHERE id = :id
                """
            ),
            {"id": booking.departure_id, "travellers": booking.travellers},
        )
    log_event(
        "booking_failed",
        logging.WARNING,
        booking_id=booking_id,
        reason=reason,
        seats_returned=booking.travellers,
    )


async def settle_unfinished_bookings() -> None:
    """Run by the worker. Looks charges up but never makes one."""
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                """
                SELECT id, created_at < now() - make_interval(secs => :give_up) AS give_up
                FROM bookings
                WHERE status = 'pending'
                  AND created_at < now() - make_interval(secs => :check_after)
                ORDER BY created_at
                LIMIT 100
                """
            ),
            {"give_up": GIVE_UP_AFTER_SECONDS, "check_after": CHECK_AFTER_SECONDS},
        )
        unfinished = result.all()

    for booking in unfinished:
        payment = await payments.find_charge(booking.id)
        if payment is PaymentResult.NOT_FOUND and booking.give_up:
            await fail(booking.id, "payment_not_completed")
        else:
            await settle(booking.id, payment)
