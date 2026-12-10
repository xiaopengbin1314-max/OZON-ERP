"""内容评分内核（scoring）单测：公式档位、评分卡归一化、补分计划、适配器与路由。

覆盖 08-云端AI模块.md §7 的口径：
* 媒体 45 / 27 / 22.5 / 13.5 / 4.5 / 0，且「有视频但图不足 8 张」保底 18；
* 文本 101–500 字 25 分、≥501 字或带富文本 12.5 分、100 字以内无富文本 0 分；
* 属性填充率 >70% 30 分、50%–70% 15 分、15%–50% 7.5 分、≤15% 0 分。
"""
from __future__ import annotations

from erp.modules.content_optimizer import rating
from erp.modules.content_optimizer.scoring import adapter, contract, engine, normalize, spec
from erp.modules.content_optimizer.scoring import service as scoring_service


# ---------------------------------------------------------------- 公式

def test_media_tiers():
    assert engine.media_points(8, True) == 45.0
    assert engine.media_points(9, True) == 45.0
    assert engine.media_points(8, False) == 27.0
    assert engine.media_points(5, False) == 22.5
    assert engine.media_points(7, False) == 22.5
    assert engine.media_points(3, False) == 13.5
    assert engine.media_points(4, False) == 13.5
    assert engine.media_points(1, False) == 4.5
    assert engine.media_points(0, False) == 0.0


def test_media_video_floor():
    # 有视频但图不足 8 张：按 18 分保底，不按 0 张计 0 分
    assert engine.media_points(0, True) == 18.0
    assert engine.media_points(2, True) == 18.0
    assert engine.media_points(5, True) == 22.5


def test_text_tiers():
    assert engine.text_points(101, False) == 25.0
    assert engine.text_points(500, False) == 25.0
    assert engine.text_points(501, False) == 12.5
    assert engine.text_points(2000, False) == 12.5
    assert engine.text_points(100, False) == 0.0
    assert engine.text_points(0, False) == 0.0
    # 富文本 +12.5，且总分不超过 25
    assert engine.text_points(50, True) == 12.5
    assert engine.text_points(101, True) == 25.0
    assert engine.text_points(0, True) == 12.5


def test_attribute_tiers():
    assert engine.attribute_points(71, 100) == 30.0
    assert engine.attribute_points(100, 100) == 30.0
    assert engine.attribute_points(70, 100) == 15.0
    assert engine.attribute_points(50, 100) == 15.0
    assert engine.attribute_points(49, 100) == 7.5
    assert engine.attribute_points(16, 100) == 7.5
    assert engine.attribute_points(15, 100) == 0.0
    assert engine.attribute_points(0, 100) == 0.0
    assert engine.attribute_points(0, 0) == 0.0


def test_total_and_rounding():
    state = {"image_count": 4, "has_video": False, "description_len": 0,
             "has_rich_content": False, "attributes_filled": 0, "attributes_total": 100}
    assert engine.total_points(state) == 13.5
    assert engine.formula_total is engine.total_points
    assert engine.round_half_up(0.15) == 0.2
    assert engine.round_half_up(2.25) == 2.3
    assert engine.round_half_up(13.44, 1) == 13.4


def test_state_from_snapshot_prefers_state():
    assert engine.state_from_snapshot({"state": {"image_count": 3}})["image_count"] == 3
    derived = engine.state_from_snapshot({
        "media": {"image_count": 2, "has_video": True},
        "text": {"description_len": 120, "has_rich_content": False},
        "attributes": {"required_total": 10, "required_filled": 6},
    })
    assert derived == {"image_count": 2, "has_video": True, "description_len": 120,
                       "has_rich_content": False, "attributes_filled": 6, "attributes_total": 10}


def test_apply_and_merge_patches():
    base = dict(engine.DEFAULT_STATE, image_count=2)
    assert engine.apply_patches(base, [{"image_count": 5}, {"image_count": 3}])["image_count"] == 5
    assert engine.apply_patches(base, [{"has_video": False}, {"has_video": True}])["has_video"] is True
    merged = engine.merge_patches([{"image_count": 8}, {"has_video": True}, {"description_len": 101}])
    assert merged == {"image_count": 8, "has_video": True, "description_len": 101}


# ---------------------------------------------------------------- 归一化

