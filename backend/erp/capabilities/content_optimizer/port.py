"""内容优化能力组（批量优化的四项可复用能力）。

能力层只做三件事：统一契约、真实健康探测、写清输入输出与联动关系；
真正的编排仍在 `erp.modules.content_optimizer`（batch/service/media_plan），
避免出现第二套真相。

拆分依据（同一条流水线里失败模式完全不同）：
- 文案/属性：依赖 AI 文本模型与 Ozon 字典；失败只影响标题、描述、属性。
- 成品图：依赖 Pillow + 水印模板，纯本地确定性处理。
- AI 套图：依赖生图模型（外部计费），1–3 张时才会用。
- 视频/富内容：依赖 ffmpeg 与生图模型，缺一不可。
"""
from __future__ import annotations

import time
from typing import Any

from ..contracts import CapabilityDescriptor, CapabilityHealth

_FLAGS_COMMON = ("skipOptimized",)


def _probe_database() -> str | None:
    try:
        from ...core.database import ping

        ping()
    except Exception as exc:  # noqa: BLE001
        return f"数据库不可达，任务无法持久化: {exc}"
    return None


def _probe_pillow() -> str | None:
    try:
        from PIL import Image  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return f"Pillow 不可用，无法处理商品图: {exc}"
    return None


def _probe_ai(port_name: str) -> tuple[str, str]:
    """复用既有文本/生图能力的真实探测结果，不重复判断 Key。"""
    try:
        if port_name == "copy":
            from ..copy_generation.port import copy_generation_port as port
        else:
            from ..image_generation.port import image_generation_port as port
        health = port.probe()
        return health.state, health.detail or ""
    except Exception as exc:  # noqa: BLE001
        return "unavailable", f"{type(exc).__name__}: {exc}"


class _BasePort:
    descriptor: CapabilityDescriptor

    def _health(self, checks: list[tuple[str, str]], started: float) -> CapabilityHealth:
        """checks: [(state, detail)]，取最差状态作为总状态。"""
        order = {"ready": 0, "degraded": 1, "unconfigured": 2, "unavailable": 3}
        worst = max(checks, key=lambda item: order.get(item[0], 3))
        state = worst[0]
        detail = "；".join(detail for st, detail in checks if detail and st == state) or "依赖均就绪"
        if state == "ready":
            detail = "依赖均就绪"
        return CapabilityHealth(
            state=state,
            detail=detail,
            latency_ms=int((time.time() - started) * 1000),
        )


class BatchAttributesPort(_BasePort):
    """批量标题 / 描述 / 属性补全。"""

    descriptor = CapabilityDescriptor(
        key="content_batch_attributes",
        name="批量内容优化 · 文案与属性",
        category="内容生成",
        version="1.0.0",
        description=(
            "按评分缺口批量补全俄语标题、描述与 Ozon 特征属性：读取线上属性与字典，"
            "只补空值与弱项，写回后回读校验。复用 content_optimizer.service + attribute_plan。"
        ),
        channels=("API", "Worker", "Web"),
        upstream=("copy_generation", "catalog", "online_products"),
        downstream=("ozon_payload_preflight", "publish"),
        inputs=(
            "ids / skus（在线商品）",
            "flags.optimizeTitle / optimizeDescription / optimizeAttributes",
            "flags.skipOptimized（跳过已有成功记录）",
        ),
        outputs=(
            "优化历史记录（content_optimize_records）",
            "每商品 resultNote、评分前后对比与属性 diff",
        ),
        meta={
            "reuses": "modules/content_optimizer",
            "flags": ["optimizeTitle", "optimizeDescription", "optimizeAttributes", *_FLAGS_COMMON],
            "entry": "POST /api/content-optimizer/batch",
        },
    )

    def probe(self) -> CapabilityHealth:
        started = time.time()
        db = _probe_database()
        ai_state, ai_detail = _probe_ai("copy")
        checks = [("ready" if db is None else "degraded", db or "")]
        checks.append((ai_state, f"文本模型: {ai_detail}"))
        return self._health(checks, started)


