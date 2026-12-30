"""Travel assistant: an AI agent that answers questions using our own package search.

The AI only chooses which of the tools below to run, and writes the answer. The tools can
read packages and nothing else, so it cannot book, pay or see any customer's data.
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter
from langchain.agents import create_agent
from langchain.tools import ToolRuntime, tool
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from openai import OpenAIError
from pydantic import Field, ValidationError

from app.auth import CustomerId
from app.errors import ApiError
from app.logs import log_event
from app.packages import PackageSearch, get_package, search_packages
from app.schemas import ApiModel, SafeText, uae_today

CALL_TIMEOUT_SECONDS = 20  # one call to OpenAI
TOTAL_TIMEOUT_SECONDS = 45  # the whole answer, with every call and tool
MAX_STEPS = 12  # each AI call or round of tools is one step, so it cannot loop forever
MAX_ANSWER_TOKENS = 2000

INSTRUCTIONS = """You are the travel assistant of MVP Travel. Today is {today}.
Help customers find a travel package. Follow these rules:
- Only mention packages, prices, dates and seats that a tool returned. Never invent any.
- If nothing matches, say so, then suggest changing one of the filters.
- Prices are in AED for each person.
- You cannot book, pay or see bookings. To book, the customer opens the package's page.
- If asked about anything other than travel, say politely that you only help with travel.
- Answer briefly in plain text, in the customer's language. Give each package's title and id."""

# Fields that only a screen needs. Leaving them out makes each AI call cheaper.
SCREEN_ONLY = {"image_url": True, "country_code": True, "provider": {"avatar_url": True}}

router = APIRouter(tags=["assistant"])


class Question(ApiModel):
    message: Annotated[SafeText, Field(min_length=1, max_length=1000)] = Field(
        examples=["Find me a family trip under AED 3000"]
    )


class Answer(ApiModel):
    answer: str


@dataclass(frozen=True)
class Context:
    """Given to the tools by our code. The AI never sees it and cannot change it."""

    customer_id: int


@tool
async def find_packages(
    runtime: ToolRuntime[Context],
    destination: str = "",
    category: Literal["relaxation", "adventure", "romantic", "luxury", "cultural", "family"]
    | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    min_days: int | None = None,
    max_days: int | None = None,
    start_from: str | None = None,
    start_to: str | None = None,
    travellers: int | None = None,
    sort: Literal["default", "priceLow", "priceHigh", "rating", "shortest", "longest"] = "default",
) -> str:
    """Search travel packages. Every filter is optional. Returns up to 5 packages, and
    totalCount for how many match.

    Args:
        destination: Part of one city or country name, in English.
        min_price: AED per person.
        max_price: AED per person.
        start_from: The trip starts on or after this date, as YYYY-MM-DD.
        start_to: The trip starts on or before this date, as YYYY-MM-DD.
        travellers: Only packages with a date that has this many seats left.
    """
    try:
        search = PackageSearch(
            destination=destination,
            category=category,
            min_price=min_price,
            max_price=max_price,
            min_days=min_days,
            max_days=max_days,
            start_from=start_from,
            start_to=start_to,
            travellers=travellers,
            sort=sort,
            limit=5,
        )
    except ValidationError as error:
        # Tell the AI what was wrong, so that it can correct the search.
        problem = error.errors()[0]
        return f"Invalid search. {'.'.join(map(str, problem['loc']))}: {problem['msg']}"
    page = await search_packages(runtime.context.customer_id, search)
    return page.model_dump_json(
        by_alias=True, exclude={"next_cursor": True, "items": {"__all__": SCREEN_ONLY}}
    )


@tool
async def get_package_details(
    runtime: ToolRuntime[Context], package_id: Annotated[int, Field(ge=1, le=2_147_483_647)]
) -> str:
    """Get one package's program, hotels, flights, meals, terms, and its dates with seats left."""
    try:
        package = await get_package(package_id, runtime.context.customer_id)
    except ApiError as error:
        return error.message
    return package.model_dump_json(
        by_alias=True, exclude={**SCREEN_ONLY, "images": True, "is_favourite": True}
    )


def create_model():
    if not os.environ.get("OPENAI_API_KEY") or not os.environ.get("OPENAI_MODEL"):
        log_event("assistant_not_configured", logging.WARNING)
        raise unavailable()
    return ChatOpenAI(
        model=os.environ["OPENAI_MODEL"],
        timeout=CALL_TIMEOUT_SECONDS,
        max_retries=1,
        max_tokens=MAX_ANSWER_TOKENS,
    )


def unavailable() -> ApiError:
    return ApiError(
        503, "assistant_unavailable", "The assistant is not available right now. Try again later."
    )


@router.post("/assistant")
async def ask_assistant(body: Question, customer_id: CustomerId) -> Answer:
    """Ask for a trip in your own words. The AI searches our packages and answers.

    Each question stands alone: earlier ones are not remembered."""
    agent = create_agent(
        model=create_model(),
        tools=[find_packages, get_package_details],
        system_prompt=INSTRUCTIONS.format(today=uae_today()),
        context_schema=Context,
    )
    started = time.perf_counter()
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_SECONDS):
            result = await agent.ainvoke(
                {"messages": [{"role": "user", "content": body.message}]},
                context=Context(customer_id=customer_id),
                config={"recursion_limit": MAX_STEPS},
            )
    except (OpenAIError, GraphRecursionError, TimeoutError) as error:
        # Only the kind of error: OpenAI's own text can contain part of the key.
        log_event(
            "assistant_failed",
            logging.WARNING,
            reason=type(error).__name__,
            provider_status=getattr(error, "status_code", None),
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        raise unavailable() from None

    messages = result["messages"]
    usage = [getattr(message, "usage_metadata", None) or {} for message in messages]
    # The question and the answer are not logged, because they can hold private details.
    log_event(
        "assistant_answered",
        tools=[call["name"] for m in messages for call in getattr(m, "tool_calls", [])],
        input_tokens=sum(u.get("input_tokens", 0) for u in usage),
        output_tokens=sum(u.get("output_tokens", 0) for u in usage),
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    answer = messages[-1].text
    if not answer.strip():
        raise unavailable()
    return Answer(answer=answer)
