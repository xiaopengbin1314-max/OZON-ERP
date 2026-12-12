"""资料驱动自动填写（autofill）的单元测试。

只验证本模块自己的契约：资料规范化、计划透出、写入通道调用与状态落地。
Ozon 与 AI 全部打桩，不打真实网络。
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

import erp.modules.content_optimizer.autofill as autofill
from erp.modules.content_optimizer import attributes as attribute_plan
from erp.modules.content_optimizer import rating, service
from erp.modules.content_optimizer.models import ContentOptimizeRecord


def _item() -> dict:
    return {
        "id": 7,
        "storeId": 1,
        "sku": "111",
        "ozonOfferId": "OFFER-1",
        "ozonProductId": "9001",
        "title": "线上标题",
    }


def _data() -> dict:
    return {
        "client_id": "cid",
        "api_key": "key",
        "info": {"id": 9001, "offer_id": "OFFER-1", "name": "线上标题", "sku": 111},
        "attr_info": {"id": 9001, "offer_id": "OFFER-1", "description_category_id": 17028922, "type_id": 123},
        "description": {"description": ""},
        "attrs": [],
    }


def _field(field_id: int = 85) -> dict:
    return {"id": field_id, "complex_id": 0, "values": [{"value": "хлопок"}], "kind": "string"}


def _patch(monkeypatch, fields: list[dict], submitted: list[dict]) -> None:
    monkeypatch.setattr(service, "fetch_product_data", lambda session, item: _data())
    monkeypatch.setattr(rating, "primary_sku", lambda info, listed="": 111)
    monkeypatch.setattr(rating, "fetch", lambda sku, credentials: {})
    monkeypatch.setattr(attribute_plan, "identity", lambda row: (9001, "OFFER-1", 17028922, 123))
    monkeypatch.setattr(
        attribute_plan, "build_plan",
        lambda data, official, credentials, **kwargs: (
            fields,
            {"status": "planned", "readyCount": len(fields), "fields": [], "message": ""},
        ),
    )

    def fake_submit(session, record, platform, source, new_attributes, credentials):
        submitted.append({"source": source, "fields": new_attributes})
        platform["attributes"] = {"status": "verified", "message": "已回读核对 1 项线上属性。"}

    monkeypatch.setattr(service, "_submit_scoped_attributes", fake_submit)


def test_normalize_materials_reports_bad_values():
    source, problems = autofill.normalize_materials({
        "description": "Материал: хлопок\nСостав: 100% хлопок",
        "attributes": [
            {"name": "Цвет", "values": ["белый"]},
            {"name": "Ссылка", "values": ["https://example.com"]},
            {"name": "", "values": ["x"]},
        ],
    })
    assert source["description"].startswith("Материал: хлопок")
    assert [row["name"] for row in source["attributes"]] == ["Цвет"]
    assert len(problems) == 2


def test_apply_one_submits_and_records_verified(db_session, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)

    result = autofill.apply_one(db_session, _item(), {"description": "Материал: хлопок"})

    assert result["status"] == "done"
    assert result["submitted"] == 1
    assert submitted and submitted[0]["source"] == (9001, "OFFER-1", 17028922, 123)
    row = db_session.execute(select(ContentOptimizeRecord)).scalars().one()
    assert row.id == result["recordId"]
    assert row.status == "done"
    assert json.loads(row.flags)["autoFill"] is True
    assert "attributeCompletion" in json.loads(row.report_after)


def test_apply_one_dry_run_never_submits(db_session, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)

    result = autofill.apply_one(db_session, _item(), {"description": "Материал: хлопок"}, dry_run=True)

    assert result["status"] == "skipped"
    assert submitted == []
    row = db_session.execute(select(ContentOptimizeRecord)).scalars().one()
    assert row.status == "skipped"
    assert "预览" in row.result_note


def test_apply_one_without_fields_marks_skipped(db_session, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [], submitted)

    result = autofill.apply_one(db_session, _item(), {})

    assert result["status"] == "skipped"
    assert submitted == []


@pytest.fixture()
def autofill_client(api_env, monkeypatch):
    """把 content_optimizer 路由挂进一个独立 app，复用内存库会话。"""
    from erp.core.database import get_session
    from erp.modules.content_optimizer.router import router as optimizer_router
    from erp.modules.online_products import service as op_service

    monkeypatch.setattr(op_service, "find_by_id", lambda session, item_id: _item() if item_id == 7 else None)
    app = FastAPI()
    app.include_router(optimizer_router)

    def override():
        session = api_env["factory"]()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    app.dependency_overrides[get_session] = override
    with TestClient(app) as client:
        yield client


def test_api_preview_and_apply(autofill_client, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)
    body = {"id": 7, "materials": {"attributes": [{"name": "Материал", "values": ["хлопок"]}]}}

    preview = autofill_client.post("/api/content-optimizer/autofill/preview", json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["readyCount"] == 1
    assert submitted == []

    applied = autofill_client.post("/api/content-optimizer/autofill/apply",
                                   json={**body, "dryRun": True})
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "skipped"
    assert submitted == []


def test_api_rejects_unknown_product(autofill_client, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)
    resp = autofill_client.post("/api/content-optimizer/autofill/preview",
                                json={"id": 999, "materials": {}})
    assert resp.status_code == 404


def test_api_batch_requires_items_and_caps_size(autofill_client, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)
    assert autofill_client.post("/api/content-optimizer/autofill/batch", json={"items": []}).status_code == 400
    too_many = {"items": [{"id": 7, "materials": {}}] * (autofill.MAX_BATCH + 1)}
    assert autofill_client.post("/api/content-optimizer/autofill/batch", json=too_many).status_code == 400


def test_preview_returns_report_and_problems(db_session, monkeypatch):
    submitted: list[dict] = []
    _patch(monkeypatch, [_field()], submitted)

    data = autofill.preview(db_session, _item(), {"attributes": [{"name": "", "values": ["x"]}]})

    assert data["readyCount"] == 1
    assert data["fields"][0]["id"] == 85
    assert data["problems"]
    assert submitted == []
