"""Login, and the check that protects every other endpoint."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field
from sqlalchemy import text

from app.db import engine
from app.errors import ApiError
from app.schemas import ApiModel, SafeText

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALGORITHM = "HS256"
TOKEN_LIFETIME = timedelta(hours=24)

router = APIRouter(tags=["auth"])
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher()

# Checked when the email is unknown, so that both cases take the same time
# and a caller cannot find out which emails have an account.
UNKNOWN_CUSTOMER_HASH = hasher.hash("no customer has this password")


class LoginRequest(ApiModel):
    email: Annotated[SafeText, Field(max_length=254)]
    password: str = Field(max_length=200)


class LoginResponse(ApiModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int


def password_matches(password_hash: str, password: str) -> bool:
    try:
        return hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def create_token(customer_id: int) -> str:
    expires_at = datetime.now(UTC) + TOKEN_LIFETIME
    claims = {"sub": str(customer_id), "exp": expires_at}
    return jwt.encode(claims, JWT_SECRET, algorithm=JWT_ALGORITHM)


@router.post("/auth/login")
async def login(body: LoginRequest) -> LoginResponse:
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT id, password_hash FROM customers WHERE email = :email"),
            {"email": body.email.lower()},
        )
        customer = result.one_or_none()

    # Hashing is slow on purpose. Run it on another thread so other requests can continue.
    password_hash = customer.password_hash if customer else UNKNOWN_CUSTOMER_HASH
    matches = await asyncio.to_thread(password_matches, password_hash, body.password)
    if customer is None or not matches:
        raise ApiError(401, "invalid_credentials", "Wrong email or password.")

    return LoginResponse(
        access_token=create_token(customer.id),
        expires_in=int(TOKEN_LIFETIME.total_seconds()),
    )


async def get_customer_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> int:
    """Read the customer id from the token, or reply 401."""
    if credentials is None:
        raise ApiError(401, "unauthenticated", "Log in to continue.")
    try:
        claims = jwt.decode(
            credentials.credentials,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        return int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise ApiError(401, "unauthenticated", "The token is invalid or has expired.") from None


# Endpoints declare `customer_id: CustomerId` to require a login.
CustomerId = Annotated[int, Depends(get_customer_id)]
