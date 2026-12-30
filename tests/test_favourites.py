import asyncio


async def favourite_ids(client, headers):
    response = await client.get("/favourites", headers=headers)
    assert response.status_code == 200
    reply = response.json()
    assert reply["count"] == reply["totalCount"] == len(reply["items"])
    return [item["id"] for item in reply["items"]]


async def test_add_and_remove_can_be_repeated(client, user1):
    for _ in range(2):
        assert (await client.put("/favourites/1", headers=user1)).status_code == 204
    assert await favourite_ids(client, user1) == [1]
    assert (await client.get("/packages/1", headers=user1)).json()["isFavourite"] is True

    for _ in range(2):
        assert (await client.delete("/favourites/1", headers=user1)).status_code == 204
    assert await favourite_ids(client, user1) == []
    assert (await client.get("/packages/1", headers=user1)).json()["isFavourite"] is False


async def test_customers_cannot_see_or_change_each_others_favourites(client, user1, user2):
    await client.put("/favourites/2", headers=user1)
    assert await favourite_ids(client, user2) == []
    assert (await client.get("/packages/2", headers=user2)).json()["isFavourite"] is False

    await client.delete("/favourites/2", headers=user2)
    assert await favourite_ids(client, user1) == [2]
    await client.delete("/favourites/2", headers=user1)


async def test_adding_the_same_favourite_at_the_same_moment(client, user1):
    replies = await asyncio.gather(*(client.put("/favourites/3", headers=user1) for _ in range(10)))
    assert {reply.status_code for reply in replies} == {204}
    assert await favourite_ids(client, user1) == [3]
    await client.delete("/favourites/3", headers=user1)


async def test_unknown_package_gets_404(client, user1):
    assert (await client.put("/favourites/999999", headers=user1)).status_code == 404
