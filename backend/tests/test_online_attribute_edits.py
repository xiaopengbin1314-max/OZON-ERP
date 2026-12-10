"""The online attribute API only touches requested, validated Ozon attributes."""
import json
from datetime import datetime
from uuid import uuid4

import pytest

from erp.modules.content_optimizer.models import ContentOptimizeRecord
from erp.modules.online_products.models import OnlineProduct
from erp.modules.online_products import attribute_edits as attrs
from erp.shared import ozon_client

BASE = "/api/online-products/attribute-edits"


@pytest.fixture
def platform(monkeypatch):
    local = {i: {"id": i, "storeId": 7, "title": f"Product {i}", "sku": f"sku-{i}",
                 "ozonProductId": str(1000+i), "ozonOfferId": f"offer-{i}"} for i in range(1, 4)}
    snapshots = {str(1000+i): {"id": 1000+i, "offer_id": f"offer-{i}", "type_id": 20,
                 "description_category_id": 30, "attributes": [
                     {"id": 10, "values": [{"dictionary_value_id": 701, "value": "Old"}]},
                     {"id": 11, "values": [{"value": "Keep me"}]},
                 ]} for i in local}
    snapshots["1003"]["attributes"][0]["complex_id"] = 13
    tasks = []
    writes = []

    def full_import(*args, **kwargs):
        pytest.fail("A scoped edit must not import a whole card")

    def update(items, **credentials):
        assert credentials == {"client_id": "test-client", "api_key": "test-key"}
        writes.append(items)
        return {"task_id": 128}

    monkeypatch.setattr(attrs.service, "find_by_id", lambda db, id: local.get(id))
    monkeypatch.setattr(attrs.service, "get_store_info", lambda db, id: ("test-client", "test-key", "test", id))
    monkeypatch.setattr(ozon_client, "get_products_attributes", lambda ids, **kw: [snapshots[i] for i in ids if i in snapshots])
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda cat, typ, **kw: {"result": [
        {"id": 10, "name": "Dictionary choice", "dictionary_id": 500, "type": "String"},
        {"id": 11, "name": "Text", "type": "String"},
        {"id": 12, "name": "Multiple", "dictionary_id": 501, "is_collection": True, "max_value_count": 2},
        {"id": 13, "name": "Nested", "type": "String", "attribute_complex_id": 2},
        {"id": 14, "name": "Decimal", "type": "Decimal"},
        {"id": 11254, "name": "Rich content", "type": "Text"},
    ]})
    monkeypatch.setattr(ozon_client, "get_attribute_values", lambda cat, typ, id, **kw: {"result": [{"id": 701, "value": "Old"}, {"id": 702, "value": "New"}]})
    monkeypatch.setattr(ozon_client, "search_attribute_values", lambda cat, typ, id, q, **kw: {"result": [{"id": 770, "value": "Searched"}] if q == "Searched" and id == 10 else []})
    monkeypatch.setattr(ozon_client, "get_import_info", lambda id, **kw: {"result": {"items": tasks}})
    monkeypatch.setattr(ozon_client, "update_product_attributes", update)
    monkeypatch.setattr(ozon_client, "import_products", full_import)
    return local, snapshots, tasks, writes


def _preview(client, ids):
    response = client.post(f"{BASE}/preview", json={"ids": ids})
    assert response.status_code == 200, response.text
    return response.json()


def _body(preview, field, choices, **kwargs):
    return {"requestId": str(uuid4()), "attributeId": field, "changes": [
        {"id": row["id"], "revision": row["fields"][str(field)]["revision"], "values": choices[row["id"]]}
        for row in preview["rows"] if row["id"] in choices
    ], **kwargs}


def test_preview_and_dictionary_scope(api_client, platform):
    preview = _preview(api_client, [1, 2, 3])
    assert {f["id"] for f in preview["fields"]} == {10, 11, 12, 14}
    assert "10" not in preview["rows"][2]["fields"]  # existing complex value must stay untouched
    assert preview["rows"][0]["fields"]["10"]["values"][0]["dictionary_value_id"] == 701
    assert api_client.get("/api/online-products/1/attribute-values/10", params={"q": "Searched"}).json() == {
        "items": [{"id": 770, "value": "Searched"}]
    }
    assert api_client.get("/api/online-products/1/attribute-values/11").status_code == 422
    assert platform[3] == []


@pytest.mark.parametrize("field,values", [(10, [999]), (10, ["702"]), (10, []), (10, [701, 702]),
                                           (12, [702, 702]), (11, [" "]), (14, ["1e30"])])
