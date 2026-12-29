"""Browse packages: search by destination, and the package detail screen."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.errors import not_found
from app.schemas import (
    MAX_INTEGER,
    ApiModel,
    PackageCard,
    PackageId,
    Provider,
    SafeText,
    fils_to_aed,
)

router = APIRouter(tags=["packages"])

# Every query that returns package cards starts with this.
SELECT_CARDS = """
    SELECT p.id, p.title, p.days, p.nights, p.event_date, p.price_fils,
           p.images ->> 0 AS image_url,
           d.city, d.country, d.country_code,
           pr.name AS provider_name, pr.avatar_url, pr.rating, pr.verified
    FROM packages p
    JOIN destinations d ON d.id = p.destination_id
    JOIN providers pr ON pr.id = p.provider_id
"""


class PackagePage(ApiModel):
    items: list[PackageCard]
    next_cursor: int | None


class Stay(ApiModel):
    nights: int
    hotel: str
    room: str


class ProgramDay(ApiModel):
    day: int
    title: str
    activities: list[str]


class PackageContents(ApiModel):
    flights: list[str]
    transportation: str
    accommodation: list[Stay]
    meals: str
    program: list[ProgramDay]


class Departure(ApiModel):
    id: int
    start_date: date
    seats_total: int
    seats_left: int


class PackageDetail(PackageCard):
    overview: str
    images: list[str]
    includes: PackageContents
    terms: str
    is_favourite: bool
    departures: list[Departure]


def card_fields(row) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "city": row.city,
        "country": row.country,
        "country_code": row.country_code,
        "image_url": row.image_url,
        "days": row.days,
        "nights": row.nights,
        "event_date": row.event_date,
        "price_per_person": fils_to_aed(row.price_fils),
        "provider": Provider(
            name=row.provider_name,
            avatar_url=row.avatar_url,
            rating=row.rating,
            verified=row.verified,
        ),
    }


def to_card(row) -> PackageCard:
    return PackageCard(**card_fields(row))


@router.get("/packages")
async def search_packages(
    customer_id: CustomerId,
    destination: Annotated[SafeText, Field(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[int, Query(ge=0, le=MAX_INTEGER)] = 0,
) -> PackagePage:
    """Find packages whose city or country contains `destination`. Empty means all."""
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                SELECT_CARDS
                + """
                WHERE p.id > :cursor
                  AND p.destination_id IN (
                      SELECT id FROM destinations
                      WHERE strpos(lower(city), lower(:destination)) > 0
                         OR strpos(lower(country), lower(:destination)) > 0
                  )
                ORDER BY p.id
                LIMIT :limit
                """
            ),
            # Ask for one extra row, to learn whether there is another page.
            {"cursor": cursor, "destination": destination, "limit": limit + 1},
        )
        rows = result.all()

    page = rows[:limit]
    next_cursor = page[-1].id if len(rows) > limit else None
    return PackagePage(items=[to_card(row) for row in page], next_cursor=next_cursor)


@router.get("/packages/{package_id}")
async def get_package(package_id: PackageId, customer_id: CustomerId) -> PackageDetail:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                """
                SELECT card.*, p.overview, p.images, p.details, p.terms,
                       EXISTS (
                           SELECT 1 FROM favourites f
                           WHERE f.customer_id = :customer_id AND f.package_id = p.id
                       ) AS is_favourite
                FROM ("""
                + SELECT_CARDS
                + """ WHERE p.id = :package_id) card
                JOIN packages p ON p.id = card.id
                """
            ),
            {"package_id": package_id, "customer_id": customer_id},
        )
        package = result.one_or_none()
        if package is None:
            raise not_found("Package")

        # Only departures that can still be booked. "Today" is the date in the UAE.
        departures = await connection.execute(
            text(
                """
                SELECT id, start_date, seats_total, seats_available AS seats_left
                FROM departures
                WHERE package_id = :package_id
                  AND start_date > (now() AT TIME ZONE 'Asia/Dubai')::date
                ORDER BY start_date, id
                """
            ),
            {"package_id": package_id},
        )

    return PackageDetail(
        **card_fields(package),
        overview=package.overview,
        images=package.images,
        includes=package.details,
        terms=package.terms,
        is_favourite=package.is_favourite,
        departures=[Departure(**row) for row in departures.mappings()],
    )
