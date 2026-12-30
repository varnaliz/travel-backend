"""Package filters. Each test compares the API's answer with one worked out in Python."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.db import engine


@pytest.fixture
def search(client, user1):
    """Returns a function that reads every page of a search in Italy."""

    async def run(**filters):
        params, items = {"destination": "Italy", "limit": 50, **filters}, []
        while True:
            response = await client.get("/packages", params=params, headers=user1)
            assert response.status_code == 200, response.text
            page = response.json()
            items += page["items"]
            assert page["count"] == len(page["items"])
            if page["nextCursor"] is None:
                assert page["totalCount"] == len(items)
                return items
            params["cursor"] = page["nextCursor"]

    return run


@pytest.mark.parametrize(
    ("filters", "matches"),
    [
        ({"minPrice": 5000}, lambda p: p["pricePerPerson"] >= 5000),
        ({"maxPrice": 5000}, lambda p: p["pricePerPerson"] <= 5000),
        ({"minDays": 5, "maxDays": 7}, lambda p: 5 <= p["days"] <= 7),
        ({"minNights": 4, "maxNights": 4}, lambda p: p["nights"] == 4),
        ({"minRating": 4.7}, lambda p: p["provider"]["rating"] >= 4.7),
        (
            {"maxPrice": 8000, "maxDays": 6, "minRating": 4.5},
            lambda p: (
                p["pricePerPerson"] <= 8000 and p["days"] <= 6 and p["provider"]["rating"] >= 4.5
            ),
        ),
    ],
    ids=["min-price", "max-price", "days", "nights", "rating", "combined"],
)
async def test_filters_return_exactly_the_matching_packages(search, filters, matches):
    everything = await search()
    expected = [p["id"] for p in everything if matches(p)]
    assert 0 < len(expected) < len(everything)  # the filter must really do something
    assert [p["id"] for p in await search(**filters)] == expected


async def test_category_filter(search):
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                """SELECT package_id FROM package_categories
                   JOIN categories ON id = category_id WHERE slug = 'luxury'"""
            )
        )
        luxury = set(result.scalars())
    expected = [p["id"] for p in await search() if p["id"] in luxury]
    assert expected
    assert [p["id"] for p in await search(category="Luxury")] == expected
    assert await search(category="nope") == []  # and both counts are 0


@pytest.mark.parametrize(
    ("sort", "key"),
    [
        ("priceLow", lambda p: (p["pricePerPerson"], p["id"])),
        ("priceHigh", lambda p: (-p["pricePerPerson"], p["id"])),
        ("rating", lambda p: (-p["provider"]["rating"], p["id"])),
        ("shortest", lambda p: (p["days"], p["id"])),
        ("longest", lambda p: (-p["days"], p["id"])),
    ],
)
async def test_sorting_works_across_pages(search, sort, key):
    expected = [p["id"] for p in sorted(await search(), key=key)]
    # Small pages with many equal values, so that ties fall across page breaks.
    assert [p["id"] for p in await search(sort=sort, limit=7)] == expected


async def test_dates_and_seats_must_match_the_same_departure(client, user1, new_departure):
    """Package 2 gets one small departure on a day when it has no other."""
    day = date.today() + timedelta(days=700)
    await new_departure(seats=3, days_ahead=700)

    async def finds_it(**filters):
        params = {"destination": "London", "limit": 50, **filters}
        response = await client.get("/packages", params=params, headers=user1)
        return 2 in [p["id"] for p in response.json()["items"]]

    on_that_day = {"startFrom": str(day), "startTo": str(day)}
    assert await finds_it(**on_that_day)
    assert await finds_it(**on_that_day, travellers=3)
    # Other departures of this package have 4 seats, but not on that day.
    assert await finds_it(travellers=4)
    assert not await finds_it(**on_that_day, travellers=4)
    assert not await finds_it(startFrom=str(day + timedelta(days=1)))


@pytest.mark.parametrize(
    "query",
    [
        "minPrice=500&maxPrice=100",
        "minDays=5&maxDays=3",
        "startFrom=2027-05-01&startTo=2027-04-01",
        "minPrice=-1",
        "maxPrice=abc",
        "minRating=6",
        "travellers=0",
        "startFrom=tomorrow",
        "sort=random",
        "category=%00",
    ],
)
async def test_invalid_filters_get_422(client, user1, query):
    response = await client.get(f"/packages?{query}", headers=user1)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")
