import json

import httpx
import pytest

from app.main import create_app

TRIP = {"reference": "fake-test", "destinations": ["Rome", "Venice"], "days": 3}


def read_plan(reply):
    content = reply.json()["text"]
    return json.loads(content[content.index("{") : content.rindex("}") + 1])


async def ask_ai():
    async with httpx.AsyncClient(timeout=10) as http_client:
        return await http_client.post("http://127.0.0.1:9000/ai/plans", json=TRIP)


async def test_ai_ok_returns_text_containing_a_valid_plan(client):
    reply = await ask_ai()
    assert [day["day"] for day in read_plan(reply)["days"]] == [1, 2, 3]
    calls = (await client.get("/test/calls")).json()["aiCalls"]
    assert calls[-1]["tripPlanId"] == "fake-test"


async def test_ai_error_and_malformed(client, change_settings):
    await change_settings(ai="error")
    assert (await ask_ai()).status_code == 500

    await change_settings(ai="malformed")
    not_json, missing_fields, wrong_day_count = [await ask_ai() for _ in range(3)]
    with pytest.raises(ValueError):
        read_plan(not_json)
    assert "activities" not in read_plan(missing_fields)["days"][0]
    assert len(read_plan(wrong_day_count)["days"]) == 4


async def test_unknown_setting_gets_422(client):
    for body in ({"payment": "nope"}, {"paymnt": "ok"}):
        assert (await client.post("/test/settings", json=body)).status_code == 422


async def test_test_endpoints_do_not_exist_when_test_mode_is_off():
    transport = httpx.ASGITransport(app=create_app(test_mode_on=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        assert (await http_client.post("/test/settings", json={})).status_code == 404
        assert (await http_client.get("/test/calls")).status_code == 404
