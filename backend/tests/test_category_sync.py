"""category Phase B 测试：树同步、属性/字典值同步（monkeypatch 掉 Ozon HTTP 调用）。"""
from __future__ import annotations

import pytest

from erp.shared import ozon_client


ZH_TREE = {
    "result": [
        {
            "description_category_id": 17028741,
            "category_name": "手机",
            "disabled": False,
            "children": [
                {
                    "description_category_id": 17028741,
                    "category_name": "手机",
                    "children": [{"type_id": 92851, "type_name": "智能手机", "children": []}],
                }
            ],
        }
    ]
}

RU_TREE = {
    "result": [
        {
            "description_category_id": 17028741,
            "category_name": "Телефоны",
            "children": [
                {
                    "description_category_id": 17028741,
                    "category_name": "Телефоны",
                    "children": [{"type_id": 92851, "type_name": "Смартфоны"}],
                }
            ],
        }
    ]
}

ZH_ATTRS = {
    "result": [
        {"id": 9089, "name": "颜色", "type": "String", "is_required": True,
         "dictionary_id": 1960, "group_name": "关键属性"},
        {"id": 4180, "name": "名称", "type": "String"},
    ]
}

RU_ATTRS = {
    "result": [
        {"id": 9089, "name": "Цвет", "type": "String", "is_required": True,
         "dictionary_id": 1960, "group_name": "Ключевые"},
    ]
}


@pytest.fixture()
def fake_ozon_tree(monkeypatch):
    monkeypatch.setattr(ozon_client, "get_category_tree", lambda language, **kw: ZH_TREE if language == "ZH_HANS" else RU_TREE)


def test_sync_category_tree_writes_bilingual_tree(api_client, db_session, fake_ozon_tree, monkeypatch):
    from erp.modules.category import sync as category_sync

    result = category_sync.sync_category_tree(db_session, force=True)
    assert result["success"] is True, result
    assert result["total_count"] == 3

    tree = api_client.get("/api/categories/tree").json()["tree"]
    l1 = tree[0]
    assert l1["category_name"] == "手机（Телефоны）"
    assert l1["category_name_zh"] == "手机"
    assert l1["category_name_ru"] == "Телефоны"
    l3 = l1["children"][0]["children"][0]
    assert l3["type_id"] == 92851
    assert l3["type_name"] == "智能手机（Смартфоны）"
    assert l3["type_name_ru"] == "Смартфоны"

    status = api_client.get("/api/categories/sync/status").json()
    assert status["category_count"] == 3
    assert status["needs_sync"] is False
    assert status["last_success"]["total_count"] == 3

    history = api_client.get("/api/categories/sync/history").json()
    assert history["total"] >= 1
    assert history["list"][0]["status"] == "success"


def test_sync_skips_when_fresh(api_client, db_session, fake_ozon_tree, monkeypatch):
    from erp.modules.category import sync as category_sync

    first = category_sync.sync_category_tree(db_session, force=True)
    assert first["success"]

    calls = {"n": 0}

    def counting_tree(language, **kwargs):
        calls["n"] += 1
        return ZH_TREE if language == "ZH_HANS" else RU_TREE

    monkeypatch.setattr(ozon_client, "get_category_tree", counting_tree)
    second = category_sync.sync_category_tree(db_session, force=False)
    assert second["success"] is True
    assert calls["n"] == 0, "数据新鲜时不应再次调用 Ozon API"


def test_sync_reports_missing_credentials(api_client, db_session, monkeypatch):
    def no_credentials(endpoint, body, client_id=None, api_key=None):
        raise ozon_client.OzonAPIError("未配置 Ozon API 凭证", 401)

    monkeypatch.setattr(ozon_client, "_call_ozon_api", no_credentials)
    from erp.modules.category import sync as category_sync

    result = category_sync.sync_category_tree(db_session, force=True)
    assert result["success"] is False
    assert "凭证" in result["message"]

    log = api_client.get("/api/categories/sync/history").json()["list"][0]
    assert log["status"] == "failed"
    assert "凭证" in log["error_message"]


def test_attribute_and_dict_sync(api_client, db_session, monkeypatch):
    from erp.modules.category import sync as category_sync
    from erp.modules.category.service import get_attributes_with_dict, find_dict_values

    monkeypatch.setattr(
        ozon_client, "get_category_attributes",
        lambda description_category_id, type_id, language, **kw: (
            {"result": []}
            if description_category_id == 123
            else (ZH_ATTRS if language == "ZH_HANS" else RU_ATTRS)
        ),
    )
    monkeypatch.setattr(
        ozon_client, "get_attribute_values_full",
        lambda description_category_id, type_id, attribute_id, language="ZH_HANS", **kw: {
            "result": [
                {"id": 1, "value": "黑色", "info": "", "picture": ""},
                {"id": 2, "value": "白色", "info": "", "picture": ""},
            ],
            "has_next": False,
        },
    )

    result = category_sync.sync_single_category_attributes(db_session, 17028741, 92851, force=True)
    assert result["success"] is True
    assert result["attr_count"] == 2

    attrs = get_attributes_with_dict(db_session, 17028741, 92851)
    color = next(a for a in attrs if a["attribute_id"] == 9089)
    assert color["name"] == "颜色（Цвет）"
    assert color["type"] == "select"

    # 重复同步（非 force）→ 从库读取
    again = category_sync.sync_single_category_attributes(db_session, 17028741, 92851)
    assert again["from_cache"] is True

    # 二次同步的类目 → API 未返回时保留本地
    empty = category_sync.sync_single_category_attributes(db_session, 123, 456)
    assert empty["success"] is False

    dict_result = category_sync.sync_single_attribute_values(db_session, 17028741, 92851, 9089, 1960, force=True)
    assert dict_result["success"] is True
    assert dict_result["value_count"] == 2
    values = find_dict_values(db_session, 1960, type_id=92851, description_category_id=17028741)
    assert {v["value"] for v in values} == {"黑色", "白色"}

    # 字典值接口此时应直接命中本地库
    response = api_client.get(
        "/api/categories/attribute-values",
        params={"description_category_id": 17028741, "type_id": 92851, "attribute_id": 9089},
    ).json()
    assert response["syncing"] is False
    assert response["total"] == 2
