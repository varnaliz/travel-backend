"""Turns pending trip plans into ready or failed ones. Run by the worker.

Limits from the brief: at most 3 AI calls for each plan, and a result within 30
seconds. Three calls of 7 seconds plus the pauses between them take about 23.
"""

import asyncio
import json
import logging
import time
from typing import Annotated
from uuid import UUID

from pydantic import Field, ValidationError
from sqlalchemy import text

from app import ai
from app.ai import AiError
from app.db import engine
from app.logs import log_event
from app.schemas import ApiModel, SafeText

MAX_ATTEMPTS = 3
PAUSE_SECONDS = {1: 0.5, 2: 1.0}  # after the first and second failed attempt
LEASE_SECONDS = 10  # longer than one AI call, so a working plan is never taken over
DEADLINE_SECONDS = 25
MAX_RUNNING = 50

running: set[asyncio.Task] = set()

NonEmptyText = Annotated[SafeText, Field(min_length=1)]


class PlanDay(ApiModel):
    day: int
    title: NonEmptyText
    activities: list[NonEmptyText] = Field(min_length=1)


class Plan(ApiModel):
    days: list[PlanDay]


def read_plan(content: str, expected_days: int) -> Plan:
    """Find the JSON inside the AI's text, and accept it only if it is complete."""
    start = content.find("{")
    if start == -1:
        raise AiError("invalid_plan", "no JSON in the reply")
    try:
        # Reads one JSON object and ignores any text after it.
        data, _ = json.JSONDecoder().raw_decode(content, start)
        plan = Plan.model_validate(data)
    except ValidationError as error:
        raise AiError("invalid_plan", f"{error.error_count()} invalid fields") from None
    except (ValueError, RecursionError):
        raise AiError("invalid_plan", "broken JSON in the reply") from None
    if [day.day for day in plan.days] != list(range(1, expected_days + 1)):
        raise AiError("invalid_plan", f"the days are not 1 to {expected_days}")
    return plan


async def start_due_plans() -> None:
    """Called twice a second. Starts work on plans, without waiting for it to finish."""
    await fail_overdue_plans()
    free = MAX_RUNNING - len(running)
    if free <= 0:
        return
    for plan in await claim_plans(free):
        task = asyncio.create_task(attempt(plan.id, plan.request, plan.attempts))
        running.add(task)
        task.add_done_callback(running.discard)


async def fail_overdue_plans() -> None:
    """Also cleans up plans that were waiting while the system was down."""
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE trip_plans
                SET status = 'failed', failure_reason = 'timed_out', updated_at = now()
                WHERE status = 'pending'
                  AND created_at < now() - make_interval(secs => :deadline)
                RETURNING id
                """
            ),
            {"deadline": DEADLINE_SECONDS},
        )
        overdue = result.scalars().all()
    for plan_id in overdue:
        log_event("trip_plan_failed", logging.WARNING, trip_plan_id=plan_id, reason="timed_out")


async def claim_plans(limit: int):
    """Take plans to work on. Two workers never get the same one.

    The attempt is counted before the AI is called, so a crash cannot lead to a 4th call.
    If this worker dies, the lease runs out and the plan can be claimed again.
    """
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE trip_plans
                SET attempts = attempts + 1, updated_at = now(),
                    lease_until = now() + make_interval(secs => :lease)
                WHERE id IN (
                    SELECT id FROM trip_plans
                    WHERE status = 'pending'
                      AND attempts < :max_attempts
                      AND next_attempt_at <= now()
                      AND (lease_until IS NULL OR lease_until < now())
                    ORDER BY next_attempt_at
                    LIMIT :limit
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, request, attempts
                """
            ),
            {"lease": LEASE_SECONDS, "max_attempts": MAX_ATTEMPTS, "limit": limit},
        )
        return result.all()


async def attempt(plan_id: UUID, trip: dict, number: int) -> None:
    """Ask the AI once, and save what came of it."""
    started = time.perf_counter()

    def log_attempt(level: int, result: str, **fields) -> None:
        log_event(
            "ai_attempt_finished",
            level,
            trip_plan_id=plan_id,
            attempt=number,
            result=result,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            **fields,
        )

    try:
        content = await ai.write_trip_plan(plan_id, trip)
        plan = read_plan(content, trip["days"])
        log_attempt(logging.INFO, "valid_plan")
        await save_ready(plan_id, number, plan)
    except AiError as error:
        log_attempt(logging.WARNING, error.reason, problem=str(error))
        if number < MAX_ATTEMPTS:
            await try_again_later(plan_id, number)
        else:
            await save_failed(plan_id, number, error.reason)
    except Exception as error:
        # For example, the database is down. The lease runs out and the plan is retried.
        log_event(
            "ai_attempt_crashed", logging.ERROR, error=error, trip_plan_id=plan_id, attempt=number
        )


# The three updates below check `attempts`, so that a late result from an old attempt
# cannot overwrite a newer one.


async def save_ready(plan_id: UUID, number: int, plan: Plan) -> None:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE trip_plans
                SET status = 'ready', plan = CAST(:plan AS jsonb), updated_at = now()
                WHERE id = :id AND status = 'pending' AND attempts = :number
                """
            ),
            {"id": plan_id, "number": number, "plan": plan.model_dump_json()},
        )
    if result.rowcount:
        log_event("trip_plan_ready", trip_plan_id=plan_id, attempts=number)


async def try_again_later(plan_id: UUID, number: int) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """
                UPDATE trip_plans
                SET next_attempt_at = now() + make_interval(secs => :pause),
                    lease_until = NULL, updated_at = now()
                WHERE id = :id AND status = 'pending' AND attempts = :number
                """
            ),
            {"id": plan_id, "number": number, "pause": PAUSE_SECONDS[number]},
        )


async def save_failed(plan_id: UUID, number: int, reason: str) -> None:
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """
                UPDATE trip_plans
                SET status = 'failed', failure_reason = :reason, updated_at = now()
                WHERE id = :id AND status = 'pending' AND attempts = :number
                """
            ),
            {"id": plan_id, "number": number, "reason": reason},
        )
    if result.rowcount:
        log_event("trip_plan_failed", logging.WARNING, trip_plan_id=plan_id, reason=reason)
