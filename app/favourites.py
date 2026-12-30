"""Favourites. Every query filters by the customer id from the token."""

from fastapi import APIRouter
from sqlalchemy import text

from app.auth import CustomerId
from app.db import engine
from app.errors import not_found
from app.logs import log_event
from app.packages import SELECT_CARDS, to_card
from app.schemas import ListReply, PackageCard, PackageId

router = APIRouter(tags=["favourites"])


class FavouriteList(ListReply):
    items: list[PackageCard]


@router.get("/favourites")
async def list_favourites(customer_id: CustomerId) -> FavouriteList:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                SELECT_CARDS
                + """
                JOIN favourites f ON f.package_id = p.id
                WHERE f.customer_id = :customer_id
                ORDER BY f.created_at DESC, p.id
                """
            ),
            {"customer_id": customer_id},
        )
        items = [to_card(row) for row in result]
    # Favourites are not split into pages, so both counts are the same.
    return FavouriteList(count=len(items), total_count=len(items), items=items)


@router.put("/favourites/{package_id}", status_code=204)
async def add_favourite(package_id: PackageId, customer_id: CustomerId) -> None:
    # engine.begin() opens a transaction and commits it at the end of the block.
    async with engine.begin() as connection:
        exists = await connection.scalar(
            text("SELECT 1 FROM packages WHERE id = :package_id"), {"package_id": package_id}
        )
        if not exists:
            raise not_found("Package")
        await connection.execute(
            text(
                """
                INSERT INTO favourites (customer_id, package_id)
                VALUES (:customer_id, :package_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"customer_id": customer_id, "package_id": package_id},
        )
    log_event("favourite_added", package_id=package_id)


@router.delete("/favourites/{package_id}", status_code=204)
async def remove_favourite(package_id: PackageId, customer_id: CustomerId) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """
                DELETE FROM favourites
                WHERE customer_id = :customer_id AND package_id = :package_id
                """
            ),
            {"customer_id": customer_id, "package_id": package_id},
        )
    log_event("favourite_removed", package_id=package_id)
