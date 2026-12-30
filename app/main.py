import os

from fastapi import FastAPI

from app import (
    assistant,
    auth,
    bookings,
    favourites,
    health,
    home,
    lookups,
    metrics,
    package_admin,
    packages,
    test_mode,
    trip_plans,
)
from app.errors import register_error_handlers
from app.request_log import RequestLogMiddleware


def create_app(test_mode_on: bool) -> FastAPI:
    application = FastAPI(title="Travel backend")
    application.add_middleware(RequestLogMiddleware)
    register_error_handlers(application)
    for module in (
        auth,
        home,
        packages,
        package_admin,
        lookups,
        favourites,
        bookings,
        trip_plans,
        assistant,
        metrics,
        health,
    ):
        application.include_router(module.router)
    if test_mode_on:
        application.include_router(test_mode.router)
    return application


app = create_app(test_mode_on=os.environ.get("TEST_MODE") == "true")