def _groups():
    return [
        {"key": "media", "name": "Media", "weight": 45, "rating": 30.0,
         "conditions": [{"key": "images", "description": "至少 8 张图", "fulfilled": False, "cost": 50}],
         "improve_attributes": []},
        {"key": "text", "name": "Text", "weight": 25, "rating": 0.0,
         "conditions": [], "improve_attributes": []},
        {"key": "other_attributes", "name": "Attrs", "weight": 30, "rating": 10.0,
         "conditions": [{"key": "a15", "description": "填充 15%", "fulfilled": False, "cost": 25},
                        {"key": "a50", "description": "填充 50%", "fulfilled": False, "cost": 50},
                        {"key": "a70", "description": "填充 70%", "fulfilled": True, "cost": 100}],
         "improve_attributes": [{"id": 4191, "name": "注释"}]},
    ]


def test_normalize_unrated_card():
    card = normalize.to_score_card([], sku=1, total=None, synced_at="")
    assert card["source"] == "unrated" and card["ready"] is False
    assert card["total"] is None and card["grade"] is None
    assert [m["key"] for m in card["modules"]] == list(spec.MODULE_KEYS)
    assert all(m["points"] is None and m["absent"] for m in card["modules"])


def test_normalize_official_card():
    card = normalize.to_score_card(_groups(), sku=2, total=18.0, synced_at="2026-01-01T00:00:00+00:00")
    assert card["source"] == "official" and card["ready"] is True
    assert card["total"] == 18.0
    assert card["grade"] == {"level": "low", "label": "低", "color": "#f56c6c"}
    media = card["modules"][0]
    assert media["key"] == "media" and media["points"] == 13.5 and media["maxPoints"] == 45.0
    assert media["missingCount"] == 1
    assert card["unknownKeys"] == []


def test_grade_boundaries():
    assert spec.grade_for(39.9)["level"] == "low"
    assert spec.grade_for(40)["level"] == "basic"
    assert spec.grade_for(79.9)["level"] == "basic"
    assert spec.grade_for(80)["level"] == "high"
    assert spec.grade_for(None) is None
    assert spec.grade_for(True) is None


# ---------------------------------------------------------------- 评分卡 / 补分计划

def _snapshot(stacked: bool = True) -> dict:
    return {
        "sku": 555, "itemId": 7, "offerId": "SKU-555", "title": "t", "image": "http://x/1.jpg",
        "fetchedAt": "2026-12-08T00:00:00+00:00", "syncedAt": "2026-12-08T00:00:00+00:00",
        "official": {"groups": _groups() if stacked else [], "rating": 18.0},
        "media": {"image_count": 4, "image_urls": ["http://x/%d.jpg" % i for i in range(4)], "has_video": False},
        "text": {"description_len": 0, "has_rich_content": False,
                 "annotation_filled": False, "description_present": False},
        "attributes": {"required_total": 100, "required_filled": 0, "ratio_source": "official-percent",
                       "missing": [{"id": 4191, "name": "注释", "hasValue": False,
                                    "dictionary": False, "dictionaryHit": None, "value": None}],
                       "improve_total": 1, "percentile": None},
        "capabilities": {"image_generation": "ready", "video": "unavailable"},
        "capabilityDetails": {"video": "ffmpeg 不在 PATH"},
    }


def test_score_card_and_gaps():
    card = engine.score(_snapshot())
    assert card["total"] == 18.0
    assert card["formulaTotal"] == 13.5
    codes = [g["code"] for g in card["gaps"]]
    # 官方 groups 里已 fulfilled 的档位（media 视频、other a70）不再出缺口
    assert "media.video" not in codes
    assert "other_attributes.a70" not in codes
    assert "media.images_min" in codes
    assert "text.description_min" in codes
    assert "other_attributes.a15" in codes and "other_attributes.a50" in codes
    image_gap = next(g for g in card["gaps"] if g["code"] == "media.images_min")
    # rating 30 + cost 50 = 80 → (80-30)*45/100 = 22.5
    assert image_gap["deltaPoints"] == 22.5
    a15 = next(g for g in card["gaps"] if g["code"] == "other_attributes.a15")
    assert a15["deltaPoints"] == 7.5  # (35-10)*30/100
    assert card["potentialGain"] == round(
        sum(g["deltaPoints"] for g in card["gaps"]), 1)
    assert card["nextBestAction"] in codes


