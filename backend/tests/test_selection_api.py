from copy import deepcopy
import hashlib
import json
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from erp.core.database import Base, get_session
from erp.modules.selection.models import (SelectionAsset, SelectionConnector, SelectionInquiryConfig,
                                          SelectionObservation, SelectionSafetyConfig, SelectionSource)
from erp.modules.selection.router import router

CONNECTOR = "dc881ecb-e37a-4c29-9ab4-c11e15cc3d21"
TOKEN = "test-only-selection-token"


def event(revision=1, sku="990000000001", **changes):
    item = {"event_id": str(uuid4()), "adapter": "bcs.smart_selection.v264", "operation": "upsert",
            "observed_at": f"2026-09-20T12:{revision:02d}:00+08:00",
            "source": {"app_version": "2.6.4", "task_id": "task-a", "row_id": sku, "revision": revision},
            "data": {"product_sku": sku, "product_name": "测试商品", "category": "玩具/积木",
                     "product_link": "https://www.ozon.ru/product/990000000001/?tracking=removed",
                     "length_mm": 100, "width_mm": 80, "height_mm": 50, "weight": 200,
                     "offer_id": "990000000002", "product_price": "23.80", "domestic_freight": "5",
                     "commission_fee_scale": "18.0", "profit_rate": "71.56", "reply_status": "未回盘",
                     "cny_to_rub": "12.737", "label_fee": "1.5", "ad_fee_rate": "6.0",
                     "other_fee_rate": "1.0", "target_profit_rate": "20.0", "target_profit": "30",
                     "other_offer_list": json.dumps([
                         {"offerId": 990000000002, "details": "候选A", "productPrice": 23.8, "resourceType": "1"},
                         {"offerId": 990000000003, "details": "候选B", "productPrice": 25, "specName": "大号"}])}}
    item["data"].update(changes)
    return item


@pytest.fixture()
def selection_env(monkeypatch):
    monkeypatch.setenv("GEEKOZON_SELECTION_CONNECTORS", json.dumps({CONNECTOR: hashlib.sha256(TOKEN.encode()).hexdigest()}))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    tables = [SelectionAsset.__table__, SelectionSource.__table__, SelectionObservation.__table__,
              SelectionInquiryConfig.__table__, SelectionSafetyConfig.__table__,
              SelectionConnector.__table__]
    Base.metadata.create_all(engine, tables=tables)
    factory = sessionmaker(engine, expire_on_commit=False)

    def session_dependency():
        with factory() as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = session_dependency
    with TestClient(app) as client:
        yield client, factory
    engine.dispose()


def send(client, *events, token=TOKEN, connector=CONNECTOR):
    return client.post("/api/selection/intake/v1/batches", headers={"Authorization": f"Bearer {token}"},
                       json={"schema_version": "1.0", "connector_id": connector,
                             "batch_id": str(uuid4()), "events": list(events)})


def test_idempotency_conflict_and_candidates(selection_env):
    client, factory = selection_env
    item = event()
    result = send(client, item).json()["results"][0]
    assert result["status"] == "created"
    assert send(client, item).json()["results"][0]["status"] == "duplicate"
    changed = deepcopy(item)
    changed["data"]["product_name"] = "changed"
    assert send(client, changed).json()["results"][0]["errors"][0]["code"] == "idempotency_conflict"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(SelectionAsset)) == 1
        assert session.scalar(select(func.count()).select_from(SelectionObservation)) == 1
        assert session.scalar(select(func.count()).select_from(SelectionSource)) == 2
    data = client.get(f"/api/selection/assets/{result['asset_id']}").json()
    assert float(data["commission_rate"]) == .18
    assert float(data["profit_rate"]) == .7156
    assert data["product_url"].endswith("/990000000001/")


def test_partial_batch_and_missing_numbers(selection_env):
    client, _ = selection_env
    invalid = event(sku="990000000004", other_offer_list="{")
    response = send(client, invalid, event(product_price=None, domestic_freight=0))
    assert response.status_code == 200
    assert [r["status"] for r in response.json()["results"]] == ["rejected", "created"]
    row = client.get("/api/selection/assets").json()["list"][0]
    assert row["purchase_price_cny"] is None
    assert float(row["domestic_freight_cny"]) == 0


