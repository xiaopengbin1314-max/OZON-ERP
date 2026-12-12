"""批量流水线接新内核的集成测试。

口径：官方分组存在时，体检报告旧字段全部由评分卡派生（overall 等于官方总分）；
官方不可用时回落旧 rule_engine，旧字段不缺失；动作决策只吃 scoreCard 的 gap。
"""
from __future__ import annotations

from typing import Any

import pytest

from erp.modules.content_optimizer import service as svc


def _info(**kw: Any) -> dict[str, Any]:
    base = {
        "id": 100,
        "offer_id": "SKU-100",
        "name": "Плед",
        "primary_image": "https://cdn.ozon.ru/main.jpg",
        "images": [f"https://cdn.ozon.ru/{index}.jpg" for index in range(1, 8)],
    }
    base.update(kw)
    return base


def _data(**info_kw: Any) -> dict[str, Any]:
    info = _info(**info_kw)
    return {
        "info": info,
        "attr_info": {"id": 100, "offer_id": "SKU-100", "attributes": []},
        "attrs": [],
        "description": {"description": "Описание" * 40},
        "client_id": "fixture",
        "api_key": "fixture",
    }


def _official(*, video_done: bool = True, images_done: bool = False) -> dict[str, Any]:
    return {
        "groups": [
            {
                "key": "media",
                "name": "Медиа",
                "weight": 45,
                "rating": 90,
                "conditions": [
                    {"key": "video", "description": "Видео", "fulfilled": video_done, "cost": 40},
                    {"key": "images_8", "description": "8 фото", "fulfilled": images_done, "cost": 60},
                ],
                "improve_attributes": [{"id": 4195, "name": "图片"}],
            },
            {"key": "text", "name": "Текст", "weight": 25, "rating": 100, "conditions": []},
            {"key": "other_attributes", "name": "Характеристики", "weight": 30, "rating": 100,
             "conditions": []},
        ],
        "rating": 95.5,
    }


class _Item(dict):
    pass


def _item() -> dict[str, Any]:
    return _Item({"id": 7, "storeId": 1, "ozonProductId": 100, "ozonOfferId": "SKU-100",
                  "sku": "100", "title": "Плед"})


def test_check_one_uses_official_card(monkeypatch, db_session):
    data = _data()
    monkeypatch.setattr(svc, "fetch_product_data", lambda *a, **k: data)
    monkeypatch.setattr(svc.rating, "fetch", lambda *a, **k: _official())

    result = svc.check_one(db_session, _item())
    report = result["report"]

    assert report["overall"] == 95.5
    assert report["scoreSource"] == "official"
    assert report["scoreCard"]["score"]["ready"] is True
    # 主图 1 + 相册 7 = 8 张；官方 images_8 仍未满足（以平台条件为准）
    assert report["image_count"] == 8
    assert report["image_target"] == 8 and report["image_gap"] == 0
    assert report["video"] is True and report["rich_content"] is False
    assert "4195" in report["improve_attributes"]
    media = next(row for row in report["groups"] if row["key"] == "media")
    assert media["rating"] == 90 and media["weight"] == 45
    assert any(row["key"] == "video" and row["fulfilled"] is True and row["cost"] == 40
               for row in media["conditions"])
    # gap 驱动：视频已满足，不得再出补视频缺口
    codes = [gap["code"] for gap in report["scoreCard"]["gaps"]]
    assert codes == ["media.images_min"]


def test_check_one_falls_back_to_legacy_when_official_missing(monkeypatch, db_session):
    data = _data()
    monkeypatch.setattr(svc, "fetch_product_data", lambda *a, **k: data)
    monkeypatch.setattr(svc.rating, "fetch", lambda *a, **k: {})

    report = svc.check_one(db_session, _item())["report"]

    assert report["scoreSource"] == "unrated"
    assert isinstance(report["overall"], (int, float))
    for key in ("image_count", "image_target", "image_gap", "annotation_length", "rich_content",
                "video", "attributes_filled", "attributes_total", "improve_attributes",
                "suggestions", "groups"):
        assert key in report
    assert report["scoreCard"]["score"]["ready"] is False


def test_optimize_one_skips_video_when_gap_fulfilled(monkeypatch, db_session):
    data = _data()
    monkeypatch.setattr(svc, "fetch_product_data", lambda *a, **k: data)
    monkeypatch.setattr(svc.rating, "fetch",
                        lambda *a, **k: _official(video_done=True, images_done=True))
    monkeypatch.setattr(svc, "has_successful_history", lambda *a, **k: False)

    result = svc.optimize_one(db_session, _item(), {"generateVideo": True})

    assert result["status"] == "skipped"
    report = result.get("report") or {}
    assert "video" not in (report.get("media") or {}), report.get("media")
    assert not any(gap["code"] == "media.video" for gap in (report.get("scoreCard") or {}).get("gaps") or [])
