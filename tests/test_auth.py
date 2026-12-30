import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.auth import JWT_SECRET


def error_code(response):
    return response.json()["error"]["code"]


@pytest.mark.parametrize(
    ("email", "password"),
    [("user1@example.com", "wrong"), ("nobody@example.com", "password123")],
)
async def test_wrong_login_gets_401(client, email, password):
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 401
    assert error_code(response) == "invalid_credentials"


async def test_email_is_not_case_sensitive(client):
    body = {"email": " User1@Example.com ", "password": "password123"}
    assert (await client.post("/auth/login", json=body)).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/home"),
        ("GET", "/packages"),
        ("GET", "/packages/1"),
        ("GET", "/favourites"),
        ("PUT", "/favourites/1"),
        ("DELETE", "/favourites/1"),
    ],
)
async def test_no_token_gets_401(client, method, path):
    response = await client.request(method, path)
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"


def make_token(secret=JWT_SECRET, algorithm="HS256", **changes):
    claims = {"sub": "1", "exp": datetime.now(UTC) + timedelta(hours=1), **changes}
    return jwt.encode(claims, secret, algorithm=algorithm)


@pytest.mark.parametrize(
    "token",
    [
        "not-a-token",
        make_token(exp=datetime.now(UTC) - timedelta(seconds=1)),
        make_token(secret="a-different-secret-that-is-long-enough"),
        make_token(secret=None, algorithm="none"),
        make_token(sub="abc"),
    ],
    ids=["garbage", "expired", "wrong-secret", "unsigned", "bad-customer-id"],
)
async def test_bad_token_gets_401(client, token):
    response = await client.get("/home", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_new_customer_can_register_and_log_in(client):
    new = {"name": " Sara ", "email": " Sara@Example.com ", "password": "a-good-password"}
    response = await client.post("/auth/register", json=new)
    assert response.status_code == 201
    customer = response.json()
    assert customer == {"id": customer["id"], "name": "Sara", "email": "sara@example.com"}

    login = {"email": "sara@example.com", "password": "a-good-password"}
    token = (await client.post("/auth/login", json=login)).json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/home", headers=headers)).json()["customerName"] == "Sara"
    assert (await client.get("/bookings", headers=headers)).json()["items"] == []


async def test_existing_email_gets_409_and_keeps_its_password(client):
    taken = {"name": "Someone", "email": "USER1@example.com", "password": "another-password"}
    response = await client.post("/auth/register", json=taken)
    assert (response.status_code, error_code(response)) == (409, "email_already_registered")
    original = {"email": "user1@example.com", "password": "password123"}
    assert (await client.post("/auth/login", json=original)).status_code == 200


async def test_registering_twice_at_the_same_moment_creates_one_account(client):
    new = {"name": "Twin", "email": "twin@example.com", "password": "a-good-password"}
    replies = await asyncio.gather(*(client.post("/auth/register", json=new) for _ in range(5)))
    assert Counter(reply.status_code for reply in replies) == {201: 1, 409: 4}


@pytest.mark.parametrize(
    "changes",
    [
        {"name": " "},
        {"email": "not-an-email"},
        {"email": "a@b"},
        {"email": "two words@example.com"},
        {"password": "short"},
        {"password": None},
    ],
)
async def test_invalid_registration_gets_422(client, changes):
    new = {"name": "Sara", "email": "new@example.com", "password": "a-good-password"}
    response = await client.post("/auth/register", json={**new, **changes})
    assert (response.status_code, error_code(response)) == (422, "validation_error")
