from datetime import date, timedelta
from uuid import uuid4

import pytest

START = str(date.today() + timedelta(days=40))
PACKAGE = {
    "title": "Desert Weekend",
    "city": "doha",
    "country": "Qatar",
    "provider": "May Green",
    "categories": ["adventure", "family"],
    "overview": "Two nights in the desert.",
    "pricePerPerson": 249.99,
    "days": 3,
    "nights": 2,
    "images": ["https://images.example.com/desert.jpg"],
    "includes": {
        "meals": "Daily breakfast",
        "program": [{"day": 1, "title": "Arrival", "activities": ["Camel ride"]}],
    },
    "terms": "Bring a passport.",
    "departures": [{"startDate": START, "seats": 5}],
}


@pytest.fixture(scope="module")
async def admin(client):
    body = {"email": "admin@example.com", "password": "password123"}
    token = (await client.post("/auth/login", json=body)).json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


async def test_customers_can_find_and_book_a_new_package(client, admin, user1):
    response = await client.post("/packages", json=PACKAGE, headers=admin)
    assert response.status_code == 201, response.text
    package = response.json()
    assert (package["city"], package["pricePerPerson"]) == ("Doha", 249.99)
    assert package["includes"]["program"][0]["activities"] == ["Camel ride"]
    [departure] = package["departures"]
    assert (departure["startDate"], departure["seatsLeft"]) == (START, 5)

    assert (await client.get(f"/packages/{package['id']}", headers=user1)).json() == package
    params, found = {"destination": "Doha", "limit": 50}, []
    while True:
        page = (await client.get("/packages", params=params, headers=user1)).json()
        found += [item["id"] for item in page["items"]]
        if page["nextCursor"] is None:
            break
        params["cursor"] = page["nextCursor"]
    assert package["id"] in found

    booking = await client.post(
        "/bookings",
        json={"departureId": departure["id"], "travellers": 2},
        headers={**user1, "Idempotency-Key": str(uuid4())},
    )
    assert (booking.status_code, booking.json()["total"]) == (201, 499.98)


async def test_only_admins_can_create_packages(client, user1):
    assert (await client.post("/packages", json=PACKAGE)).status_code == 401
    response = await client.post("/packages", json=PACKAGE, headers=user1)
    assert (response.status_code, response.json()["error"]["code"]) == (403, "admin_only")


async def test_nobody_can_register_as_an_admin(client):
    account = {"email": "sneaky@example.com", "password": "a-good-password"}
    new = {**account, "name": "Sneaky", "isAdmin": True, "is_admin": True}
    assert (await client.post("/auth/register", json=new)).status_code == 201
    token = (await client.post("/auth/login", json=account)).json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.post("/packages", json=PACKAGE, headers=headers)).status_code == 403


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"city": "Atlantis"}, "unknown_destination"),
        ({"provider": "Nobody"}, "unknown_provider"),
        ({"categories": ["family", "nope"]}, "unknown_category"),
        ({"departures": []}, "validation_error"),
        ({"departures": [{"startDate": "2020-01-01", "seats": 5}]}, "validation_error"),
        ({"departures": [{"startDate": START, "seats": 0}]}, "validation_error"),
        ({"pricePerPerson": 0}, "validation_error"),
        ({"pricePerPerson": 10.999}, "validation_error"),
        ({"includes": {"meals": "\x00"}}, "validation_error"),
        ({"title": " "}, "validation_error"),
    ],
)
async def test_invalid_packages_get_422(client, admin, changes, code):
    response = await client.post("/packages", json={**PACKAGE, **changes}, headers=admin)
    assert (response.status_code, response.json()["error"]["code"]) == (422, code)
