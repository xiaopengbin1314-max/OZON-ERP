"""类目匹配引擎测试（不调用真实 Ozon / AI）。"""
from __future__ import annotations

from erp.modules.category import ai_matcher, matcher
from erp.modules.category.models import OzonCategory


def _seed_tree(session) -> None:
    """种一棵含两个 L3 的 mini 树，覆盖精确匹配与消歧。"""
    l1 = OzonCategory(level=1, category_name="电子", category_name_zh="电子", category_name_ru="Электроника")
    session.add(l1)
    session.flush()
    l2 = OzonCategory(
        parent_id=l1.id,
        description_category_id=17028741,
        level=2,
        category_name="手机",
        category_name_zh="手机",
        category_name_ru="телефоны",
    )
    session.add(l2)
    session.flush()
    session.add(
        OzonCategory(
            parent_id=l2.id,
            type_id=92851,
            level=3,
            category_name="智能手机",
            category_name_zh="智能手机",
            category_name_ru="смартфоны",
        )
    )
    session.add(
        OzonCategory(
            parent_id=l2.id,
            type_id=92852,
            level=3,
            category_name="手机壳",
            category_name_zh="手机壳",
            category_name_ru="чехлы",
        )
    )
    session.flush()


def test_match_without_category_falls_back(api_client, monkeypatch):
    """老版采集编辑器允许空来源类目：走标题兜底匹配而非 400。"""
    # Never use the model configured in the running ERP for a category test.
    monkeypatch.setattr(ai_matcher, "get_ai_config", lambda: {"api_key": ""})
    result = api_client.post(
        "/api/categories/match", json={"platform": "ozon", "title": "storage box"}
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["matched"] is False
    assert body["candidates"] == []
    assert body["reason"]


def test_match_general_mapping_layer(api_client, db_session):
    """层 2：静态 GENERAL_MAPPINGS 子串命中（不需要本地类目树）。"""
    from data.category_mapping_general import GENERAL_MAPPINGS

    mapping = next(m for m in GENERAL_MAPPINGS if m.get("source_patterns"))
    pattern = mapping["source_patterns"][0]
    result = api_client.post(
        "/api/categories/match", json={"category": f"采集 > {pattern} > 详情", "platform": "1688"}
    )
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["matched"] is True
    assert data["_source"] == "general"
    assert data["description_category_id"] == mapping["description_category_id"]
    assert data["type_id"] == mapping["type_id"]
    assert data["confidence"] == "high"


def test_match_exact_l3_and_cache(api_client, db_session):
    _seed_tree(db_session)
    db_session.commit()

    first = api_client.post("/api/categories/match", json={"category": "电子 > 手机 > 智能手机"}).json()
    assert first["matched"] is True
    assert first["_source"] == "exact_l3_zh"
    assert first["type_id"] == 92851
    assert first["description_category_id"] == 17028741
    assert first["confidence"] == "high"

    # 第二次应命中缓存（层 1）
    second = api_client.post("/api/categories/match", json={"category": "电子 > 手机 > 智能手机"}).json()
    assert second["matched"] is True
    assert second["_source"] == "cache"
    assert second["type_id"] == 92851


def test_match_exact_l3_russian_and_plural(api_client, db_session):
    _seed_tree(db_session)
    db_session.commit()

    # 俄文精确
    ru = api_client.post("/api/categories/match", json={"category": "Электроника > Телефоны > Смартфоны"}).json()
    assert ru["matched"] is True
    assert ru["_source"] in ("exact_l3_ru", "exact_l3_ru_norm")
    assert ru["type_id"] == 92851

    # L2 精确匹配（L3 未定时 matched=False，由层 3 单独返回候选；
    # 主流程会继续走层 4，所以这里直接测 _try_exact_name_match）
    from erp.modules.category.sync import get_category_tree_bilingual

    tree = get_category_tree_bilingual(db_session, use_cache=True)
    flat = matcher._build_flat_categories(tree)
    l2 = matcher._try_exact_name_match("телефоны", flat, "ru")
    assert l2 is not None
    assert l2["matched"] is False
    assert l2["_source"] == "exact_l2_ru"
    assert l2["description_category_id"] == 17028741
    assert len(l2["candidates"]) == 2


def test_match_keyword_scoring(api_client, db_session, monkeypatch):
    """层 4：精确名称打不中时走关键词打分（关闭 AI）。"""
    _seed_tree(db_session)
    db_session.commit()
    monkeypatch.setattr(matcher, "_try_ai_match", lambda *a, **k: None)

    result = api_client.post("/api/categories/match", json={"category": "智能手机保护壳配件"}).json()
    # 关键词层命中"手机壳"或"智能手机"
    assert result["_source"] in ("keyword", "partial_l3", "no_match")
    if result["matched"]:
        assert result["type_id"] in (92851, 92852)
        assert result["confidence"] in ("high", "medium")


def test_match_empty_tree_without_general(api_client, monkeypatch, tmp_path):
    """既无本地树、又无通用映射命中、Ozon 凭据缺失 → 返回加载失败原因。

    隔离三类外部状态：凭证 provider（读真实运行库）、类目树内存缓存、
    data/cache 磁盘缓存——否则本机配好店铺后该用例会拿到真实类目树。
    """
    from erp.shared import ozon_client

    monkeypatch.setattr(matcher, "_try_general_mappings", lambda *a, **k: None)
    monkeypatch.setattr(ozon_client, "_credentials_provider", None)
    monkeypatch.setattr(ozon_client, "CACHE_DIR", tmp_path)
    monkeypatch.delenv("OZON_CLIENT_ID", raising=False)
    monkeypatch.delenv("OZON_API_KEY", raising=False)
    ozon_client.clear_memory_cache()

    result = api_client.post("/api/categories/match", json={"category": "这是一个不会命中任何映射的奇怪类目XYZ"}).json()
    assert result["matched"] is False
    assert "加载类目树失败" in result["reason"] or "类目树为空" in result["reason"]
