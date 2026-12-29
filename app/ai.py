"""Client for the AI provider. Returns its raw text, which nobody should trust yet."""

import asyncio
import os
from uuid import UUID

import httpx

CALL_TIMEOUT_SECONDS = 7

client = httpx.AsyncClient(base_url=os.environ["PROVIDERS_URL"])


class AiError(Exception):
    """The provider failed, or its reply was unusable. `reason` is saved with the plan."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


async def write_trip_plan(plan_id: UUID, trip: dict) -> str:
    try:
        async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
            response = await client.post(
                "/ai/plans", json={**trip, "reference": str(plan_id)}, timeout=None
            )
        response.raise_for_status()
        content = response.json()["text"]
    except TimeoutError:
        raise AiError("timed_out", "no reply in time") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        raise AiError("ai_unavailable", repr(error)) from None
    if not isinstance(content, str):
        raise AiError("invalid_plan", "the reply is not text")
    return content
