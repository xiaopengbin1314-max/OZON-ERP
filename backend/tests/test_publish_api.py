"""publish 模块测试：Ozon HTTP 与后台队列均 mock。"""
from __future__ import annotations

from contextlib import contextmanager

from erp.modules.catalog import service as catalog_service
from erp.modules.publish import service as publish_service
from erp.shared import ozon_client


def _store(api_client):
    return api_client.post(
        "/api/stores",
        json={
            "storeId": "publish-store",
            "alias": "发布店铺",
            "currency": "RUB",
            "clientId": "cid-publish",
            "apiKey": "key-publish",
            "authStatus": "active",
        },
    ).json()


def _product(api_client):
    return api_client.post(
        "/api/products/collect",
        json={
            "title": "待发布商品",
            "platform": "manual",
            "price": 1200,
            "oldPrice": 1500,
            "images": ["https://img.example/product.jpg"],
            "skus": [{"offerId": "offer-publish", "price": 1200, "stock": 5}],
            "sourceId": "source-1",
            "sourceName": "1688分销",
            "descriptionCategoryId": 17028741,
            "typeId": 92851,
            "attributes": [{"id": 1000, "value": "测试属性"}],
            "sourceLink": "https://detail.1688.com/item.htm?id=1",
        },
    ).json()


def test_build_items_and_create_record(api_client, db_session, monkeypatch):
    store = _store(api_client)
    product = _product(api_client)
    items = publish_service.build_items(product, price_offset=10)
    assert len(items) == 1
    assert items[0]["offer_id"] == "offer-publish"
    # Ozon /v3/product/import 的 price/old_price 是顶层字符串（不是改价接口的嵌套形状）
    assert float(items[0]["price"]) == 1210.0
    assert float(items[0]["old_price"]) == 1510.0
    assert items[0]["description_category_id"] == 17028741
    assert items[0]["type_id"] == 92851
    assert items[0]["currency_code"]
    assert items[0]["vat"] == "0"
    assert items[0]["sources"][0]["offer_id"] == "offer-publish"
    assert float(items[0]["sources"][0]["price"]) == 1210.0

    queued = []
    monkeypatch.setattr(publish_service.jobs, "submit", lambda *args, **kwargs: queued.append(args) or {"id": "job"})
    task, record = publish_service.create_task(db_session, product["id"], store["id"], price_offset=10)
    assert task.status == "pending"
    assert record.status == "pending"
    assert task.product_id == product["id"]
    assert queued and queued[0][0] == "publish"

    records = api_client.get("/api/publish-records").json()
    assert records["total"] == 1
    assert records["list"][0]["title"] == "待发布商品"
    stats = api_client.get("/api/publish-records/stats").json()
    assert stats["stats"]["pending"] == 1


