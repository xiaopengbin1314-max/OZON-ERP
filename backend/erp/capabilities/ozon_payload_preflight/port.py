"""Ozon 上架载荷预检技能（ozon_payload_preflight）。

复用既有实现，不重复造轮子：
- 组装：`erp.modules.publish.payload.build_items`
- 校验：`erp.modules.publish.payload.validate_ozon_product_items`

能力层只负责：暴露统一契约、真实健康探测、标准化调用结果。
**不复制载荷组装逻辑**——Ozon 字段规则只有一处真相。
"""
from __future__ import annotations

import time
from typing import Any

from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth


class OzonPayloadPreflightPort:
    """Ozon 载荷组装与预检能力实现。"""

    descriptor = CapabilityDescriptor(
        key="ozon_payload_preflight",
        name="Ozon 上架载荷组装与预检技能",
        category="上架与合规",
        version="1.0.0",
        description=(
            "把商品草稿组装为 Ozon /v3/product/import 载荷，并按目标类目的实时"
            "属性定义逐项预检：必需属性、类目 ID 对、属性取值类型与枚举合法性。"
            "预检通过前不注入库存，避免建卡被官方驳回。"
        ),
        channels=("API", "Worker"),
        upstream=("catalog", "category", "pricing_calculate", "template"),
        downstream=("ozon_publish",),
        inputs=(
            "product（商品草稿，含 descriptionCategoryId / typeId）",
            "items（已组装的 Ozon item 列表，预检时传入）",
            "store_id（目标店铺，决定币种与仓库）",
            "publish_mode（单变体 / 多变体）",
            "schema（可选，复用的类目属性定义，避免重复拉取）",
        ),
        outputs=(
            "items（组装后的 Ozon 载荷）",
            "valid（预检是否通过）",
            "errors / warnings（逐项确定错误与已跳过项说明）",
            "skipped（类目属性定义不可得时为 true，不阻断但明确告知）",
        ),
        meta={
            "reuses": "modules/publish/payload.py",
            "api": "Ozon /v3/product/import",
        },
    )

    # ---------- 健康探测 ----------
    def probe(self) -> CapabilityHealth:
        """真实检查：类目属性定义是否可得（决定预检能否真正生效）。

        预检依赖本地类目库；若类目库为空则只能跳过校验。此时如实标
        degraded 并说明，而不是声称预检可用。
        """
        started = time.time()
        try:
            from ...core.database import ping

            ping()
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"数据库不可达: {exc}")

        try:
            from ...core.database import session_scope
            from ...modules.category import service as category_service

            with session_scope() as session:
                count = category_service.category_count(session)
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(
                state="degraded", detail=f"类目库不可读，预检将跳过 schema 校验: {exc}"
            )

        latency = int((time.time() - started) * 1000)
        if not count:
            return CapabilityHealth(
                state="degraded",
                detail="本地类目库为空，预检将跳过属性校验（请先同步类目）",
                latency_ms=latency,
            )
        return CapabilityHealth(
            state="ready",
            detail=f"类目库 {count} 条，可按类目实时预检",
            latency_ms=latency,
        )

    # ---------- 调用 ----------
    def build_items(
        self,
        product: dict[str, Any],
        price_offset: float = 0,
        store_id: Any = None,
        publish_mode: str | None = None,
        schema: Any = None,
        session: Any = None,
    ) -> Any:
        """组装 Ozon 载荷；失败抛 CapabilityError。"""
        from ...modules.publish import payload as payload_module

        try:
            return payload_module.build_items(
                product,
                price_offset=price_offset,
                store_id=store_id,
                publish_mode=publish_mode,
                schema=schema,
                session=session,
            )
        except (TypeError, KeyError, ValueError) as exc:
            raise CapabilityError(
                f"载荷参数非法: {exc}", kind="invalid_request", retryable=False
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(
                f"载荷组装失败: {exc}", kind="payload_error", retryable=False
            ) from exc

    def preflight(self, product: dict[str, Any], items: Any, schema: Any = None) -> dict[str, Any]:
        """按目标类目预检载荷；返回 valid/errors/warnings（含 skipped 标记）。"""
        from ...modules.publish import payload as payload_module

        try:
            return payload_module.validate_ozon_product_items(product, items, schema=schema)
        except (TypeError, KeyError, ValueError) as exc:
            raise CapabilityError(
                f"预检参数非法: {exc}", kind="invalid_request", retryable=False
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(
                f"预检失败: {exc}", kind="preflight_error", retryable=False
            ) from exc


ozon_payload_preflight_port = OzonPayloadPreflightPort()
