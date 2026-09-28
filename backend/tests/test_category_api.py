"""category 模块 Phase A 测试（内存库；同步在 test_category_sync.py 另测）。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from erp.modules.category import sync as category_sync
from erp.modules.category.models import CategoryAttribute, CategoryMapping, OzonCategory


def _seed_tree(session: Session) -> None:
    """种一棵 mini 类目树：L1 电子 → L2 手机(17028741) → L3 智能手机(92851)。"""
    l1 = OzonCategory(level=1, category_name="电子", category_name_zh="电子", category_name_ru="Электроника")
    session.add(l1)
    session.flush()
    l2 = OzonCategory(
        parent_id=l1.id,
        description_category_id=17028741,
        level=2,
        category_name="手机（Телефоны）",
        category_name_zh="手机",
        category_name_ru="Телефоны",
    )
    session.add(l2)
    session.flush()
    l3 = OzonCategory(
        parent_id=l2.id,
        type_id=92851,
        level=3,
        category_name="智能手机（Смартфоны）",
        category_name_zh="智能手机",
        category_name_ru="Смартфоны",
    )
    session.add(l3)
    session.flush()


def test_local_tree_and_search(api_client, db_session):
    _seed_tree(db_session)

    tree = api_client.get("/api/categories/tree").json()["tree"]
    assert len(tree) == 1
    assert tree[0]["children"][0]["description_category_id"] == 17028741
    l3 = tree[0]["children"][0]["children"][0]
    assert l3["type_id"] == 92851
    assert l3["type_name_zh"] == "智能手机"

    found = api_client.get("/api/categories/search", params={"keyword": "智能手机"}).json()
    assert found["total"] == 1
    row = found["list"][0]
    assert row["type_id"] == 92851
    assert row["description_category_id"] == 17028741
    assert row["parent_category_name_zh"] == "手机"


def test_mapping_crud_requires_valid_pair(api_client, db_session, monkeypatch, tmp_path):
    # 空类目库 → 回退 Ozon API 树校验；无凭据时应报凭证错误。
    # 依赖三处外部状态都要隔离：凭证 provider 读真实运行库、类目树有进程内存缓存，
    # 还有 data/cache/category_tree_*.json 磁盘缓存。任一处漏掉，用例结果都会
    # 随「本机是否配好店铺 / 是否跑过同步」漂移。
    from erp.shared import ozon_client

    monkeypatch.setattr(ozon_client, "_credentials_provider", None)
    monkeypatch.setattr(ozon_client, "CACHE_DIR", tmp_path)
    monkeypatch.delenv("OZON_CLIENT_ID", raising=False)
    monkeypatch.delenv("OZON_API_KEY", raising=False)
    ozon_client.clear_memory_cache()

    rejected = api_client.post(
        "/api/categories/mappings",
        json={"source_category": "玩具/毛绒玩具", "description_category_id": 1, "type_id": 2},
    )
    assert rejected.status_code == 400
    assert "凭证" in rejected.json()["detail"]

    _seed_tree(db_session)
    # 先提交：后续请求若触发依赖回滚，不会丢种子数据（同一连接共享事务）
    db_session.commit()

    created = api_client.post(
        "/api/categories/mappings",
        json={
            "source_category": "电子/手机",
            "title": "",
            "description_category_id": 17028741,
            "type_id": 92851,
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["label"] == "电子 / 手机 / 智能手机"

    # 错配的 type → 校验失败
    invalid = api_client.post(
        "/api/categories/mappings",
        json={"source_category": "x", "description_category_id": 17028741, "type_id": 999},
    )
    assert invalid.status_code == 400
    assert "typeId 不属于" in invalid.json()["detail"]

    listed = api_client.get("/api/categories/mappings").json()
    assert listed["total"] == 1
    assert listed["stats"]["manual_entries"] == 1

    deleted = api_client.request(
        "DELETE",
        "/api/categories/mappings",
        json={"source_category": "电子/手机", "title": ""},
    )
    assert deleted.status_code == 200
    assert api_client.get("/api/categories/mappings").json()["total"] == 0


def test_attributes_endpoint_reads_local_library(api_client, db_session, monkeypatch, tmp_path):
    # 本测试只验证读取路径，屏蔽后台字典同步的任务提交
    monkeypatch.setattr(category_sync, "submit_attr_values_sync_job", lambda *a, **k: None)
    # 「未同步类目 → 在线拉取」这一分支要断言无凭据时的报错，所以必须隔离三处
    # 外部状态：凭证 provider（读真实运行库）、类目树内存缓存、data/cache 磁盘缓存。
    from erp.shared import ozon_client

    monkeypatch.setattr(ozon_client, "_credentials_provider", None)
    monkeypatch.setattr(ozon_client, "CACHE_DIR", tmp_path)
    monkeypatch.delenv("OZON_CLIENT_ID", raising=False)
    monkeypatch.delenv("OZON_API_KEY", raising=False)
    ozon_client.clear_memory_cache()

    _seed_tree(db_session)
    db_session.add(
        CategoryAttribute(
            description_category_id=17028741,
            type_id=92851,
            attribute_id=4180,
            name="名称",
            name_zh="名称",
            attr_type="String",
        )
    )
    db_session.add(
        CategoryAttribute(
            description_category_id=17028741,
            type_id=92851,
            attribute_id=9089,
            name="颜色（Цвет）",
            name_zh="颜色",
            attr_type="String",
            is_required=1,
            dictionary_id=1960,
            group_name="关键属性",
        )
    )
    db_session.commit()

    # 未同步的类目 → 在线拉取；测试环境无 Ozon 凭据 → 500 + 凭证提示
    missing = api_client.get(
        "/api/categories/attributes",
        params={"description_category_id": 1, "type_id": 2},
    )
    assert missing.status_code == 500
    assert "凭证" in missing.json()["detail"]

    response = api_client.get(
        "/api/categories/attributes",
        params={"description_category_id": 17028741, "type_id": 92851},
    )
    assert response.status_code == 200, response.text
    attrs = response.json()["list"]
    # 通用属性 4180（名称）被过滤，只剩颜色
    assert len(attrs) == 1
    color = attrs[0]
    assert color["attribute_id"] == 9089
    assert color["type"] == "select"  # 有 dictionary_id → 下拉
    assert color["required"] is True

    # 字典值未同步 → 提交后台同步并返回 syncing=True（Phase B 行为，与老版一致）
    values = api_client.get(
        "/api/categories/attribute-values",
        params={"description_category_id": 17028741, "type_id": 92851, "attribute_id": 9089},
    ).json()
    assert values["list"] == []
    assert values["syncing"] is True

    # 无字典的属性 → 404
    free_text = api_client.get(
        "/api/categories/attribute-values",
        params={"description_category_id": 17028741, "type_id": 92851, "attribute_id": 4180},
    )
    assert free_text.status_code == 404


def test_promote_candidates_and_general_info(api_client, db_session):
    _seed_tree(db_session)
    db_session.add(
        CategoryMapping(
            cache_key="abcdef1234567890",
            source_category="手机壳",
            title="",
            description_category_id=17028741,
            type_id=92851,
            label="电子 / 手机 / 智能手机",
            confidence="high",
            matched=1,
            manual=0,
            hit_count=9,
        )
    )
    db_session.flush()

    candidates = api_client.get(
        "/api/categories/mappings/promote-candidates", params={"min_hits": 5}
    ).json()
    assert candidates["total"] == 1
    assert candidates["candidates"][0]["hit_count"] == 9
    assert candidates["candidates"][0]["general_entry"]["source_keywords"]

    general = api_client.get("/api/categories/mappings/general").json()
    assert general["general_mappings_count"] > 0
    assert general["synonym_count"] > 0


def test_sync_status_and_attribute_stats(api_client):
    status = api_client.get("/api/categories/sync/status").json()
    assert status["category_count"] == 0
    assert status["needs_sync"] is True
    assert status["l3_count"] == 0

    attr_status = api_client.get("/api/categories/attributes/sync/status").json()
    assert attr_status["attr_count"] == 0
    assert attr_status["is_syncing"] is False
