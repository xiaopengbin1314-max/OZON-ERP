"""OpenAI-compatible model discovery. Listing never invokes a model."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ...shared import ai_config

_MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class CatalogError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(message)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a model key to a redirected URL.


def _fetch(base_url: str, api_key: str) -> bytes:
    request = urllib.request.Request(base_url + '/models', method='GET', headers=ai_config.ai_request_headers(api_key))
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(request, timeout=10) as response:
        return response.read(_MAX_RESPONSE_BYTES + 1)


def _upstream_error(status: int) -> CatalogError:
    if status in (401, 403):
        return CatalogError(502, f'API Key 验证失败或无模型列表权限（上游 HTTP {status}）。')
    if status in (404, 405):
        return CatalogError(502, f'该地址未开放 GET /models（上游 HTTP {status}）。请检查 Base URL，或手动添加模型。')
    if 300 <= status < 400:
        return CatalogError(502, f'模型接口返回重定向（上游 HTTP {status}），请填写最终的 Base URL。')
    if status == 429:
        return CatalogError(502, '模型列表请求被限流（上游 HTTP 429），请稍后重试。')
    return CatalogError(502, f'模型服务请求失败（上游 HTTP {status}）。')


def discover(base_url: str, api_key: str) -> tuple[str, list[dict[str, str]]]:
    original = base_url.strip().rstrip('/')
    base_url = ai_config.normalize_catalog_base(base_url)
    api_key = ai_config.validate_catalog_key(api_key)
    candidates = [base_url]
    # A bare origin may serve /models or /v1/models. Only try the same origin,
    # and only after a route-not-found response; explicit paths are not guessed.
    if not urlsplit(original).path:
        candidates.append(base_url + '/v1')
    for index, candidate in enumerate(candidates):
        try:
            raw = _fetch(candidate, api_key)
            base_url = candidate
            break
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if status in (404, 405) and index + 1 < len(candidates):
                continue
            raise _upstream_error(status) from None
        except TimeoutError:
            raise CatalogError(504, '获取模型列表超时，请检查端点后重试。') from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise CatalogError(504, '获取模型列表超时，请检查端点后重试。') from None
            raise CatalogError(502, '连接模型端点失败，请检查服务地址、端口和证书。') from None
        except (OSError, http.client.HTTPException, ValueError):
            raise CatalogError(502, '连接模型端点失败，请检查服务地址、端口和证书。') from None
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise CatalogError(502, '模型列表响应超过 4 MB，请使用范围更小的端点或手动添加。')
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise CatalogError(502, '端点未返回 JSON 模型列表，请检查 Base URL。') from None
    rows = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise CatalogError(502, '端点未返回 OpenAI 兼容的模型列表（缺少 data 数组）。')
    models: dict[str, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            model_id = ai_config.validate_catalog_model_id(row.get('id'))
        except ValueError:
            continue
        # Do not allow an upstream error/echo padded as a model to reflect the key.
        if model_id == api_key or (len(api_key) >= 8 and api_key in model_id):
            continue
        owner = row.get('owned_by')
        if not isinstance(owner, str) or not owner.isprintable() or owner == api_key or (len(api_key) >= 8 and api_key in owner):
            owner = ''
        models.setdefault(model_id, {'id': model_id, 'owned_by': owner.strip()[:120]})
    if rows and not models:
        raise CatalogError(502, '端点返回了目录，但没有有效的模型 ID。')
    if len(models) > 20_000:
        raise CatalogError(502, '模型目录超过 20,000 项，请使用范围更小的端点。')
    return base_url, sorted(models.values(), key=lambda row: (row['id'].casefold(), row['id']))
