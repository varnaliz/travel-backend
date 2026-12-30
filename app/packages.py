"""Browse packages: search with filters, and the package detail screen."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.errors import not_found
from app.schemas import (
    MAX_INTEGER,
    ApiModel,
    ListReply,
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


class PackagePage(ListReply):
    items: list[PackageCard]
    next_cursor: int | None


class Stay(ApiModel):
    nights: int
    hotel: SafeText
    room: SafeText


class ProgramDay(ApiModel):
    day: int
    title: SafeText
    activities: list[SafeText]


class PackageContents(ApiModel):
    flights: list[SafeText] = []
    transportation: SafeText = ""
    accommodation: list[Stay] = []
    meals: SafeText = ""
    program: list[ProgramDay] = []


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


# What to sort by. Largest first is done with a minus sign, so that every order goes
# upwards and paging works the same way for all of them.
SORT_KEYS = {
    "default": "p.id",
    "priceLow": "p.price_fils",
    "priceHigh": "-p.price_fils",
    "rating": "-pr.rating",
    "shortest": "p.days",
    "longest": "-p.days",
}


class PackageSearch(ApiModel):
    """Every filter is optional, and a package must match all the ones that are sent."""

    destination: Annotated[SafeText, Field(max_length=100)] = Field(
        "", description="Part of a city or country name"
    )
    category: Annotated[SafeText, Field(max_length=50)] | None = Field(
        None, description="relaxation, adventure, romantic, luxury, cultural or family"
    )
    min_price: Decimal | None = Field(None, ge=0, le=1_000_000, decimal_places=2)
    max_price: Decimal | None = Field(
        None, ge=0, le=1_000_000, decimal_places=2, description="AED per person"
    )
    min_days: int | None = Field(None, ge=1, le=365)
    max_days: int | None = Field(None, ge=1, le=365)
    min_nights: int | None = Field(None, ge=0, le=365)
    max_nights: int | None = Field(None, ge=0, le=365)
    min_rating: Decimal | None = Field(None, ge=0, le=5, description="The provider's rating")
    start_from: date | None = Field(None, description="Has a departure on or after this date")
    start_to: date | None = Field(None, description="Has a departure on or before this date")
    travellers: int | None = Field(
        None, ge=1, le=100, description="Has a departure with this many seats left"
    )
    sort: Literal["default", "priceLow", "priceHigh", "rating", "shortest", "longest"] = "default"
    limit: int = Field(20, ge=1, le=50)
    cursor: int | None = Field(
        None, ge=0, le=MAX_INTEGER, description="nextCursor from the previous page"
    )

    @model_validator(mode="after")
    def ranges_must_make_sense(self):
        for low, high in [
            ("min_price", "max_price"),
            ("min_days", "max_days"),
            ("min_nights", "max_nights"),
            ("start_from", "start_to"),
        ]:
            low_value, high_value = getattr(self, low), getattr(self, high)
            if low_value is not None and high_value is not None and low_value > high_value:
                raise ValueError(f"{to_camel(low)} must not be more than {to_camel(high)}")
        return self


def to_fils(aed: Decimal | None) -> int | None:
    return None if aed is None else int(aed * 100)


def build_conditions(search: PackageSearch) -> tuple[list[str], dict]:
    """Turn the filters that were sent into SQL conditions and their parameters.

    The SQL text is always ours. Values from the customer are only ever parameters.
    """
    conditions, params = [], {}

    def add(value, condition: str, **values) -> None:
        if value is not None:
            conditions.append(condition)
            params.update(values)

    add(
        search.destination or None,
        """p.destination_id IN (
               SELECT id FROM destinations
               WHERE strpos(lower(city), lower(:destination)) > 0
                  OR strpos(lower(country), lower(:destination)) > 0)""",
        destination=search.destination,
    )
    add(
        search.category,
        """EXISTS (SELECT 1 FROM package_categories pc
                   JOIN categories c ON c.id = pc.category_id
                   WHERE pc.package_id = p.id AND c.slug = lower(:category))""",
        category=search.category,
    )
    add(search.min_price, "p.price_fils >= :min_price", min_price=to_fils(search.min_price))
    add(search.max_price, "p.price_fils <= :max_price", max_price=to_fils(search.max_price))
    add(search.min_days, "p.days >= :min_days", min_days=search.min_days)
    add(search.max_days, "p.days <= :max_days", max_days=search.max_days)
    add(search.min_nights, "p.nights >= :min_nights", min_nights=search.min_nights)
    add(search.max_nights, "p.nights <= :max_nights", max_nights=search.max_nights)
    add(search.min_rating, "pr.rating >= :min_rating", min_rating=search.min_rating)

    if search.start_from or search.start_to or search.travellers:
        # One departure must meet all of these together, and still be open for booking.
        departure = [
            "dep.package_id = p.id",
            "dep.start_date > (now() AT TIME ZONE 'Asia/Dubai')::date",
            "dep.seats_available >= :travellers",
        ]
        params["travellers"] = search.travellers or 1
        if search.start_from:
            departure.append("dep.start_date >= :start_from")
            params["start_from"] = search.start_from
        if search.start_to:
            departure.append("dep.start_date <= :start_to")
            params["start_to"] = search.start_to
        conditions.append(f"EXISTS (SELECT 1 FROM departures dep WHERE {' AND '.join(departure)})")
    return conditions, params


def to_where(conditions: list[str]) -> str:
    return f"WHERE {' AND '.join(conditions)}" if conditions else ""


@router.get("/packages")
async def search_packages(
    customer_id: CustomerId, search: Annotated[PackageSearch, Query()]
) -> PackagePage:
    """Search and filter packages. For the next page, send the same filters and sort
    again, with `cursor` set to `nextCursor`."""
    conditions, params = build_conditions(search)
    # Counted without the cursor, so the total is the same on every page.
    count_sql = f"""SELECT count(*) FROM packages p JOIN providers pr ON pr.id = p.provider_id
                    {to_where(conditions)}"""
    count_params = dict(params)

    sort_key = SORT_KEYS[search.sort]
    if search.cursor is not None:
        # Continue after the last package of the previous page. The id settles ties.
        conditions.append(
            f"""({sort_key}, p.id) > (
                    SELECT {sort_key}, p.id FROM packages p
                    JOIN providers pr ON pr.id = p.provider_id WHERE p.id = :cursor)"""
        )
        params["cursor"] = search.cursor

    async with engine.connect() as connection:
        total_count = await connection.scalar(text(count_sql), count_params)
        result = await connection.execute(
            text(f"{SELECT_CARDS} {to_where(conditions)} ORDER BY {sort_key}, p.id LIMIT :limit"),
            # Ask for one extra row, to learn whether there is another page.
            {**params, "limit": search.limit + 1},
        )
        rows = result.all()

    page = rows[: search.limit]
    next_cursor = page[-1].id if len(rows) > search.limit else None
    return PackagePage(
        count=len(page),
        total_count=total_count,
        items=[to_card(row) for row in page],
        next_cursor=next_cursor,
    )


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
