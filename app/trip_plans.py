"""Trip plan endpoints. They only save and read; the worker does the slow part."""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from pydantic import Field, field_validator
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.errors import not_found
from app.logs import log_event
from app.schemas import ApiModel, ListReply, SafeText, uae_today
from app.trip_planner import Plan

router = APIRouter(tags=["trip plans"])


class TripDetails(ApiModel):
    destinations: list[Annotated[SafeText, Field(min_length=1, max_length=100)]] = Field(
        min_length=1, max_length=10
    )
    start_date: date
    days: int = Field(ge=1, le=30)
    accommodation: Annotated[SafeText, Field(max_length=200)] | None = None
    notes: Annotated[SafeText, Field(max_length=1000)] | None = None


class CreateTripPlan(TripDetails):
    # Only for new plans: a saved plan must stay readable after its date has passed.
    @field_validator("start_date")
    @classmethod
    def must_not_be_in_the_past(cls, value: date) -> date:
        if value < uae_today():
            raise ValueError("must not be in the past")
        return value


class TripPlan(TripDetails):
    id: UUID
    status: str
    failure_reason: str | None
    plan: Plan | None
    created_at: datetime


class TripPlanPage(ListReply):
    items: list[TripPlan]
    next_cursor: UUID | None


def to_trip_plan(row) -> TripPlan:
    return TripPlan(
        **row.request,
        id=row.id,
        status=row.status,
        failure_reason=row.failure_reason,
        plan=row.plan,
        created_at=row.created_at,
    )


@router.post("/trip-plans", status_code=202)
async def request_trip_plan(body: CreateTripPlan, customer_id: CustomerId) -> TripPlan:
    """Ask for a plan. Replies at once with status `pending`; then call
    GET /trip-plans/{id} every second or two until it is `ready` or `failed`."""
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                INSERT INTO trip_plans (id, customer_id, request)
                VALUES (:id, :customer_id, CAST(:request AS jsonb))
                RETURNING *
                """
            ),
            {
                "id": uuid4(),
                "customer_id": customer_id,
                "request": body.model_dump_json(by_alias=True),
            },
        )
        trip_plan = to_trip_plan(result.one())
    log_event("trip_plan_requested", trip_plan_id=trip_plan.id, days=trip_plan.days)
    return trip_plan


@router.get("/trip-plans")
async def list_trip_plans(
    customer_id: CustomerId,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: UUID | None = None,
) -> TripPlanPage:
    """The customer's trip plans, newest first."""
    sql = "SELECT * FROM trip_plans WHERE customer_id = :customer_id"
    params = {"customer_id": customer_id, "limit": limit + 1}
    if cursor:
        sql += """ AND (created_at, id) < (
            SELECT created_at, id FROM trip_plans WHERE id = :cursor AND customer_id = :customer_id
        )"""
        params["cursor"] = cursor
    sql += " ORDER BY created_at DESC, id DESC LIMIT :limit"
    async with engine.connect() as connection:
        rows = (await connection.execute(text(sql), params)).all()
        total_count = await connection.scalar(
            text("SELECT count(*) FROM trip_plans WHERE customer_id = :customer_id"),
            {"customer_id": customer_id},
        )
    page = rows[:limit]
    next_cursor = page[-1].id if len(rows) > limit else None
    return TripPlanPage(
        count=len(page),
        total_count=total_count,
        items=[to_trip_plan(row) for row in page],
        next_cursor=next_cursor,
    )


@router.get("/trip-plans/{plan_id}")
async def get_trip_plan(plan_id: UUID, customer_id: CustomerId) -> TripPlan:
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT * FROM trip_plans WHERE id = :id AND customer_id = :customer_id"),
            {"id": plan_id, "customer_id": customer_id},
        )
        row = result.one_or_none()
    if row is None:
        raise not_found("Trip plan")
    return to_trip_plan(row)
