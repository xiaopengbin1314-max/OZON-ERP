"""Missing gallery, video and rich-content work; generated assets are not write receipts."""
from __future__ import annotations

import hashlib
import io
import json
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from ...capabilities.contracts import CapabilityError
from ...capabilities.image_generation.port import image_generation_port
from ...capabilities.image_process.port import image_process_port
from ..media import images as storage
from ..media.models import WatermarkTemplate

IMAGE_TARGET = 8
MEDIA_FLAGS = ("optimizeImages", "completeImageSet", "generateVideo", "optimizeRichContent")
READBACK_STATES = {"submitted", "pending_readback", "count_observed"}


def gallery_urls(*rows: dict[str, Any]) -> list[str]:
    """Count main and gallery images, not color swatches, video or rich content."""
    urls: list[str] = []
    for key in ("primary_image", "images"):
        for row in rows:
            entries = row.get(key) or []
            for item in (entries if isinstance(entries, list) else [entries]):
                url = (item.get("url") or item.get("file_name") or item.get("src")) if isinstance(item, dict) else item
                if isinstance(url, str) and storage.is_public_media_url(url) and url not in urls:
                    urls.append(url)
    return urls


def image_status(flags: dict[str, Any], count: int) -> dict[str, Any]:
    plan: dict[str, Any] = {"status": "skipped", "beforeCount": count, "targetCount": IMAGE_TARGET,
                            "generatedCount": 0, "submittedCount": 0, "verifiedCount": 0}
    if count >= IMAGE_TARGET:
        plan["message"] = f"已有 {count} 张，保留原图。"
    elif not count:
        plan["message"] = "缺少商品原图，跳过补图。"
    elif count < 4 and not flags.get("completeImageSet"):
        plan["message"] = f"仅 {count} 张原图；普通补图需要至少 4 张，未启用 AI 套图。"
    elif count >= 4 and not flags.get("optimizeImages"):
        plan["message"] = f"已有 {count} 张原图；AI 套图仅用于 1–3 张。"
    else:
        plan.update(status="planned", mode="ai_set" if count < 4 else "retouch")
    return plan


def template_options(session: Session, template_id: int) -> tuple[dict[str, Any], str]:
    if not template_id:
        return {"enableZoom": True, "zoomScale": 1.08}, "系统默认模板"
    row = session.get(WatermarkTemplate, template_id)
    if row is None:
        raise ValueError("选中的水印模板不存在，请重新选择。")
    return dict(row.config or {}), row.name


def _template_assets(opts: dict[str, Any]) -> dict[str, bytes]:
    result = {}
    for name, needed, url in (
        ("border_asset", opts.get("enableBorder"), opts.get("customBorderUrl")),
        ("logo_asset", opts.get("enableWatermark") and opts.get("watermarkType") == "image",
         opts.get("imageWatermarkUrl") or (opts.get("watermarkOptions") or {}).get("imageWatermarkUrl")),
    ):
        if needed and url:
            raw = storage.fetch_image_bytes(url)
            if not raw:
                raise ValueError("改图模板的边框或水印素材不可读。")
            result[name] = raw
    return result


def _fingerprint(raw: bytes) -> bytes:
    """Reject exact visual duplicates even if metadata/encoding differs."""
    with Image.open(io.BytesIO(raw)) as img:
        if img.width * img.height > 25_000_000 or getattr(img, "is_animated", False):
            raise ValueError("不支持超大或动画参考图")
        frame = ImageOps.exif_transpose(img).convert("RGB")
        return hashlib.sha256(frame.resize((64, 64)).tobytes()).digest()


