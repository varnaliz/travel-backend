"""Client for the payment provider. The rest of the app only sees a PaymentResult."""

import asyncio
import logging
import os
from enum import Enum
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)

CHARGE_TIMEOUT_SECONDS = 5
LOOKUP_TIMEOUT_SECONDS = 2

client = httpx.AsyncClient(base_url=os.environ["PROVIDERS_URL"])


class PaymentResult(Enum):
    SUCCEEDED = "succeeded"
    DECLINED = "declined"
    NOT_FOUND = "not_found"  # the provider has no charge with this reference
    UNKNOWN = "unknown"  # no usable reply, so the money may or may not have moved


async def charge(booking_id: UUID, amount_fils: int) -> PaymentResult:
    """Charge the customer. Must be called at most once for each booking."""
    body = {"reference": str(booking_id), "amount_fils": amount_fils}
    try:
        async with asyncio.timeout(CHARGE_TIMEOUT_SECONDS):
            response = await client.post("/payments/charges", json=body, timeout=None)
    except (httpx.HTTPError, TimeoutError) as error:
        logger.warning("No reply to the charge for booking %s: %r", booking_id, error)
        return PaymentResult.UNKNOWN
    if response.status_code == 201:
        return PaymentResult.SUCCEEDED
    if response.status_code == 402:
        return PaymentResult.DECLINED
    logger.warning("Charge for booking %s got status %s", booking_id, response.status_code)
    return PaymentResult.UNKNOWN


async def find_charge(booking_id: UUID) -> PaymentResult:
    """Ask what happened to a charge. Moves no money, so it is safe to repeat."""
    try:
        async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS):
            response = await client.get(f"/payments/charges/{booking_id}", timeout=None)
        if response.status_code == 404:
            return PaymentResult.NOT_FOUND
        response.raise_for_status()
        return PaymentResult(response.json()["status"])
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError) as error:
        logger.warning("Could not look up the charge for booking %s: %r", booking_id, error)
        return PaymentResult.UNKNOWN
