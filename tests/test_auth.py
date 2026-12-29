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