def prepare_images(session: Session, plan: dict[str, Any], originals: list[str], *, template_id: int = 0) -> list[str]:
    if plan.get("status") != "planned":
        return []
    if not storage.has_public_hosting():
        plan.update(status="failed", message="图片未生成：缺少公网素材托管配置。")
        return []
    gap = IMAGE_TARGET - len(originals)
    urls: list[str] = []
    seen: set[bytes] = set()
    first_error = ""

    def publish(raw: bytes) -> None:
        marker = _fingerprint(raw)
        if marker in seen:
            return
        url = storage.save_image(raw, "jpg")
        if not storage.is_public_media_url(url):
            raise ValueError("上传未返回公网直链")
        if url not in originals and url not in urls:
            urls.append(url)
            seen.add(marker)

    normal = {"minimumRenderLongSide": 1000, "outputFormat": "jpeg"}
    retouch = plan.get("mode") == "retouch"
    opts: dict[str, Any] = {}
    extras: dict[str, bytes] = {}
    if template_id:
        opts, plan["template"] = template_options(session, template_id)
        extras = _template_assets(opts)
    sources: list[bytes] = []
    for url in originals:
        try:
            raw = storage.fetch_image_bytes(url)
            if raw and (marker := _fingerprint(raw)) not in seen:
                seen.add(marker)
                sources.append(raw)
        except (ValueError, OSError, Image.DecompressionBombError):
            continue
    try:
        if not sources:
            raise ValueError("没有可读取的同款原图。")
        if retouch:
            for raw in sources:
                if len(urls) >= gap:
                    break
                try:
                    publish(image_process_port.process(raw, {**opts, **normal}, **extras))
                except (CapabilityError, ValueError, OSError, Image.DecompressionBombError) as exc:
                    first_error = first_error or str(exc)
        else:
            # Cap the requested number at the actual gap and never retry failed paid calls.
            for index, count in enumerate((min(4, gap), max(0, gap - 4))):
                if not count:
                    continue
                style = ("neutral studio background and comfortable framing" if index == 0
                         else "another plain neutral background and slightly different framing")
                prompt = ("Create a supplemental marketplace photograph editing only the background and framing. "
                          "Use the reference's exact item, visible orientation, construction, colour, markings, "
                          "quantity and accessories. Do not invent another perspective, text, logos, "
                          f"measurements, props or included items. Use {style}.")
                result = image_generation_port.generate(session, prompt, count=count, size="1024x1024",
                                                        reference_image=sources[index % len(sources)])
                plan["model"] = result["model"]
                for asset in (result.get("assets") or [])[:count]:
                    try:
                        raw = storage.fetch_image_bytes(asset.get("url") or "")
                        if raw:
                            publish(image_process_port.process(raw, {**opts, **normal}, **extras))
                    except (CapabilityError, ValueError, OSError, Image.DecompressionBombError) as exc:
                        first_error = first_error or str(exc)
    except (CapabilityError, ValueError, OSError) as exc:
        first_error = first_error or str(exc)
    plan.update(status="generated" if urls else "failed", generatedCount=len(urls))
    if len(urls) < gap:
        plan["message"] = f"目标补 {gap} 张，已生成并托管 {len(urls)} 张；原图保留。"
        if first_error:
            plan["message"] += " " + first_error[:230]
    return urls


def complex_fields(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [field for row in snapshot.get("complex_attributes") or [] if isinstance(row, dict)
            for field in (row["attributes"] if isinstance(row.get("attributes"), list) else [row])
            if isinstance(field, dict)]


def video_urls(rows: list[dict[str, Any]], field_id: int) -> set[str]:
    return {value["value"] for row in rows if str(row.get("id")) == str(field_id)
            for value in row.get("values") or [] if isinstance(value, dict)
            and isinstance(value.get("value"), str) and storage.is_public_media_url(value["value"])}


def rich_digest(value: Any) -> str:
    if not isinstance(value, (str, dict)) or not value or len(value) > 250_000:
        return ""
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return hashlib.sha256(json.dumps(parsed, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    except (ValueError, TypeError, RecursionError):
        return ""


def observe(state: dict[str, Any], info: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """Ozon may copy uploaded images to another CDN; report count separately from exact URL matching."""
    for key, item in state.items():
        if item.get("status") not in READBACK_STATES:
            continue
        plain = snapshot.get("attributes") or []
        if key == "images":
            current = gallery_urls(snapshot, info)
            expected = item.get("submittedUrls") or []
            matches = sum(url in current for url in expected)
            item.update(afterCount=len(current), verifiedCount=matches)
            if expected and matches == len(expected):
                item.update(status="verified", message=f"Ozon 已回读确认新增 {matches} 张图片。")
                continue
            if expected and len(current) >= item["beforeSubmitCount"] + len(expected):
                item.update(status="count_observed", message="线上图片张数已增加；Ozon 直链可能已转存，未逐张匹配。"); continue
        elif key == "video":
            fields = plain + complex_fields(snapshot)
            placements = [field for field in (21841, 21845)
                          if item.get("submittedUrl") in video_urls(fields, field)]
            item["verifiedPlacements"] = placements
            if 21841 in placements:
                item.update(status="verified", message="Ozon 已回读确认本次商品视频。")
                continue
        elif key == "richContent" and any(rich_digest(value.get("value")) == item.get("digest")
              for row in plain if str(row.get("id")) == "11254" for value in row.get("values") or [] if isinstance(value, dict)):
            item.update(status="verified", message="Ozon 已回读本次富内容。"); continue
        item.update(status="pending_readback", message="已提交，当前回读还未匹配本次素材；可稍后刷新。")
