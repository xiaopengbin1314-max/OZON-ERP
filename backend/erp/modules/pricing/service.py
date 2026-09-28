"""定价计算引擎。

自旧 services/pricing_service.py 平移：计算逻辑（运费/佣金/税费/利润/反推售价）
逐行保留，仅把 SQLite 裸 SQL 换成 ORM；配置落 pricing_config 单行表，
行缺失时自动按默认值自愈创建。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import CategoryCommission, PricingConfig, PricingHistory

CONFIG_FLOAT_FIELDS = (
    "exchange_rate_cny_to_rub",
    "profit_margin",
    "old_price_ratio",
    "commission_rate_1",
    "commission_rate_2",
    "commission_rate_3",
    "commission_threshold_1",
    "commission_threshold_2",
    "shipping_rate_per_kg",
    "shipping_first_weight_kg",
    "shipping_first_weight_fee",
    "fbs_shipping_rate_per_kg",
    "realfbs_shipping_rate_per_kg",
    "volumetric_divisor",
    "vat_rate",
    "individual_tax_rate",
    "return_rate",
    "loss_rate",
    "packaging_fee",
    "other_cost",
)

DEFAULT_CURRENCY = "CNY"

# 默认币种提供函数：store 模块启动时注册（返回第一个 active 店铺的币种）；
# 未注册时回退 pricing_config.default_currency。对应旧 _get_store_currency。
_default_currency_provider = None


def register_default_currency_provider(provider) -> None:
    global _default_currency_provider
    _default_currency_provider = provider


def resolve_default_currency(session: Session) -> str:
    if _default_currency_provider is not None:
        try:
            currency = _default_currency_provider(session)
            if currency:
                return str(currency)
        except Exception as exc:
            print(f"[定价] 默认币种 provider 异常: {exc}")
    return str(get_config_dict(session).get("default_currency") or DEFAULT_CURRENCY)


class PricingError(ValueError):
    """业务错误，router 层转为 HTTP 400。"""


# ===== 配置读写 =====


def get_config_row(session: Session) -> PricingConfig:
    row = session.get(PricingConfig, 1)
    if row is None:
        row = PricingConfig(id=1, default_currency=DEFAULT_CURRENCY)
        session.add(row)
        session.flush()
    return row


def get_config_dict(session: Session) -> dict[str, Any]:
    row = get_config_row(session)
    data = {"default_currency": row.default_currency}
    for field in CONFIG_FLOAT_FIELDS:
        data[field] = float(getattr(row, field) or 0)
    return data


def update_config(session: Session, updates: dict[str, Any]) -> dict[str, Any]:
    """按白名单更新配置；返回更新后的完整配置。"""
    row = get_config_row(session)
    for key, value in updates.items():
        if key in CONFIG_FLOAT_FIELDS:
            setattr(row, key, float(value))
        elif key == "default_currency" and value:
            row.default_currency = str(value)
    session.flush()
    return get_config_dict(session)


# ===== 类目佣金 =====


def get_category_commission(
    session: Session, description_category_id: int | None, type_id: int | None = None
) -> CategoryCommission | None:
    if not description_category_id:
        return None
    if type_id:
        row = session.scalar(
            select(CategoryCommission).where(
                CategoryCommission.description_category_id == description_category_id,
                CategoryCommission.type_id == type_id,
            )
        )
        if row:
            return row
    return session.scalar(
        select(CategoryCommission).where(
            CategoryCommission.description_category_id == description_category_id,
            CategoryCommission.type_id == 0,
        )
    )


def commission_dict(row: CategoryCommission) -> dict[str, Any]:
    return {
        "id": row.id,
        "description_category_id": row.description_category_id,
        "type_id": row.type_id,
        "sale_commission_rate": row.sale_commission_rate,
        "logistics_commission_rate": row.logistics_commission_rate,
        "acquisition_commission_rate": row.acquisition_commission_rate,
        "fbo_handling_fee": row.fbo_handling_fee,
        "fbs_handling_fee": row.fbs_handling_fee,
        "source": row.source,
        "updated_at": row.updated_at.isoformat(sep=" ", timespec="seconds") if row.updated_at else None,
    }


def upsert_category_commission(
    session: Session,
    description_category_id: int,
    type_id: int = 0,
    *,
    sale_commission_rate: float = 0.15,
    logistics_commission_rate: float = 0,
    acquisition_commission_rate: float = 0,
    fbo_handling_fee: float = 0,
    fbs_handling_fee: float = 0,
    source: str = "manual",
) -> CategoryCommission:
    # 只按精确 (类目, 类型) 匹配；不能复用 get_category_commission 的回退逻辑，
    # 否则会把 (类目, 0) 的类目级通用行误当成精确行更新（与旧版 ON CONFLICT 行为不一致）
    effective_type_id = type_id or 0
    row = session.scalar(
        select(CategoryCommission).where(
            CategoryCommission.description_category_id == description_category_id,
            CategoryCommission.type_id == effective_type_id,
        )
    )
    if row is None:
        row = CategoryCommission(
            description_category_id=description_category_id, type_id=effective_type_id
        )
        session.add(row)
    row.sale_commission_rate = sale_commission_rate
    row.logistics_commission_rate = logistics_commission_rate
    row.acquisition_commission_rate = acquisition_commission_rate
    row.fbo_handling_fee = fbo_handling_fee
    row.fbs_handling_fee = fbs_handling_fee
    row.source = source
    session.flush()
    return row


# ===== 运费计算（公式与旧版一致） =====


def _get_shipping_rate_per_kg(logistics_mode: str, config: dict[str, Any]) -> float:
    mode = (logistics_mode or "fbo").lower()
    if mode == "fbs":
        return float(config.get("fbs_shipping_rate_per_kg") or 60)
    if mode == "realfbs":
        return float(config.get("realfbs_shipping_rate_per_kg") or 50)
    return float(config.get("shipping_rate_per_kg") or 80)


def _calculate_shipping(
    weight_g: float,
    length_mm: float,
    width_mm: float,
    height_mm: float,
    logistics_mode: str,
    config: dict[str, Any],
) -> tuple[float, dict[str, Any]]:
    weight_kg = (float(weight_g or 0)) / 1000
    divisor = float(config.get("volumetric_divisor") or 5000)
    vol_weight = (
        (float(length_mm) * float(width_mm) * float(height_mm)) / divisor
        if all([length_mm, width_mm, height_mm]) and divisor
        else 0
    )
    chargeable_kg = max(weight_kg, vol_weight)

    if chargeable_kg <= 0:
        return 0, {
            "weight_kg": 0,
            "volumetric_weight_kg": 0,
            "chargeable_kg": 0,
            "rate": 0,
            "first_weight_kg": 0,
            "first_weight_fee": 0,
            "fee": 0,
        }

    rate = _get_shipping_rate_per_kg(logistics_mode, config)
    first_kg = float(config.get("shipping_first_weight_kg") or 0)
    first_fee = float(config.get("shipping_first_weight_fee") or 0)

    if first_kg > 0 and chargeable_kg <= first_kg:
        fee = first_fee
    elif first_kg > 0:
        fee = first_fee + (chargeable_kg - first_kg) * rate
    else:
        fee = chargeable_kg * rate

    return round(fee, 2), {
        "weight_kg": round(weight_kg, 4),
        "volumetric_weight_kg": round(vol_weight, 4),
        "chargeable_kg": round(chargeable_kg, 4),
        "rate": rate,
        "first_weight_kg": first_kg,
        "first_weight_fee": first_fee,
        "fee": round(fee, 2),
    }


def _get_commission_rate(
    session: Session,
    sell_price_rub: float,
    config: dict[str, Any],
    description_category_id: int | None = None,
    type_id: int | None = None,
) -> tuple[float, CategoryCommission | None]:
    """佣金率：优先类目精确佣金，回退 3 档默认。"""
    cat_comm = get_category_commission(session, description_category_id, type_id)
    if cat_comm and cat_comm.sale_commission_rate is not None:
        return float(cat_comm.sale_commission_rate), cat_comm

    price = float(sell_price_rub or 0)
    t1 = float(config.get("commission_threshold_1") or 1500)
    t2 = float(config.get("commission_threshold_2") or 5000)
    if price <= t1:
        rate = float(config.get("commission_rate_1") or 0.15)
    elif price <= t2:
        rate = float(config.get("commission_rate_2") or 0.12)
    else:
        rate = float(config.get("commission_rate_3") or 0.10)
    return rate, None


# ===== 利润计算 =====


def calculate_profit(
    session: Session,
    sell_price_rub: float,
    cost_cny: float,
    weight_g: float = 0,
    length_mm: float = 0,
    width_mm: float = 0,
    height_mm: float = 0,
    logistics_mode: str = "fbo",
    description_category_id: int | None = None,
    type_id: int | None = None,
    store_currency: str = "RUB",
    exchange_rate: float | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = get_config_dict(session)
    if overrides:
        config = {**config, **overrides}

    if exchange_rate is None:
        exchange_rate = 1.0 if store_currency == "CNY" else float(config.get("exchange_rate_cny_to_rub") or 12.5)

    cost_rub = (float(cost_cny or 0)) * exchange_rate
    shipping_fee, shipping_detail = _calculate_shipping(
        weight_g, length_mm, width_mm, height_mm, logistics_mode, config
    )

    commission_rate, cat_comm = _get_commission_rate(
        session, sell_price_rub, config, description_category_id, type_id
    )
    if overrides and "commission_rate" in overrides:
        try:
            commission_rate = float(overrides["commission_rate"])
            commission_source = "manual_override"
        except (TypeError, ValueError):
            commission_source = "category" if cat_comm else "default_3tier"
    else:
        commission_source = "category" if cat_comm else "default_3tier"
    commission_fee = (float(sell_price_rub or 0)) * commission_rate

    logistics_commission_rate = float(cat_comm.logistics_commission_rate or 0) if cat_comm else 0
    acquisition_rate = float(cat_comm.acquisition_commission_rate or 0) if cat_comm else 0
    if overrides:
        if "logistics_commission_rate" in overrides:
            try:
                logistics_commission_rate = float(overrides["logistics_commission_rate"])
            except (TypeError, ValueError):
                pass
        if "acquisition_rate" in overrides:
            try:
                acquisition_rate = float(overrides["acquisition_rate"])
            except (TypeError, ValueError):
                pass
    logistics_commission_fee = (float(sell_price_rub or 0)) * logistics_commission_rate
    acquisition_fee = (float(sell_price_rub or 0)) * acquisition_rate

    fbo_handling_fee = 0.0
    fbs_handling_fee = 0.0
    if cat_comm:
        if logistics_mode == "fbo":
            fbo_handling_fee = float(cat_comm.fbo_handling_fee or 0)
        elif logistics_mode == "fbs":
            fbs_handling_fee = float(cat_comm.fbs_handling_fee or 0)

    vat_rate = float(config.get("vat_rate") or 0)
    individual_tax_rate = float(config.get("individual_tax_rate") or 0)
    vat_fee = (
        (float(sell_price_rub or 0)) * vat_rate / (1 + vat_rate) if vat_rate > 0 else 0
    )
    gross_profit = (
        (float(sell_price_rub or 0))
        - cost_rub
        - shipping_fee
        - commission_fee
        - logistics_commission_fee
        - acquisition_fee
    )
    individual_tax_fee = gross_profit * individual_tax_rate if individual_tax_rate > 0 else 0

    packaging_fee = float(config.get("packaging_fee") or 0)
    other_cost = float(config.get("other_cost") or 0)
    loss_rate = float(config.get("loss_rate") or 0)
    loss_cost = cost_rub * loss_rate
    return_rate = float(config.get("return_rate") or 0)
    return_cost = (shipping_fee + commission_fee + logistics_commission_fee) * return_rate

    total_cost = (
        cost_rub
        + shipping_fee
        + commission_fee
        + logistics_commission_fee
        + acquisition_fee
        + vat_fee
        + individual_tax_fee
        + packaging_fee
        + other_cost
        + loss_cost
        + return_cost
        + fbo_handling_fee
        + fbs_handling_fee
    )

    profit = (float(sell_price_rub or 0)) - total_cost
    profit_rate = profit / sell_price_rub if sell_price_rub else 0
    profit_margin = profit / total_cost if total_cost > 0 else 0

    return {
        "sell_price": round(float(sell_price_rub or 0), 2),
        "cost_cny": round(float(cost_cny or 0), 2),
        "exchange_rate": exchange_rate,
        "store_currency": store_currency,
        "cost_rub": round(cost_rub, 2),
        "shipping_fee": round(shipping_fee, 2),
        "commission_fee": round(commission_fee, 2),
        "commission_rate": commission_rate,
        "commission_source": commission_source,
        "logistics_commission_fee": round(logistics_commission_fee, 2),
        "logistics_commission_rate": logistics_commission_rate,
        "acquisition_fee": round(acquisition_fee, 2),
        "acquisition_rate": acquisition_rate,
        "fbo_handling_fee": round(fbo_handling_fee, 2),
        "fbs_handling_fee": round(fbs_handling_fee, 2),
        "vat_fee": round(vat_fee, 2),
        "vat_rate": vat_rate,
        "individual_tax_fee": round(individual_tax_fee, 2),
        "individual_tax_rate": individual_tax_rate,
        "packaging_fee": round(packaging_fee, 2),
        "other_cost": round(other_cost, 2),
        "loss_cost": round(loss_cost, 2),
        "loss_rate": loss_rate,
        "return_cost": round(return_cost, 2),
        "return_rate": return_rate,
        "total_cost": round(total_cost, 2),
        "profit": round(profit, 2),
        "profit_rate": round(profit_rate, 4),
        "profit_margin": round(profit_margin, 4),
        "logistics_mode": logistics_mode,
        "shipping_detail": shipping_detail,
    }


# ===== 定价反推 =====


def calculate_price(
    session: Session,
    cost_cny: float,
    weight_g: float = 0,
    length_mm: float = 0,
    width_mm: float = 0,
    height_mm: float = 0,
    logistics_mode: str = "fbo",
    description_category_id: int | None = None,
    type_id: int | None = None,
    target_margin: float | None = None,
    store_currency: str = "RUB",
    exchange_rate: float | None = None,
    old_price_ratio: float | None = None,
    competitor_price_min: float | None = None,
    competitor_price_max: float | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = get_config_dict(session)
    if overrides:
        config = {**config, **overrides}

    if target_margin is None:
        pm = float(config.get("profit_margin") or 1.3)
        target_margin = (pm - 1) / pm if pm > 1 else 0.3
    if old_price_ratio is None:
        old_price_ratio = float(config.get("old_price_ratio") or 1.2)
    if exchange_rate is None:
        exchange_rate = 1.0 if store_currency == "CNY" else float(config.get("exchange_rate_cny_to_rub") or 12.5)

    cost_rub = (float(cost_cny or 0)) * exchange_rate
    _, shipping_detail = _calculate_shipping(
        weight_g, length_mm, width_mm, height_mm, logistics_mode, config
    )
    shipping_fee = shipping_detail["fee"]
    packaging_fee = float(config.get("packaging_fee") or 0)
    other_cost = float(config.get("other_cost") or 0)
    loss_rate = float(config.get("loss_rate") or 0)
    loss_cost = cost_rub * loss_rate

    fixed_cost = cost_rub + shipping_fee + packaging_fee + other_cost + loss_cost

    cat_comm = get_category_commission(session, description_category_id, type_id)
    if cat_comm:
        est_commission_rate = float(cat_comm.sale_commission_rate or 0.12)
        logistics_comm_rate = float(cat_comm.logistics_commission_rate or 0)
        acquisition_rate = float(cat_comm.acquisition_commission_rate or 0)
        if logistics_mode == "fbo":
            handling_fee = float(cat_comm.fbo_handling_fee or 0)
        elif logistics_mode == "fbs":
            handling_fee = float(cat_comm.fbs_handling_fee or 0)
        else:
            handling_fee = 0
        commission_source = "category"
    else:
        est_commission_rate = float(config.get("commission_rate_2") or 0.12)
        logistics_comm_rate = 0
        acquisition_rate = 0
        handling_fee = 0
        commission_source = "default"

    vat_rate = float(config.get("vat_rate") or 0)
    individual_tax_rate = float(config.get("individual_tax_rate") or 0)
    return_rate = float(config.get("return_rate") or 0)

    variable_rate = (
        est_commission_rate
        + logistics_comm_rate
        + acquisition_rate
        + vat_rate
        + individual_tax_rate
        + return_rate * (est_commission_rate + logistics_comm_rate)
    )
    denominator = 1 - variable_rate - target_margin
    if denominator <= 0:
        suggested_price = fixed_cost * (1 + target_margin)
    else:
        suggested_price = (fixed_cost + handling_fee) / denominator

    competitor_status = None
    if competitor_price_min and competitor_price_max:
        if suggested_price < competitor_price_min:
            competitor_status = "below_market"
        elif suggested_price > competitor_price_max:
            competitor_status = "above_market"
        else:
            competitor_status = "in_range"

    profit_detail = calculate_profit(
        session,
        suggested_price,
        cost_cny,
        weight_g,
        length_mm,
        width_mm,
        height_mm,
        logistics_mode,
        description_category_id,
        type_id,
        store_currency,
        exchange_rate,
        overrides,
    )

    old_price = suggested_price * old_price_ratio

    return {
        "suggested_price": round(suggested_price, 2),
        "old_price": round(old_price, 2),
        "profit": profit_detail["profit"],
        "profit_rate": profit_detail["profit_rate"],
        "profit_margin": profit_detail["profit_margin"],
        "target_margin": round(target_margin, 4),
        "old_price_ratio": old_price_ratio,
        "competitor_price_min": competitor_price_min,
        "competitor_price_max": competitor_price_max,
        "competitor_status": competitor_status,
        "cost_breakdown": {
            "cost_rub": round(cost_rub, 2),
            "shipping_fee": round(shipping_fee, 2),
            "shipping_detail": shipping_detail,
            "packaging_fee": round(packaging_fee, 2),
            "other_cost": round(other_cost, 2),
            "loss_cost": round(loss_cost, 2),
            "handling_fee": round(handling_fee, 2),
            "est_commission_rate": est_commission_rate,
            "logistics_comm_rate": logistics_comm_rate,
            "acquisition_rate": acquisition_rate,
            "vat_rate": vat_rate,
            "individual_tax_rate": individual_tax_rate,
            "return_rate": return_rate,
            "variable_rate": round(variable_rate, 4),
            "fixed_cost": round(fixed_cost, 2),
        },
        "logistics_mode": logistics_mode,
        "store_currency": store_currency,
        "exchange_rate": exchange_rate,
        "commission_source": commission_source,
    }


# ===== 定价历史 =====


def save_history(
    session: Session,
    *,
    product_id: str | None,
    source: str,
    params: dict[str, Any],
    result: dict[str, Any],
) -> None:
    session.add(
        PricingHistory(
            product_id=product_id,
            source=source,
            cost_cny=params.get("cost_cny", 0) or 0,
            weight_g=params.get("weight_g", 0) or 0,
            length_mm=params.get("length_mm", 0) or 0,
            width_mm=params.get("width_mm", 0) or 0,
            height_mm=params.get("height_mm", 0) or 0,
            description_category_id=params.get("description_category_id"),
            type_id=params.get("type_id"),
            logistics_mode=params.get("logistics_mode", "fbo"),
            target_margin=params.get("target_margin"),
            suggested_price=result.get("suggested_price"),
            old_price=result.get("old_price"),
            profit=result.get("profit"),
            profit_rate=result.get("profit_rate"),
            cost_breakdown=json.dumps(result.get("cost_breakdown") or {}, ensure_ascii=False),
        )
    )
    session.flush()


def history_dict(row: PricingHistory) -> dict[str, Any]:
    breakdown: Any = None
    if row.cost_breakdown:
        try:
            breakdown = json.loads(row.cost_breakdown)
        except (TypeError, ValueError):
            breakdown = None
    return {
        "id": row.id,
        "product_id": row.product_id,
        "source": row.source,
        "cost_cny": row.cost_cny,
        "weight_g": row.weight_g,
        "length_mm": row.length_mm,
        "width_mm": row.width_mm,
        "height_mm": row.height_mm,
        "description_category_id": row.description_category_id,
        "type_id": row.type_id,
        "logistics_mode": row.logistics_mode,
        "target_margin": row.target_margin,
        "suggested_price": row.suggested_price,
        "old_price": row.old_price,
        "profit": row.profit,
        "profit_rate": row.profit_rate,
        "cost_breakdown": breakdown,
        "created_at": row.created_at.isoformat(sep=" ", timespec="seconds") if row.created_at else None,
    }


def list_history(
    session: Session, product_id: str | None = None, limit: int = 20, offset: int = 0
) -> list[dict[str, Any]]:
    query = select(PricingHistory)
    if product_id:
        query = query.where(PricingHistory.product_id == product_id)
    rows = session.scalars(
        query.order_by(PricingHistory.created_at.desc(), PricingHistory.id.desc()).limit(limit).offset(offset)
    )
    return [history_dict(row) for row in rows]
