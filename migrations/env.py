"""Alembic entry point: runs the scripts in versions/ against our database."""

import asyncio

from alembic import context

from app.db import engine


def run_migrations(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


asyncio.run(main())
