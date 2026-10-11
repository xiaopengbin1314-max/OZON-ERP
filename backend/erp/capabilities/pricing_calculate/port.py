"""定价计算技能（pricing_calculate）。

复用既有实现，不重复造轮子：
- 反推售价：`erp.modules.pricing.service.calculate_price`
- 利润测算：`erp.modules.pricing.service.calculate_profit`

能力层只负责：暴露统一契约、真实健康探测（数据库与定价配置可达性）、
标准化调用结果。**不复制定价公式**——公式是业务规则，只有一处真相。
"""
from __future__ import annotations

import time
from typing import Any

from ..contracts import CapabilityDescriptor, CapabilityError, CapabilityHealth


class PricingCalculatePort:
    """定价计算能力实现。"""

    descriptor = CapabilityDescriptor(
        key="pricing_calculate",
        name="定价反推与利润测算技能",
        category="成本与定价",
        version="1.0.0",
        description=(
            "按采购成本、重量尺寸、物流模式与类目佣金反推建议售价，"
            "并给出利润拆解（成本/运费/佣金/税费/退货）。"
            "类目佣金优先取该类目实测费率，缺失时回落到定价配置默认值。"
        ),
        channels=("API", "Worker"),
        upstream=("category", "template"),
        downstream=("publish", "listing"),
        inputs=(
            "cost_cny（采购成本，人民币）",
            "weight_g / length_mm / width_mm / height_mm（计费尺寸）",
            "logistics_mode（fbo / fbs / realFBS）",
            "description_category_id / type_id（用于取类目佣金）",
            "target_margin（目标利润率，缺省读定价配置）",
            "store_currency / exchange_rate（币种与汇率）",
        ),
        outputs=(
            "suggested_price（建议售价，店铺币种）",
            "profit / profit_rate（利润与利润率）",
            "成本明细（采购、运费、佣金、税费、退货）",
            "commission_source（category / default，标明佣金来源）",
        ),
        meta={
            "reuses": "modules/pricing/service.py",
            "deterministic": "纯计算，无外部网络调用",
        },
    )

    # ---------- 健康探测 ----------
    def probe(self) -> CapabilityHealth:
        """真实检查：数据库可达 + 定价配置可读。

        定价公式依赖数据库里的配置与类目佣金表，因此数据库不可用时
        该能力必须如实降级，而不是显示就绪。
        """
        started = time.time()
        try:
            from ...core.database import ping

            ping()
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"数据库不可达: {exc}")

        try:
            from ...core.database import session_scope
            from ...modules.pricing import service as pricing_service

            with session_scope() as session:
                config = pricing_service.get_config_dict(session)
        except Exception as exc:  # noqa: BLE001
            return CapabilityHealth(state="unavailable", detail=f"读取定价配置失败: {exc}")

        if not isinstance(config, dict) or not config:
            return CapabilityHealth(
                state="unconfigured",
                detail="定价配置为空（系统设置 → 定价配置）",
            )
        latency = int((time.time() - started) * 1000)
        return CapabilityHealth(
            state="ready",
            detail=f"定价配置可读（{len(config)} 项）",
            latency_ms=latency,
        )

    # ---------- 调用 ----------
    def calculate_price(self, session: Any, **kwargs: Any) -> dict[str, Any]:
        """反推建议售价；参数与 pricing.service.calculate_price 一致。"""
        from ...modules.pricing import service as pricing_service

        try:
            return pricing_service.calculate_price(session, **kwargs)
        except (TypeError, ValueError) as exc:
            raise CapabilityError(
                f"定价参数非法: {exc}", kind="invalid_request", retryable=False
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(
                f"定价计算失败: {exc}", kind="pricing_error", retryable=False
            ) from exc

    def calculate_profit(self, session: Any, **kwargs: Any) -> dict[str, Any]:
        """按给定售价测算利润；参数与 pricing.service.calculate_profit 一致。"""
        from ...modules.pricing import service as pricing_service

        try:
            return pricing_service.calculate_profit(session, **kwargs)
        except (TypeError, ValueError) as exc:
            raise CapabilityError(
                f"利润参数非法: {exc}", kind="invalid_request", retryable=False
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CapabilityError(
                f"利润测算失败: {exc}", kind="pricing_error", retryable=False
            ) from exc


pricing_calculate_port = PricingCalculatePort()
