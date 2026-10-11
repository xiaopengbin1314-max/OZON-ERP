"""图片处理技能（image_process）。

复用既有实现，不重复造轮子：
- 处理：`erp.modules.media.image_engine.process_image_bytes`
  （缩放 / 边框 / 水印 / 像素扰动 / 长边约束 → webp）

能力层只负责：暴露统一契约、真实健康探测、标准化调用结果。
**不重写图像处理逻辑**——模板语义只有一处真相。

与 `image_generation` 的区别：
- `image_generation` 调 AI 模型**生成**新图（依赖外部 API Key）；
- `image_process` 对**既有图**做确定性后处理（依赖 Pillow + 模板配置）。
两者失败模式完全不同，故分开注册，健康状态各自独立。
"""
from __future__ import annotations

import time
from typing import Any

from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth


class ImageProcessPort:
    """图片后处理能力实现。"""

    descriptor = CapabilityDescriptor(
        key="image_process",
        name="商品图后处理技能（缩放/边框/水印/扰动）",
        category="内容生成",
        version="1.0.0",
        description=(
            "按水印模板对既有商品图做确定性后处理：等比缩放、加边框、"
            "文字或图片水印、像素扰动防重复、长边约束与格式转换。"
            "模板存 watermark_templates.config，默认模板兜底。"
        ),
        channels=("API", "Worker"),
        upstream=("catalog", "template", "media"),
        downstream=("ozon_payload_preflight", "publish"),
        inputs=(
            "data（原始图片字节）",
            "config（模板配置：enableZoom/enableBorder/enableWatermark/"
            "enablePixelPerturbation/enableAspectRatio/outputFormat/quality）",
            "border_asset / logo_asset（可选的自定义边框与水印图字节）",
        ),
        outputs=(
            "处理后的图片字节（webp / jpeg / png，取决于 outputFormat）",
            "失败时抛 CapabilityError（图片无法解码等）",
        ),
        meta={
            "reuses": "modules/media/image_engine.py",
            "deterministic": "纯本地图像处理，无外部网络调用",
            "templates_table": "watermark_templates",
        },
    )

    # ---------- 健康探测 ----------
    def probe(self) -> CapabilityHealth:
        """真实检查：Pillow 可用 + 数据库可达（模板配置来源）。

        该能力完全本地，只要 Pillow 能导入且模板表可读即可用；
        任一不成立都如实降级，不假装就绪。
        """
        started = time.time()
        try:
            from PIL import Image  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"Pillow 不可用: {exc}")

        try:
            from ...core.database import ping

            ping()
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(
                state="degraded",
                detail=f"数据库不可达，无法读取水印模板，将走默认模板: {exc}",
            )

        latency = int((time.time() - started) * 1000)
        return CapabilityHealth(
            state="ready",
            detail="Pillow 可用且水印模板可读",
            latency_ms=latency,
        )

    # ---------- 调用 ----------
    def process(
        self,
        data: bytes,
        config: dict[str, Any] | None = None,
        *,
        border_asset: bytes | None = None,
        logo_asset: bytes | None = None,
    ) -> bytes:
        """按模板配置处理一张图片，返回处理后的字节。"""
        from ...modules.media import image_engine

        if not data:
            raise CapabilityError("图片数据为空", kind="invalid_request", retryable=False)
        try:
            return image_engine.process_image_bytes(
                data, config, border_asset=border_asset, logo_asset=logo_asset
            )
        except image_engine.ImageEngineError as exc:
            raise CapabilityError(
                str(exc), kind="image_process_error", retryable=False
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(
                f"图片处理失败: {exc}", kind="image_process_error", retryable=False
            ) from exc


image_process_port = ImageProcessPort()
