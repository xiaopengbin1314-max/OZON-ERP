"""Wire-format and model configuration regression tests with a local fake API."""
from __future__ import annotations

import io
import json
from urllib.error import HTTPError, URLError

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from erp.modules.ai.router import router
from erp.modules.content_optimizer.product_context import parse
from erp.shared import ai_config, ai_protocol, ai_service


# Same gateway error shape and protocol hint reported by the user.
MISMATCH = {"error": {"message": (
    "模型 gpt-6.2-sol 不支持 /v1/chat/completions 接口，请改用 /v1/responses（OpenAI Responses API）。"
    "Model gpt-6.2-sol does not support /v1/chat/completions, please use /v1/responses instead."
), "type": "new_api_error"}}
BASE = "https://relay.example/prefix/v1"
KEY = "fixture-secret-token"


def _responses(*texts):
    return {"status": "completed", "model": "gpt-6.2-sol", "output": [
        {"type": "reasoning", "summary": []},
        {"type": "message", "role": "assistant", "status": "completed", "content": [
            {"type": "output_text", "text": text} for text in texts
        ]},
    ]}


@pytest.fixture
def wire(monkeypatch):
    calls, results = [], []

    def fake_open(req, timeout):
        calls.append((req.full_url, json.loads(req.data), req.get_header("Authorization"), timeout))
        item = results.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple):
            status, body = item
            raise HTTPError(req.full_url, status, "upstream failure", {}, io.BytesIO(json.dumps(body, ensure_ascii=False).encode()))
        return io.BytesIO(json.dumps(item, ensure_ascii=False).encode())

    monkeypatch.setattr(ai_protocol, "_open", fake_open)
    return calls, results


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_config, "CONFIG_PATH", tmp_path / "ai_models.json")
    monkeypatch.setenv("GEEKOZON_SECRET_KEY", "isolated-model-protocol-test")
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _cfg(protocol="auto", base=BASE):
    return {"api_key": KEY, "base_url": base, "model": "gpt-6.2-sol", "api_protocol": protocol}


def test_reported_protocol_error_retries_optimizer_and_parses_attributes(monkeypatch, wire):
    monkeypatch.setattr(ai_service, "get_ai_config", lambda purpose: _cfg())
    calls, results = wire
    results.extend([(400, MISMATCH), _responses('{"attributes":', '{"4384":{"value":"скворечник"}}}')])
    out = ai_service.generate("product_optimization", '{"outputs":{"attributes":true}}')
    assert parse(out)["attributes"]["4384"]["value"] == "скворечник"
    assert [call[0] for call in calls] == [BASE + "/chat/completions", BASE + "/responses"]
    assert all(call[2] == f"Bearer {KEY}" for call in calls)
    assert calls[0][1]["max_tokens"] == calls[1][1]["max_output_tokens"] == 9000
    assert calls[1][1]["input"][1]["content"] == [{"type": "input_text", "text": '{"outputs":{"attributes":true}}'}]
    assert calls[1][1]["store"] is False
    assert not ({"messages", "temperature", "max_tokens"} & calls[1][1].keys())


@pytest.mark.parametrize("mode,base", [("responses", BASE), ("auto", BASE + "/responses/")])
def test_vision_uses_responses_with_image_parts(monkeypatch, wire, mode, base):
    slots = []

    def config(purpose):
        slots.append(purpose)
        return _cfg(mode, base)

    monkeypatch.setattr(ai_service, "get_ai_config", config)
    calls, results = wire
    results.append(_responses("{}"))
    pic = "https://cdn.example/public/photo.jpg"
    assert ai_service.generate("product_optimization", "data", {"purpose": "vision", "image_urls": [pic]}) == "{}"
    assert slots == ["vision"]
    assert [call[0] for call in calls] == [BASE + "/responses"]
    assert calls[0][1]["input"][1]["content"] == [
        {"type": "input_text", "text": "data"}, {"type": "input_image", "image_url": pic, "detail": "auto"},
    ]