def test_invalid_values_leave_no_writes_or_history(api_client, platform, field, values):
    body = _body(_preview(api_client, [1]), field, {1: values})
    assert api_client.post(BASE, json=body).status_code == 422
    assert platform[3] == []
    assert api_client.get(BASE).json()["items"] == []


def test_conflict_and_mixed_scope_stop_before_platform_write(api_client, platform):
    local, snapshots, _, writes = platform
    body = _body(_preview(api_client, [1]), 10, {1: [702]})
    snapshots["1001"]["attributes"][0]["values"][0]["dictionary_value_id"] = 703
    assert api_client.post(BASE, json=body).status_code == 409
    snapshots["1002"]["type_id"] = 21
    assert api_client.post(f"{BASE}/preview", json={"ids": [1, 2]}).status_code == 422
    local[2]["storeId"] = 8
    assert api_client.post(f"{BASE}/preview", json={"ids": [1, 2]}).status_code == 422
    assert writes == []


def test_minimal_update_replay_and_confirmed_readback(api_client, platform):
    _, snapshots, tasks, writes = platform
    body = _body(_preview(api_client, [1, 2, 3]), 10, {1: [770], 2: [701]}, dictionaryQueries=["Searched"])
    post = api_client.post(BASE, json=body)
    assert post.status_code == 200, post.text
    assert post.json()["status"] == "pending"
    assert [row["status"] for row in post.json()["items"]] == ["pending", "unchanged"]
    assert post.json()["taskId"] == "128"
    assert writes == [[{"offer_id": "offer-1", "attributes": [
        {"id": 10, "complex_id": 0, "values": [{"dictionary_value_id": 770}]}
    ]}]]
    assert api_client.post(BASE, json=body).json()["requestId"] == body["requestId"]
    path = f"{BASE}/{body['requestId']}/refresh"
    assert api_client.post(path).json()["status"] == "pending"
    tasks.append({"offer_id": "offer-1", "status": "imported", "errors": [{"level": "warning", "code": "note"}]})
    result = api_client.post(path).json()
    assert result["status"] == "waiting_readback"
    assert result["items"][0]["actual"][0]["dictionary_value_id"] == 701
    snapshots["1001"]["attributes"][0]["values"] = [{"dictionary_value_id": 770, "value": "Localized"}]
    assert api_client.post(path).json()["status"] == "verified"
    assert api_client.get(BASE).json()["items"][0]["status"] == "verified"
    body["changes"][0]["values"] = [702]
    assert api_client.post(BASE, json=body).status_code == 409
    assert len(writes) == 1
    assert snapshots["1001"]["attributes"][1]["values"] == [{"value": "Keep me"}]


def test_partial_platform_error_is_per_product(api_client, platform):
    _, snapshots, tasks, writes = platform
    body = _body(_preview(api_client, [1, 2]), 10, {1: [702], 2: [702]})
    assert api_client.post(BASE, json=body).json()["status"] == "pending"
    tasks.extend([{"offer_id": "offer-1", "status": "imported"},
                  {"offer_id": "offer-2", "status": "imported", "errors": [{"level": "error", "code": "INVALID_ATTRIBUTE"}]}])
    for snapshot in snapshots.values():
        snapshot["attributes"][0]["values"] = [{"dictionary_value_id": 702}]
    result = api_client.post(f"{BASE}/{body['requestId']}/refresh").json()
    assert result["status"] == "partial"
    assert [entry["status"] for entry in result["items"]] == ["verified", "failed"]
    assert result["items"][1]["message"] == "INVALID_ATTRIBUTE"
    assert len(writes) == 1


def test_timeout_records_unknown_instead_of_retrying(api_client, platform, monkeypatch):
    _, snapshots, _, writes = platform

    def timeout(payload, **kw):
        writes.append(payload)
        raise ozon_client.OzonAPIError("timeout")

    monkeypatch.setattr(ozon_client, "update_product_attributes", timeout)
    body = _body(_preview(api_client, [1]), 11, {1: ["Replacement"]})
    for _ in range(2):
        assert api_client.post(BASE, json=body).json()["status"] == "unknown"
    path = f"{BASE}/{body['requestId']}/refresh"
    assert api_client.post(path).json()["status"] == "unknown"
    snapshots["1001"]["attributes"][1]["values"] = [{"value": "Replacement"}]
    assert api_client.post(path).json()["status"] == "verified"
    assert len(writes) == 1


def test_number_canonicalization_does_not_submit_formatting_only(api_client, platform):
    platform[1]["1001"]["attributes"].append({"id": 14, "values": [{"value": "0.500"}]})
    body = _body(_preview(api_client, [1]), 14, {1: ["+0,500"]})
    assert api_client.post(BASE, json=body).json()["status"] == "unchanged"
    assert platform[3] == []


