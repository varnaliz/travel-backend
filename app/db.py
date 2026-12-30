"""Database connection pool, shared by the whole process."""

import os

from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine(
    os.environ["DATABASE_URL"],
    pool_size=10,  # per API process; PostgreSQL allows 100 connections in total
    max_overflow=5,
    pool_pre_ping=True,  # replace connections that died, e.g. after a database restart
    hide_parameters=True,  # keep customers' data out of error messages and logs
    connect_args={"timeout": 3},  # seconds to wait for a new connection
)