def test_config_save_reload_and_test_use_same_protocol(client, wire):
    calls, results = wire
    given = {"api_key": KEY, "base_url": BASE + "/responses", "model": "gpt-6.2-sol"}
    response = client.put("/api/ai/models/relay", json=given)
    assert response.json()["config"]["providers"]["relay"]["api_protocol"] == "auto"
    snapshot = ai_config.CONFIG_PATH.read_bytes()
    assert client.put("/api/ai/models/relay", json={"api_protocol": "bogus"}).status_code == 400
    assert ai_config.CONFIG_PATH.read_bytes() == snapshot
    response = client.put("/api/ai/models/relay", json={"api_protocol": "responses"})
    assert response.json()["config"]["providers"]["relay"]["api_protocol"] == "responses"
    assert client.put("/api/ai/models/active", json={"provider": "relay", "purpose": "text"}).status_code == 200
    assert client.get("/api/ai/models").json()["providers"]["relay"]["api_protocol"] == "responses"
    assert client.get("/api/ai/models/status").json()["api_protocol"] == "responses"
    assert ai_config.get_ai_config()["api_key"] == KEY
    assert KEY not in ai_config.CONFIG_PATH.read_text(encoding="utf-8")
    results.extend([_responses("ok"), _responses("{}")])
    response = client.post("/api/ai/models/test", json={"provider": "relay"})
    assert response.status_code == 200
    assert response.json()["api_protocol"] == "responses"
    assert "Responses API" in response.json()["message"]
    assert ai_service.generate("product_optimization", "{}") == "{}"
    assert [call[0] for call in calls] == [BASE + "/responses"] * 2
    assert ai_config.normalize_catalog_base(BASE + "/responses") == BASE


@pytest.mark.parametrize("outcome", [(401, MISMATCH), (429, MISMATCH), (500, MISMATCH),
                                     (400, {"error": {"message": "invalid max_tokens"}}),
                                     (404, {"error": {"message": "model not found"}}), URLError("timeout")])
def test_unrelated_errors_do_not_switch(wire, outcome):
    calls, results = wire
    results.append(outcome)
    with pytest.raises(RuntimeError, match="AI API"):
        ai_protocol.complete(_cfg(), [{"role": "user", "content": "x"}], retries=0)
    assert [call[0] for call in calls] == [BASE + "/chat/completions"]


def test_explicit_chat_remains_chat_even_on_protocol_error(wire):
    calls, results = wire
    results.append((400, MISMATCH))
    with pytest.raises(RuntimeError, match="模型配置中切换协议"):
        ai_protocol.complete(_cfg("chat_completions"), [{"role": "user", "content": "x"}])
    assert [call[0] for call in calls] == [BASE + "/chat/completions"]


@pytest.mark.parametrize("invalid", [dict(_responses("{}"), status="incomplete"),
    {"status": "completed", "output": [{"type": "function_call", "name": "ignore"}]},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "x"}]}]},
])
def test_incomplete_or_non_text_responses_are_errors(wire, invalid):
    calls, results = wire
    results.append(invalid)
    with pytest.raises(RuntimeError):
        ai_protocol.complete(_cfg("responses"), [{"role": "user", "content": "x"}])
    assert [call[0] for call in calls] == [BASE + "/responses"]


def test_responses_json_mode_keeps_structured_output_for_category(wire, monkeypatch):
    from erp.modules.category import ai_matcher

    monkeypatch.setattr(ai_matcher, "get_ai_config", lambda: _cfg("responses"))
    calls, results = wire
    results.append(_responses('{"matched":true}'))
    assert json.loads(ai_matcher._call_ai_api([{"role": "user", "content": "Return JSON"}])) == {"matched": True}
    assert calls[0][1]["text"] == {"format": {"type": "json_object"}}
