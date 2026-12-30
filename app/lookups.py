"""Lists of the values to choose from, for dropdowns and search filters.

They are short, so they are returned whole and not split into pages.
"""

from fastapi import APIRouter
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.schemas import ApiModel, ListReply

router = APIRouter(tags=["lookups"])


class Destination(ApiModel):
    id: int
    city: str
    country: str
    country_code: str


class ProviderOption(ApiModel):
    id: int
    name: str
    rating: float
    verified: bool


class Category(ApiModel):
    slug: str
    name: str


class DestinationList(ListReply):
    items: list[Destination]


class ProviderList(ListReply):
    items: list[ProviderOption]


class CategoryList(ListReply):
    items: list[Category]


async def read_all(sql: str) -> dict:
    """Run a query and return the rows with both counts."""
    async with engine.connect() as connection:
        rows = (await connection.execute(text(sql))).mappings().all()
    return {"count": len(rows), "total_count": len(rows), "items": [dict(row) for row in rows]}


@router.get("/destinations")
async def list_destinations(customer_id: CustomerId) -> DestinationList:
    """Every city, with its country. Sorted by country, then city."""
    return DestinationList(
        **await read_all(
            "SELECT id, city, country, country_code FROM destinations ORDER BY country, city"
        )
    )


@router.get("/providers")
async def list_providers(customer_id: CustomerId) -> ProviderList:
    """Every provider, sorted by name."""
    return ProviderList(
        **await read_all("SELECT id, name, rating, verified FROM providers ORDER BY name, id")
    )


@router.get("/categories")
async def list_categories(customer_id: CustomerId) -> CategoryList:
    """Every category. Use `slug` when filtering or creating packages."""
    return CategoryList(**await read_all("SELECT slug, name FROM categories ORDER BY id"))
