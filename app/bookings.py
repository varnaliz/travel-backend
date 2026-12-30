"""Booking endpoints. The rules are in booking_service.py."""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from pydantic import Field
from sqlalchemy import text

from app.auth import CustomerId
from app.booking_service import BookingRequest, create_booking
from app.db import engine
from app.errors import ApiError, not_found
from app.logs import add_to_request
from app.schemas import MAX_INTEGER, ApiModel, ListReply, SafeText, fils_to_aed

router = APIRouter(tags=["bookings"])

SELECT_BOOKINGS = """
    SELECT b.*, d.start_date, p.id AS package_id, p.title AS package_title
    FROM bookings b
    JOIN departures d ON d.id = b.departure_id
    JOIN packages p ON p.id = d.package_id
    WHERE b.customer_id = :customer_id
"""

FAILURE_MESSAGES = {
    "payment_declined": "The payment was declined.",
    "payment_not_completed": "The payment was not completed.",
}


class CreateBooking(ApiModel):
    departure_id: int = Field(ge=1, le=MAX_INTEGER)
    travellers: int = Field(ge=1, le=100)
    promo_code: Annotated[SafeText, Field(min_length=1, max_length=50)] | None = None


class Booking(ApiModel):
    id: UUID
    status: str
    failure_reason: str | None
    package_id: int
    package_title: str
    departure_id: int
    start_date: date
    travellers: int
    price_per_person: float
    discount: float
    total: float
    currency: str = "AED"
    promo_code: str | None
    created_at: datetime


class BookingPage(ListReply):
    items: list[Booking]
    next_cursor: UUID | None


def to_booking(row) -> Booking:
    return Booking(
        id=row.id,
        status=row.status,
        failure_reason=row.failure_reason,
        package_id=row.package_id,
        package_title=row.package_title,
        departure_id=row.departure_id,
        start_date=row.start_date,
        travellers=row.travellers,
        price_per_person=fils_to_aed(row.unit_price_fils),
        discount=fils_to_aed(row.discount_fils),
        total=fils_to_aed(row.total_fils),
        promo_code=row.promo_code,
        created_at=row.created_at,
    )


@router.post("/bookings", status_code=201)
async def book(
    body: CreateBooking,
    customer_id: CustomerId,
    response: Response,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> Booking:
    """Book seats and pay. Send a new Idempotency-Key for each new booking, and the
    same key when repeating a request, so that a repeat can never charge twice."""
    # So that a refused booking, such as a sold out one, shows what was asked for.
    add_to_request(departure_id=body.departure_id, travellers=body.travellers)
    if not idempotency_key:
        raise ApiError(400, "idempotency_key_missing", "Send an Idempotency-Key header.")

    booking_id, created = await create_booking(
        BookingRequest(
            customer_id=customer_id,
            idempotency_key=idempotency_key,
            departure_id=body.departure_id,
            travellers=body.travellers,
            promo_code=body.promo_code.upper() if body.promo_code else None,
        )
    )
    add_to_request(booking_id=booking_id)
    booking = await get_booking(booking_id, customer_id)

    if booking.status == "failed":
        raise ApiError(402, booking.failure_reason, FAILURE_MESSAGES[booking.failure_reason])
    if booking.status == "pending":
        if not created:
            raise ApiError(409, "booking_in_progress", "This booking is still being processed.")
        response.status_code = 202  # payment result not known yet; the worker will settle it
    elif not created:
        response.status_code = 200  # a repeat of a booking that is already confirmed
    return booking


@router.get("/bookings")
async def list_bookings(
    customer_id: CustomerId,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: UUID | None = None,
) -> BookingPage:
    """The customer's bookings, newest first."""
    sql, params = SELECT_BOOKINGS, {"customer_id": customer_id, "limit": limit + 1}
    if cursor:
        sql += """ AND (b.created_at, b.id) < (
            SELECT created_at, id FROM bookings WHERE id = :cursor AND customer_id = :customer_id
        )"""
        params["cursor"] = cursor
    sql += " ORDER BY b.created_at DESC, b.id DESC LIMIT :limit"
    async with engine.connect() as connection:
        rows = (await connection.execute(text(sql), params)).all()
        total_count = await connection.scalar(
            text("SELECT count(*) FROM bookings WHERE customer_id = :customer_id"),
            {"customer_id": customer_id},
        )
    page = rows[:limit]
    next_cursor = page[-1].id if len(rows) > limit else None
    return BookingPage(
        count=len(page),
        total_count=total_count,
        items=[to_booking(row) for row in page],
        next_cursor=next_cursor,
    )


@router.get("/bookings/{booking_id}")
async def get_booking(booking_id: UUID, customer_id: CustomerId) -> Booking:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(SELECT_BOOKINGS + " AND b.id = :id"),
            {"id": booking_id, "customer_id": customer_id},
        )
        row = result.one_or_none()
    if row is None:
        raise not_found("Booking")
    return to_booking(row)
