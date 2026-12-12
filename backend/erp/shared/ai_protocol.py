"""OpenAI-compatible text and image-input transport (not image/video generation)."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .ai_config import ai_request_headers, normalize_catalog_base, normalize_text_protocol

_ENDPOINTS = {"chat_completions": "/chat/completions", "responses": "/responses"}
_MAX_BODY = 8 * 1024 * 1024
_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


@dataclass(frozen=True)
class TextResult:
    text: str
    model: str
    protocol: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(request: urllib.request.Request, timeout: float):
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _response_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for message in messages:
        content = message["content"]
        parts = [{"type": "input_text", "text": content}] if isinstance(content, str) else []
        if isinstance(content, list):
            for part in content:
                if part["type"] == "text":
                    parts.append({"type": "input_text", "text": part["text"]})
                elif part["type"] == "image_url":
                    image = part["image_url"]
                    parts.append({"type": "input_image", "image_url": image["url"], "detail": image.get("detail", "auto")})
                else:
                    raise RuntimeError("Responses API 收到不支持的输入类型")
        items.append({"role": message["role"], "content": parts})
    return items


def _payload(protocol: str, model: str, messages: list[dict[str, Any]],
             max_tokens: int, temperature: float, json_object: bool) -> dict[str, Any]:
    if protocol == "responses":
        payload: dict[str, Any] = {"model": model, "input": _response_input(messages),
                                   "max_output_tokens": max(16, max_tokens), "store": False}
        if json_object:
            payload["text"] = {"format": {"type": "json_object"}}
        return payload  # Reasoning models may not accept temperature.
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if json_object:
        payload["response_format"] = {"type": "json_object"}
    return payload


def _chat_text(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return content.strip() if isinstance(content, str) else ""


def _responses_text(data: dict[str, Any]) -> str:
    status = data.get("status")
    if status not in (None, "completed"):
        if status == "incomplete":
            raise RuntimeError("Responses API 输出未完成，未采用部分结果")
        raise RuntimeError("Responses API 未返回已完成的结果")
    parts: list[str] = []
    output = data.get("output")
    has_message = False
    for item in output if isinstance(output, list) else []:
        if not isinstance(item, dict) or item.get("type") != "message" or item.get("role", "assistant") != "assistant":
            continue
        has_message = True
        if item.get("status") not in (None, "completed"):
            raise RuntimeError("Responses API 输出未完成，未采用部分结果")
        content = item.get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "refusal":
                raise RuntimeError("Responses API 未返回可用文本（模型返回拒答）")
            if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                parts.append(part["text"])
    if not has_message and isinstance(data.get("output_text"), str):
        return data["output_text"].strip()
    return "".join(parts).strip()


def _requests_responses(status: int, body: str) -> bool:
    # Retry only when the gateway explicitly tells us to use Responses instead.
    # A generic 400/404, rate limit, auth error or ambiguous transport failure is not a route signal.
    return status in (400, 404, 405, 422, 501) and bool(re.search(
        r"(?:\b(?:please\s+)?use\s+(?:the\s+)?|\bonly\s+supports?\s+(?:the\s+)?|"
        r"\bswitch\s+to\s+|\brequires?\s+(?:the\s+)?|(?:请改用|请使用|请切换到|仅支持|只支持|必须使用)\s*)"
        r"(?:`|\"|')?(?:/(?:v\d+/)?responses\b|openai\s+responses\s+api\b|responses\s+api\b)", body, re.I,
    ))


def complete(config: dict[str, Any], messages: list[dict[str, Any]], *, max_tokens: int = 2000,
             temperature: float = 0.7, timeout: float = 30, json_object: bool = False,
             retries: int = 2) -> TextResult:
    """Call an OpenAI-compatible endpoint, retrying transient gateway/timeout failures.

    中转站常见 524/502/503/504 与偶发连接超时：这类错误重试一次往往就能过，
    直接判失败会让整个商品的优化白跑（批量勾选时尤其明显）。
    """
    api_key, base, model = (config.get(field) for field in ("api_key", "base_url", "model"))
    if not api_key:
        raise RuntimeError("AI API Key 未配置")
    if not base or not model:
        raise RuntimeError("AI base_url 或 model 未配置")
    try:
        base_url = normalize_catalog_base(base)
        configured = normalize_text_protocol(config.get("api_protocol", "auto"))
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    path_hint = base.strip().rstrip("/")
    protocol = configured if configured != "auto" else "responses" if path_hint.endswith("/responses") else "chat_completions"
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        endpoint = _ENDPOINTS[protocol]
        request = urllib.request.Request(
            base_url + endpoint, method="POST", headers=ai_request_headers(api_key),
            data=json.dumps(_payload(protocol, model, messages, max_tokens, temperature, json_object)).encode("utf-8"),
        )
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("请求超时")
            with _open(request, remaining) as response:
                raw = response.read(_MAX_BODY + 1)
            if len(raw) > _MAX_BODY:
                raise RuntimeError("AI API 响应体过大")
            data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            with exc:
                body = exc.read(8192).decode("utf-8", errors="replace")
            if configured == "auto" and protocol == "chat_completions" and _requests_responses(exc.code, body):
                protocol = "responses"
                continue
            if exc.code == 403 and "1010" in body:
                raise RuntimeError("AI API HTTP 403: 被中转站/网关的安全策略拦截（Cloudflare error 1010）。请检查网关是否允许服务端调用") from exc
            if 300 <= exc.code < 400:
                raise RuntimeError(f"AI API HTTP {exc.code} ({endpoint}): 请填写最终 API 地址，未跟随重定向") from exc
            if configured == "chat_completions" and _requests_responses(exc.code, body):
                raise RuntimeError(f"AI API HTTP {exc.code} ({endpoint}): 网关要求使用 Responses API，请在模型配置中切换协议") from exc
            if exc.code in _RETRY_STATUS and attempt < retries:
                attempt += 1
                time.sleep(min(2.0 * attempt, 8.0))
                deadline = time.monotonic() + timeout
                continue
            detail = (body or str(exc.reason)).replace(api_key, "[REDACTED]")[:300]
            raise RuntimeError(f"AI API HTTP {exc.code} ({endpoint}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < retries:
                attempt += 1
                time.sleep(min(2.0 * attempt, 8.0))
                deadline = time.monotonic() + timeout
                continue
            raise RuntimeError(f"AI API 连接失败 ({endpoint}): {getattr(exc, 'reason', exc)}") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"AI API 返回的不是有效 JSON ({endpoint})") from exc
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError(f"AI API 未返回有效结果 ({endpoint})")
        text = _responses_text(data) if protocol == "responses" else _chat_text(data)
        if not text:
            raise RuntimeError(f"AI 未返回有效内容 ({endpoint})")
        actual_model = data.get("model")
        return TextResult(text, actual_model if isinstance(actual_model, str) and actual_model else model, protocol)