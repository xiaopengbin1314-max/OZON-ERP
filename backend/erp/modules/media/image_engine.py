"""改图引擎（后端 Pillow）：水印 / 边框 / 放大 / 像素扰动 / 图片比例。

参数与 BCS 前端 image-refine worker 对齐，配置结构见 docs。
模板存 ``watermark_templates.config``；上架时按模板名解析（默认模板兜底）。
"""
from __future__ import annotations

import io
import math
import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# 与 BCS 一致：长边上限、最小边长
MAX_LONG_SIDE = 1600
MIN_SIDE = 50
MAX_ZOOM_SIDE = 2000
# 像素扰动比例（BCS: 总像素的 1%）
PIXEL_PERTURBATION_RATIO = 0.01
PIXEL_PERTURBATION_MAX_DELTA = 5
# 边框厚度比例（BCS: 短边 0.4%，2~8px）
BORDER_RATIO = 0.004
BORDER_MIN, BORDER_MAX = 2, 8

_BORDER_COLORS = {
    "black": (0, 0, 0, 255),
    "white": (255, 255, 255, 255),
    "red": (255, 0, 0, 255),
    "green": (0, 128, 0, 255),
    "blue": (0, 0, 255, 255),
    "yellow": (255, 255, 0, 255),
}

# 常见位置：九宫格
_POSITION_ANCHORS = {
    "top-left": ("left", "top"),
    "top-center": ("center", "top"),
    "top-right": ("right", "top"),
    "middle-left": ("left", "middle"),
    "center": ("center", "middle"),
    "middle-right": ("right", "middle"),
    "bottom-left": ("left", "bottom"),
    "bottom-center": ("center", "bottom"),
    "bottom-right": ("right", "bottom"),
}


class ImageEngineError(ValueError):
    pass


# 覆盖中日韩的字体优先表（Windows 自带，按字形覆盖面排序）
_CJK_FONTS = ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "Deng.ttf")
_LATIN_FONTS = ("arial.ttf", "DejaVuSans.ttf", "segoeui.ttf")


def _needs_cjk(text: str) -> bool:
    """文本里出现 CJK（含中文、日文假名、韩文）时需要 CJK 字体，否则会渲染成方块。"""
    for ch in str(text or ""):
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF      # CJK 统一表意
            or 0x3400 <= code <= 0x4DBF   # 扩展 A
            or 0xF900 <= code <= 0xFAFF   # 兼容表意
            or 0x3040 <= code <= 0x30FF   # 平假名/片假名
            or 0xAC00 <= code <= 0xD7AF   # 韩文音节
        ):
            return True
    return False


def _font(size: int, family: str = "Arial", text: str = ""):
    """尽量取系统字体；有 CJK 字符时优先用含中日韩字形的字体，避免渲染成方块。"""
    candidates: list[str] = []
    if _needs_cjk(text):
        candidates += list(_CJK_FONTS)
    if family:
        candidates.append(family)
    candidates += list(_LATIN_FONTS)
    if not _needs_cjk(text):
        candidates += list(_CJK_FONTS)

    windir = Path(r"C:\Windows\Fonts")
    seen: set[str] = set()
    for name in candidates:
        if name in seen:
            continue
        seen.add(name)
        for path in (Path(name), windir / name):
            try:
                if path.is_file():
                    return ImageFont.truetype(str(path), size)
            except Exception:
                continue
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _hex_to_rgba(color: str, opacity: float) -> tuple[int, int, int, int]:
    text = str(color or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) != 6:
        try:
            return (255, 255, 255, int(255 * opacity))
        except Exception:
            return (255, 255, 255, 128)
    try:
        r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        r, g, b = 255, 255, 255
    alpha = max(0, min(255, round(255 * float(opacity or 0))))
    return (r, g, b, alpha)


def _apply_zoom(img: Image.Image, scale: float) -> Image.Image:
    if not scale or scale <= 1:
        return img
    w = min(round(img.width * scale), MAX_ZOOM_SIDE)
    h = min(round(img.height * scale), MAX_ZOOM_SIDE)
    return img.resize((max(1, w), max(1, h)), Image.LANCZOS)


def _apply_border(img: Image.Image, color: str, border_image: Image.Image | None = None) -> Image.Image:
    if border_image is not None:
        overlay = border_image.convert("RGBA").resize(img.size, Image.LANCZOS)
        out = Image.alpha_composite(img.convert("RGBA"), overlay)
        return out
    thickness = max(BORDER_MIN, min(BORDER_MAX, round(min(img.size) * BORDER_RATIO)))
    rgba = _BORDER_COLORS.get(str(color or "black").strip().lower(), _BORDER_COLORS["black"])
    out = img.convert("RGBA")
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, 0, out.width - 1, thickness - 1], fill=rgba)
    draw.rectangle([0, out.height - thickness, out.width - 1, out.height - 1], fill=rgba)
    draw.rectangle([0, 0, thickness - 1, out.height - 1], fill=rgba)
    draw.rectangle([out.width - thickness, 0, out.width - 1, out.height - 1], fill=rgba)
    return out


