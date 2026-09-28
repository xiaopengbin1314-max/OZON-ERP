"""AI 图片生成。

自旧 backend/routes/gallery_routes.py 的 /api/ai/images/generate 平移：
调用 OpenAI 兼容的 /images/generations 接口生成图片，落盘并登记进图库，
生成的图片可直接在我的图库中查看/复用。
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Any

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


def generate_images(
    session: Session, prompt: str, size: str = "1024x1024", count: int = 1, model: str = ""
) -> tuple[list[dict[str, Any]], str]:
    """调用图片模型生成并入库，返回 (图库素材列表, 使用的模型名)。"""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise AIImageError("请输入图片描述")

    config = ai_config.get_ai_config()
    api_key = config.get("api_key")
    base_url = (config.get("base_url") or "").rstrip("/")
    if not api_key or not base_url:
        raise AIImageError("请先在模型管理配置支持图片生成的 API")

    count = min(max(int(count or 1), 1), 4)
    size = size if size in ALLOWED_SIZES else "1024x1024"
    model = str(model or "").strip() or DEFAULT_MODEL

    payload = {"model": model, "prompt": prompt, "n": count, "size": size}
    request = urllib.request.Request(
        f"{base_url}/images/generations",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=_GENERATE_TIMEOUT) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise AIImageError(f"图片模型调用失败 HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AIImageError(f"图片模型连接失败: {exc.reason}") from exc

    assets: list[dict[str, Any]] = []
    for index, item in enumerate(result.get("data") or []):
        try:
            image_data = _read_image_bytes(item)
            if not image_data:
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