@pytest.fixture
def review_record(db_session, platform):
    db_session.add(OnlineProduct(id=1, sku="sku-1", title="Product 1", image="https://img.example.test/item.png",
                                store_id=7, ozon_product_id="1001", ozon_offer_id="offer-1"))
    fields = [{"id": 10, "name": "Choice", "status": "needs_review", "source": "image:1", "evidence": "Caption",
               "values": ["Searched"], "dictionaryIds": [770]},
              {"id": 11, "name": "Text", "status": "needs_review", "source": "image:1", "evidence": "Only a clue"},
              {"id": 11254, "status": "needs_review", "values": ["Blocked"], "dictionaryIds": [770]}]
    record = ContentOptimizeRecord(store_id=7, sku="sku-1", offer_id="offer-1", ozon_product_id="1001",
        status="partial", rating_before=29.5, finished_at=datetime(2026, 1, 1),
        flags=json.dumps({"optimizeAttributes": True}),
        report_after=json.dumps({"version": 1, "attributeCompletion": {"status": "planned", "fields": fields}}))
    db_session.add(record)
    db_session.commit()
    return record, f"/api/content-optimizer/history/{record.id}/attribute-review/10"


def test_review_is_read_only_until_confirm_and_keeps_existing_values(api_client, platform, review_record):
    record, path = review_record
    response = api_client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert data["revision"] is None
    assert data["currentValues"][0]["dictionary_value_id"] == 701
    assert api_client.post(path, json={"revision": "0" * 64}).status_code == 409
    assert api_client.get(path.replace("/10", "/11")).status_code == 404
    assert api_client.get(path.removesuffix("10") + "11254").status_code == 404
    history = api_client.get("/api/content-optimizer/history").json()["items"]
    assert [f["reviewable"] for f in history[0]["attributeCompletion"]["fields"]] == [True, False, False]
    assert api_client.get(BASE).json()["items"] == []
    assert platform[3] == []
    assert record.rating_after is None


def test_review_one_saved_choice_replay_refresh_and_durable_result(api_client, platform, review_record):
    record, path = review_record
    _, snapshots, tasks, writes = platform
    snapshots["1001"]["attributes"].pop(0)
    data = api_client.get(path).json()
    assert data["offerId"] == "offer-1" and data["source"] == "image:1"
    assert data["currentImage"] == "https://img.example.test/item.png"
    assert data["options"] == [{"id": 770, "value": "Searched"}]
    body = {"revision": data["revision"]}
    assert api_client.post(path, json={**body, "values": [701]}).status_code == 422
    assert api_client.post(path, json={"revision": "0" * 64}).status_code == 409
    assert writes == []
    response = api_client.post(path, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "pending"
    assert result["items"][0]["optimizerRecordId"] == record.id
    assert api_client.post(path, json=body).json()["requestId"] == result["requestId"]
    read = f"{BASE}/{result['requestId']}/refresh"
    tasks.append({"offer_id": "offer-1", "status": "imported"})
    assert api_client.post(read).json()["status"] == "waiting_readback"
    snapshots["1001"]["attributes"].append({"id": 10, "values": [{"dictionary_value_id": 770}]})
    assert api_client.post(read).json()["status"] == "verified"
    assert api_client.get(path).json()["result"]["status"] == "verified"
    assert writes == [[{"offer_id": "offer-1", "attributes": [
        {"id": 10, "complex_id": 0, "values": [{"dictionary_value_id": 770}]}]}]]
    assert record.rating_after is None  # Attribute readback is not a rating change.
    assert snapshots["1001"]["attributes"][0]["id"] == 11


def test_review_rechecks_same_product_and_official_dictionary(api_client, platform, review_record, monkeypatch):
    _, path = review_record
    local, snapshots, _, writes = platform
    snapshots["1001"]["attributes"].pop(0)
    body = {"revision": api_client.get(path).json()["revision"]}
    local[1]["storeId"] = 8
    assert api_client.post(path, json=body).status_code == 409
    local[1]["storeId"] = 7
    monkeypatch.setattr(ozon_client, "search_attribute_values", lambda *a, **k: {"result": []})
    assert api_client.post(path, json=body).status_code == 422
    assert writes == []


def test_review_never_overwrites_after_preview(api_client, platform, review_record):
    _, path = review_record
    _, snapshots, _, writes = platform
    restored = snapshots["1001"]["attributes"].pop(0)
    body = {"revision": api_client.get(path).json()["revision"]}
    snapshots["1001"]["attributes"].append(restored)
    result = api_client.post(path, json=body)
    assert result.status_code == 409
    assert "保留原值" in result.json()["detail"]
    assert writes == []