def test_score_unrated_keeps_reason():
    snapshot = _snapshot(stacked=False)
    snapshot["officialError"] = "HTTP 500"
    card = engine.score(snapshot)
    assert card["total"] is None and card["source"] == "unrated"
    assert "Ozon 未返回" in card["reason"] and "HTTP 500" in card["reason"]
    # 未评分时仍给出公式分与可执行的补分动作
    assert card["formulaTotal"] == 13.5 and card["gaps"]


def test_plan_what_if_and_recheck():
    card = engine.score(_snapshot())
    plan = engine.plan(card["gaps"], card)
    assert plan["expectedGain"] == round(sum(g["deltaPoints"] for g in card["gaps"]), 1)
    assert plan["expectedTotal"] == engine.what_if(card, [g["code"] for g in card["gaps"]])
    assert [s["order"] for s in plan["actions"]] == list(range(1, len(plan["actions"]) + 1))
    assert set(plan["byModule"]) == set(spec.MODULE_KEYS)

    only_images = engine.plan(card["gaps"], card, ["media.images_min"])
    # 公式 state（13.5）与官方总分（18）对不上 → 以官方总分为基线
    assert only_images["expectedTotal"] == 18.0 + 22.5
    assert only_images["expectedTotal"] == engine.what_if(card, ["media.images_min"])

    no_card = engine.plan(card["gaps"])
    assert no_card["expectedTotal"] is None
    assert no_card["expectedGain"] > 0
    assert engine.what_if(card, []) == card["total"]
    assert engine.what_if(card, ["nope"]) == card["total"]

    again = engine.recheck(card, engine.score(_snapshot()))
    assert again["delta"] == 0.0
    assert again["byModule"]["media"]["after"] == 13.5
    assert engine.recheck(None, card)["delta"] is None


# ---------------------------------------------------------------- 适配器

def test_adapter_from_item_and_payload():
    item = {"id": 7, "storeId": 1, "ozonProductId": 999, "ozonOfferId": "SKU-555",
            "title": "标题", "image": "http://x/cover.jpg"}
    info = {"sku": 555, "offer_id": "SKU-555", "title": "标题",
            "primary_image": "http://x/cover.jpg",
            "images": ["http://x/cover.jpg", "http://x/2.jpg"],
            "attributes": [{"id": 85, "values": [{"value": "Brand"}]},
                           {"id": 4191, "values": [{"value": "注释内容"}]},
                           {"id": 11254, "values": [{"value": "<p>富文本</p>"}]}]}
    data = {"client_id": "c", "api_key": "k", "info": info,
            "attr_info": {"attributes": info["attributes"]},
            "description": {"result": "<p>描述</p>"}, "attrs": info["attributes"]}
    snapshot = adapter.build_snapshot(item, data, {"groups": _groups(), "rating": 18.0})
    assert snapshot["sku"] == 555 and snapshot["itemId"] == 7
    assert snapshot["media"]["image_count"] == 2 and snapshot["media"]["has_video"] is False
    assert snapshot["text"]["description_len"] >= 2
    assert snapshot["text"]["has_rich_content"] is True
    assert snapshot["text"]["annotation_filled"] is True
    assert snapshot["attributes"]["ratio_source"] == "official-percent"
    assert snapshot["attributes"]["required_filled"] == 10
    assert snapshot["official"]["rating"] == 18.0


def test_adapter_without_official_rating_is_unknown():
    item = {"id": 8, "storeId": 1, "ozonProductId": 1000, "ozonOfferId": "SKU-1000"}
    snapshot = adapter.build_snapshot(item, None, None)
    assert snapshot["official"] == {}
    assert snapshot["attributes"]["ratio_source"] == "unknown"
    assert snapshot["attributes"]["required_total"] == 0
    assert snapshot["media"]["image_count"] == 0
    gap_codes = [g["code"] for g in engine.score(snapshot)["gaps"]]
    assert "other_attributes.unknown" in gap_codes


# ---------------------------------------------------------------- 服务层（无网络）

