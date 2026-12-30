"""Building blocks shared by the request and reply models."""

from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import Path
from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic.alias_generators import to_camel

# PostgreSQL text cannot hold the NUL character, so refuse it as invalid input.
SafeText = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\x00]*$")]

MAX_INTEGER = 2_147_483_647  # the largest value of a PostgreSQL integer column
PackageId = Annotated[int, Path(ge=1, le=MAX_INTEGER)]


class ApiModel(BaseModel):
    """Python code uses snake_case; the JSON uses camelCase."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ListReply(ApiModel):
    """The two counts that every list reply has."""

    count: int  # records in this reply
    total_count: int  # all matching records, on every page together


class Provider(ApiModel):
    name: str
    avatar_url: str
    rating: float
    verified: bool


class PackageCard(ApiModel):
    """A package as shown in lists and on Home."""

    id: int
    title: str
    city: str
    country: str
    country_code: str
    image_url: str
    days: int
    nights: int
    event_date: date | None
    price_per_person: float
    currency: str = "AED"
    provider: Provider


def uae_today() -> date:
    return datetime.now(timezone(timedelta(hours=4))).date()


def fils_to_aed(fils: int) -> float:
    """For replies only. All calculations use whole fils."""
    return fils / 100