def test_dimensions_reply_and_unknown_original(selection_env):
    client, _ = selection_env
    result = send(client, event(reply_status="已回盘", length_mm=999,
                  offer_length_mm=999, offer_width_mm=400, offer_height_mm=200, inquiry_weight=800)).json()["results"][0]
    row = client.get(f"/api/selection/assets/{result['asset_id']}").json()
    assert row["competitor_dimensions"]["length_mm"] is None
    assert row["supplier_package"]["length_mm"] == "999"
    assert result["warnings"]
    send(client, event(2, reply_status="已回盘", length_mm=999, ozon_length_mm=100,
                      ozon_width_mm=80, ozon_height_mm=50, ozon_weight=200,
                      offer_length_mm=999, offer_width_mm=400, offer_height_mm=200, inquiry_weight=800))
    row = client.get(f"/api/selection/assets/{result['asset_id']}").json()
    assert row["competitor_dimensions"]["length_mm"] == "100"
    assert row["supplier_package"]["length_mm"] == "999"


def test_manual_verification_survives_refresh_and_version_conflict(selection_env):
    client, _ = selection_env
    asset_id = send(client, event()).json()["results"][0]["asset_id"]
    row = client.get(f"/api/selection/assets/{asset_id}").json()
    path = f"/api/selection/assets/{asset_id}/sources/{row['selected_source']['id']}/verification"
    assert client.put(path, json={"status": "mismatch", "version": row["version"]}).status_code == 200
    assert client.put(path, json={"status": "confirmed", "version": row["version"]}).status_code == 409
    send(client, event(2, source_verify_status="confirmed"))
    data = client.get(f"/api/selection/assets/{asset_id}").json()
    assert data["selected_source"]["verify_status"] == "mismatch"
    assert data["selected_source"]["verification_origin"] == "manual"
    assert client.get("/api/selection/assets?verify_status=mismatch").json()["total"] == 1


def test_out_of_order_and_cross_task_merge(selection_env):
    client, _ = selection_env
    asset_id = send(client, event(3, product_price=30)).json()["results"][0]["asset_id"]
    assert send(client, event(1, product_price=10)).json()["results"][0]["status"] == "historical"
    other = event(4, product_price=40)
    other["source"].update(task_id="task-b", row_id="row-b")
    assert send(client, other).json()["results"][0]["asset_id"] == asset_id
    assert client.get("/api/selection/assets?task_id=task-a").json()["total"] == 1
    assert client.get("/api/selection/assets?task_id=task-b").json()["total"] == 1
    assert float(client.get(f"/api/selection/assets/{asset_id}").json()["purchase_price_cny"]) == 40
    assert len(client.get(f"/api/selection/assets/{asset_id}").json()["observations"]) == 3


def test_filters_pagination_and_literal_wildcards(selection_env):
    client, _ = selection_env
    send(client, event(product_price=12), event(sku="990000000099", product_price=99, product_name="特殊%商品"))
    assert client.get("/api/selection/assets?price_min=20&price_max=100").json()["total"] == 1
    assert client.get("/api/selection/assets", params={"keyword": "%"}).json()["total"] == 1
    assert client.get("/api/selection/assets?pageSize=1&page=2").json()["list"]
    assert client.get("/api/selection/assets?pageSize=0").status_code == 422


def test_auth_unknown_fields_adapter_and_timezone(selection_env):
    client, _ = selection_env
    assert send(client, event(), token="wrong").status_code == 403
    assert send(client, event(), connector=str(uuid4())).status_code == 403
    assert send(client, event(user_id="must-not-persist")).json()["results"][0]["status"] == "rejected"
    unknown = event()
    unknown["adapter"] = "bcs.stage3_goods.v264"
    assert send(client, unknown).json()["results"][0]["errors"][0]["code"] == "unsupported_adapter"
    unknown["observed_at"] = "2026-09-20T12:00:00"
    assert send(client, unknown).status_code == 422
    assert client.get("/api/selection/assets").json()["total"] == 0


@pytest.mark.parametrize("field,value", [("product_price", "NaN"), ("commission_fee_scale", 180),
                                         ("length_mm", -3), ("product_sku", True)])
def test_invalid_numbers_and_identity(selection_env, field, value):
    client, _ = selection_env
    assert send(client, event(**{field: value})).json()["results"][0]["status"] == "rejected"


def test_revision_conflict_and_source_identity_change(selection_env):
    client, _ = selection_env
    send(client, event())
    assert send(client, event()).json()["results"][0]["errors"][0]["code"] == "revision_conflict"
    changed = event(2, sku="12345")
    changed["source"]["row_id"] = "990000000001"
    assert send(client, changed).json()["results"][0]["errors"][0]["code"] == "identity_conflict"


