"""AI 模块测试（不调用真实 AI 接口，HTTP 全部替身）。"""
from __future__ import annotations

import json
import urllib.error



from erp.shared import ai_config, ai_protocol, ai_service


def test_request_headers_include_browser_user_agent():
    """AI 请求必须带 UA。

    回归：中转站常挂 Cloudflare，无 UA 的请求被拒（`error code: 1010`），
    表现为"测试连接失败但我明明配好了 Key"（实测于 deepseek 提供商）。
    """
    headers = ai_config.ai_request_headers("sk-abc")
    assert headers["Authorization"] == "Bearer sk-abc"
    assert headers["Content-Type"] == "application/json"
    assert "Mozilla/5.0" in headers["User-Agent"]
    assert len(headers["User-Agent"]) > 30


def test_test_provider_connection_uses_user_agent(monkeypatch):
    """测试连接要真的把 UA 发出去，并且能解析成功响应。"""
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            return json.dumps(
                {"model": "deepseek-v4.1-flash", "choices": [{"message": {"content": "ok"}}]}
            ).encode()

    def fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.headers)
        captured["url"] = request.full_url
        return FakeResponse()

    monkeypatch.setattr(ai_protocol, "_open", fake_urlopen)
    result = ai_config.test_provider_connection(
        "deepseek", api_key="sk-test", base_url="https://relay.example/v1", model="m1"
    )

    assert result["success"] is True
    assert result["model"] == "deepseek-v4.1-flash"
    # 关键断言：UA 必须随请求发出（这是 403/1010 的根因）
    assert any(k.lower() == "user-agent" and "Mozilla" in v for k, v in captured["headers"].items())
    assert captured["url"] == "https://relay.example/v1/chat/completions"


def test_cloudflare_1010_gets_readable_message(monkeypatch):
    """被 Cloudflare 拦时要给出可操作的提示，而不是只报 HTTP 403。"""

    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, **{"fp": None}  # type: ignore[arg-type]
        )

    class FakeErr(urllib.error.HTTPError):
        def read(self, size=-1):
            return b"error code: 1010\n"

    def raise_1010(request, timeout=None):
        raise FakeErr(request.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(ai_protocol, "_open", raise_1010)
    result = ai_config.test_provider_connection(
        "deepseek", api_key="sk-test", base_url="https://relay.example/v1", model="m1"
    )
    assert result["success"] is False
    assert "1010" in result["message"]
    assert "浏览器" in result["message"] or "拦截" in result["message"]


def test_missing_credentials_reported_without_http():
    """缺 Key / 缺 URL 时不该发请求。"""
    r1 = ai_config.test_provider_connection("nonexistent-provider-xyz", api_key="", base_url="", model="")
    assert r1["success"] is False
    assert "API Key" in r1["message"] or "未配置" in r1["message"]

    r2 = ai_config.test_provider_connection("p", api_key="sk-x", base_url="", model="")
    assert r2["success"] is False
    assert "Base URL" in r2["message"]


def test_ai_service_generate_sends_user_agent(monkeypatch):
    """AI 撰写链路同样要带 UA（同一个 header helper）。"""
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            return json.dumps({"choices": [{"message": {"content": "Термокружка"}}]}).encode()

    def fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.headers)
        return FakeResponse()

    monkeypatch.setattr(ai_protocol, "_open", fake_urlopen)
    # 让 get_ai_config 返回一份可用配置
    monkeypatch.setattr(
        ai_service,
        "get_ai_config",
        lambda *args, **kwargs: {"api_key": "sk-x", "base_url": "https://relay.example/v1", "model": "m1"},
    )

    out = ai_service.generate("translate", "保温杯", {"language": "ru"})
    assert out == "Термокружка"
    assert any(k.lower() == "user-agent" and "Mozilla" in v for k, v in captured["headers"].items())


def test_ai_module_api_endpoints(api_client):
    """接口层：列表 / 状态 / 测试连接的响应结构。"""
    models = api_client.get("/api/ai/models").json()
    assert "providers" in models and "active_provider" in models

    status = api_client.get("/api/ai/models/status").json()
    assert set(status) >= {"provider", "name", "model", "has_key", "base_url"}

    # 测试连接失败时返回 400，且 detail 里要带可读 message
    bad = api_client.post("/api/ai/models/test", json={"provider": "no-such-provider"})
    assert bad.status_code == 400
    detail = bad.json()["detail"]
    assert isinstance(detail, dict)
    assert detail.get("success") is False
    assert detail.get("message")
