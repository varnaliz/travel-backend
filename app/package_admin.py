"""Creating packages. Admins only."""

import json
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field, field_validator
from sqlalchemy import text

from app.auth import AdminId
from app.db import engine
from app.errors import ApiError
from app.logs import log_event
from app.packages import PackageContents, PackageDetail, get_package
from app.schemas import ApiModel, SafeText, uae_today

router = APIRouter(tags=["packages (admin)"])

ShortText = Annotated[SafeText, Field(min_length=1, max_length=200)]
LongText = Annotated[SafeText, Field(min_length=1, max_length=5000)]


class NewDeparture(ApiModel):
    start_date: date
    seats: int = Field(ge=1, le=1000)

    @field_validator("start_date")
    @classmethod
    def must_be_bookable(cls, value: date) -> date:
        if value <= uae_today():
            raise ValueError("must be after today")
        return value


class CreatePackage(ApiModel):
    title: ShortText
    city: ShortText
    country: ShortText
    provider: ShortText
    categories: list[ShortText] = Field(min_length=1, max_length=10)
    overview: LongText
    price_per_person: Decimal = Field(gt=0, le=1_000_000, decimal_places=2)
    days: int = Field(ge=1, le=60)
    nights: int = Field(ge=0, le=60)
    images: list[ShortText] = Field(min_length=1, max_length=20)
    includes: PackageContents = PackageContents()
    terms: LongText
    departures: list[NewDeparture] = Field(min_length=1, max_length=100)


@router.post("/packages", status_code=201)
async def create_package(body: CreatePackage, admin_id: AdminId) -> PackageDetail:
    """Create a package with its departures. The city, provider and categories must exist."""
    # One transaction, so a package can never be saved without its departures.
    async with engine.begin() as connection:
        destination_id = await connection.scalar(
            text(
                """SELECT id FROM destinations
                   WHERE lower(city) = lower(:city) AND lower(country) = lower(:country)"""
            ),
            {"city": body.city, "country": body.country},
        )
        if destination_id is None:
            raise ApiError(422, "unknown_destination", "This city and country do not exist.")

        provider_id = await connection.scalar(
            text("SELECT id FROM providers WHERE lower(name) = lower(:name) ORDER BY id LIMIT 1"),
            {"name": body.provider},
        )
        if provider_id is None:
            raise ApiError(422, "unknown_provider", "This provider does not exist.")

        slugs = {slug.lower() for slug in body.categories}
        result = await connection.execute(
            text("SELECT id FROM categories WHERE slug = ANY(CAST(:slugs AS text[]))"),
            {"slugs": list(slugs)},
        )
        category_ids = result.scalars().all()
        if len(category_ids) != len(slugs):
            raise ApiError(422, "unknown_category", "One of the categories does not exist.")
       
        package_id = await connection.scalar(
            text(
                """
                INSERT INTO packages (title, destination_id, provider_id, overview, price_fils,
                                      days, nights, images, details, terms)
                VALUES (:title, :destination_id, :provider_id, :overview, :price_fils,
                        :days, :nights, CAST(:images AS jsonb), CAST(:details AS jsonb), :terms)
                RETURNING id
                """
            ),
            {
                "title": body.title,
                "destination_id": destination_id,
                "provider_id": provider_id,
                "overview": body.overview,
                "price_fils": int(body.price_per_person * 100),
                "days": body.days,
                "nights": body.nights,
                "images": json.dumps(body.images),
                "details": body.includes.model_dump_json(),
                "terms": body.terms,
            },
        )
        await connection.execute(
            text(
                """INSERT INTO package_categories (package_id, category_id)
                   VALUES (:package_id, :category_id)"""
            ),
            [{"package_id": package_id, "category_id": id_} for id_ in category_ids],
        )
        await connection.execute(
            text(
                """
                INSERT INTO departures (package_id, start_date, seats_total, seats_available)
                VALUES (:package_id, :start_date, :seats, :seats)
                """
            ),
            [
                {"package_id": package_id, "start_date": item.start_date, "seats": item.seats}
                for item in body.departures
            ],
        )
    log_event("package_created", package_id=package_id, departures=len(body.departures))
    return await get_package(package_id, admin_id)
