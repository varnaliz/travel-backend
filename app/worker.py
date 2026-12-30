"""Background work, in its own process so that it cannot slow the API down.

Run with: python -m app.worker
"""

import asyncio
import json
import logging
import logging.config
from pathlib import Path

from app.booking_service import settle_unfinished_bookings
from app.logs import log_event
from app.trip_planner import start_due_plans

BOOKING_CHECK_SECONDS = 5
TRIP_PLAN_CHECK_SECONDS = 0.5


async def repeat(job, seconds: float) -> None:
    """Run a job forever. An error is logged, and the job runs again next time."""
    while True:
        try:
            await job()
        except Exception as error:
            log_event("worker_job_failed", logging.ERROR, error=error, job=job.__name__)
        await asyncio.sleep(seconds)


async def main() -> None:
    await asyncio.gather(
        repeat(settle_unfinished_bookings, BOOKING_CHECK_SECONDS),
        repeat(start_due_plans, TRIP_PLAN_CHECK_SECONDS),
    )


if __name__ == "__main__":
    logging.config.dictConfig(json.loads(Path("logging.json").read_text()))
    log_event("worker_started")
    asyncio.run(main())
