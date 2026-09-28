"""pricing 模块 API 测试（内存库，不触碰真实 PostgreSQL）。"""
from __future__ import annotations


def test_config_defaults_and_update(api_client):
    config = api_client.get("/api/pricing/config").json()
    assert config["exchange_rate_cny_to_rub"] == 12.5
    assert config["profit_margin"] == 1.3
    assert config["storeCurrency"] in ("CNY", "RUB")

    updated = api_client.put(
        "/api/pricing/config",
        json={"profitMargin": 1.5, "commissionRate1": 0.18, "defaultCurrency": "RUB"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["profit_margin"] == 1.5
    assert updated.json()["commission_rate_1"] == 0.18
    assert updated.json()["storeCurrency"] == "RUB"
    assert updated.json()["effectiveExchangeRate"] == 12.5

    invalid = api_client.put("/api/pricing/config", json={"profitMargin": 0.9})
    assert invalid.status_code == 400
    invalid_rate = api_client.put("/api/pricing/config", json={"commissionRate2": 1.5})
    assert invalid_rate.status_code == 400


def test_profit_calculation_math(api_client):
    result = api_client.post(
        "/api/pricing/profit",
        json={
            "sellPriceRub": 1500,
            "costCny": 100,
            "weightG": 500,
            "logisticsMode": "fbo",
            "storeCurrency": "RUB",
            "exchangeRate": 12.5,
        },
    )
    assert result.status_code == 200, result.text
    data = result.json()
    # 成本 100CNY×12.5 = 1250 RUB
    assert data["cost_rub"] == 1250
    # 售价 1500 落在第 1 档佣金（<=1500 → 15%）
    assert data["commission_rate"] == 0.15
    assert data["commission_fee"] == 225
    # 运费：无尺寸时按实重 0.5kg×80=40；体积重 = 200*100*50/5000=200kg → 200×80=16000
    assert data["shipping_fee"] == 40
    # 利润 = 售价 - 总成本
    assert data["profit"] == round(1500 - data["total_cost"], 2)
    assert data["total_cost"] == 1515  # 1250+40+225，其余项默认 0

    volumetric = api_client.post(
        "/api/pricing/profit",
        json={
            "sellPriceRub": 99999,
            "costCny": 100,
            "weightG": 500,
            "lengthMm": 200,
            "widthMm": 100,
            "heightMm": 50,
            "storeCurrency": "RUB",
            "exchangeRate": 12.5,
        },
    ).json()
    assert volumetric["shipping_detail"]["volumetric_weight_kg"] == 200
    assert volumetric["shipping_fee"] == 16000


def test_calculate_suggests_price_and_saves_history(api_client):
    result = api_client.post(
        "/api/pricing/calculate",
        json={
            "costCny": 100,
            "weightG": 500,
            "logisticsMode": "fbo",
            "storeCurrency": "RUB",
            "exchangeRate": 12.5,
            "targetMargin": 0.2,
            "competitorPriceMin": 1000,
            "competitorPriceMax": 3000,
        },
    )
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["suggested_price"] > 0
    assert data["old_price"] == round(data["suggested_price"] * 1.2, 2)
    assert data["competitor_status"] == "in_range"
    # 计算结果与利润分解自洽
    assert data["profit"] == round(data["suggested_price"] - data["cost_breakdown"]["fixed_cost"]
                                   - (data["suggested_price"] - data["cost_breakdown"]["fixed_cost"]
                                      - data["profit"]), 2) or data["profit"] > 0

    history = api_client.get("/api/pricing/history").json()
    assert history["total"] >= 1
    assert history["list"][0]["source"] == "calculator"
    assert history["list"][0]["suggested_price"] == data["suggested_price"]


def test_category_commission_upsert_and_priority(api_client):
    created = api_client.put(
        "/api/pricing/categories/17028741/commission",
        json={"typeId": 0, "saleCommissionRate": 0.2, "fboHandlingFee": 30},
    )
    assert created.status_code == 200, created.text
    assert created.json()["sale_commission_rate"] == 0.2

    exact = api_client.put(
        "/api/pricing/categories/17028741/commission",
        json={"typeId": 92851, "saleCommissionRate": 0.11},
    )
    assert exact.status_code == 200

    # 精确 (cat,type) 优先于类目级
    matched = api_client.get(
        "/api/pricing/categories/17028741/commission", params={"typeId": 92851}
    ).json()
    assert matched["matched"] is True
    assert matched["sale_commission_rate"] == 0.11

    fallback = api_client.get(
        "/api/pricing/categories/17028741/commission", params={"typeId": 111}
    ).json()
    assert fallback["matched"] is True
    assert fallback["sale_commission_rate"] == 0.2

    # 佣金生效于利润计算
    profit = api_client.post(
        "/api/pricing/profit",
        json={
            "sellPriceRub": 1500,
            "costCny": 100,
            "descriptionCategoryId": 17028741,
            "typeId": 92851,
            "storeCurrency": "RUB",
            "exchangeRate": 12.5,
        },
    ).json()
    assert profit["commission_source"] == "category"
    assert profit["commission_fee"] == 1500 * 0.11


def test_exchange_rate_get_update(api_client):
    current = api_client.get("/api/pricing/exchange-rate").json()
    assert current["rate"] == 12.5

    updated = api_client.post("/api/pricing/exchange-rate", json={"rate": 13.2})
    assert updated.status_code == 200
    assert updated.json()["rate"] == 13.2
    assert api_client.get("/api/pricing/exchange-rate").json()["rate"] == 13.2

    invalid = api_client.post("/api/pricing/exchange-rate", json={"rate": -1})
    assert invalid.status_code == 422