def _draw_text_watermark(img: Image.Image, text: str, options: dict[str, Any]) -> None:
    if not text:
        return
    font_family = str(options.get("fontFamily") or "Arial")
    base_size = float(options.get("fontSize") or 24)
    weight = int(options.get("fontWeight") or 400)
    color = str(options.get("fontColor") or "#ffffff")
    opacity = float(options.get("opacity", 0.5))
    angle = float(options.get("angle") or 0)
    fill = bool(options.get("fill"))
    position = str(options.get("position") or "bottom-right")

    scale = min(img.width, img.height) / 500
    size = max(12, round(base_size * scale))
    font = _font(size, font_family, text)
    if weight >= 600:
        bold = _font(size, "msyhbd.ttc" if _needs_cjk(text) else "arialbd.ttf", text)
        if bold is not None:
            font = bold
    fill_rgba = _hex_to_rgba(color, opacity)

    # 铺满：斜向平铺（对应 BCS 的 4x4 网格 + 旋转）
    if fill:
        diag = math.hypot(img.width, img.height)
        layer = Image.new("RGBA", (round(diag), round(diag)), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        step = diag / 5
        for row in range(4):
            for col in range(4):
                x = step * (col + 1)
                y = step * (row + 1)
                draw.text((x, y), text, font=font, fill=fill_rgba)
        layer = layer.rotate(angle, expand=False, resample=Image.BICUBIC)
        left = int((img.width - layer.width) / 2)
        top = int((img.height - layer.height) / 2)
        img.alpha_composite(layer, (left, top))
        return

    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    margin = max(8, round(min(img.size) * 0.02))
    hx, vy = _POSITION_ANCHORS.get(position, ("right", "bottom"))
    x = margin if hx == "left" else (img.width - tw - margin if hx == "right" else (img.width - tw) / 2)
    y = margin if vy == "top" else (img.height - th - margin if vy == "bottom" else (img.height - th) / 2)
    draw.text((x - bbox[0], y - bbox[1]), text, font=font, fill=fill_rgba)

    if angle:
        rotated = layer.rotate(angle, expand=False, resample=Image.BICUBIC)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        layer.alpha_composite(rotated, (0, 0))
    img.alpha_composite(layer)


def _draw_image_watermark(img: Image.Image, logo: Image.Image, options: dict[str, Any]) -> None:
    position = str(options.get("position") or "bottom-right")
    scale = float(options.get("scale") or options.get("logoScale") or 0.15)
    opacity = float(options.get("opacity", 0.5))
    target_w = max(8, round(img.width * scale))
    target_h = max(8, round(logo.height * target_w / max(1, logo.width)))
    logo_rgba = logo.convert("RGBA").resize((target_w, target_h), Image.LANCZOS)
    if opacity < 1:
        alpha = logo_rgba.split()[3].point(lambda a: int(a * max(0.0, min(1.0, opacity))))
        logo_rgba.putalpha(alpha)
    margin = max(8, round(min(img.size) * 0.02))
    hx, vy = _POSITION_ANCHORS.get(position, ("right", "bottom"))
    x = margin if hx == "left" else (img.width - target_w - margin if hx == "right" else (img.width - target_w) / 2)
    y = margin if vy == "top" else (img.height - target_h - margin if vy == "bottom" else (img.height - target_h) / 2)
    img.alpha_composite(logo_rgba, (int(x), int(y)))


def _apply_pixel_perturbation(img: Image.Image, ratio: float = PIXEL_PERTURBATION_RATIO) -> Image.Image:
    pixels = img.convert("RGBA")
    width, height = pixels.size
    data = bytearray(pixels.tobytes())
    count = int(width * height * ratio)
    for _ in range(count):
        x = random.randrange(width)
        y = random.randrange(height)
        idx = (y * width + x) * 4
        delta = random.randint(-PIXEL_PERTURBATION_MAX_DELTA, PIXEL_PERTURBATION_MAX_DELTA)
        data[idx] = min(255, max(0, data[idx] + delta))
    return Image.frombytes("RGBA", (width, height), bytes(data))


def _apply_aspect_ratio(img: Image.Image, ratio_w: float, ratio_h: float) -> Image.Image:
    if not ratio_w or not ratio_h:
        return img
    target = ratio_w / ratio_h
    current = img.width / max(1, img.height)
    if abs(target - current) < 1e-6:
        return img
    if target > current:      # 需要更宽 → 增高
        new_h = round(img.width / target)
        new_w = img.width
    else:                     # 需要更高 → 增宽
        new_w = round(img.height * target)
        new_h = img.height
    out = Image.new("RGBA", (new_w, new_h), (255, 255, 255, 255))
    out.alpha_composite(img.convert("RGBA"), ((new_w - img.width) // 2, (new_h - img.height) // 2))
    return out


def _fit_output(img: Image.Image, minimum_long_side: int = 0) -> Image.Image:
    long_side = max(img.width, img.height)
    if minimum_long_side and long_side < minimum_long_side:
        scale = minimum_long_side / long_side
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        long_side = max(img.width, img.height)
    if long_side > MAX_LONG_SIDE:
        scale = MAX_LONG_SIDE / long_side
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
        long_side = max(img.size)
    if min(img.size) < MIN_SIDE:
        scale = MIN_SIDE / min(img.size)
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    return img


def _normalize_quality(raw: Any) -> float:
    """把配置里的 quality 归一化为 0~1 的小数。

    历史坑：本函数下游按 `round(quality * 100)` 传给 Pillow，即**期望 0~1**。
    但 `quality` 这个键名在模板 UI/导出配置里更常被写成 0~100 的百分数
    （如 `quality: 80`）。一旦如此，`round(80*100)=8000` 会让 Pillow 抛
    `invalid configuration`，整条上架图片处理链路直接失败——且报错信息
    完全不提 quality，极难定位。

    这里统一容错：>1 视为百分数并除以 100，其余按小数处理，最后夹到
    [0.01, 1.0] 的合法区间（0 或负数会让 Pillow 拒绝）。
    """
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.85
    if value > 1:
        value = value / 100.0
    return min(max(value, 0.01), 1.0)


def process_image_bytes(data: bytes, config: dict[str, Any] | None,
                        border_asset: bytes | None = None,
                        logo_asset: bytes | None = None) -> bytes:
    """按模板配置处理一张图片，返回 webp 字节。

    配置键（与 BCS 对齐）：
      enableZoom/zoomScale, enableBorder/borderColor/customBorderUrl,
      enableWatermark/watermarkType(text|image)/textWatermark/imageWatermarkUrl/watermarkOptions,
      enablePixelPerturbation, enableAspectRatio/aspectRatioWidth/aspectRatioHeight,
      minimumRenderLongSide, outputFormat(webp|jpeg|png),
      quality（0~1 小数或 0~100 百分数都可，内部归一化）
    """
    config = config or {}
    try:
        img = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception as exc:
        raise ImageEngineError(f"图片无法解码: {type(exc).__name__}") from exc

    if bool(config.get("enableZoom")):
        img = _apply_zoom(img, float(config.get("zoomScale") or 1.2))

    if bool(config.get("enableBorder")):
        border_img = None
        if border_asset:
            try:
                border_img = Image.open(io.BytesIO(border_asset)).convert("RGBA")
            except Exception:
                border_img = None
        img = _apply_border(img, str(config.get("borderColor") or "black"), border_img)

    if bool(config.get("enableWatermark")):
        options = config.get("watermarkOptions") if isinstance(config.get("watermarkOptions"), dict) else {}
        wtype = str(config.get("watermarkType") or "text")
        if wtype == "text" and config.get("textWatermark"):
            _draw_text_watermark(img, str(config.get("textWatermark")), options)
        elif wtype == "image" and logo_asset:
            try:
                logo = Image.open(io.BytesIO(logo_asset)).convert("RGBA")
                _draw_image_watermark(img, logo, options)
            except Exception:
                pass

    if bool(config.get("enablePixelPerturbation")):
        img = _apply_pixel_perturbation(img)

    if bool(config.get("enableAspectRatio")):
        img = _apply_aspect_ratio(img, float(config.get("aspectRatioWidth") or 1),
                                  float(config.get("aspectRatioHeight") or 1))

    img = _fit_output(img, int(config.get("minimumRenderLongSide") or 0))

    fmt = str(config.get("outputFormat") or "webp").lower()
    default_quality = 0.8 if img.width * img.height > 5_000_000 else 0.85
    raw_quality = config.get("quality")
    quality = _normalize_quality(raw_quality) if raw_quality not in (None, "") else default_quality
    buffer = io.BytesIO()
    if fmt in ("jpg", "jpeg"):
        img.convert("RGB").save(buffer, format="JPEG", quality=round(quality * 100))
    elif fmt == "png":
        img.save(buffer, format="PNG", optimize=True)
    else:
        img.convert("RGB").save(buffer, format="WEBP", quality=round(quality * 100))
    return buffer.getvalue()
