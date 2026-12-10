"""online_products 模块测试（Ozon HTTP 全部 mock）。"""
from __future__ import annotations

from erp.modules.online_products import service
from erp.shared import ozon_client


def _create_active_store(api_client):
    return api_client.post(
        "/api/stores",
        json={
            "storeId": "store-1",
            "alias": "测试店铺",
            "currency": "RUB",
            "clientId": "cid-1",
            "apiKey": "key-1",
            "authStatus": "active",
        },
    ).json()


def _ozon_info(product_id="1001", offer_id="offer-1"):
    return {
        "id": product_id,
        "offer_id": offer_id,
        "name": "测试商品",
        "primary_image": ["https://img.example/1.jpg"],
        "price": "1200",
        "old_price": "1500",
        "stocks": {"stocks": [{"present": 7}]},
        "sources": [{"source": "ozon", "count": 9}],
        "description_category_id": 17028741,
        "sku": 5678,
        "status": "active",
    }


def test_from_ozon_info_and_local_crud(api_client, db_session):
    payload = service.from_ozon_info(_ozon_info(), store_name="测试店铺", store_id=1)
    item = service.upsert(db_session, payload)
    assert item["sku"] == "offer-1"
    assert item["status"] == "onsale"
    assert item["price"] == 1200
    assert item["originalPrice"] == 1500
    assert item["stock"] == 7
    assert item["sales"] == 9

    updated = service.upsert(db_session, {"ozon_product_id": "1001", "title": "新版标题", "stock": 12})
    assert updated["id"] == item["id"]
    assert updated["title"] == "新版标题"
    assert updated["stock"] == 12
    assert updated["price"] == 1200

    listing = api_client.get("/api/online-products", params={"keyword": "新版"}).json()
    assert listing["total"] == 1
    assert listing["list"][0]["group"] == "未分组"

    local = api_client.put(f"/api/online-products/{item['id']}", json={"group": "3C", "note": "人工备注"})
    assert local.status_code == 200
    assert local.json()["group"] == "3C"
    assert local.json()["note"] == "人工备注"

    stats = api_client.get("/api/online-products/stats").json()
    assert stats["stats"]["onsale"] == 1
    assert stats["total"] == 1

    batch = api_client.post("/api/online-products/batch/update", json={"ids": [item["id"]], "updates": {"status": "offline"}})
    assert batch.json()["affected"] == 1
    assert api_client.get(f"/api/online-products/{item['id']}").json()["status"] == "offline"

    deleted = api_client.delete(f"/api/online-products/{item['id']}")
    assert deleted.status_code == 200


def test_sync_full_and_orphan_cleanup(api_client, monkeypatch):
    store = _create_active_store(api_client)
    monkeypatch.setattr(ozon_client, "list_all_products", lambda **kw: [{"product_id": "1001"}, {"product_id": "1002"}])
    monkeypatch.setattr(ozon_client, "get_product_info_list", lambda ids, **kw: [_ozon_info(str(pid), f"offer-{pid}") for pid in ids])
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", lambda *a, **kw: [{"sku": 5678, "rating": 88.5}])
    monkeypatch.setattr(ozon_client, "get_product_stocks", lambda **kw: [])

    synced = api_client.post("/api/online-products/sync", json={"storeId": str(store["id"])}).json()
    assert synced["total"] == 2
    assert synced["inserted"] == 2
    assert synced["failed"] == 0

    listed = api_client.get("/api/online-products").json()
    assert listed["total"] == 2
    assert all(row["storeId"] == store["id"] for row in listed["list"])

    monkeypatch.setattr(ozon_client, "list_all_products", lambda **kw: [{"product_id": "1001"}])
    synced2 = api_client.post("/api/online-products/sync", json={"storeId": str(store["id"])}).json()
    assert synced2["orphanDeleted"] == 1
    assert api_client.get("/api/online-products").json()["total"] == 1


def test_price_stock_push_and_single_sync(api_client, monkeypatch):
    store = _create_active_store(api_client)
    monkeypatch.setattr(ozon_client, "list_all_products", lambda **kw: [{"product_id": "1001"}])
    monkeypatch.setattr(ozon_client, "get_product_info_list", lambda ids, **kw: [_ozon_info()])
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", lambda *a, **kw: [])
    monkeypatch.setattr(ozon_client, "get_product_stocks", lambda **kw: [])
    api_client.post("/api/online-products/sync", json={"storeId": str(store["id"])})
    item = api_client.get("/api/online-products").json()["list"][0]

    sent = {}
    def capture_prices(items, **kw):
        sent["price"] = items
        return {}
    monkeypatch.setattr(ozon_client, "update_prices", capture_prices)
    price = api_client.put(f"/api/online-products/{item['id']}/price", json={"price": 1300, "oldPrice": 1600})
    assert price.status_code == 200
    assert price.json()["price"] == 1300
    assert sent["price"][0]["price"]["price"] == "1300.00"
    assert sent["price"][0]["price"]["old_price"] == "1600.00"

    def capture_stocks(items, **kw):
        sent["stock"] = items
        return {}
    monkeypatch.setattr(ozon_client, "update_stocks", capture_stocks)
    stock = api_client.put(f"/api/online-products/{item['id']}/stock", json={"stock": 25})
    assert stock.status_code == 200
    assert stock.json()["stock"] == 25
    # /v2/products/stocks 用整数 stock（旧式 {present,reserved} 已随端点下线）
    assert sent["stock"][0]["stock"] == 25

    refreshed = _ozon_info("1001", "offer-1")
    refreshed["name"] = "远端更新标题"
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kw: refreshed)
    single = api_client.post(f"/api/online-products/{item['id']}/sync")
    assert single.status_code == 200
    assert single.json()["title"] == "远端更新标题"


