"""Basic metrics for bookings and AI calls: totals counted from our own tables. Admins only."""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.auth import AdminId
from app.db import engine
from app.schemas import ApiModel, fils_to_aed

router = APIRouter(tags=["metrics (admin)"])

# Without `hours`, everything is counted.
IN_PERIOD = """(CAST(:hours AS integer) IS NULL
                OR created_at >= now() - make_interval(hours => CAST(:hours AS integer)))"""


class BookingMetrics(ApiModel):
    total: int
    confirmed: int
    failed: int
    pending: int
    success_percent: float | None  # of the finished ones; null if there are none yet
    failure_reasons: dict[str, int]
    confirmed_value_aed: float


class TripPlanMetrics(ApiModel):
    total: int
    ready: int
    failed: int
    pending: int
    success_percent: float | None
    failure_reasons: dict[str, int]
    ai_calls: int
    average_seconds_to_ready: float | None


class Metrics(ApiModel):
    period_hours: int | None
    bookings: BookingMetrics
    trip_plans: TripPlanMetrics


def percent(succeeded: int, failed: int) -> float | None:
    finished = succeeded + failed
    return round(100 * succeeded / finished, 1) if finished else None


@router.get("/metrics")
async def get_metrics(
    admin_id: AdminId, hours: Annotated[int | None, Query(ge=1, le=8760)] = None
) -> Metrics:
    """Totals for bookings and trip plans created in the last `hours`. Leave it empty for all."""
    async with engine.connect() as connection:

        async def failure_reasons(table: str) -> dict[str, int]:
            # `table` is one of the two names below, never user input.
            result = await connection.execute(
                text(
                    f"""SELECT failure_reason, count(*) AS total FROM {table}
                        WHERE status = 'failed' AND {IN_PERIOD}
                        GROUP BY failure_reason ORDER BY total DESC, failure_reason"""
                ),
                {"hours": hours},
            )
            return {row.failure_reason: row.total for row in result}

        # FILTER is PostgreSQL's short form of SUM(CASE WHEN ... THEN 1 ELSE 0 END).
        result = await connection.execute(
            text(
                f"""
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE status = 'confirmed') AS confirmed,
                       count(*) FILTER (WHERE status = 'failed') AS failed,
                       count(*) FILTER (WHERE status = 'pending') AS pending,
                       COALESCE(sum(total_fils) FILTER (WHERE status = 'confirmed'), 0) AS fils
                FROM bookings WHERE {IN_PERIOD}
                """
            ),
            {"hours": hours},
        )
        bookings = result.one()

        # Every AI call is one attempt, and a ready plan was last updated when it became ready.
        result = await connection.execute(
            text(
                f"""
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE status = 'ready') AS ready,
                       count(*) FILTER (WHERE status = 'failed') AS failed,
                       count(*) FILTER (WHERE status = 'pending') AS pending,
                       COALESCE(sum(attempts), 0) AS ai_calls,
                       round(avg(extract(epoch FROM updated_at - created_at))
                             FILTER (WHERE status = 'ready'), 1) AS seconds_to_ready
                FROM trip_plans WHERE {IN_PERIOD}
                """
            ),
            {"hours": hours},
        )
        plans = result.one()

        return Metrics(
            period_hours=hours,
            bookings=BookingMetrics(
                total=bookings.total,
                confirmed=bookings.confirmed,
                failed=bookings.failed,
                pending=bookings.pending,
                success_percent=percent(bookings.confirmed, bookings.failed),
                failure_reasons=await failure_reasons("bookings"),
                confirmed_value_aed=fils_to_aed(int(bookings.fils)),
            ),
            trip_plans=TripPlanMetrics(
                total=plans.total,
                ready=plans.ready,
                failed=plans.failed,
                pending=plans.pending,
                success_percent=percent(plans.ready, plans.failed),
                failure_reasons=await failure_reasons("trip_plans"),
                ai_calls=plans.ai_calls,
                average_seconds_to_ready=plans.seconds_to_ready,
            ),
        )
