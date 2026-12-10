"""content_optimizer 模块测试：体检器规则 + 属性 diff + 编排状态机（不触网）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from erp.modules.content_optimizer import rule_engine
from erp.modules.content_optimizer.service import diff_attributes, normalize_flags


def _info(**kw):
    base = {
        "name": "Тест", "description": "",
        "primary_image": "https://cdn.ozone.ru/1.jpg",
        "images": [f"https://cdn.ozone.ru/{i}.jpg" for i in range(1, 9)],
    }
    base.update(kw)
    return base


def _attrs(*pairs):
    """pairs: (id, has_values)"""
    return [
        {"id": str(a), "values": [{"value": "x"}] if has else []}
        for a, has in pairs
    ]


def test_media_full_score():
    """8 图 + 视频 → media 组满分（视频 40 + 图片最高档 60 = 100/100）。"""
    attrs = _attrs(("21841", True))
    report = rule_engine.check_product(
        _info(), attrs, {"description": "д" * 600}
    )
    media = next(g for g in report["groups"] if g["key"] == "media")
    assert media["rating"] == 100.0, media
    # 描述 600 字 + 无富内容 → text 组 150/200
    text = next(g for g in report["groups"] if g["key"] == "text")
    assert text["rating"] == 75.0, text
    assert report["improve_attributes"] == ["11254"]


def test_no_images_no_video_low_score():
    attrs = _attrs(("4191", False), ("21841", False))
    report = rule_engine.check_product(_info(images=[], primary_image=""), attrs, {"description": ""})
    assert report["image_count"] == 0
    media = next(g for g in report["groups"] if g["key"] == "media")
    assert media["rating"] == 0.0
    assert "video" in report["suggestions"]
    assert "images:0/8+" in report["suggestions"]
    assert "description" in report["suggestions"]


def test_attribute_fill_ratio():
    """80% 填充率 → attributes 组命中 70%+ 档（100/175）；描述 500+ 富内容 → text 满分。"""
    attrs = [*[{"id": str(i), "values": [{"value": "v"}]} for i in range(80)],
             *[{"id": str(i), "values": []} for i in range(20)]]
    report = rule_engine.check_product(
        _info(), attrs, {"description": "д" * 500, "rich_content_json": "{}"}
    )
    attr_group = next(g for g in report["groups"] if g["key"] == "attributes")
    assert attr_group["rating"] == round(100 / 175 * 100, 1)
    assert report["attributes_filled"] == 80 and report["attributes_total"] == 100


def test_diff_attributes_only_changed():
    baseline = [
        {"id": "85", "values": [{"value": "IKEA"}]},
        {"id": "4386", "values": [{"value": "25"}]},
        {"id": "508", "complex_id": 0, "values": [{"value": "old"}]},
    ]
    updates = [
        {"id": "85", "values": [{"value": "IKEA"}]},          # 不变 → 剔除
        {"id": "4386", "values": [{"value": "30"}]},          # 变 → 保留
        {"id": "508", "complex_id": 0, "values": [{"value": "new"}]},  # 变 → 保留
        {"id": "4191", "values": [{"value": "新描述"}]},       # 新增 → 保留
    ]
    changed = diff_attributes(baseline, updates)
    assert {str(e["id"]) for e in changed} == {"4386", "508", "4191"}


def test_normalize_flags():
    flags = normalize_flags({"optimizeTitle": True, "optimizeDescription": 1,
                             "unknownFlag": True})
    assert flags == {"optimizeTitle": True, "optimizeDescription": True,
                     "optimizeAttributes": False, "optimizeRichContent": False,
                     "optimizeImages": False, "completeImageSet": False, "generateVideo": False,
                     "skipOptimized": False}


def _import_payload(status: str, errors: list[dict] | None = None) -> dict:
    return {"result": {"items": [{"status": status, "errors": errors or []}]}}


def test_confirm_import_task_error_level_blocks_done(monkeypatch):
    """平台已收单（imported）但字段被驳回时不能判 done。"""
    from erp.modules.content_optimizer import service as svc
    from erp.shared import ozon_client

    payload = _import_payload("imported", [
        {"code": "warning_attribute_values_out_of_range", "level": "warning",
         "attribute_id": 10096, "message": "значение вне диапазона"},
        {"code": "FB_ORIGINAL", "level": "error", "attribute_id": 4191,
         "attribute_name": "Аннотация", "message": "рич-контент не прошёл проверку"},
    ])
    monkeypatch.setattr(ozon_client, "get_import_info", lambda *a, **k: payload)
    out = svc.confirm_import_task("1", "cid", "key", timeout_seconds=1, settle_seconds=0)
    assert out["status"] == "partial"
    assert "Аннотация" in out["note"] and "рич-контент" in out["note"]
    assert any("вне диапазона" in w for w in out["warnings"])


def test_confirm_import_task_warning_only_is_done(monkeypatch):
    """只有 level=warning 的提示不应影响成功判定。"""
    from erp.modules.content_optimizer import service as svc
    from erp.shared import ozon_client

    payload = _import_payload("imported", [
        {"code": "warning_attribute_values_out_of_range", "level": "warning",
         "attribute_id": 10096, "message": "значение вне диапазона"},
    ])
    monkeypatch.setattr(ozon_client, "get_import_info", lambda *a, **k: payload)
    out = svc.confirm_import_task("2", "cid", "key", timeout_seconds=1, settle_seconds=0)
    assert out["status"] == "done"
    assert out["warnings"]


def test_confirm_import_task_rejected_is_failed(monkeypatch):
    from erp.modules.content_optimizer import service as svc
    from erp.shared import ozon_client

    payload = _import_payload("failed", [{"code": "X", "level": "error", "message": "bad"}])
    monkeypatch.setattr(ozon_client, "get_import_info", lambda *a, **k: payload)
    out = svc.confirm_import_task("3", "cid", "key", timeout_seconds=1, settle_seconds=0)
    assert out["status"] == "failed"


def test_optimizer_import_appends_images_and_preserves_card_fields(monkeypatch, db_session):
    from copy import deepcopy
    from erp.modules.content_optimizer import service as svc
    from erp.shared import ozon_client

    offer = "SKU-100"
    first, second = "https://cdn.ozon.ru/main.jpg", "https://cdn.ozon.ru/other.jpg"
    color = "https://cdn.ozon.ru/swatch.jpg"
    new_img, clip = "https://cdn.example.com/extra.jpg", "https://cdn.example.com/clip.mp4"
    rich = '{"content":[{"widgetName":"raImageList","images":["https://cdn.ozon.ru/rich.jpg"]}]}'
    info = {"id": 100, "offer_id": offer, "name": "Оригинал", "price": "125.50", "old_price": "220",
            "currency_code": "CNY", "vat": "0.2", "primary_image": [first], "images": [second], "color_image": color}
    attrs = [{"id": 11254, "complex_id": 0, "values": [{"value": rich}]},
             {"id": 85, "complex_id": 0, "values": [{"value": "Марка", "dictionary_value_id": 42}]}]
    groups = [{"attributes": [{"id": 9001, "complex_id": 77, "values": [{"value": "Плетеное"}]}]},
              {"attributes": [{"id": 9001, "complex_id": 77, "values": [{"value": "Ручное"}]}]}]
    snapshot = {"id": 100, "offer_id": offer, "attributes": attrs, "complex_attributes": groups,
                "description_category_id": 44, "type_id": 55, "width": 11, "height": 12, "depth": 13,
                "weight": 200, "dimension_unit": "cm", "weight_unit": "g", "images360": [second]}
    before = deepcopy(snapshot)
    data = {"info": info, "attr_info": snapshot, "attrs": attrs, "description": {"description": "Старое"},
            "client_id": "fixture", "api_key": "fixture"}
    requests = []
    monkeypatch.setattr(svc, "fetch_product_data", lambda *a: data)
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: {"result": []})
    monkeypatch.setattr(ozon_client, "import_products", lambda items, **kw: requests.extend(items) or {"result": {"task_id": 44}})
    item = {"id": 1, "ozonProductId": 100, "ozonOfferId": offer, "storeId": 1}
    result = svc.write_back(db_session, item, [], "Новое название", "Новое описание",
                            additional_images=[second, new_img, new_img], new_video=clip, source_gallery=[first, second])
    assert result["taskId"] == 44 and result["addedImages"] == [new_img] and result["videoChanged"]
    (body,) = requests
    assert body["offer_id"] == offer and body["primary_image"] == first
    assert body["images"] == [second, new_img] and body["color_image"] == color
    assert body["images360"] == [second] and body["complex_attributes"][:2] == groups
    assert (body["price"], body["old_price"], body["currency_code"], body["vat"], body["dimension_unit"]) == ("125.50", "220", "CNY", "0.2", "cm")
    assert body["name"] == "Новое название" and body["description"] == "Новое описание"
    fields = {f["id"]: f["values"] for f in body["attributes"]}
    assert fields[11254] == [{"value": rich}] and fields[85] == attrs[1]["values"]
    assert fields[4191] == [{"value": "Новое описание"}]
    assert 21841 not in fields and 21845 not in fields
    video_group = body["complex_attributes"][2]["attributes"]
    assert {f["id"]: f["complex_id"] for f in video_group} == {21837: 100001, 21841: 100001}
    assert video_group[1]["values"] == [{"value": clip}]
    assert snapshot == before

    # If the online seller has since added video or rich content, don't overwrite it.
    video_flat = [{"id": 21837, "complex_id": 100001, "values": [{"value": "Видео товара"}]},
                  {"id": 21841, "complex_id": 100001, "values": [{"value": clip}]}]
    snapshot["complex_attributes"] = groups + video_flat
    result = svc.write_back(db_session, item, [{"id": 11254, "values": [{"value": "pending"}]}], None, None,
                            additional_images=[new_img], new_video=clip, source_gallery=["https://cdn.example.com/stale.jpg"])
    assert not result["changed"] and len(requests) == 1
    assert "原图已变化" in result["mediaWarning"] and "线上已有视频" in result["mediaWarning"]
    assert "线上已有富内容" in result["mediaWarning"]
    svc.write_back(db_session, item, [], "Другое название", None, new_video=clip, source_gallery=[first, second])
    assert requests[1]["complex_attributes"] == groups + [{"attributes": video_flat}]


def test_write_back_rejects_wrong_listing_and_noops_early(monkeypatch):
    import pytest
    from erp.modules.content_optimizer import service as svc

    assert svc.write_back(object(), {"sku": "S1"}, [], None, None, additional_images=[]) == {"changed": False}
    monkeypatch.setattr(svc, "fetch_product_data", lambda *a: {
        "info": {"id": 1, "offer_id": "A"}, "attr_info": {"id": 1, "offer_id": "B", "attributes": []},
    })
    with pytest.raises(ValueError, match="完整属性快照"):
        svc.write_back(object(), {"ozonProductId": 1, "ozonOfferId": "A"}, [], "Новое название", None)