def test_edit_data_reverse_and_submit(api_client, monkeypatch):
    """反向编辑：GET 还原成编辑器结构，PUT 复用 publish payload 提交回 Ozon。"""
    store = _create_active_store(api_client)
    monkeypatch.setattr(ozon_client, "list_all_products", lambda **kw: [{"product_id": "1001"}])
    monkeypatch.setattr(ozon_client, "get_product_info_list", lambda ids, **kw: [_ozon_info()])
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", lambda *a, **kw: [])
    monkeypatch.setattr(ozon_client, "get_product_stocks", lambda **kw: [])
    api_client.post("/api/online-products/sync", json={"storeId": str(store["id"])})
    item = api_client.get("/api/online-products").json()["list"][0]

    # 反向读取依赖 Ozon 详情 + 属性 + 描述
    monkeypatch.setattr(
        ozon_client,
        "get_product_info",
        lambda **kw: {
            "id": "1001",
            "offer_id": "offer-1",
            "name": "反向商品",
            "sku": 5678,
            "price": "1200",
            "old_price": "1500",
            "stocks": {"stocks": [{"present": 7}]},
            "primary_image": ["https://img.example/1.jpg"],
            "width": 100, "height": 50, "depth": 200,
            "weight": 300, "dimension_unit": "mm", "weight_unit": "g",
        },
    )
    monkeypatch.setattr(
        ozon_client,
        "get_product_attributes",
        lambda *a, **kw: [
            {
                "sku": 5678,
                "description_category_id": 17028741,
                "type_id": 91565,
                "attributes": [
                    {"id": 10096, "values": [{"value": "черный", "dictionary_value_id": 61575}]},
                    {"id": 11254, "values": [{"value": '{"content":[{"src":"https://img.example/d1.jpg"}]}'}]},
                    {"id": 85, "values": [{"value": "Acme"}]},
                ],
            }
        ],
    )
    monkeypatch.setattr(ozon_client, "get_product_description", lambda *a, **kw: {"description": "商品描述"})
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: [])
    monkeypatch.setattr(
        "erp.modules.category.sync.get_category_tree_bilingual", lambda *a, **kw: []
    )

    reverse = api_client.get(f"/api/online-products/{item['id']}/edit-data")
    assert reverse.status_code == 200
    data = reverse.json()
    assert data["_editorMode"] == "online"
    assert data["onlineProductId"] == str(item["id"])
    assert data["offerId"] == "offer-1"
    assert data["ozonProductId"] == "1001"
    assert data["stock"] == 7
    assert data["price"] == 1200
    assert data["dimensions"]["length"] == 200
    assert data["typeId"] == 91565
    assert "https://img.example/1.jpg" in data["images"]
    assert "https://img.example/d1.jpg" in data["detailImages"]
    assert len(data["skus"]) == 1
    assert data["skus"][0]["offerId"] == "offer-1"

    # 提交：只允许更新原 offer_id
    submitted = []
    monkeypatch.setattr(ozon_client, "import_products", lambda items, **kw: submitted.append(items) or {"result": {"task_id": 99}})
    ok = api_client.put(
        f"/api/online-products/{item['id']}/edit-data",
        json={
            "title": "改后的标题",
            "descriptionCategoryId": 17028741,
            "typeId": 91565,
            "images": ["https://img.example/new.jpg"],
            "price": 1300,
            "skus": [{"offerId": "offer-1", "price": 1300, "stock": 5}],
            "attributes": [{"id": 85, "value": "Acme"}],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["taskId"] == 99
    assert len(submitted) == 1
    assert submitted[0][0]["offer_id"] == "offer-1"

    # 换了 offer_id 必须拒绝
    bad = api_client.put(
        f"/api/online-products/{item['id']}/edit-data",
        json={"title": "x", "skus": [{"offerId": "other-offer"}]},
    )
    assert bad.status_code == 502
    assert "offer_id" in bad.json()["detail"]


def test_edit_data_errors(api_client, db_session):
    """商品不存在返回 404；未配置 Ozon 凭证返回 401。"""
    assert api_client.get("/api/online-products/9999/edit-data").status_code == 404
    assert api_client.put("/api/online-products/9999/edit-data", json={}).status_code == 404

    # store_id 为空 → 店铺模块无凭证 → 401
    item = service.upsert(db_session, service.from_ozon_info(_ozon_info(), store_name="无凭证店铺"))
    db_session.commit()  # 测试库与请求会话共用连接，未提交的造数会被请求收尾回滚
    assert api_client.get(f"/api/online-products/{item['id']}/edit-data").status_code == 401
    saved = api_client.put(f"/api/online-products/{item['id']}/edit-data", json={"skus": []})
    assert saved.status_code == 401

def test_per_warehouse_stock_and_price_detail_sync(api_client, monkeypatch):
    """BCS 口径：分仓 stocks_json + 同步回填 price_detail + 按仓推送库存。"""
    store = _create_active_store(api_client)
    info = _ozon_info()
    info["stocks"] = {"stocks": [
        {"present": 5000, "warehouse_id": 11, "name": "OGL"},
        {"present": 0, "warehouse_id": 22, "name": "ural", "type": "rFBS"},
    ]}
    monkeypatch.setattr(ozon_client, "list_all_products", lambda **kw: [{"product_id": "1001"}])
    monkeypatch.setattr(ozon_client, "get_product_info_list", lambda ids, **kw: [info])
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", lambda *a, **kw: [])
    monkeypatch.setattr(ozon_client, "get_product_stocks", lambda **kw: [{"product_id": 1001, "offer_id": "offer-1", "stocks": [{"type": "fbs", "present": 5000, "warehouse_ids": []}, {"type": "rfbs", "present": 0, "warehouse_ids": []}]}])
    monkeypatch.setattr(ozon_client, "list_warehouses", lambda **kw: {"warehouses": [{"warehouse_id": 11, "name": "OGL", "status": "created", "warehouse_type": "ogl"}, {"warehouse_id": 22, "name": "ural", "status": "created", "warehouse_type": "rfbs", "is_rfbs": True}]})
    monkeypatch.setattr(ozon_client, "get_product_prices", lambda **kw: [{
        "offer_id": "offer-1", "product_id": 1001,
        "price": {"price": "1200", "old_price": "1500", "marketing_seller_price": "1180", "min_price": "1100", "currency_code": "CNY", "auto_action_enabled": True},
        "commissions": {},
        "price_indexes": {"color_index": "COLOR_INDEX_RED", "external_index_data": {"min_price": 900}},
        "marketing_actions": {"current_period_to": "2026-12-18 12:59"},
    }])
    api_client.post("/api/online-products/sync", json={"storeId": str(store["id"])})
    item = api_client.get("/api/online-products").json()["list"][0]
    assert item["stock"] == 5000
    stocks = {s["warehouseId"]: s for s in item["stocks"]}
    assert stocks["11"]["stock"] == 5000 and stocks["11"]["name"] == "OGL"
    assert stocks["22"]["stock"] == 0 and stocks["22"]["mode"] == "rFBS"
    assert stocks["11"]["mode"] == "OGL" and stocks["22"]["name"] == "ural"
    assert item["skuId"] == "5678"
    detail = item["priceDetail"]
    assert detail["promoPrice"] == 1180 and detail["competitorPrice"] == 900
    assert detail["minPrice"] == 1100 and detail["priceIndexColor"] == "COLOR_INDEX_RED"

    monkeypatch.setattr(ozon_client, "list_warehouses", lambda **kw: {"warehouses": [
        {"warehouse_id": 11, "name": "OGL", "status": "created", "warehouse_type": "ogl"},
        {"warehouse_id": 22, "name": "ural", "status": "created", "warehouse_type": "rfbs", "is_rfbs": True},
    ]})
    wh = api_client.get(f"/api/online-products/{item['id']}/warehouses").json()
    assert wh["totalStock"] == 5000
    assert {w["warehouseId"]: w["stock"] for w in wh["warehouses"]} == {"11": 5000, "22": 0}
    assert {w["warehouseId"]: w["mode"] for w in wh["warehouses"]} == {"11": "OGL", "22": "rFBS"}

    sent = {}
    monkeypatch.setattr(ozon_client, "update_stocks", lambda items, **kw: sent.update(items=items) or {})
    pushed = api_client.put(f"/api/online-products/{item['id']}/stock", json={"stocks": [
        {"warehouseId": "11", "stock": 4000}, {"warehouseId": "22", "stock": 5},
    ]})
    assert pushed.status_code == 200
    assert pushed.json()["stock"] == 4005
    assert {i["warehouse_id"]: i["stock"] for i in sent["items"]} == {"11": 4000, "22": 5}
