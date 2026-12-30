"""Endpoints for the reviewers' checks. main.py adds them only when TEST_MODE=true."""

import os
from datetime import UTC, datetime
from typing import Literal

import httpx
from fastapi import APIRouter
from pydantic import ConfigDict
from sqlalchemy import text

from app.db import engine
from app.errors import ApiError
from app.logs import log_event
from app.schemas import ApiModel, fils_to_aed

router = APIRouter(prefix="/test", tags=["test mode"])
client = httpx.AsyncClient(base_url=os.environ["PROVIDERS_URL"], timeout=5)


class ChangeSettings(ApiModel):
    model_config = ConfigDict(extra="forbid")  # so a misspelt setting is reported

    payment: Literal["ok", "slow", "decline", "charge_then_timeout"] | None = None
    ai: Literal["ok", "slow", "error", "malformed"] | None = None
    flash50_ends_at: datetime | None = None


class Settings(ApiModel):
    payment: str
    ai: str
    flash50_ends_at: datetime


class PaymentCharge(ApiModel):
    booking_id: str
    amount: float
    currency: str = "AED"
    created_at: datetime


class AiCall(ApiModel):
    trip_plan_id: str
    mode: str
    created_at: datetime


class Calls(ApiModel):
    payment_charges: list[PaymentCharge]
    ai_calls: list[AiCall]


async def call_fakes(method: str, path: str, **options) -> dict:
    try:
        response = await client.request(method, path, **options)
        response.raise_for_status()
    except httpx.HTTPError:
        raise ApiError(503, "provider_unavailable", "The fake providers did not reply.") from None
    return response.json()


@router.post("/settings")
async def change_settings(body: ChangeSettings) -> Settings:
    providers = await call_fakes(
        "POST", "/control/settings", json={"payment": body.payment, "ai": body.ai}
    )
    ends_at = body.flash50_ends_at
    if ends_at and ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=UTC)
    async with engine.begin() as connection:
        ends_at = await connection.scalar(
            text(
                """UPDATE promo_codes
                   SET ends_at = COALESCE(CAST(:ends_at AS timestamptz), ends_at)
                   WHERE code = 'FLASH50' RETURNING ends_at"""
            ),
            {"ends_at": ends_at},
        )
    log_event("test_settings_changed", **providers, flash50_ends_at=ends_at)
    return Settings(**providers, flash50_ends_at=ends_at)


@router.get("/calls")
async def list_calls() -> Calls:
    """Successful charges with their booking, and AI calls with their trip plan."""
    calls = await call_fakes("GET", "/control/calls")
    return Calls(
        payment_charges=[
            PaymentCharge(
                booking_id=charge["reference"],
                amount=fils_to_aed(charge["amount_fils"]),
                created_at=charge["created_at"],
            )
            for charge in calls["payment_charges"]
            if charge["status"] == "succeeded"
        ],
        ai_calls=[
            AiCall(trip_plan_id=call["reference"], mode=call["mode"], created_at=call["created_at"])
            for call in calls["ai_calls"]
        ],
    )