def test_score_item_with_stubbed_io(monkeypatch):
    info = {"sku": 555, "offer_id": "SKU-555", "title": "标题",
            "primary_image": "http://x/cover.jpg", "images": ["http://x/cover.jpg"],
            "attributes": [{"id": 85, "values": [{"value": "Brand"}]}]}
    data = {"client_id": "c", "api_key": "k", "info": info,
            "attr_info": {"attributes": info["attributes"]},
            "description": {}, "attrs": info["attributes"]}
    monkeypatch.setattr(scoring_service.optimizer_service, "fetch_product_data",
                        lambda session, item: data)
    monkeypatch.setattr(rating, "fetch", lambda sku, credentials: {"rating": 18.0, "groups": _groups()})
    scoring_service.clear_cache()
    item = {"id": 7, "storeId": 1, "ozonProductId": 555, "ozonOfferId": "SKU-555"}
    card = scoring_service.score_item(None, item, refresh=True)
    assert card["itemId"] == 7 and card["sku"] == 555
    assert card["total"] == 18.0 and card["cached"] is False
    assert card["evidence"]["imageCount"] == 1
    cached = scoring_service.score_item(None, item, refresh=False)
    assert cached["cached"] is True
    assert scoring_service.score_item(None, dict(item, ozonOfferId=""), refresh=True) is not None


def test_score_batch_collects_errors(monkeypatch):
    item = {"id": 1, "storeId": 1, "ozonProductId": 555, "ozonOfferId": "SKU-555"}
    monkeypatch.setattr(scoring_service, "resolve_items", lambda session, ids, skus: [item])
    monkeypatch.setattr(scoring_service.optimizer_service, "fetch_product_data",
                        lambda session, item: (_ for _ in ()).throw(PermissionError("店铺未授权")))
    scoring_service.clear_cache()
    result = scoring_service.score_batch(None, ids=[1], skus=None, refresh=True)
    assert result["items"] == [] and len(result["errors"]) == 1
    assert "店铺未授权" in result["errors"][0]["error"]


# ---------------------------------------------------------------- 路由

def test_spec_endpoint(api_env):
    client = api_env["client"]
    resp = client.get("/api/content-optimizer/scoring/spec")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ruleVersion"] == spec.RULE_VERSION
    assert body["maxTotal"] == 100.0
    assert [m["key"] for m in body["modules"]] == list(spec.MODULE_KEYS)
    assert len(body["mediaTiers"]) == len(spec.MEDIA_TIER_TABLE)
    assert body["grades"][-1]["level"] == "high"


def test_score_requires_selector(api_env):
    client = api_env["client"]
    resp = client.post("/api/content-optimizer/scoring/score", json={})
    assert resp.status_code == 400