def test_batch_verify_is_per_item_and_version_guarded(selection_env):
    client, _ = selection_env
    asset_id = send(client, event()).json()["results"][0]["asset_id"]
    row = client.get(f"/api/selection/assets/{asset_id}").json()
    source_id = row["selected_source"]["id"]
    body = {"items": [
        {"asset_id": asset_id, "status": "confirmed", "source_id": source_id, "version": row["version"]},
        {"asset_id": asset_id, "status": "mismatch", "source_id": source_id, "version": 99},
        {"asset_id": "missing", "status": "confirmed", "source_id": source_id, "version": 1},
    ]}
    results = client.post("/api/selection/verify/batch", json=body).json()["results"]
    assert [item["status"] for item in results] == ["ok", "conflict", "failed"]
    detail = client.get(f"/api/selection/assets/{asset_id}").json()
    assert detail["selected_source"]["verify_status"] == "confirmed"
    assert detail["selected_source"]["verification_origin"] == "manual"


def test_workbench_and_inline_fields_recalculate(selection_env):
    client, _ = selection_env
    send(client, event())
    page = client.get("/api/selection/verify/workbench?pageSize=10").json()
    assert page["total"] == 1 and len(page["rows"][0]["sources"]) == 2
    asset = page["rows"][0]
    assert asset["cny_to_rub"] is not None
    updated = client.post(f"/api/selection/assets/{asset['id']}/fields", json={
        "version": asset["version"], "sale_price_rub": "1200", "domestic_freight_cny": "5"}).json()
    assert float(updated["suggested_price_rub"]) == 1200
    assert updated["profit_cny"] is not None
    assert client.post(f"/api/selection/assets/{asset['id']}/fields",
                       json={"version": asset["version"], "ctypo": 1}).status_code == 422


def test_switch_source_updates_selection(selection_env):
    client, _ = selection_env
    asset_id = send(client, event()).json()["results"][0]["asset_id"]
    detail = client.get(f"/api/selection/assets/{asset_id}").json()
    other = next(s for s in detail["sources"] if s["source_key"] != detail["selected_source_key"])
    switched = client.post(f"/api/selection/assets/{asset_id}/source", json={"source_key": other["source_key"]}).json()
    assert switched["selected_source"]["source_key"] == other["source_key"]
    assert switched["purchase_price_cny"] == other["price_cny"]
    assert client.post(f"/api/selection/assets/{asset_id}/source", json={"source_key": "nope"}).status_code == 404


def test_filter_options_and_advanced_filters(selection_env):
    client, _ = selection_env
    first = event(task_name="任务甲")
    second = event(sku="990000000077", product_name="第二个商品", task_name="任务乙")
    second["source"]["task_id"] = "task-b"
    second["source"]["row_id"] = "990000000077"
    send(client, first)
    send(client, second)
    options = client.get("/api/selection/filter-options").json()
    names = {task["taskName"] for task in options["tasks"]}
    assert {"任务甲", "任务乙"} <= names
    assert options["categories"]
    assert client.get("/api/selection/assets", params={"keyword": "任务甲"}).json()["total"] == 1
    assert client.get("/api/selection/assets", params={"task_id": "task-b"}).json()["total"] == 1
    assert client.get("/api/selection/assets", params={"offer_id": "990000000002"}).json()["total"] == 2
    assert client.get("/api/selection/assets", params={"has_source": "false"}).json()["total"] == 0
    assert client.get("/api/selection/assets", params={"listing_status": "none"}).json()["total"] == 2
    assert client.get("/api/selection/assets", params={"price_min": 10, "price_max": 30}).json()["total"] == 2
    assert client.get("/api/selection/assets", params={"price_min": 30, "price_max": 10}).status_code == 422
    sorted_rows = client.get("/api/selection/assets", params={"sort": "purchase_asc"}).json()["list"]
    assert sorted_rows


def test_delete_export_and_config(selection_env):
    client, _ = selection_env
    asset_id = send(client, event()).json()["results"][0]["asset_id"]
    csv_response = client.get("/api/selection/export")
    assert csv_response.status_code == 200 and "竞品SKU" in csv_response.text
    assert client.get("/api/selection/export", params={"ids": asset_id}).status_code == 200
    assert client.get("/api/selection/inquiry-config").json()["batchSize"] == 5
    saved = client.put("/api/selection/inquiry-config", json={
        "enabled": True, "weekdays": [1, 3], "startTime": "09:00", "endTime": "18:00",
        "question": "发什么快递", "batchSize": 10, "dailyLimit": 50}).json()
    assert saved["enabled"] is True and saved["weekdays"] == [1, 3]
    assert client.put("/api/selection/safety-config",
                      json={"tiers": [{"minPriceRatio": 1.2, "level": "safe"}]}).json()["tiers"][0]["level"] == "safe"
    assert client.delete(f"/api/products/{asset_id}").status_code in (404, 405)
    deleted = client.post("/api/selection/assets/delete", json={"ids": [asset_id]}).json()
    assert deleted["deleted"] == 1
    assert client.get(f"/api/selection/assets/{asset_id}").status_code == 404