class ImageRenderPort(_BasePort):
    """批量成品图：裁切放大 + 水印模板。"""

    descriptor = CapabilityDescriptor(
        key="content_batch_image_render",
        name="批量内容优化 · 成品图与水印",
        category="媒体处理",
        version="1.0.0",
        description=(
            "对 4–7 张图的商品批量出成品图：按水印模板裁切放大、加边框/文字或图片水印、"
            "像素扰动，追加到最多 8 张，不替换主图与附图。纯本地确定性处理。"
        ),
        channels=("API", "Worker"),
        upstream=("image_process", "template", "media"),
        downstream=("publish", "ozon_payload_preflight"),
        inputs=(
            "ids / skus（在线商品）",
            "flags.optimizeImages + flags.retouchTemplateId（0=仅裁切放大，不打水印）",
        ),
        outputs=(
            "公网可访问的成品图 URL 列表（写入商品媒体）",
            "每商品 media 动作明细与失败原因",
        ),
        meta={
            "reuses": "modules/content_optimizer/media_plan.py + modules/media/image_engine.py",
            "flags": ["optimizeImages", *_FLAGS_COMMON],
            "template_table": "watermark_templates",
        },
    )

    def probe(self) -> CapabilityHealth:
        started = time.time()
        db = _probe_database()
        pillow = _probe_pillow()
        checks = [("ready" if db is None else "degraded", db or "")]
        checks.append(("ready" if pillow is None else "unavailable", pillow or ""))
        # 成品图不依赖生图模型：1–3 张的套图由 content_ai_image_set 单独负责。
        return self._health(checks, started)


class AiImageSetPort(_BasePort):
    """AI 套图：1–3 张时用同款原图补套图。"""

    descriptor = CapabilityDescriptor(
        key="content_ai_image_set",
        name="批量内容优化 · AI 补全套图",
        category="内容生成",
        version="1.0.0",
        description=(
            "商品图不足 4 张时，调用生图模型以同款原图生成场景套图并补齐到 4 张以上，"
            "再按需套水印模板；已有原图或已满 8 张时自动跳过。外部计费能力。"
        ),
        channels=("API", "Worker"),
        upstream=("image_generation", "media"),
        downstream=("image_process", "publish"),
        inputs=(
            "ids / skus（在线商品）",
            "flags.completeImageSet（或 optimizeImages）",
            "flags.retouchTemplateId（可选水印模板）",
        ),
        outputs=(
            "AI 生成图 URL 列表（追加到商品媒体，不替换主图）",
            "跳过原因（原图已足够 / 已达 8 张 / 未配置生图用途）",
        ),
        meta={
            "reuses": "modules/content_optimizer/media_plan.py::prepare_images(mode=ai_set)",
            "flags": ["completeImageSet", "optimizeImages", *_FLAGS_COMMON],
            "billing": "调用生图模型，按张计费",
            "entry": "POST /api/content-optimizer/ai-image-set",
        },
    )

    def probe(self) -> CapabilityHealth:
        started = time.time()
        db = _probe_database()
        ai_state, ai_detail = _probe_ai("image")
        pillow = _probe_pillow()
        checks = [("ready" if db is None else "degraded", db or "")]
        checks.append((ai_state, f"生图模型: {ai_detail}"))
        checks.append(("ready" if pillow is None else "unavailable", pillow or ""))
        return self._health(checks, started)


class BatchVideoPort(_BasePort):
    """批量视频 / 富内容。"""

    descriptor = CapabilityDescriptor(
        key="content_batch_video",
        name="批量内容优化 · 视频与富内容",
        category="内容生成",
        version="1.0.0",
        description=(
            "有 1 张主图即可合成幻灯片 MP4；已有视频不覆盖。富内容用同款原图与俄语要点"
            "生成图文，已有内容不覆盖。依赖 ffmpeg 与生图模型。"
        ),
        channels=("API", "Worker"),
        upstream=("image_generation", "media"),
        downstream=("publish",),
        inputs=(
            "ids / skus（在线商品）",
            "flags.generateVideo / flags.optimizeRichContent",
        ),
        outputs=("视频 MP4 URL 与富内容 JSON（写入商品媒体）", "依赖缺失时的明确跳过原因"),
        meta={
            "reuses": "modules/content_optimizer/media_plan.py + service.py",
            "flags": ["generateVideo", "optimizeRichContent", *_FLAGS_COMMON],
        },
    )

    def probe(self) -> CapabilityHealth:
        started = time.time()
        db = _probe_database()
        ai_state, ai_detail = _probe_ai("image")
        checks = [("ready" if db is None else "degraded", db or "")]
        checks.append((ai_state, f"生图模型: {ai_detail}"))
        try:
            import shutil

            ffmpeg = shutil.which("ffmpeg")
        except Exception:  # noqa: BLE001
            ffmpeg = None
        checks.append(("ready" if ffmpeg else "unavailable", "" if ffmpeg else "未找到 ffmpeg，视频无法合成"))
        if ffmpeg:
            checks[-1] = ("ready", "")
        return self._health(checks, started)


batch_attributes_port = BatchAttributesPort()
image_render_port = ImageRenderPort()
ai_image_set_port = AiImageSetPort()
batch_video_port = BatchVideoPort()

content_optimizer_ports = (
    batch_attributes_port,
    image_render_port,
    ai_image_set_port,
    batch_video_port,
)
