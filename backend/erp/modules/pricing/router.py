"""定价模块 API：计算、配置、类目佣金、汇率、历史。

路径自旧版 /api/config/pricing 等收敛到 /api/pricing/* 模块前缀下；
旧路径以兼容别名保留（前端采集编辑器等存量代码直接调用）。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service

router = APIRouter(prefix="/api/pricing", tags=["pricing"])
legacy_router = APIRouter(tags=["pricing-legacy"])


class ProfitRequest(BaseModel):
    sellPriceRub: float = Field(gt=0)
    costCny: float = 0
    weightG: float = 0
    lengthMm: float = 0
    widthMm: float = 0
    heightMm: float = 0
    logisticsMode: str = "fbo"
    descriptionCategoryId: int | None = None
    typeId: int | None = None
    storeCurrency: Literal["CNY", "RUB"] | None = None
    exchangeRate: float | None = None
    overrides: dict[str, Any] | None = None


class CalculateRequest(BaseModel):
    costCny: float = Field(gt=0)
    weightG: float = 0
    lengthMm: float = 0
    widthMm: float = 0
    heightMm: float = 0
    logisticsMode: str = "fbo"
    descriptionCategoryId: int | None = None
    typeId: int | None = None
    targetMargin: float | None = None
    storeCurrency: Literal["CNY", "RUB"] | None = None
    exchangeRate: float | None = None
    oldPriceRatio: float | None = None
    competitorPriceMin: float | None = None
    competitorPriceMax: float | None = None
    productId: str | None = None
    overrides: dict[str, Any] | None = None


class ExchangeRateUpdate(BaseModel):
    rate: float = Field(gt=0)


def _resolve_currency(request_currency: str | None, session: Session) -> str:
    # 权威来源：第一个 active 店铺的币种（store 模块注册的 provider），
    # 无店铺时回退 pricing_config.default_currency —— 与旧 _get_store_currency 行为一致
    return request_currency or service.resolve_default_currency(session)


# ===== 定价配置 =====


@router.get("/config", summary="读取定价配置")
def get_config(session: Session = Depends(get_session)) -> dict[str, Any]:
    config = service.get_config_dict(session)
    currency = config.get("default_currency") or "CNY"
    config["storeCurrency"] = currency
    config["effectiveExchangeRate"] = (
        1.0 if currency == "CNY" else float(config.get("exchange_rate_cny_to_rub") or 12.5)
    )
    return config


CONFIG_FIELD_MAP = {
    "exchangeRateCnyToRub": "exchange_rate_cny_to_rub",
    "profitMargin": "profit_margin",
    "oldPriceRatio": "old_price_ratio",
    "commissionRate1": "commission_rate_1",
    "commissionRate2": "commission_rate_2",
    "commissionRate3": "commission_rate_3",
    "commissionThreshold1": "commission_threshold_1",
    "commissionThreshold2": "commission_threshold_2",
    "shippingRatePerKg": "shipping_rate_per_kg",
    "shippingFirstWeightKg": "shipping_first_weight_kg",
    "shippingFirstWeightFee": "shipping_first_weight_fee",
    "fbsShippingRatePerKg": "fbs_shipping_rate_per_kg",
    "realfbsShippingRatePerKg": "realfbs_shipping_rate_per_kg",
    "volumetricDivisor": "volumetric_divisor",
    "vatRate": "vat_rate",
    "individualTaxRate": "individual_tax_rate",
    "returnRate": "return_rate",
    "lossRate": "loss_rate",
    "packagingFee": "packaging_fee",
    "otherCost": "other_cost",
    "defaultCurrency": "default_currency",
}

RATE_FIELDS_0_1 = (
    "commission_rate_1",
    "commission_rate_2",
    "commission_rate_3",
    "vat_rate",
    "individual_tax_rate",
    "return_rate",
    "loss_rate",
)


class ConfigUpdate(BaseModel):
    data: dict[str, Any]


@router.put("/config", summary="更新定价配置")
def update_config(body: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for camel, snake in CONFIG_FIELD_MAP.items():
        if camel in body:
            updates[snake] = body[camel]

    if "exchange_rate_cny_to_rub" in updates and float(updates["exchange_rate_cny_to_rub"]) <= 0:
        raise HTTPException(status_code=400, detail="汇率必须大于0")
    if "profit_margin" in updates and float(updates["profit_margin"]) <= 1:
        raise HTTPException(status_code=400, detail="利润系数必须大于1")
    if "old_price_ratio" in updates and float(updates["old_price_ratio"]) <= 1:
        raise HTTPException(status_code=400, detail="划线价系数必须大于1")
    for key in RATE_FIELDS_0_1:
        if key in updates and not (0 <= float(updates[key]) <= 1):
            raise HTTPException(status_code=400, detail=f"{key} 必须在 0-1 之间")

    if not updates:
        raise HTTPException(status_code=400, detail="无有效更新字段")

    config = service.update_config(session, updates)
    currency = config.get("default_currency") or "CNY"
    config["storeCurrency"] = currency
    config["effectiveExchangeRate"] = (
        1.0 if currency == "CNY" else float(config.get("exchange_rate_cny_to_rub") or 12.5)
    )
    return config


# ===== 汇率 =====


@router.get("/exchange-rate", summary="当前 CNY→RUB 汇率")
def get_exchange_rate(session: Session = Depends(get_session)) -> dict[str, Any]:
    config = service.get_config_dict(session)
    return {
        "currencyFrom": "CNY",
        "currencyTo": "RUB",
        "rate": float(config.get("exchange_rate_cny_to_rub") or 12.5),
    }


@router.post("/exchange-rate", summary="更新 CNY→RUB 汇率")
def update_exchange_rate(
    body: ExchangeRateUpdate, session: Session = Depends(get_session)
) -> dict[str, Any]:
    config = service.update_config(session, {"exchange_rate_cny_to_rub": body.rate})
    return {"currencyFrom": "CNY", "currencyTo": "RUB", "rate": float(config["exchange_rate_cny_to_rub"])}


# ===== 计算 =====


@router.post("/calculate", summary="反推建议售价")
def calculate(body: CalculateRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    store_currency = _resolve_currency(body.storeCurrency, session)
    result = service.calculate_price(
        session,
        cost_cny=body.costCny,
        weight_g=body.weightG,
        length_mm=body.lengthMm,
        width_mm=body.widthMm,
        height_mm=body.heightMm,
        logistics_mode=body.logisticsMode or "fbo",
        description_category_id=body.descriptionCategoryId,
        type_id=body.typeId,
        target_margin=body.targetMargin,
        store_currency=store_currency,
        exchange_rate=body.exchangeRate,
        old_price_ratio=body.oldPriceRatio,
        competitor_price_min=body.competitorPriceMin,
        competitor_price_max=body.competitorPriceMax,
        overrides=body.overrides,
    )
    service.save_history(
        session,
        product_id=body.productId,
        source="calculator",
        params={
            "cost_cny": body.costCny,
            "weight_g": body.weightG,
            "length_mm": body.lengthMm,
            "width_mm": body.widthMm,
            "height_mm": body.heightMm,
            "description_category_id": body.descriptionCategoryId,
            "type_id": body.typeId,
            "logistics_mode": body.logisticsMode,
            "target_margin": body.targetMargin,
        },
        result=result,
    )
    return result


@router.post("/profit", summary="计算给定售价的利润分解")
def profit(body: ProfitRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    store_currency = _resolve_currency(body.storeCurrency, session)
    return service.calculate_profit(
        session,
        sell_price_rub=body.sellPriceRub,
        cost_cny=body.costCny,
        weight_g=body.weightG,
        length_mm=body.lengthMm,
        width_mm=body.widthMm,
        height_mm=body.heightMm,
        logistics_mode=body.logisticsMode or "fbo",
        description_category_id=body.descriptionCategoryId,
        type_id=body.typeId,
        store_currency=store_currency,
        exchange_rate=body.exchangeRate,
        overrides=body.overrides,
    )


# ===== 类目佣金 =====


@router.get("/categories/{description_category_id}/commission", summary="查询类目佣金率")
def get_commission(
    description_category_id: int,
    typeId: int | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    row = service.get_category_commission(session, description_category_id, typeId)
    if row:
        return {**service.commission_dict(row), "source": "category", "matched": True}
    config = service.get_config_dict(session)
    return {
        "description_category_id": description_category_id,
        "type_id": typeId or 0,
        "sale_commission_rate": None,
        "logistics_commission_rate": 0,
        "acquisition_commission_rate": 0,
        "fbo_handling_fee": 0,
        "fbs_handling_fee": 0,
        "source": "default",
        "matched": False,
        "default_3tier": {
            "rate_1": config.get("commission_rate_1", 0.15),
            "rate_2": config.get("commission_rate_2", 0.12),
            "rate_3": config.get("commission_rate_3", 0.10),
            "threshold_1": config.get("commission_threshold_1", 1500),
            "threshold_2": config.get("commission_threshold_2", 5000),
        },
    }


class CommissionUpdate(BaseModel):
    typeId: int = 0
    saleCommissionRate: float = 0.15
    logisticsCommissionRate: float = 0
    acquisitionCommissionRate: float = 0
    fboHandlingFee: float = 0
    fbsHandlingFee: float = 0
    source: str = "manual"


@router.put("/categories/{description_category_id}/commission", summary="更新类目佣金率")
def update_commission(
    description_category_id: int, body: CommissionUpdate, session: Session = Depends(get_session)
) -> dict[str, Any]:
    row = service.upsert_category_commission(
        session,
        description_category_id,
        body.typeId,
        sale_commission_rate=body.saleCommissionRate,
        logistics_commission_rate=body.logisticsCommissionRate,
        acquisition_commission_rate=body.acquisitionCommissionRate,
        fbo_handling_fee=body.fboHandlingFee,
        fbs_handling_fee=body.fbsHandlingFee,
        source=body.source,
    )
    return service.commission_dict(row)


# ===== 定价历史 =====


@router.get("/history", summary="定价历史")
def history(
    productId: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    items = service.list_history(session, product_id=productId, limit=limit, offset=offset)
    return {"list": items, "total": len(items)}


# ===== 旧路径兼容别名 =====
# 老版采集编辑器等存量前端直接调用这些路径，保留以免迁移期二次改动。


@legacy_router.get("/api/config/pricing", summary="读取定价配置（旧路径）")
def legacy_get_config(session: Session = Depends(get_session)) -> dict[str, Any]:
    return get_config(session)


@legacy_router.put("/api/config/pricing", summary="更新定价配置（旧路径）")
def legacy_update_config(
    body: dict[str, Any], session: Session = Depends(get_session)
) -> dict[str, Any]:
    return update_config(body, session)


@legacy_router.get(
    "/api/categories/{description_category_id}/commission", summary="查询类目佣金率（旧路径）"
)
def legacy_get_commission(
    description_category_id: int,
    typeId: int | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return get_commission(description_category_id, typeId, session)
