from sqlalchemy import text

from app.db import engine


async def test_home_shows_the_sections_from_the_design(client, user1):
    response = await client.get("/home", headers=user1)
    assert response.status_code == 200
    home = response.json()
    assert home["customerName"] == "Hassan"
    assert home["flashSale"]["code"] == "FLASH50"
    assert home["topPackages"][0]["title"] == "Historical Korea"
    assert home["trendingPackages"][0]["title"] == "Summer in London"
    assert len(home["featured"]) == 3
    assert len(home["categories"]) == 6
    counts = [(g["country"], g["packageCount"]) for g in home["getaways"]]
    assert counts == [("Greece", 13), ("Thailand", 10), ("France", 8)]


async def test_home_hides_the_flash_sale_after_it_ends(client, user1):
    async with engine.begin() as connection:
        ends_at = await connection.scalar(text("SELECT ends_at FROM promo_codes"))
        await connection.execute(text("UPDATE promo_codes SET ends_at = now()"))
    try:
        home = (await client.get("/home", headers=user1)).json()
        assert home["flashSale"] is None
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE promo_codes SET ends_at = :ends_at"), {"ends_at": ends_at}
            )


async def test_search_matches_part_of_city_or_country_in_any_case(client, user1):
    async def search(value):
        response = await client.get(
            "/packages", params={"destination": value, "limit": 50}, headers=user1
        )
        return response.json()["items"]

    assert {item["city"] for item in await search("aThEn")} == {"Athens"}
    assert {item["country"] for item in await search("greece")} == {"Greece"}
    assert await search("nowhere") == []
    assert await search("%") == []  # not treated as a wildcard


async def test_paging_returns_every_package_once(client, user1):
    params, ids, counts = {"destination": "Greece", "limit": 5}, [], []
    while True:
        page = (await client.get("/packages", params=params, headers=user1)).json()
        ids += [item["id"] for item in page["items"]]
        counts.append((page["count"], page["totalCount"]))
        if page["nextCursor"] is None:
            break
        params["cursor"] = page["nextCursor"]
    assert len(ids) == 13
    assert len(set(ids)) == 13
    assert counts == [(5, 13), (5, 13), (3, 13)]


async def test_package_detail_matches_the_screen(client, user1):
    response = await client.get("/packages/1", headers=user1)
    assert response.status_code == 200
    package = response.json()
    assert package["title"] == "Historical Korea"
    assert (package["pricePerPerson"], package["currency"]) == (100, "AED")
    assert package["provider"]["name"] == "May Green"
    assert [day["day"] for day in package["includes"]["program"]] == [1, 2, 3, 4, 5]
    departures = [(d["id"], d["seatsTotal"], d["seatsLeft"]) for d in package["departures"]]
    assert departures == [(1, 10, 10), (2, 10, 10), (3, 10, 10)]


async def test_unknown_package_and_path_get_404(client, user1):
    for path in ("/packages/999999", "/no-such-path"):
        response = await client.get(path, headers=user1)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


async def test_invalid_input_gets_422(client, user1):
    bad_paths = [
        "/packages?limit=0",
        "/packages?limit=51",
        "/packages?cursor=-1",
        "/packages?destination=%00",
        "/packages/abc",
        "/packages/99999999999",
    ]
    for path in bad_paths:
        response = await client.get(path, headers=user1)
        assert response.status_code == 422, path
        assert response.json()["error"]["code"] == "validation_error"
