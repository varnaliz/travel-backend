"""Fake payment and AI providers.

This is a separate service that stands in for two outside companies, so it shares
no code with the app. The app may only call it over HTTP.
"""

import asyncio
import itertools
import json
import os
import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
app = FastAPI(title="Fake providers")

SLOW_PAYMENT_SECONDS = 3
AI_SECONDS = 1
SLOW_AI_SECONDS = 60

malformed_kinds = itertools.cycle(["not_json", "missing_fields", "wrong_day_count"])


class ChargeRequest(BaseModel):
    reference: str
    amount_fils: int = Field(gt=0)


class TripRequest(BaseModel):
    reference: str
    destinations: list[str] = Field(min_length=1)
    days: int = Field(ge=1)


class SettingsChange(BaseModel):
    payment: Literal["ok", "slow", "decline", "charge_then_timeout"] | None = None
    ai: Literal["ok", "slow", "error", "malformed"] | None = None


async def read_settings():
    async with engine.connect() as connection:
        result = await connection.execute(text("SELECT payment, ai FROM fakes.settings"))
        return result.one()


async def wait(request: Request, seconds: float) -> None:
    """Wait, but stop early if the caller has hung up."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and not await request.is_disconnected():
        await asyncio.sleep(min(0.25, max(0, end - time.monotonic())))


@app.get("/health")
async def health():
    await read_settings()
    return {"status": "ok"}


# --- Payment provider ---


@app.post("/payments/charges", status_code=201)
async def create_charge(body: ChargeRequest, request: Request):
    mode = (await read_settings()).payment
    status = "declined" if mode == "decline" else "succeeded"
    # Saved before any delay: the money has moved even if the reply never arrives.
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """INSERT INTO fakes.payment_charges (reference, amount_fils, status)
                   VALUES (:reference, :amount_fils, :status)"""
            ),
            {**body.model_dump(), "status": status},
        )
    if mode == "slow":
        await wait(request, SLOW_PAYMENT_SECONDS)
    elif mode == "charge_then_timeout":
        await wait(request, float("inf"))
    reply = {"reference": body.reference, "status": status}
    return JSONResponse(reply, status_code=402 if status == "declined" else 201)


@app.get("/payments/charges/{reference}")
async def find_charge(reference: str):
    async with engine.connect() as connection:
        status = await connection.scalar(
            text(
                """SELECT status FROM fakes.payment_charges WHERE reference = :reference
                   ORDER BY status = 'succeeded' DESC, id DESC LIMIT 1"""
            ),
            {"reference": reference},
        )
    if status is None:
        raise HTTPException(404, "No charge has this reference")
    return {"reference": reference, "status": status}


# --- AI provider ---


def write_plan(trip: TripRequest, days: int) -> dict:
    plan = []
    for day in range(1, days + 1):
        city = trip.destinations[(day - 1) % len(trip.destinations)]
        activities = [f"Morning walk in {city}", "Local lunch", "Evening at leisure"]
        plan.append({"day": day, "title": f"Day {day} in {city}", "activities": activities})
    return {"days": plan}


def as_ai_text(plan: dict) -> str:
    """AI models often put sentences around the JSON, so this one does too."""
    return f"Here is your trip plan:\n```json\n{json.dumps(plan)}\n```\nEnjoy your trip!"


def write_malformed_text(trip: TripRequest) -> str:
    kind = next(malformed_kinds)
    if kind == "not_json":
        return "Sorry, here is a lovely trip: day one, see the sights."
    if kind == "missing_fields":
        plan = write_plan(trip, trip.days)
        for day in plan["days"]:
            del day["activities"]
        return as_ai_text(plan)
    return as_ai_text(write_plan(trip, trip.days + 1))


@app.post("/ai/plans")
async def create_plan(body: TripRequest, request: Request):
    mode = (await read_settings()).ai
    async with engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO fakes.ai_calls (reference, mode) VALUES (:reference, :mode)"),
            {"reference": body.reference, "mode": mode},
        )
    if mode == "error":
        raise HTTPException(500, "The AI provider failed")
    if mode == "malformed":
        return {"text": write_malformed_text(body)}
    await wait(request, SLOW_AI_SECONDS if mode == "slow" else AI_SECONDS)
    return {"text": as_ai_text(write_plan(body, body.days))}


# --- Controls, used by the app's /test endpoints ---


@app.post("/control/settings")
async def change_settings(body: SettingsChange):
    async with engine.begin() as connection:
        result = await connection.execute(
            text(
                """UPDATE fakes.settings
                   SET payment = COALESCE(:payment, payment), ai = COALESCE(:ai, ai)
                   RETURNING payment, ai"""
            ),
            body.model_dump(),
        )
        return dict(result.mappings().one())


@app.get("/control/calls")
async def list_calls():
    async with engine.connect() as connection:
        charges = await connection.execute(
            text(
                """SELECT reference, amount_fils, status, created_at
                   FROM fakes.payment_charges ORDER BY id"""
            )
        )
        ai_calls = await connection.execute(
            text("SELECT reference, mode, created_at FROM fakes.ai_calls ORDER BY id")
        )
        return {
            "payment_charges": [dict(row) for row in charges.mappings()],
            "ai_calls": [dict(row) for row in ai_calls.mappings()],
        }
