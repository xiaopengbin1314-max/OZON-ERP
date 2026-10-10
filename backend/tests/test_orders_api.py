"""订单模块测试：拉取落库（mock Ozon）、列表筛选、统计、幂等 upsert。"""
from __future__ import annotations

from datetime import datetime

from erp.modules.store.models import Store


def _make_store(api_client):
    return api_client.post(
        "/api/stores",
        json={
            "storeId": "ord-store-1", "alias": "订单店", "currency": "CNY",
            "clientId": "ord-cid-1", "apiKey": "ord-key-1", "authStatus": "active",
        },
    ).json()


SAMPLE_POSTING = {
    "posting_number": "12345-0001-1",
    "order_id": 900001,
    "order_number": "12345-0001",
    "status": "awaiting_packaging",
    "substatus": "",
    "created_at": "2026-10-09T10:00:00Z",
    "in_process_at": "2026-10-09T10:05:00Z",
    "shipment_date": "2026-10-11T10:00:00Z",
    "currency_code": "CNY",
    "tracking_number": "TRK0001",
    "customer": {"name": "张三"},
    "products": [
        {"name": "折叠露营灯", "offer_id": "OF-1", "sku": 1001, "quantity": 2, "price": "199.00", "currency_code": "CNY"},
        {"name": "备用电池", "offer_id": "OF-2", "sku": 1002, "quantity": 1, "price": "50.00", "currency_code": "CNY"},
    ],
}


def test_order_sync_upsert_list_stats(api_client, db_session, monkeypatch):
    _make_store(api_client)

    from erp.modules.orders import service as order_service
    from erp.shared import ozon_client

    monkeypatch.setattr(
        ozon_client, "list_all_postings",
        lambda **kwargs: [SAMPLE_POSTING],
    )
    # upsert 内部通过 store_service.get_store_credentials 取凭据，测试库已配好

    synced = api_client.post("/api/orders/sync", json={"days": 14})
    assert synced.status_code == 200, synced.text
    assert synced.json()["total"] == 1

    listed = api_client.get("/api/orders").json()
    assert listed["total"] == 1
    row = listed["list"][0]
    assert row["postingNumber"] == "12345-0001-1"
    assert row["status"] == "awaiting_packaging"
    assert row["statusLabel"] == "等待备货"
    assert row["productsCount"] == 3
    assert row["totalPrice"] == 448.0  # 199*2 + 50
    assert row["customerName"] == "张三"
    assert "折叠露营灯" in row["itemsSummary"]

    stats = api_client.get("/api/orders/stats").json()
    assert stats["total"] == 1
    assert stats["byStatus"]["awaiting_packaging"] == 1
    assert stats["byLabel"]["等待备货"] == 1

    # 幂等：再同步一次不新增行
    api_client.post("/api/orders/sync", json={"days": 14})
    assert api_client.get("/api/orders").json()["total"] == 1

    # 关键词筛选
    hit = api_client.get("/api/orders", params={"keyword": "露营灯"}).json()
    assert hit["total"] == 1
    miss = api_client.get("/api/orders", params={"keyword": "不存在"}).json()
    assert miss["total"] == 0


def test_order_sync_skips_store_without_credentials(api_client, monkeypatch):
    """没有 client_id/api_key 的店铺不进入拉取范围，不会被当成失败项。"""
    api_client.post("/api/stores", json={"storeId": "ord-store-2", "alias": "无密钥店"})
    from erp.shared import ozon_client

    monkeypatch.setattr(ozon_client, "list_all_postings", lambda **kwargs: [])

    result = api_client.post("/api/orders/sync", json={"days": 7}).json()
    store_ids = [s["storeId"] for s in result["stores"]]
    assert "ord-store-2" not in store_ids
    assert result["total"] == 0


def test_order_stores_endpoint(api_client):
    _make_store(api_client)
    data = api_client.get("/api/orders/stores").json()
    assert any(s["storeId"] == "ord-store-1" for s in data["list"])
