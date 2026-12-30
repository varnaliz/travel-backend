"""Registration, login, and the check that protects every other endpoint."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, StringConstraints
from sqlalchemy import text

from app.db import engine
from app.errors import ApiError
from app.logs import add_to_request, log_event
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


# Saved in lower case, because User@example.com and user@example.com are the same person.
NewEmail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$",
    ),
]


class RegisterRequest(ApiModel):
    name: Annotated[SafeText, Field(min_length=1, max_length=100)]
    email: NewEmail
    password: str = Field(min_length=8, max_length=200)


class Customer(ApiModel):
    id: int
    name: str
    email: str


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


@router.post("/auth/register", status_code=201)
async def register(body: RegisterRequest) -> Customer:
    """Create a customer account. Then log in with POST /auth/login to get a token."""
    password_hash = await asyncio.to_thread(hasher.hash, body.password)
    async with engine.begin() as connection:
        # The unique email decides, so two requests at once cannot both create the account.
        customer_id = await connection.scalar(
            text(
                """
                INSERT INTO customers (email, name, password_hash)
                VALUES (:email, :name, :password_hash)
                ON CONFLICT (email) DO NOTHING
                RETURNING id
                """
            ),
            {"email": body.email, "name": body.name, "password_hash": password_hash},
        )
        if customer_id is None:
            raise ApiError(409, "email_already_registered", "This email already has an account.")
    log_event("customer_registered", new_customer_id=customer_id)
    return Customer(id=customer_id, name=body.name, email=body.email)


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
        # The email itself is not logged. People sometimes type a password into that box.
        log_event(
            "login_failed",
            logging.WARNING,
            reason="wrong_password" if customer else "unknown_email",
            attempted_customer_id=customer.id if customer else None,
        )
        raise ApiError(401, "invalid_credentials", "Wrong email or password.")

    add_to_request(customer_id=customer.id)
    log_event("login_succeeded")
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
        customer_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise ApiError(401, "unauthenticated", "The token is invalid or has expired.") from None
    add_to_request(customer_id=customer_id)
    return customer_id


# Endpoints declare `customer_id: CustomerId` to require a login.
CustomerId = Annotated[int, Depends(get_customer_id)]


async def get_admin_id(customer_id: CustomerId) -> int:
    """Reply 403 unless the customer is an admin. Read from the database and not from the
    token, so that removing someone's admin rights works at once."""
    async with engine.connect() as connection:
        is_admin = await connection.scalar(
            text("SELECT is_admin FROM customers WHERE id = :id"), {"id": customer_id}
        )
    if not is_admin:
        raise ApiError(403, "admin_only", "Only an admin can do this.")
    return customer_id


# Endpoints declare `admin_id: AdminId` to require an admin.
AdminId = Annotated[int, Depends(get_admin_id)]
