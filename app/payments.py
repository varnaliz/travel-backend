"""Client for the payment provider. The rest of the app only sees a PaymentResult."""

import asyncio
import logging
import os
import time
from enum import Enum
from uuid import UUID

import httpx

from app.logs import log_event

CHARGE_TIMEOUT_SECONDS = 5
LOOKUP_TIMEOUT_SECONDS = 2

client = httpx.AsyncClient(base_url=os.environ["PROVIDERS_URL"])


class PaymentResult(Enum):
    SUCCEEDED = "succeeded"
    DECLINED = "declined"
    NOT_FOUND = "not_found"  # the provider has no charge with this reference
    UNKNOWN = "unknown"  # no usable reply, so the money may or may not have moved


def log_result(event: str, booking_id: UUID, result: PaymentResult, started: float, problem=None):
    log_event(
        event,
        logging.WARNING if result is PaymentResult.UNKNOWN else logging.INFO,
        booking_id=booking_id,
        result=result.value,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        **({"problem": problem} if problem else {}),
    )


async def charge(booking_id: UUID, amount_fils: int) -> PaymentResult:
    """Charge the customer. Must be called at most once for each booking."""
    body = {"reference": str(booking_id), "amount_fils": amount_fils}
    started, problem = time.perf_counter(), None
    try:
        async with asyncio.timeout(CHARGE_TIMEOUT_SECONDS):
            response = await client.post("/payments/charges", json=body, timeout=None)
        if response.status_code == 201:
            result = PaymentResult.SUCCEEDED
        elif response.status_code == 402:
            result = PaymentResult.DECLINED
        else:
            result, problem = PaymentResult.UNKNOWN, f"status {response.status_code}"
    except (httpx.HTTPError, TimeoutError) as error:
        result, problem = PaymentResult.UNKNOWN, repr(error)
    log_result("payment_charge_finished", booking_id, result, started, problem)
    return result


async def find_charge(booking_id: UUID) -> PaymentResult:
    """Ask what happened to a charge. Moves no money, so it is safe to repeat."""
    started, problem = time.perf_counter(), None
    try:
        async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS):
            response = await client.get(f"/payments/charges/{booking_id}", timeout=None)
        if response.status_code == 404:
            result = PaymentResult.NOT_FOUND
        else:
            response.raise_for_status()
            result = PaymentResult(response.json()["status"])
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError) as error:
        result, problem = PaymentResult.UNKNOWN, repr(error)
    log_result("payment_lookup_finished", booking_id, result, started, problem)
    return result
