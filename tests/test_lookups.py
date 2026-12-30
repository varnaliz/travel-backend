import pytest


async def read(client, headers, path):
    response = await client.get(path, headers=headers)
    assert response.status_code == 200
    reply = response.json()
    assert reply["count"] == reply["totalCount"] == len(reply["items"])
    return reply["items"]


async def test_lists_show_every_value_in_order(client, user1):
    destinations = await read(client, user1, "/destinations")
    assert len(destinations) == 133
    places = [(item["country"], item["city"]) for item in destinations]
    assert ("Qatar", "Doha") in places
    countries = [country for country, _ in places]
    assert countries.index("Armenia") < countries.index("Qatar") < countries.index("Vietnam")

    providers = await read(client, user1, "/providers")
    assert len(providers) == 8
    assert ("May Green", 4.9) in [(item["name"], item["rating"]) for item in providers]

    categories = await read(client, user1, "/categories")
    assert [item["slug"] for item in categories] == [
        "relaxation",
        "adventure",
        "romantic",
        "luxury",
        "cultural",
        "family",
    ]


async def test_every_category_works_as_a_search_filter(client, user1):
    for category in await read(client, user1, "/categories"):
        params = {"category": category["slug"], "limit": 1}
        reply = await client.get("/packages", params=params, headers=user1)
        assert reply.json()["totalCount"] > 0


@pytest.mark.parametrize("path", ["/destinations", "/providers", "/categories"])
async def test_lists_need_a_login(client, path):
    assert (await client.get(path)).status_code == 401
