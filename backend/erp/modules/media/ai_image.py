"""AI 图片生成。

自旧 backend/routes/gallery_routes.py 的 /api/ai/images/generate 平移：
调用 OpenAI 兼容的 /images/generations 接口生成图片，落盘并登记进图库，
生成的图片可直接在我的图库中查看/复用。
"""
from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.request
from uuid import uuid4
from typing import Any

from PIL import Image
from sqlalchemy.orm import Session

from ...core import config as core_config
from ...shared import ai_config
from . import service

ALLOWED_SIZES = {"1024x1024", "1536x1024", "1024x1536"}
DEFAULT_MODEL = "gpt-image-1"
_GENERATE_TIMEOUT = 180
_DOWNLOAD_TIMEOUT = 60


class AIImageError(ValueError):
    """AI 生图失败（未配置 / 上游报错 / 无可保存结果）。"""


def _read_image_bytes(item: dict[str, Any]) -> bytes | None:
    """从模型返回项取出图片二进制（支持 b64_json 与 url 两种形式）。"""
    if item.get("b64_json"):
        try:
            return base64.b64decode(item["b64_json"])
        except (ValueError, TypeError):
            return None
    if item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=_DOWNLOAD_TIMEOUT) as response:
            return response.read(core_config.MAX_IMAGE_SIZE + 1)
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _reference_payload(fields: dict[str, Any], image_bytes: bytes) -> tuple[bytes, str]:
    """Use the actual same-SKU photo, not a prompt-only generation fallback."""
    if not image_bytes or len(image_bytes) > core_config.MAX_IMAGE_SIZE:
        raise AIImageError("参考图为空或超过大小上限")
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            fmt = {"PNG": "png", "JPEG": "jpeg", "WEBP": "webp"}.get(image.format or "")
            if not fmt or image.width * image.height > 25_000_000:
                raise AIImageError("参考图格式或尺寸不受支持")
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise AIImageError("参考图无法解码") from exc
    boundary = uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8")
             for key, value in fields.items()]
    parts.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="reference.{fmt}"\r\n'
                  f'Content-Type: image/{fmt}\r\n\r\n'.encode("utf-8"), image_bytes, f'\r\n--{boundary}--\r\n'.encode()))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def generate_images(
    session: Session, prompt: str, size: str = "1024x1024", count: int = 1, model: str = "",
    *, reference_image: bytes | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """调用图片模型生成并入库，返回 (图库素材列表, 使用的模型名)。"""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise AIImageError("请输入图片描述")

    config = ai_config.get_ai_config("image")
    api_key = config.get("api_key")
    base_url = (config.get("base_url") or "").rstrip("/")
    if not api_key or not base_url:
        raise AIImageError("请先在模型管理配置支持图片生成的 API")

    count = min(max(int(count or 1), 1), 4)
    size = size if size in ALLOWED_SIZES else "1024x1024"
    model = str(model or config.get("model") or DEFAULT_MODEL).strip()
    payload = {"model": model, "prompt": prompt, "n": count, "size": size}
    if reference_image is not None:
        wire, content_type = _reference_payload(payload, reference_image)
        route = "edits"
        opener = urllib.request.build_opener(_NoRedirect()).open
    else:
        wire, content_type = json.dumps(payload).encode("utf-8"), "application/json"
        route = "generations"
        opener = urllib.request.urlopen
    request = urllib.request.Request(
        f"{base_url}/images/{route}", data=wire,
        headers={"Content-Type": content_type, "Authorization": f"Bearer {api_key}"},
    )
    try:
        with opener(request, timeout=_GENERATE_TIMEOUT) as response:
            limit = (core_config.MAX_IMAGE_SIZE * 2) * count + 65536
            body = response.read(limit + 1)
            if len(body) > limit:
                raise AIImageError("图片模型响应超过大小上限")
            result = json.loads(body)
    except urllib.error.HTTPError as exc:
        if reference_image is not None:
            raise AIImageError(f"参考图生成失败 HTTP {exc.code}；请核对图片用途模型的 /images/edits 支持。") from exc
        detail = exc.read(500).decode("utf-8", errors="replace")
        raise AIImageError(f"图片模型调用失败 HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AIImageError("图片模型连接失败或超时") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AIImageError("图片模型未返回有效 JSON") from exc
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise AIImageError("图片模型未返回图片列表")

    assets: list[dict[str, Any]] = []
    for index, item in enumerate(rows[:count]):
        try:
            image_data = _read_image_bytes(item)
            if not image_data or len(image_data) > core_config.MAX_IMAGE_SIZE:
                continue
            asset = service.save_upload(
                session,
                image_data,
                f"ai-{index + 1}.png",
                source="ai",
                prompt=prompt,
                tags=["AI生成"],
            )
            asset.title = f"AI 生成 {index + 1}"
            session.flush()
            assets.append(service.asset_dict(asset))
        except service.MediaError as exc:
            print(f"[AI图片] 保存第 {index + 1} 张失败: {exc}")
        except Exception as exc:  # noqa: BLE001 - 单张失败不影响其余
            print(f"[AI图片] 保存第 {index + 1} 张失败: {exc}")

    if not assets:
        raise AIImageError("模型未返回可保存的图片")
    return assets, model