def test_score_unknown_item_is_reported(api_env):
    client = api_env["client"]
    resp = client.post("/api/content-optimizer/scoring/score",
                       json={"ids": [987654], "skus": ["NOPE"], "refresh": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == [] and len(body["errors"]) == 2
    assert all("商品不存在" in e["error"] for e in body["errors"])


def test_single_score_404(api_env):
    client = api_env["client"]
    assert client.get("/api/content-optimizer/scoring/score/987654").status_code == 404


# ------------------------------------------------ 前端契约别名（/api/content-optimizer/*）

CONTRACT_ROUTES = {
    ("/api/content-optimizer/score", "POST"),
    ("/api/content-optimizer/score/{item_id}", "GET"),
    ("/api/content-optimizer/plan", "POST"),
    ("/api/content-optimizer/recheck", "POST"),
}


def _walk_routes(routes):
    """FastAPI 的 include_router 是惰性的（_IncludedRouter），要递归进 original_router。"""
    for route in routes:
        path = getattr(route, "path", None)
        if path is not None:
            yield path, tuple(sorted(getattr(route, "methods", set()) or ()))
        original = getattr(route, "original_router", None)
        if original is not None:
            yield from _walk_routes(getattr(original, "routes", []))


def test_contract_routes_registered():
    from erp.main import app

    registered = {
        (path, method)
        for path, methods in _walk_routes(app.routes)
        for method in methods
    }
    missing = {(path, method) for path, method in CONTRACT_ROUTES
               if (path, method) not in registered}
    assert not missing, (missing, sorted(p for p, _ in registered if "optimizer" in p))


def test_contract_score_requires_selector(api_env):
    client = api_env["client"]
    assert client.post("/api/content-optimizer/score", json={}).status_code == 400
    assert client.post("/api/content-optimizer/score",
                       json={"ids": [], "skus": []}).status_code == 400


def test_contract_score_shape(api_env, monkeypatch):
    client = api_env["client"]
    card = dict(engine.score(_snapshot()), itemId=7)
    monkeypatch.setattr(scoring_service, "score_batch",
                        lambda *a, **k: {"items": [card], "errors": []})
    resp = client.post("/api/content-optimizer/score", json={"ids": [7]})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"items", "summary", "errors"}
    item = body["items"][0]
    assert item["id"] == 7 and item["sku"] == "555"
    assert set(item["score"]) == {"total", "grade", "ready", "source", "syncedAt"}
    assert item["score"]["total"] == 18.0 and item["score"]["source"] == "official"
    assert item["score"]["grade"]["level"] == "low"
    assert {m["key"] for m in item["modules"]} == set(spec.MODULE_KEYS)
    assert item["gaps"] and all(g["action"]["type"] in contract.FRONTEND_ACTION_TYPES
                                for g in item["gaps"])
    assert body["summary"]["count"] == 1
    assert body["summary"]["avgScore"] == 18.0
    assert body["summary"]["gradeDist"]["low"] == 1


def test_contract_plan_shape(api_env, monkeypatch):
    client = api_env["client"]
    card = dict(engine.score(_snapshot()), itemId=7)
    plan = engine.plan(card["gaps"], card)
    monkeypatch.setattr(scoring_service, "plan_batch",
                        lambda *a, **k: {"items": [dict(card, plan=plan)], "errors": []})
    resp = client.post("/api/content-optimizer/plan", json={"ids": [7]})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) >= {"items", "expectedGainTotal", "byModule"}
    assert set(body["byModule"]) == set(spec.MODULE_KEYS)
    row = body["items"][0]
    assert row["id"] == 7 and row["actions"]
    assert row["expectedGain"] == plan["expectedGain"]
    assert all("deltaPoints" in action for action in row["actions"])
    assert body["expectedGainTotal"] == plan["expectedGain"]


def test_contract_plan_empty_ids(api_env):
    client = api_env["client"]
    body = client.post("/api/content-optimizer/plan", json={"ids": []}).json()
    assert body["items"] == [] and body["expectedGainTotal"] == 0.0
    assert body["byModule"] == {key: 0.0 for key in spec.MODULE_KEYS}


def test_contract_recheck_shape(api_env, monkeypatch):
    client = api_env["client"]
    rows = [{"id": 7, "sku": "555", "before": 18.0, "after": 45.0, "delta": 27.0,
             "changed": True, "byModule": {"media": 27.0}}]
    monkeypatch.setattr(scoring_service, "recheck_batch",
                        lambda *a, **k: {"items": rows, "errors": []})
    resp = client.post("/api/content-optimizer/recheck",
                       json={"ids": [7], "before": {"7": 18.0}})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"][0]["before"] == 18.0
    assert body["items"][0]["after"] == 45.0
    assert body["items"][0]["delta"] == 27.0
    assert body["items"][0]["byModule"]["media"] == 27.0


def test_contract_aliases_keep_internal_routes(api_env):
    client = api_env["client"]
    assert client.get("/api/content-optimizer/scoring/spec").status_code == 200


# ------------------------------------------------ lead 复核口径：已满足不报缺口 / 阶梯 what-if

def _lead_groups() -> list[dict]:
    return [
        {"key": "media", "name": "Media", "weight": 45, "rating": 90.0,
         "conditions": [
             {"key": "video", "description": "视频", "fulfilled": True, "cost": 40},
             {"key": "images_1_2", "description": "1-2 张", "fulfilled": False, "cost": 10},
             {"key": "images_3_4", "description": "3-4 张", "fulfilled": False, "cost": 30},
             {"key": "images_5_7", "description": "5-7 张", "fulfilled": True, "cost": 50},
             {"key": "images_8", "description": "8 张", "fulfilled": False, "cost": 60},
         ],
         "improve_attributes": [{"id": 4195, "name": "图片"}]},
        {"key": "text", "name": "Text", "weight": 25, "rating": 100.0,
         "conditions": [
             {"key": "c100", "description": "100 字", "fulfilled": False, "cost": 100},
             {"key": "c500", "description": "500 字", "fulfilled": True, "cost": 50},
             {"key": "rich", "description": "富文本", "fulfilled": True, "cost": 50},
         ],
         "improve_attributes": []},
        {"key": "other_attributes", "name": "Attrs", "weight": 30, "rating": 100.0,
         "conditions": [
             {"key": "a15", "description": "15%", "fulfilled": False, "cost": 25},
             {"key": "a50", "description": "50%", "fulfilled": False, "cost": 50},
             {"key": "a70", "description": "70%", "fulfilled": True, "cost": 100},
         ],
         "improve_attributes": []},
    ]