def test_submit_publish_success_without_real_ozon(api_client, db_session, monkeypatch):
    store = _store(api_client)
    product = _product(api_client)
    queued = []
    monkeypatch.setattr(publish_service.jobs, "submit", lambda *args, **kwargs: queued.append(args) or {"id": "job"})
    response = api_client.post(
        "/api/publish",
        json={"productIds": [product["id"]], "storeId": store["id"], "priceOffset": 0},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["count"] == 1
    assert len(data["taskIds"]) == 1
    assert data["failedCount"] == 0
    assert queued[0][0] == "publish"

    task = api_client.get(f"/api/publish/{data['taskIds'][0]}/status").json()
    assert task["status"] == "pending"


def test_execute_task_failure_is_persisted(api_client, db_session, monkeypatch):
    store = _store(api_client)
    product = _product(api_client)
    monkeypatch.setattr(publish_service.ozon_client, "import_products", lambda *a, **k: (_ for _ in ()).throw(ozon_client.OzonAPIError("mock Ozon failure", 502)))
    task = publish_service.PublishTask(
        id="task-failure-1", product_id=product["id"], store_id=store["id"], status="pending", progress={}
    )
    db_session.add(task)
    db_session.flush()
    record = publish_service.PublishRecord(product_id=product["id"], title=product["title"], store_id=store["id"], status="pending")
    db_session.add(record)
    db_session.commit()

    @contextmanager
    def test_scope():
        yield db_session

    monkeypatch.setattr(publish_service, "session_scope", test_scope)
    publish_service._execute_task(task.id)
    row = api_client.get(f"/api/publish/{task.id}/status").json()
    assert row["status"] == "failed"
    assert "mock Ozon failure" in row["error"]


def test_retry_requires_failed_and_requeues(api_client, db_session, monkeypatch):
    product = _product(api_client)
    task = publish_service.PublishTask(id="task-retry-1", product_id=product["id"], status="failed", error="old", progress={})
    db_session.add(task)
    db_session.commit()
    queued = []
    monkeypatch.setattr(publish_service.jobs, "submit", lambda *args, **kwargs: queued.append(args) or {"id": "job"})
    response = api_client.post(f"/api/publish/{task.id}/retry")
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert queued and queued[0][0] == "publish"

    pending = publish_service.PublishTask(id="task-pending-1", product_id=product["id"], status="pending", progress={})
    db_session.add(pending)
    db_session.commit()
    rejected = api_client.post(f"/api/publish/{pending.id}/retry")
    assert rejected.status_code == 400


def test_submit_existing_record_reuses_it(api_client, db_session, monkeypatch):
    store = _store(api_client)
    product = _product(api_client)
    record = api_client.post('/api/publish-records', json={'productId': product['id'], 'storeId': store['id']}).json()
    assert record['title'] == '待发布商品'
    queued = []
    monkeypatch.setattr(publish_service.jobs, 'submit', lambda *args, **kwargs: queued.append(args) or {'id': 'job'})
    task = api_client.post(f"/api/publish-records/{record['id']}/submit").json()
    records = api_client.get('/api/publish-records').json()
    assert records['total'] == 1
    assert records['list'][0]['publishTaskId'] == task['id']
    assert queued


def test_refresh_processing_updates_record_and_product(api_client, db_session, monkeypatch):
    store = _store(api_client)
    product = _product(api_client)
    task = publish_service.PublishTask(
        id='task-poll-1', product_id=product['id'], store_id=store['id'],
        status='processing', ozon_task_id='ozon-task-1', progress={},
    )
    record = publish_service.PublishRecord(
        product_id=product['id'], title=product['title'], store_id=store['id'],
        status='processing', publish_task_id='task-poll-1', ozon_task_id='ozon-task-1',
    )
    db_session.add_all([task, record])
    db_session.commit()
    monkeypatch.setattr(ozon_client, 'get_import_info', lambda *a, **k: {'result': {'items': [{'status': 'imported', 'product_id': 'ozon-product-9'}]}})

    refreshed = api_client.post('/api/publish/refresh-processing')
    assert refreshed.status_code == 200
    assert refreshed.json()['updated'] == 1
    assert api_client.get(f"/api/publish/{task.id}/status").json()['status'] == 'published'
    published_product = api_client.get(f"/api/products/{product['id']}").json()
    assert published_product['status'] == 'published'
    assert published_product['ozonProductId'] == 'ozon-product-9'
    assert api_client.get('/api/publish-records').json()['list'][0]['status'] == 'published'


def test_publish_records_batch_and_delete(api_client, db_session, monkeypatch):
    product = _product(api_client)
    response = api_client.post("/api/publish-records/batch", json={"productIds": [product["id"]]})
    assert response.status_code == 200
    assert response.json()["count"] == 1
    records = api_client.get("/api/publish-records").json()["list"]
    record_id = records[0]["id"]
    assert api_client.put(f"/api/publish-records/{record_id}", json={"note": "审核备注", "publisher": "管理员"}).status_code == 200
    assert api_client.get(f"/api/publish-records/{record_id}").json()["note"] == "审核备注"
    assert api_client.post("/api/publish-records/batch/delete", json={"ids": [record_id]}).json()["deleted"] == 1
