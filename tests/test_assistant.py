"""The assistant, with a scripted AI in place of OpenAI. Free, and needs no key."""

import json

import httpx
import openai
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

from app import assistant


class ScriptedModel(GenericFakeChatModel):
    """Gives the prepared replies in order, and remembers what it was sent."""

    seen: list = []
    tools: list = []

    def bind_tools(self, tools, **kwargs):
        self.tools.extend(tools)
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, *args, **kwargs)


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": "call-1"}])


@pytest.fixture
def script(monkeypatch):
    def use(*replies):
        def play():
            for reply in replies:
                if isinstance(reply, Exception):
                    raise reply
                yield reply

        model = ScriptedModel(messages=play(), seen=[], tools=[])
        monkeypatch.setattr(assistant, "create_model", lambda: model)
        return model

    return use


async def ask(client, headers, message="Find me a trip"):
    return await client.post("/assistant", json={"message": message}, headers=headers)


def tool_reply(model) -> str:
    """What the tool sent back to the AI."""
    last = model.seen[-1][-1]
    assert isinstance(last, ToolMessage)
    return last.content


async def test_answers_from_our_own_packages(client, user1, script):
    model = script(call("find_packages", destination="korea", max_price=3000), AIMessage("Found!"))
    response = await ask(client, user1, "A trip to Korea under AED 3000")
    assert (response.status_code, response.json()) == (200, {"answer": "Found!"})
    found = json.loads(tool_reply(model))
    assert "Historical Korea" in [item["title"] for item in found["items"]]
    assert all(item["pricePerPerson"] <= 3000 for item in found["items"])
    assert len(found["items"]) <= 5
    assert "imageUrl" not in found["items"][0]


async def test_details_have_dates_and_seats(client, user1, script):
    model = script(call("get_package_details", package_id=1), AIMessage("Here it is"))
    assert (await ask(client, user1)).status_code == 200
    details = json.loads(tool_reply(model))
    assert details["title"] == "Historical Korea"
    assert details["departures"][0]["seatsLeft"] >= 0


@pytest.mark.parametrize(
    "bad_call, expected",
    [
        (call("find_packages", min_price=5000, max_price=100), "minPrice must not be more"),
        (call("find_packages", start_from="next week"), "Invalid search. start_from"),
        (call("find_packages", category="cheap"), "category"),
        (call("get_package_details", package_id=999999), "Package not found."),
        (call("get_package_details", package_id=10**12), "package_id"),
        (call("cancel_booking", id=1), "cancel_booking"),
    ],
)
async def test_ai_mistakes_are_sent_back_to_it(client, user1, script, bad_call, expected):
    model = script(bad_call, AIMessage("Sorry, nothing matches"))
    assert (await ask(client, user1)).status_code == 200
    assert expected in tool_reply(model)


async def test_ai_cannot_choose_the_customer(client, user1, script):
    model = script(AIMessage("Hello"))
    await ask(client, user1)
    assert {tool.name for tool in model.tools} == {"find_packages", "get_package_details"}
    for tool in model.tools:
        assert "runtime" not in tool.tool_call_schema.model_json_schema()["properties"]
        assert "customer" not in str(tool.tool_call_schema.model_json_schema())


async def test_needs_login_and_a_message(client, user1, script):
    model = script(AIMessage("Hello"))
    assert (await ask(client, {})).status_code == 401
    for message in ("", "   ", "x" * 1001):
        assert (await ask(client, user1, message)).status_code == 422
    assert model.seen == []


async def test_openai_failure_gets_503_and_hides_the_cause(client, user1, script, caplog):
    request = httpx.Request("POST", "https://api.openai.com")
    script(
        openai.AuthenticationError(
            "Incorrect API key: sk-secret", response=httpx.Response(401, request=request), body=None
        )
    )
    with caplog.at_level("INFO", logger="app.events"):
        response = await ask(client, user1)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "assistant_unavailable"
    fields = [r.fields for r in caplog.records if r.getMessage() == "assistant_failed"]
    assert (fields[0]["reason"], fields[0]["provider_status"]) == ("AuthenticationError", 401)
    assert "sk-secret" not in str([r.__dict__ for r in caplog.records])


async def test_endless_tool_calls_are_stopped(client, user1, script):
    model = script(*(call("find_packages") for _ in range(50)))
    assert (await ask(client, user1)).status_code == 503
    assert len(model.seen) <= assistant.MAX_STEPS


async def test_slow_ai_is_stopped(client, user1, script, monkeypatch):
    script(call("find_packages"), AIMessage("too late"))
    monkeypatch.setattr(assistant, "TOTAL_TIMEOUT_SECONDS", 0)
    assert (await ask(client, user1)).status_code == 503


async def test_without_a_key_only_the_assistant_is_off(client, user1, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert (await ask(client, user1)).status_code == 503
    assert (await client.get("/packages", headers=user1)).status_code == 200