def test_fulfilled_conditions_produce_no_gap():
    import erp.modules.content_optimizer.scoring.gaps as gaps_module

    card = normalize.to_score_card(_lead_groups(), sku="6455311859", total=95.5, synced_at="")
    # rating=100 的模块，未满足条件也提不动分，missingCount 必须为 0
    counts = {m["key"]: m["missingCount"] for m in card["modules"]}
    assert counts == {"media": 1, "text": 0, "other_attributes": 0}

    gaps = gaps_module.derive_gaps(card)
    codes = [g["code"] for g in gaps]
    # 已 fulfilled 的 video / images_5_7 / c500 / rich / a70 全部不出缺口
    assert codes == ["media.images_min"]
    assert len(gaps) == 1 and gaps[0]["deltaPoints"] == 4.5


def test_gap_delta_follows_what_if_ladder():
    import erp.modules.content_optimizer.scoring.gaps as gaps_module

    card = normalize.to_score_card(_lead_groups(), sku="6455311859", total=95.5, synced_at="")
    gap = gaps_module.derive_gaps(card)[0]
    # media rating 90 + 未满足档成本 10+30+60 = 190 → 封顶 100
    # delta = (100-90) * 45/100 = 4.5，而不是 10+30+60 线性相加
    assert gap["deltaPoints"] == 4.5
    assert gap["deltaPoints"] == engine.round_half_up(
        (min(100.0, 90.0 + 10 + 30 + 60) - 90.0) * 45 / 100, 1
    )
    # 阶梯重叠时增量不等于成本直加
    assert gap["deltaPoints"] != engine.round_half_up(100 * 45 / 100, 1)
def _card_with(*gaps):
    return {"gaps": [dict(gap) for gap in gaps]}


def test_flags_for_maps_internal_action_names():
    import erp.modules.content_optimizer.scoring.service as svc

    card = _card_with(
        {"module": "media", "code": "media.video", "deltaPoints": 18.0, "auto": True,
         "action": {"type": "generate_video"}},
        {"module": "media", "code": "media.images_min", "deltaPoints": 13.5, "auto": True,
         "action": {"type": "generate_images"}},
        {"module": "text", "code": "text.description_min", "deltaPoints": 12.5, "auto": True,
         "action": {"type": "ai_write_description"}},
        {"module": "other_attributes", "code": "other_attributes.11254", "deltaPoints": 7.5,
         "auto": True, "action": {"type": "attribute_suggest"}},
    )
    assert svc.flags_for([card]) == {
        "generateVideo": True,
        "optimizeImages": True,
        "completeImageSet": True,
        "optimizeDescription": True,
        "optimizeAttributes": True,
    }


def test_flags_for_skips_blocked_zero_and_manual_gaps():
    import erp.modules.content_optimizer.scoring.service as svc

    card = _card_with(
        {"module": "media", "code": "media.video", "deltaPoints": 18.0, "auto": True,
         "blocked": "ffmpeg 不在 PATH", "action": {"type": "generate_video"}},
        {"module": "text", "code": "text.rich_content", "deltaPoints": 0.0, "auto": True,
         "action": {"type": "rich_text_builder"}},
        {"module": "media", "code": "media.unknown", "deltaPoints": 9.0, "auto": False,
         "action": {"type": "manual_review"}},
    )
    assert svc.flags_for([card]) == {}


def test_flags_for_respects_module_filter():
    import erp.modules.content_optimizer.scoring.service as svc

    card = _card_with(
        {"module": "media", "code": "media.video", "deltaPoints": 18.0, "auto": True,
         "action": {"type": "generate_video"}},
        {"module": "text", "code": "text.description_min", "deltaPoints": 12.5, "auto": True,
         "action": {"type": "ai_write_description"}},
    )
    assert svc.flags_for([card], ["text"]) == {"optimizeDescription": True}
