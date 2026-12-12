"""content_optimizer 批量编排测试：内存库 + mock AI/Ozon，验证状态机与进度。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from erp.modules.content_optimizer import service
from erp.modules.online_products import models as op_models


@pytest.fixture(autouse=True)
def isolate_platform_and_worker(monkeypatch):
    from erp.modules.content_optimizer import batch
    from erp.shared import ozon_client

    class InlineWorker:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    # Exercise the actual worker state transitions without concurrent use of the shared SQLite connection.
    monkeypatch.setattr(batch, "threading", SimpleNamespace(Thread=InlineWorker))
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", lambda *args, **kwargs: [])
    monkeypatch.setattr(ozon_client, "_call_ozon_api", lambda *a, **k: {"result": []})


@pytest.fixture()
def two_products(db_session):
    rows = [
        op_models.OnlineProduct(
            sku="6394850001", title="Товар 1", ozon_product_id="101",
            ozon_offer_id="OFF-1", store_id=1, content_score=65.0, status="selling",
        ),
        op_models.OnlineProduct(
            sku="6394850002", title="Товар 2", ozon_product_id="102",
            ozon_offer_id="OFF-2", store_id=1, content_score=69.5, status="selling",
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()
    return rows


def _mock_no_gap(monkeypatch):
    """mock：体检无缺口且 AI 不改写→跳过，不计为成功回写。"""
    from erp.modules.content_optimizer import service as svc
    from erp.modules.online_products import service as op_service

    monkeypatch.setattr(op_service, "get_store_info", lambda *a, **k: ("1", "k", "", ""))

    def fake_fetch(self_session, item):
        return {
            "client_id": "1", "api_key": "k",
            "info": {
                "name": item.get("title") or "T", "sku": "100",
                "primary_image": "https://c/1.jpg",
                "images": [f"https://c/{i}.jpg" for i in range(1, 9)],
            },
            "attr_info": {"description_category_id": 1, "type_id": 1,
                          "attributes": [{"id": "21841", "values": [{"value": "v"}]}]},
            "description": {"description": "д" * 600,
                            "rich_content_json": "{\"content\":[]}" },
            "attrs": [
                {"id": "21841", "values": [{"value": "v"}]},
                {"id": "4191", "values": [{"value": "д" * 600}]},
            ],
        }

    monkeypatch.setattr(svc, "fetch_product_data", fake_fetch)
    from erp.shared import ai_config
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {"text": {"enabled": True, "has_key": True, "model": "fixture"}})
    monkeypatch.setattr(svc, "_call_ai", lambda *a, **k: "{}")


def test_batch_flow_skips_when_there_is_no_update(api_env, monkeypatch, two_products):
    _mock_no_gap(monkeypatch)
    client = api_env["client"]
    resp = client.post("/api/content-optimizer/batch", json={
        "ids": [r.id for r in two_products],
        "flags": {"optimizeTitle": True, "optimizeDescription": True,
                  "skipOptimized": False},
    })
    assert resp.status_code == 200, resp.text
    group_id = resp.json()["groupId"]
    assert resp.json()["total"] == 2

    # 轮询直到 finished（无 AI，秒级）
    state = None
    for _ in range(50):
        state = client.get(f"/api/content-optimizer/batch/progress/{group_id}").json()
        if state["status"] == "finished":
            break
        time.sleep(0.1)
    assert state["status"] == "finished"
    assert state["skipped"] == 2 and state["failed"] == 0 and state["done"] == 0, state
    assert all(i["status"] == "skipped" for i in state["items"])
    assert "未提交" in state["items"][0]["note"]
    assert all(not it["taskId"] for it in state["items"])


def test_batch_progress_unknown_group(api_client):
    resp = api_client.get("/api/content-optimizer/batch/progress/nope")
    assert resp.status_code == 404


def test_batch_requires_ids(api_client):
    resp = api_client.post("/api/content-optimizer/batch", json={"flags": {}})
    assert resp.status_code == 400


def test_history_endpoint(api_env, db_session, two_products):
    from erp.modules.content_optimizer.models import ContentOptimizeRecord
    rec = ContentOptimizeRecord(
        store_id=1, sku="6394850001", offer_id="OFF-1", ozon_product_id="101",
        status="done", result_note="标题已改；描述已写。", rating_before=65.0,
    )
    db_session.add(rec)
    db_session.commit()
    resp = api_env["client"].get("/api/content-optimizer/history?skus=6394850001")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1 and items[0]["sku"] == "6394850001"
    assert items[0]["status"] == "done"


def test_check_endpoint_mock(api_env, monkeypatch, two_products):
    _mock_no_gap(monkeypatch)
    client = api_env["client"]
    resp = client.post("/api/content-optimizer/check", json={
        "ids": [two_products[0].id],
    })
    assert resp.status_code == 200, resp.text
    item = resp.json()["items"][0]
    assert item["report"]["groups"][0]["key"] == "media"
    # mock 数据：有视频+500字富内容→overall 应更高
    assert item["report"]["overall"] >= 80


@pytest.mark.parametrize(("scenario", "expected"), [
    ("accepted", "done"), ("field_rejection", "partial"), ("query_error", "pending_submission"),
    ("rejected", "failed"), ("model_error", "failed"),
])
def test_batch_platform_outcomes(api_env, monkeypatch, two_products, scenario, expected):
    """入口到数据库、商品反显组装、异步回写确认。只替换 AI 与 Ozon 边界。"""
    from erp.modules.online_products import service as products
    from erp.shared import ai_config, ozon_client

    row = two_products[0]
    cid, product_id, offer = row.id, int(row.ozon_product_id), row.ozon_offer_id
    new_title = "Новый заголовок товара"
    image = "https://ir.ozone.ru/fixture.jpg"
    source = {"name": "Товар 1", "price": "125", "old_price": "250", "images": [image],
              "offer_id": offer, "id": product_id, "primary_image": [image], "sku": "6394850001"}
    attrs = {"id": product_id, "offer_id": offer, "description_category_id": 17028733, "type_id": 971298346, "depth": 100, "width": 80,
             "height": 60, "weight": 90, "dimension_unit": "mm", "weight_unit": "g", "attributes": []}
    monkeypatch.setattr(products, "get_store_info", lambda *a: ("test-client", "test-key", "", 1))
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {
        "text": {"enabled": True, "has_key": True, "model": "unit-model", "resolved_provider": "fixture"},
    })
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kw: source)
    monkeypatch.setattr(ozon_client, "get_product_attributes", lambda *a, **kw: [attrs])
    monkeypatch.setattr(ozon_client, "get_product_description", lambda *a, **kw: {"description": "Исходный текст"})

    def fake_model(*args, **kwargs):
        if scenario == "model_error":
            raise RuntimeError("gateway connection reset")
        return json.dumps({"title": new_title})

    monkeypatch.setattr(service, "_call_ai", fake_model)
    requests = []

    def submit(items, **kw):
        requests.extend(items)
        return {"result": {"task_id": 4321}}

    def import_info(task_id, **kw):
        assert str(task_id) == "4321"
        if scenario == "query_error":
            raise ozon_client.OzonAPIError("temporarily unavailable", 503)
        errors = []
        if scenario in ("field_rejection", "rejected"):
            errors = [{"code": "FB_ORIGINAL", "level": "error", "attribute_name": "Название"}]
        return {"result": {"items": [{"status": "failed" if scenario == "rejected" else "imported",
                                     "errors": errors}]}}

    monkeypatch.setattr(ozon_client, "import_products", submit)
    monkeypatch.setattr(ozon_client, "get_import_info", import_info)
    confirm = service.confirm_import_task
    monkeypatch.setattr(service, "confirm_import_task", lambda *a, **kw: confirm(*a, **(kw | {"settle_seconds": 0})))
    client = api_env["client"]
    req = {"ids": [cid], "flags": {"optimizeTitle": True}}
    preflight = client.post("/api/content-optimizer/preflight", json=req)
    assert preflight.status_code == 200 and preflight.json()["ready"], preflight.text
    resp = client.post("/api/content-optimizer/batch", json=req)
    assert resp.status_code == 200, resp.text
    for _ in range(80):
        result = client.get(f"/api/content-optimizer/batch/progress/{resp.json()['groupId']}").json()
        if result["status"] in ("finished", "finished_pending"):
            break
        time.sleep(0.075)
    expected_group = "finished_pending" if expected == "pending_submission" else "finished"
    assert result["status"] == expected_group and result[expected] == 1, [(i["status"], i["note"], i["warning"]) for i in result["items"]]
    # pending_submission 不得计入 100%，且阶段应停在确认类而非 finished
    if expected == "pending_submission":
        assert result["percent"] < 100 and result["items"][0]["stage"] == "confirming", result
    else:
        assert result["percent"] == 100, result
    entry = result["items"][0]
    assert entry["status"] == expected
    history = client.get(f"/api/content-optimizer/history?skus={row.sku}").json()["items"][0]
    assert history["status"] == expected and history["ratingAfter"] is None
    if scenario == "model_error":
        assert not requests and not entry["taskId"] and "gateway connection reset" in entry["warning"]
    else:
        assert len(requests) == 1 and requests[0]["offer_id"] == offer and requests[0]["name"] == new_title
        assert entry["taskId"] == history["sessionId"] == "4321"
        assert bool(entry["warning"]) == (expected != "done")
        assert result["done"] == int(expected == "done")


def test_batch_media_requires_public_upload_url(api_env, monkeypatch, two_products):
    from erp.core import config
    from erp.modules.online_products import service as products

    monkeypatch.setattr(config, "IMAGE_BASE_URL", "http://127.0.0.1:5001")
    monkeypatch.setattr(config, "OBJECT_STORAGE_TYPE", "qiniu")
    monkeypatch.setattr(config, "QINIU_ACCESS_KEY", "")
    monkeypatch.setattr(config, "QINIU_SECRET_KEY", "")
    monkeypatch.setattr(config, "QINIU_BUCKET", "")
    monkeypatch.setattr(config, "QINIU_DOMAIN", "")
    monkeypatch.setattr(config, "MEDIA_UPLOAD_URL", "")
    monkeypatch.setattr(config, "MEDIA_PUBLIC_BASE", "")
    monkeypatch.setattr(products, "get_store_info", lambda *a: ("test-client", "test-key", "", 1))
    client = api_env["client"]
    req = {"ids": [two_products[0].id], "flags": {"optimizeImages": True}}
    check = client.post("/api/content-optimizer/preflight", json=req).json()
    assert not check["ready"]
    assert any(c["key"] == "media_hosting" and c["required"] and not c["ok"] for c in check["checks"])
    blocked = client.post("/api/content-optimizer/batch", json=req)
    assert blocked.status_code == 409
    assert client.get("/api/content-optimizer/history").json()["items"] == []


@pytest.mark.parametrize("case", ["lagging", "new_value", "invented_id", "unknown_result", "mixed_pending", "prose", "prior_card", "group_first", "total_first", "maxed"])
def test_attribute_only_submission_and_rating_readback(api_env, monkeypatch, two_products, db_session, case):
    import json

    from erp.modules.online_products import service as products
    from erp.shared import ozon_client

    row = two_products[0]
    sku, pid, offer = int(row.sku), int(row.ozon_product_id), row.ozon_offer_id
    info = {"id": pid, "offer_id": offer, "name": "Подставка", "sources": [{"sku": sku}]}
    state = {"reads": 0, "offer": "unrelated", "values": [], "rating": 40.0, "group_rating": 100 if case == "maxed" else 25}
    payloads = []

    def snapshot(*args, **kwargs):
        state["reads"] += 1
        if case == "new_value" and state["reads"] > 1:
            return [{**info, "description_category_id": 44, "type_id": 55, "attributes": [
                {"id": 4958, "values": [{"dictionary_value_id": 777}]},
            ]}]
        return [{**info, "description_category_id": 44, "type_id": 55, "attributes": state["values"]}]

    def ratings(ids, **kwargs):
        assert ids == [sku]
        return [{"sku": sku + 1, "rating": 99}, {"sku": sku, "rating": state["rating"], "groups": [
            {"key": "other_attributes", "rating": state["group_rating"], "weight": 30,
             "improve_at_least": 0 if state["group_rating"] == 100 else (1 if state["values"] else 3),
             "improve_attributes": [] if state["group_rating"] == 100 else [{"id": 4958}, {"id": 110}]},
            {"key": "media", "improve_attributes": [{"id": 111}]},
        ]}]

    def choose(kind, text, params=None):
        assert kind == "product_optimization"
        request = json.loads(text)
        if case == "mixed_pending":
            assert set(request["outputs"]) == {"title"}
            return json.dumps({"title": "Новое название товара"})
        assert [f["id"] for f in request["pending_attributes"]] == [4958]
        if case == "invented_id":
            return '{"attributes":{"4958": {"source": "description", "quote": "Сталь", "value": 999}}}'
        assert case == "prose"
        return '{"attributes":{"4958": {"source": "description", "quote": "Материал изделия — Сталь", "value": "Сталь"}}}'

    def submit(items, **kwargs):
        payloads.extend(items)
        if case == "unknown_result":
            raise ozon_client.OzonAPIError("timeout")
        return {"task_id": 333}

    def only_attr(*args, **kwargs):
        pytest.fail("attribute-only job attempted whole-card import")

    monkeypatch.setattr(products, "get_store_info", lambda *a: ("fixture", "key", "", 1))
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kwargs: info)
    monkeypatch.setattr(ozon_client, "get_product_attributes", snapshot)
    monkeypatch.setattr(ozon_client, "get_product_description", lambda *a, **kw: {
        "description": ("Материал изделия — Сталь.\nФорма: Круглая\nПокрытие: Глянец"
                        if case in {"invented_id", "prose"} else "Материал: Сталь\nФорма: Круглая\nПокрытие: Глянец"),
    })
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", ratings)
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": [
        {"id": 4958, "name": "Материал", "dictionary_id": 8, "is_collection": False},
        {"id": 110, "name": "Форма", "type": "String", "is_aspect": True},
        {"id": 111, "name": "Покрытие", "type": "String"},
    ]})

    def candidates(category, kind, field, query, **kwargs):
        assert (category, kind, field, query) == (44, 55, 4958, "Сталь")
        return {"result": [{"id": 71, "value": "Сталь"}, {"id": 72, "value": "Цвет стали"}]}

    monkeypatch.setattr(ozon_client, "search_attribute_values", candidates)
    from erp.shared import ai_config
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {"text": {"enabled": True, "has_key": True, "model": "fixture"}})
    monkeypatch.setattr(service, "_call_ai", choose)
    monkeypatch.setattr(ozon_client, "update_product_attributes", submit)
    monkeypatch.setattr(ozon_client, "import_products", only_attr)
    monkeypatch.setattr(ozon_client, "get_import_info", lambda tid, **kw: {"result": {"items": [
        {"offer_id": state["offer"], "status": "imported", "errors": []},
    ]}})
    if case == "mixed_pending":
        def wait_for_card(db, item, changed_attrs, title, description, **kwargs):
            assert not changed_attrs and title == "Новое название товара"
            return {"changed": True, "taskId": "888"}
        monkeypatch.setattr(service, "write_back", wait_for_card)
        monkeypatch.setattr(service, "confirm_import_task", lambda *a, **k: {"status": "pending_submission", "note": "waiting"})
    client = api_env["client"]
    if case == "prior_card":
        from erp.modules.content_optimizer.models import ContentOptimizeRecord

        db_session.add(ContentOptimizeRecord(store_id=1, sku=str(sku), ozon_product_id=str(pid),
                         offer_id=offer, status="done", session_id="887", flags='{"optimizeTitle":true}'))
        db_session.commit()
        monkeypatch.setattr(service, "_call_ai", lambda *a: pytest.fail("unneeded model invocation"))
    flags = {"optimizeAttributes": True, "optimizeTitle": case in {"mixed_pending", "prior_card"},
             "skipOptimized": case == "prior_card"}
    is_batch = case in {"lagging", "group_first", "total_first", "maxed", "invented_id"}
    path = "/api/content-optimizer/batch" if is_batch else "/api/content-optimizer/optimize-one"
    request = {"ids": [row.id]} if is_batch else {"id": row.id}
    start = client.post(path, json={**request, "flags": flags})
    assert start.status_code == 200, start.text
    history = client.get("/api/content-optimizer/history").json()["items"][0]
    assert history["ratingBefore"] == 40.0 and history["ratingAfter"] is None
    before = {"rating": 25.0, "weight": 30.0, "points": 7.5, "improveAtLeast": 3, "recommendedCount": 2}
    if is_batch:
        progress_url = f"/api/content-optimizer/batch/progress/{start.json()['groupId']}"
        batch = client.get(progress_url).json()
        item = batch["items"][0]
        assert item["historyId"] == history["id"] and item["attributeGroup"] == history["attributeGroup"]
        assert item["ratingBefore"] == 40.0 and item["ratingAfter"] is None
    if case == "maxed":
        assert not payloads and not history["canRefresh"]
        assert history["status"] == "skipped" and history["attributeCompletion"]["status"] == "already_max"
        assert history["attributeGroup"]["status"] == "already_max"
        assert history["attributeGroup"]["before"]["points"] == 30
        assert batch["status"] == "finished" and batch["skipped"] == 1
        return
    assert history["attributeGroup"]["before"] == before
    if case in {"new_value", "invented_id", "mixed_pending"}:
        assert payloads == []
        assert history["status"] == ("pending_submission" if case == "mixed_pending" else "skipped")
        if case == "mixed_pending":
            assert history["sessionId"] == "888" and history["attributes"] is None
        if case == "new_value":
            assert history["attributes"]["status"] == "skipped"
        return

    expected = {"id": 4958, "complex_id": 0, "values": [{"dictionary_value_id": 71}]}
    assert payloads == [{"offer_id": offer, "attributes": [expected]}]
    assert history["canRefresh"] and history["status"] == "pending_submission"
    assert history["attributes"]["status"] == ("unknown" if case == "unknown_result" else "pending_submission")
    assert history["attributeGroup"]["status"] == "waiting_write"
    if is_batch:
        assert batch["status"] == "finished_pending" and batch["percent"] == 75 and batch["done"] == 0
        assert item["stage"] == "confirming" and item["canRefresh"]
    url = f"/api/content-optimizer/history/{history['id']}/refresh"
    state["offer"] = offer
    refresh = client.post(url).json()
    assert refresh["status"] == "pending_submission" and refresh["ratingAfter"] is None
    state["values"] = [{**expected, "values": [{"dictionary_value_id": 71, "value": "平台展示值"}]}]
    refresh = client.post(url).json()
    assert refresh["status"] == "done" and refresh["attributes"]["verifiedCount"] == 1
    assert refresh["attributes"]["verifiedIds"] == [4958]
    assert refresh["platformRating"]["status"] == "unchanged" and refresh["platformRating"]["value"] == 40
    assert refresh["ratingAfter"] is None
    assert refresh["attributeGroup"]["status"] == "unchanged"
    assert refresh["attributeGroup"]["after"]["improveAtLeast"] == 1  # Fewer gaps ≈ higher score.
    if is_batch:
        batch = client.get(progress_url).json()
        assert batch["status"] == "finished" and batch["percent"] == 100 and batch["done"] == 1
        item = batch["items"][0]
        assert item["attributes"]["verifiedCount"] == 1 and item["ratingAfter"] is None and item["canRefresh"]
    if case == "group_first":
        state["group_rating"] = 100
        refresh = client.post(url).json()
        assert refresh["attributeGroup"]["status"] == "observed" and refresh["attributeGroup"]["after"]["points"] == 30
        assert refresh["ratingAfter"] is None and refresh["canRefresh"]
    state["rating"] = 62.5
    if case != "total_first":
        state["group_rating"] = 100
    refresh = client.post(url).json()
    assert refresh["ratingAfter"] == 62.5 and refresh["platformRating"]["status"] == "observed"
    if case == "total_first":
        assert refresh["attributeGroup"]["status"] == "unchanged" and refresh["canRefresh"]
        state["group_rating"] = 100
        refresh = client.post(url).json()
    assert refresh["attributeGroup"]["status"] == "observed" and refresh["attributeGroup"]["after"]["points"] == 30
    assert not refresh["canRefresh"] and len(payloads) == 1
    if is_batch:
        item = client.get(progress_url).json()["items"][0]
        assert item["ratingAfter"] == 62.5 and item["attributeGroup"]["after"]["points"] == 30
        assert not item["canRefresh"] and item["attributes"]["verifiedIds"] == [4958]


@pytest.mark.parametrize("count", range(9))
def test_existing_images_workload_does_not_require_generation(api_env, monkeypatch, two_products, count):
    import io
    from PIL import Image, ImageDraw
    from erp.capabilities.image_generation.port import image_generation_port
    from erp.modules.media import images
    from erp.shared import ozon_client

    row = two_products[0]
    pid, offer = int(row.ozon_product_id), row.ozon_offer_id
    urls = [f"https://cdn.test/{i}.jpg" for i in range(count)]
    info = {"id": pid, "offer_id": offer, "name": "Товар", "images": urls, "price": "125"}
    snap = {**info, "description_category_id": 44, "type_id": 55, "attributes": []}
    readback = dict(info)
    seen = []
    assets = []
    writes = []

    def load(url):
        seen.append(url)
        image = Image.new("RGB", (300, 300), (int(url[-5]) * 15, 120, 30))
        ImageDraw.Draw(image).rectangle((20, 40, 70, 150), fill="red")
        out = io.BytesIO()
        image.save(out, "JPEG")
        return out.getvalue()

    def save(raw, ext):
        assert raw.startswith(b"\xff\xd8") and ext == "jpg"
        asset = f"https://cdn.test/processed-{len(assets)}.jpg"
        assets.append(asset)
        return asset

    def submit(items, **kw):
        writes.extend(items)
        readback["images"] = items[0]["images"]
        return {"result": {"task_id": 555}}

    monkeypatch.setattr(service, "fetch_product_data", lambda *a: {
        "info": info, "attrs": [], "description": {}, "attr_info": snap, "client_id": "fixture", "api_key": "fixture",
    })
    monkeypatch.setattr(images, "has_public_hosting", lambda: True)
    monkeypatch.setattr(images, "fetch_image_bytes", load)
    monkeypatch.setattr(images, "save_image", save)
    monkeypatch.setattr(image_generation_port, "generate", lambda *a, **kw: pytest.fail("ordinary retouch called the image model"))
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: {"result": []})
    monkeypatch.setattr(ozon_client, "import_products", submit)
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kw: readback)
    monkeypatch.setattr(ozon_client, "get_product_attributes", lambda *a, **kw: [snap])
    monkeypatch.setattr(service, "confirm_import_task", lambda *a, **kw: {"status": "done", "note": "imported"})
    out = api_env["client"].post("/api/content-optimizer/optimize-one", json={
        "id": row.id, "flags": {"optimizeImages": True},
    }).json()
    eligible = 4 <= count < 8
    assert seen == (urls if eligible else [])
    if eligible:
        assert len(writes) == 1 and len(assets) == 8 - count
        assert writes[0]["primary_image"] == urls[0] and writes[0]["images"] == urls[1:] + assets
        assert out["status"] == "done" and out["report"]["media"]["images"]["status"] == "verified", out
    else:
        assert not writes and not assets and out["status"] == "skipped", out


def test_unified_model_request_and_running_progress(api_env, monkeypatch, two_products, db_session):
    """Replay one plausible birdhouse with mixed flags, including readback and stage publication."""
    from erp.modules.content_optimizer import batch
    from erp.modules.content_optimizer.models import ContentOptimizeGroup
    from erp.modules.online_products import service as products
    from erp.shared import ai_config, ozon_client
    row = two_products[0]
    sku, pid, offer = int(row.sku), int(row.ozon_product_id), row.ozon_offer_id
    image = "https://ir.ozone.ru/fixture.jpg"
    desc = "Скворечник сплетен из натуральных травяных волокон. Скворечник можно подвесить. Высота упаковки: 130 мм."
    attrs = [{"id": 9002, "name": "Вид птицы", "values": [{"value": "Скворец"}]}]
    info = {"id": pid, "offer_id": offer, "sku": sku, "name": "Скворечник плетеный", "images": [image]}
    snapshot = {**info, "description_category_id": 44, "type_id": 55, "attributes": attrs}
    monkeypatch.setattr(service, "fetch_product_data", lambda *a: {
        "client_id": "fixture", "api_key": "test-secret", "info": info, "attr_info": snapshot,
        "description": {"description": desc}, "attrs": attrs,
    })
    monkeypatch.setattr(products, "get_store_info", lambda *a: ("fixture", "test-secret", "", 1))
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {key: {"enabled": True, "has_key": True, "model": key} for key in ("text", "vision")})
    schema = [{"id": 6383, "name": "Материал", "dictionary_id": 1}, {"id": 10684, "name": "Вид установки", "dictionary_id": 2},
              {"id": 8414, "name": "Высота изделия, см", "type": "Decimal"}]
    options = {6383: {"id": 61792, "value": "Волокно"}, 10684: {"id": 970591776, "value": "Подвесная"}}
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": schema})
    monkeypatch.setattr(ozon_client, "get_attribute_values", lambda c, t, aid, **kw: {"result": [options[aid]]})
    monkeypatch.setattr(ozon_client, "search_attribute_values", lambda *a, **k: pytest.fail("known scoped candidate should be reused"))
    monkeypatch.setattr(ozon_client, "get_product_attributes", lambda *a, **k: [snapshot])
    calls = []
    def ratings(ids, **kw):
        assert ids == [sku]
        return [{"sku": sku, "rating": 70.5 if calls.count("attributes") else 44.5, "groups": [
            {"key": "other_attributes", "improve_at_least": 2, "improve_attributes": schema},
        ]}]
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", ratings)

    def ai(kind, data, params):
        calls.append("model")
        req = json.loads(data)
        assert set(req["outputs"]) == {"title", "description", "rich_blocks", "attributes"}
        assert req["sources"]["description"] == desc and req["product_info"]["category_id"] == 44
        assert "test-secret" not in data and req["known_facts"][0]["id"] == 9002
        assert req["pending_attributes"][0]["official_options"] == [options[6383]]
        assert kind == "product_optimization" and params == {"purpose": "vision", "image_urls": [image]}
        with db_session.get_bind().connect() as conn:
            from sqlalchemy.orm import Session
            with Session(conn) as read:
                group = read.query(ContentOptimizeGroup).one()
                state = batch.progress(group.id, read)
                assert state["percent"] == 25 and state["running"] == 1
                assert state["items"][0]["ratingBefore"] == 44.5 and state["items"][0]["offerId"] == offer
        return json.dumps({"title": "Плетеный скворечник", "description": ("Скворечник сплетен из травяных волокон. " * 5),
            "rich_blocks": [{"title": "Материал", "text": "Скворечник из травяных волокон."}, {"title": "Установка", "text": "Скворечник можно подвесить."}],
            "attributes": {"6383": {"source": "description", "quote": desc.split('.')[0], "value": "Волокно"},
                           "10684": {"source": "description", "quote": "Скворечник можно подвесить", "value": "Подвесная"},
                           "8414": {"source": "description", "quote": "Высота упаковки: 130 мм", "value": "13"}}})
    monkeypatch.setattr(service, "_call_ai", ai)

    def write(db, item, fields, title, description, **kw):
        calls.append("card")
        assert title == "Плетеный скворечник" and description.startswith("Скворечник")
        assert [field["id"] for field in fields] == ["11254"]
        assert image in fields[0]["values"][0]["value"]
        return {"changed": True, "taskId": "100"}
    monkeypatch.setattr(service, "write_back", write)
    monkeypatch.setattr(service, "confirm_import_task", lambda *a, **k: {"status": "done", "note": "ok"})
    def update(items, **kw):
        calls.append("attributes")
        assert items[0]["offer_id"] == offer
        actual = items[0]["attributes"]
        assert {a["id"]: a["values"][0]["dictionary_value_id"] for a in actual} == {6383: 61792, 10684: 970591776}
        attrs.extend(actual)
        return {"task_id": 101}
    monkeypatch.setattr(ozon_client, "update_product_attributes", update)
    monkeypatch.setattr(ozon_client, "get_import_info", lambda *a, **k: {"result": {"items": [{"offer_id": offer, "status": "imported", "errors": []}]}})
    client = api_env["client"]
    resp = client.post("/api/content-optimizer/batch", json={"ids": [row.id], "flags": {
        "optimizeTitle": True, "optimizeDescription": True, "optimizeAttributes": True, "optimizeRichContent": True,
    }})
    assert resp.status_code == 200, resp.text
    final = client.get(f"/api/content-optimizer/batch/progress/{resp.json()['groupId']}").json()
    assert final["percent"] == 100 and final["previouslyOptimized"] == 0
    assert final["items"][0]["status"] == "done", final["items"][0]
    history = client.get("/api/content-optimizer/history").json()["items"][0]
    assert history["ratingBefore"] == 44.5 and history["ratingAfter"] == 70.5
    assert calls == ["model", "card", "attributes"]


def test_vision_is_opt_in_and_only_accepts_public_platform_images(monkeypatch):
    from erp.modules.content_optimizer import product_context
    from erp.shared import ai_config
    config = ai_config._default_config()
    monkeypatch.setattr(ai_config, "_load_config", lambda **kwargs: config)
    monkeypatch.setattr(ai_config, "_save_config", lambda c: None)
    assert ai_config.get_purposes_summary()["vision"]["provider"] == "off"
    assert not ai_config.get_ai_config("vision")["model"]
    ai_config.set_active_provider("qwen", "vision")
    assert ai_config.get_purposes_summary()["vision"]["provider"] == "qwen"
    ai_config.set_active_provider("off", "vision")
    assert ai_config.get_purposes_summary()["vision"]["provider"] == "off"
    assert product_context.vision_images(["https://ir.ozone.ru/demo.jpg", "http://127.0.0.1/demo.png",
        "https://ir.ozone.ru.evil.invalid/demo.png", "https://ir.ozone.ru/demo.jpg?key=hidden"]) == ["https://ir.ozone.ru/demo.jpg"]


def test_mixed_media_batch_waits_for_content_then_records_official_scores(api_env, monkeypatch, two_products):
    """Real code through batch/history; only partner gateways and media bytes are fixtures."""
    from copy import deepcopy
    from erp.modules.content_optimizer import media_plan, video_builder
    from erp.modules.online_products import service as products
    from erp.shared import ai_config, ozon_client

    row = two_products[0]
    pid, offer, sku = int(row.ozon_product_id), row.ozon_offer_id, int(row.sku)
    gallery = [f"https://originals.example.test/{i}.jpg" for i in range(7)]
    added, clip = "https://files.example.test/new.jpg", "https://files.example.test/slides.mp4"
    info = {"id": pid, "offer_id": offer, "sku": sku, "name": "Домик для птиц", "price": "120",
            "primary_image": [gallery[0]], "images": gallery[1:]}
    snapshot = {**info, "description_category_id": 44, "type_id": 55, "height": 130, "width": 80,
                "depth": 80, "weight": 80, "dimension_unit": "mm", "weight_unit": "g",
                "attributes": [{"id": 85, "values": [{"dictionary_value_id": 123, "value": "Марка"}]}]}
    score_changed = False
    requests = []
    attr_requests = []
    monkeypatch.setattr(products, "get_store_info", lambda *a: ("fixture", "fixture", "", 1))
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kw: deepcopy(info))
    monkeypatch.setattr(ozon_client, "get_product_attributes", lambda *a, **kw: [deepcopy(snapshot)])
    monkeypatch.setattr(ozon_client, "get_product_description", lambda *a, **kw: {})
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: {"result": [
        {"id": 701, "name": "Высота упаковки, см", "type": "Decimal"}]})
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {"text": {
        "enabled": True, "has_key": True, "model": "fixture"}})
    monkeypatch.setattr(service, "_call_ai", lambda *a, **kw: json.dumps({
        "title": "Плетеный домик для птиц", "rich_blocks": [
            {"title": "Домик для птиц", "text": "Плетеный домик для размещения на улице."},
            {"title": "Внешний вид", "text": "На фотографиях показан внешний вид домика."},
        ]}))
    monkeypatch.setattr(media_plan.storage, "has_public_hosting", lambda: True)

    def prepare(session, plan, source, **kw):
        assert source == gallery and plan["mode"] == "retouch"
        plan.update(status="generated", generatedCount=1, message="fixture")
        return [added]

    def render(source):
        assert source == gallery
        return b"fixture mp4"

    def import_card(items, **kw):
        (body,) = items
        requests.append(deepcopy(body))
        assert body["images"] == gallery[1:] + [added] and body["primary_image"] == gallery[0]
        assert {f["id"] for f in body["attributes"]} == {85, 11254}
        return {"result": {"task_id": 4001}}

    def write_attributes(items, **kw):
        assert requests and len(items) == 1 and items[0]["offer_id"] == offer
        assert items[0]["attributes"] == [{"id": 701, "complex_id": 0, "values": [{"value": "13"}]}]
        attr_requests.extend(deepcopy(items))
        snapshot["attributes"].extend(items[0]["attributes"])
        return {"result": {"task_id": 4002}}

    def get_score(keys, **kw):
        assert keys == [sku]
        values = (100, 100, 100) if score_changed else (50, 50, 75)
        return [{"sku": sku, "rating": 100 if score_changed else 56.25, "groups": [
            {"key": key, "weight": weight, "rating": val, "improve_at_least": 0 if score_changed else 1,
             "improve_attributes": [{"id": 701}] if key == "other_attributes" and not score_changed else []}
            for key, weight, val in zip(("other_attributes", "media", "text"), (30, 45, 25), values)]}]

    monkeypatch.setattr(media_plan, "prepare_images", prepare)
    monkeypatch.setattr(video_builder, "build_slideshow_video", render)
    monkeypatch.setattr(video_builder, "upload_video_to_ozon", lambda data: clip)
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", get_score)
    monkeypatch.setattr(ozon_client, "import_products", import_card)
    monkeypatch.setattr(ozon_client, "update_product_attributes", write_attributes)

    def import_info(task_id, **kw):
        assert task_id == 4002
        return {"result": {"items": [{"offer_id": offer, "product_id": pid, "status": "imported", "errors": []}]}}

    monkeypatch.setattr(ozon_client, "get_import_info", import_info)
    monkeypatch.setattr(service, "confirm_import_task", lambda *a, **kw: {"status": "done", "note": "imported"})

    client = api_env["client"]
    flags = {key: True for key in ("optimizeTitle", "optimizeAttributes", "optimizeImages", "optimizeRichContent", "generateVideo")}
    response = client.post("/api/content-optimizer/batch", json={"ids": [row.id], "flags": flags})
    assert response.is_success, response.text
    progress = f"/api/content-optimizer/batch/progress/{response.json()['groupId']}"
    for _ in range(100):
        batch_status = client.get(progress).json()
        if batch_status["status"].startswith("finished"):
            break
        time.sleep(.08)
    result = batch_status["items"][0]
    assert result["status"] == "pending_submission" and batch_status["percent"] == 75, result
    assert result["attributes"]["verifiedIds"] == [701] and result["ratingAfter"] is None
    assert set(s["status"] for s in result["media"].values()) == {"pending_readback"}

    (body,) = requests
    info["images"] = body["images"]
    snapshot["images"] = body["images"]
    snapshot["complex_attributes"] = body["complex_attributes"][0]["attributes"]  # Live v4 shape is flat.
    snapshot["attributes"].extend(f for f in body["attributes"] if f["id"] == 11254)
    refresh = f"/api/content-optimizer/history/{result['historyId']}/refresh"
    unchanged = client.post(refresh).json()
    assert {s["status"] for s in unchanged["media"].values()} == {"verified"}
    assert unchanged["ratingAfter"] is None and unchanged["platformRating"]["status"] == "unchanged"
    assert {s["status"] for s in unchanged["scoreGroups"].values()} == {"unchanged"} and unchanged["canRefresh"]

    score_changed = True
    observed = client.post(refresh).json()
    assert observed["ratingAfter"] == 100 and observed["attributeGroup"]["after"]["points"] == 30
    assert observed["scoreGroups"]["media"]["after"]["points"] == 45
    assert observed["scoreGroups"]["text"]["after"]["points"] == 25
    assert not observed["canRefresh"] and len(requests) == len(attr_requests) == 1
    done = client.get(progress).json()
    assert done["done"] == 1 and done["percent"] == 100


def test_bcs_dimension_fallback_batch_submits_only_attributes(api_env, monkeypatch, two_products):
    from erp.modules.online_products import service as products
    from erp.shared import ai_config, ozon_client

    row = two_products[0]
    sku, pid, offer = int(row.sku), int(row.ozon_product_id), row.ozon_offer_id
    info = {"id": pid, "offer_id": offer, "name": "Подвесное укрытие-гамак", "sources": [{"sku": sku}]}
    dimensions = {"depth": 250, "width": 100, "height": 60, "dimension_unit": "mm"}
    sid_to_label = {8414: "Высота, см", 11122: "Длина большей стороны, см", 11123: "Длина меньшей стороны, см"}
    expected = [{"id": i, "complex_id": 0, "values": [{"value": v}]} for i, v in [(8414, "6"), (11122, "25"), (11123, "25")]]
    applied, writes = [], []

    def snapshot(*a, **kw):
        return [{**info, **dimensions, "description_category_id": 44, "type_id": 55, "attributes": list(applied)}]

    def ratings(ids, **kw):
        assert ids == [sku]
        return [{"sku": sku, "rating": 77.5 if applied else 55, "groups": [{
            "key": "other_attributes", "rating": 100 if applied else 25, "weight": 30,
            "improve_at_least": 0 if applied else 3,
            "improve_attributes": [] if applied else [{"id": i} for i in sid_to_label],
        }]}]

    def submit(items, **kw):
        writes.extend(items)
        return {"task_id": 4217}

    def receipt(task_id, **kw):
        assert task_id == 4217
        return {"result": {"items": [{"offer_id": offer, "product_id": pid, "errors": [],
                                       "status": "imported" if applied else "pending"}]}}

    monkeypatch.setattr(products, "get_store_info", lambda *a: ("fixture", "key", "", 1))
    monkeypatch.setattr(ai_config, "get_purposes_summary", lambda: {})
    monkeypatch.setattr(service, "_call_ai", lambda *a, **kw: pytest.fail("package dimension fallback called AI"))
    monkeypatch.setattr(ozon_client, "get_product_info", lambda **kw: info)
    monkeypatch.setattr(ozon_client, "get_product_attributes", snapshot)
    monkeypatch.setattr(ozon_client, "get_product_description", lambda *a, **kw: {})
    monkeypatch.setattr(ozon_client, "get_product_content_ratings", ratings)
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: {
        "result": [{"id": i, "name": name, "type": "Decimal"} for i, name in sid_to_label.items()],
    })
    monkeypatch.setattr(ozon_client, "get_import_info", receipt)
    monkeypatch.setattr(ozon_client, "update_product_attributes", submit)
    monkeypatch.setattr(ozon_client, "import_products", lambda *a, **kw: pytest.fail("attribute-only batch submitted whole card"))

    client = api_env["client"]
    response = client.post("/api/content-optimizer/batch", json={"ids": [row.id], "flags": {"optimizeAttributes": True}})
    assert response.is_success, response.text
    group = client.get(f"/api/content-optimizer/batch/progress/{response.json()['groupId']}").json()
    item, = group["items"]
    assert writes == [{"offer_id": offer, "attributes": expected}]
    assert group["status"] == "finished_pending" and item["ratingAfter"] is None
    assert item["attributeCompletion"]["readyRecommendedCount"] == 3
    assert all(f["source"] == "ozonPackage" for f in item["attributeCompletion"]["fields"])
    assert item["attributeGroup"]["before"]["points"] == 7.5
    applied.extend(expected)
    refresh = client.post(f"/api/content-optimizer/history/{item['historyId']}/refresh").json()
    assert refresh["attributes"]["verifiedIds"] == sorted(sid_to_label)
    assert refresh["attributeGroup"]["after"]["points"] == 30
    assert refresh["ratingAfter"] == 77.5 and refresh["status"] == "done"
    assert len(writes) == 1
