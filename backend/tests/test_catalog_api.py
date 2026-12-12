"""catalog 商品池、收藏、选品规则测试。"""
from __future__ import annotations


def test_collect_normalizes_marketplace_payload_and_dedupes(api_client):
    raw = {
        "title": "  测试   商品  ",
        "platform": "alibaba1688",
        "sourceUrl": "https://detail.1688.com/item.htm?id=1",
        "categoryPath": "家居 > 收纳 > 收纳盒",
        "images": ["https://img.example/a.jpg", "https://img.example/a.jpg", "bad"],
        "skus": [{"sku": "source-1", "price": "12.5", "stock": "4", "combo": {"颜色": "红色"}}],
        "description": "<p> 商品描述 </p>",
    }
    response = api_client.post("/api/products/collect", json=raw)
    assert response.status_code == 200, response.text
    product = response.json()
    assert product["title"] == "测试 商品"
    assert product["platform"] == "1688"
    assert product["originalUrl"] == "https://detail.1688.com/item.htm?id=1"
    assert product["category"] == "收纳盒"
    assert product["categoryPath"] == "家居 / 收纳 / 收纳盒"
    assert product["images"] == ["https://img.example/a.jpg"]
    assert product["sourcePrice"] == 12.5
    assert product["skus"][0]["skuCode"]
    assert product["_isExisting"] is False

    api_client.put(f"/api/products/{product['id']}", json={"title": "人工标题", "note": "保留备注"})
    second = api_client.post("/api/products/collect", json={**raw, "title": "新采集标题", "images": ["https://img.example/b.jpg"]}).json()
    assert second["_isExisting"] is True
    assert second["title"] == "人工标题"
    assert set(second["images"]) == {"https://img.example/a.jpg", "https://img.example/b.jpg"}
    assert second["note"] == "保留备注"


def test_product_list_stats_update_and_batch(api_client):
    ids = []
    for index, status in enumerate(["unpublished", "scheduled", "published"]):
        item = api_client.post("/api/products/collect", json={"title": f"商品{index}", "platform": "manual", "status": status}).json()
        ids.append(item["id"])
    stats = api_client.get("/api/products/stats").json()
    assert stats["total"] == 3
    assert stats["stats"] == {"unpublished": 1, "scheduled": 1, "published": 1}
    assert api_client.get("/api/products", params={"status": "scheduled"}).json()["total"] == 1
    assert api_client.post("/api/products/batch/update", json={"ids": ids[:2], "updates": {"group": "重点", "assignee": "张三"}}).json()["updated"] == 2
    detail = api_client.get(f"/api/products/{ids[0]}").json()
    assert detail["group"] == "重点" and detail["assignee"] == "张三"
    assert api_client.get(f"/api/products/{ids[2]}/publish-status").json()["status"] == "published"
    assert api_client.post("/api/products/batch/delete", json={"ids": ids[:2]}).json()["deleted"] == 2


def test_rich_content_synchronized_with_attribute(api_client):
    rich = {"content": [{"widgetName": "raTextBlock", "text": {"items": [{"content": "正文"}]}}]}
    product = api_client.post("/api/products/collect", json={"title": "富内容商品", "platform": "ozon", "contentEvidence": {"mode": "rich_content"}, "richContent": rich}).json()
    assert product["contentType"] == "rich_content" and product["description"] == ""
    rich_attr = next(a for a in product["attributes"] if str(a.get("id")) == "11254")
    assert rich_attr["value"] == product["richContent"]
    updated = api_client.put(f"/api/products/{product['id']}", json={"contentType": "plain_description", "description": "普通描述", "richContent": ""}).json()
    assert updated["contentType"] == "plain_description" and updated["richContent"] == ""
    assert all(str(a.get("id")) != "11254" for a in updated["attributes"])


def test_favorites_full_flow(api_client):
    created = api_client.post("/api/products/favorite/toggle", json={"sku": "fav-1", "productInfo": {"title": "收藏商品", "coverImage": "https://img/a.jpg", "priceInfo": {"price": 9}, "ruleIds": [1], "autoFavorite": True}})
    assert created.json()["favorited"] is True
    assert api_client.get("/api/products/favorite/skus").json()["skus"] == ["fav-1"]
    favorites = api_client.get("/api/products/favorites", params={"autoFavorite": "1"}).json()
    assert favorites["total"] == 1 and favorites["list"][0]["priceInfo"] == {"price": 9}
    assert api_client.post("/api/products/favorite/toggle", json={"sku": "fav-1"}).json()["favorited"] is False


def test_selection_rules_crud(api_client):
    rule = api_client.post("/api/selection/rules", json={"name": "high_profit", "label": "高利润商品", "priority": 100, "isAutoFavorite": True, "isOpen": True, "conditions": [{"field": "profit", "gte": 100}]})
    assert rule.status_code == 200
    rid = rule.json()["id"]
    updated = api_client.put(f"/api/selection/rules/{rid}", json={"priority": 200, "cardColor": "#52c41a"}).json()
    assert updated["priority"] == 200 and updated["cardColor"] == "#52c41a"
    assert api_client.post(f"/api/selection/rules/{rid}/toggle", json={"isOpen": False}).json()["isOpen"] is False
    assert api_client.get("/api/selection/rules", params={"isOpen": "0"}).json()["total"] == 1
    assert api_client.post("/api/selection/rules", json={"name": "high_profit"}).status_code == 400
    assert api_client.delete(f"/api/selection/rules/{rid}").status_code == 200


def test_catalog_publish_actions_defer_to_publish(api_client):
    product = api_client.post("/api/products/collect", json={"title": "待发布商品", "platform": "manual"}).json()
    assert api_client.post(f"/api/products/{product['id']}/prefill-attributes").status_code == 501
    assert api_client.put(f"/api/products/{product['id']}/update-published", json={}).status_code == 501
