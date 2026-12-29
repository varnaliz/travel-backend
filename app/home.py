"""Everything the Home screen needs, in one reply."""

import asyncio
import time
from datetime import datetime

from fastapi import APIRouter
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.errors import ApiError
from app.packages import SELECT_CARDS, to_card
from app.schemas import ApiModel, PackageCard

router = APIRouter(tags=["home"])

CACHE_SECONDS = 30
CARDS_PER_SECTION = 10


class FlashSale(ApiModel):
    code: str
    percent_off: int
    ends_at: datetime


class Category(ApiModel):
    slug: str
    name: str


class Getaway(ApiModel):
    city: str
    country: str
    country_code: str
    image_url: str
    package_count: int


class SharedSections(ApiModel):
    """The part of Home that is the same for every customer."""

    featured: list[PackageCard]
    categories: list[Category]
    top_packages: list[PackageCard]
    getaways: list[Getaway]
    trending_packages: list[PackageCard]


class Home(SharedSections):
    customer_name: str
    flash_sale: FlashSale | None


class SharedSectionsCache:
    """Keeps the shared sections in memory. Each API process has its own copy."""

    def __init__(self):
        self._value: SharedSections | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> SharedSections:
        if self._is_fresh():
            return self._value
        # When the copy expires, one request reloads it and the others wait for that.
        async with self._lock:
            if not self._is_fresh():
                self._value = await load_shared_sections()
                self._expires_at = time.monotonic() + CACHE_SECONDS
            return self._value

    def _is_fresh(self) -> bool:
        return self._value is not None and time.monotonic() < self._expires_at


cache = SharedSectionsCache()


async def load_shared_sections() -> SharedSections:
    async with engine.connect() as connection:

        async def cards_by(rank_column: str) -> list[PackageCard]:
            # rank_column is one of the three names below, never user input.
            result = await connection.execute(
                text(
                    f"""{SELECT_CARDS}
                    WHERE p.{rank_column} IS NOT NULL
                    ORDER BY p.{rank_column}, p.id
                    LIMIT {CARDS_PER_SECTION}"""
                )
            )
            return [to_card(row) for row in result]

        featured = await cards_by("featured_rank")
        top = await cards_by("top_rank")
        trending = await cards_by("trending_rank")
        categories = await connection.execute(text("SELECT slug, name FROM categories ORDER BY id"))
        getaways = await connection.execute(
            text(
                """
                SELECT d.city, d.country, d.country_code, d.image_url,
                       count(p.id) AS package_count
                FROM destinations d
                LEFT JOIN packages p ON p.destination_id = d.id
                WHERE d.getaway_rank IS NOT NULL
                GROUP BY d.id
                ORDER BY d.getaway_rank
                """
            )
        )
        return SharedSections(
            featured=featured,
            categories=[Category(**row) for row in categories.mappings()],
            top_packages=top,
            getaways=[Getaway(**row) for row in getaways.mappings()],
            trending_packages=trending,
        )


@router.get("/home")
async def get_home(customer_id: CustomerId) -> Home:
    shared = await cache.get()
    # Not cached: the name is personal, and the sale must disappear as soon as it ends.
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                """
                SELECT c.name, promo.code, promo.percent_off, promo.ends_at
                FROM customers c
                LEFT JOIN promo_codes promo ON promo.code = 'FLASH50' AND promo.ends_at > now()
                WHERE c.id = :customer_id
                """
            ),
            {"customer_id": customer_id},
        )
        row = result.one_or_none()
    if row is None:
        raise ApiError(401, "unauthenticated", "This account no longer exists.")

    flash_sale = None
    if row.code:
        flash_sale = FlashSale(code=row.code, percent_off=row.percent_off, ends_at=row.ends_at)
    return Home(**dict(shared), customer_name=row.name, flash_sale=flash_sale)
