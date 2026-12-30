"""Shared test setup. Like @BeforeAll methods that any test can ask for by name."""

import asyncio
import os
import subprocess
import sys
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import engine
from app.main import app

TEST_DATABASE = make_url(os.environ["DATABASE_URL"])
# The setup below deletes the database, so refuse to run against a real one.
assert TEST_DATABASE.database.endswith("_test"), "Tests need a database named *_test"


@pytest.fixture(scope="session", autouse=True)
async def database():
    """Create an empty test database, then run the real migrations and seed on it."""
    admin = create_async_engine(
        TEST_DATABASE.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    async with admin.connect() as connection:
        name = TEST_DATABASE.database
        await connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        await connection.execute(text(f"CREATE DATABASE {name}"))
    await admin.dispose()
    subprocess.run(["alembic", "upgrade", "head"], check=True)
    subprocess.run([sys.executable, "-m", "app.seed"], check=True)
    yield
    await engine.dispose()


@pytest.fixture(scope="session")
async def fakes(database):
    """Run the fake providers as a real server, so that timeouts are real too."""
    command = [sys.executable, "-m", "uvicorn", "fakes.main:app", "--port", "9000"]
    server = subprocess.Popen([*command, "--timeout-graceful-shutdown", "1"])
    async with httpx.AsyncClient() as http_client:
        for _ in range(100):
            try:
                await http_client.get("http://127.0.0.1:9000/health")
                break
            except httpx.ConnectError:
                await asyncio.sleep(0.1)
    yield
    server.terminate()
    server.wait()


@pytest.fixture(scope="session")
async def client(fakes):
    """Calls the app directly, without a network."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture(scope="session")
async def login(client):
    """Returns a function that logs a customer in and gives back the request headers."""

    async def log_in(number: int) -> dict:
        body = {"email": f"user{number}@example.com", "password": "password123"}
        response = await client.post("/auth/login", json=body)
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['accessToken']}"}

    return log_in


@pytest.fixture(scope="session")
async def user1(login):
    return await login(1)


@pytest.fixture(scope="session")
async def user2(login):
    return await login(2)


@pytest.fixture
async def change_settings(client):
    """Changes the fakes' behaviour, and puts everything back after the test."""

    async def change(**settings):
        response = await client.post("/test/settings", json=settings)
        assert response.status_code == 200, response.text
        return response.json()

    original = await change()
    yield change
    await change(payment="ok", ai="ok", flash50EndsAt=original["flash50EndsAt"])


@pytest.fixture
async def new_departure():
    """Returns a function that adds a departure at AED 100, so tests never share seats."""

    async def create(seats=10, days_ahead=30) -> int:
        async with engine.begin() as connection:
            return await connection.scalar(
                text(
                    """INSERT INTO departures (package_id, start_date, seats_total, seats_available)
                       VALUES (2, :start_date, :seats, :seats) RETURNING id"""
                ),
                {"start_date": date.today() + timedelta(days=days_ahead), "seats": seats},
            )

    return create


@pytest.fixture(scope="session")
async def admin(client):
    body = {"email": "admin@example.com", "password": "password123"}
    token = (await client.post("/auth/login", json=body)).json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}
