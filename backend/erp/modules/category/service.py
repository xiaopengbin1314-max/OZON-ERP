"""类目域数据访问服务。

自旧 models/category.py + services/category_mapping_cache.py 平移：
SQL 语义逐条保留，仅换成 ORM。树/属性同步与匹配引擎在 Phase B
（依赖 Ozon API 共享客户端）迁入。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import alias, delete, func, select
from sqlalchemy.orm import Session

from .models import (
    AttrSyncProgress,
    AttributeDictionaryValue,
    CategoryAttribute,
    CategoryMapping,
    CategorySyncLog,
    OzonCategory,
)

# 与旧版一致的缓存策略
CACHE_TTL_SECONDS = 30 * 24 * 3600
MAX_MAPPINGS = 2000


class CategoryError(ValueError):
    """业务错误，router 层转为 HTTP 4xx。"""


def generate_key(source_category: str, title: str = "") -> str:
    raw = f"{source_category or ''}||{title or ''}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def row_dict(row: Any) -> dict[str, Any]:
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


# ===== OzonCategory =====


def category_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(OzonCategory)) or 0)


def category_count_by_level(session: Session, level: int) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(OzonCategory).where(OzonCategory.level == level)
        )
        or 0
    )


def get_tree(session: Session) -> list[dict[str, Any]]:
    """完整类目树（嵌套结构，与旧 JSON 缓存格式兼容）。"""
    rows = session.scalars(select(OzonCategory).order_by(OzonCategory.level, OzonCategory.id)).all()
    if not rows:
        return []
    by_id: dict[int, dict[str, Any]] = {}
    l1_list: list[dict[str, Any]] = []
    for row in rows:
        node = row_dict(row)
        if node.get("level") == 3:
            node["type_name"] = node.get("category_name", "")
            node["type_name_zh"] = node.get("category_name_zh", "")
            node["type_name_ru"] = node.get("category_name_ru", "")
        node["children"] = []
        by_id[node["id"]] = node
    for row in rows:
        node = by_id[row.id]
        if row.level == 1:
            l1_list.append(node)
        elif row.parent_id and row.parent_id in by_id:
            by_id[row.parent_id]["children"].append(node)
    return l1_list


def search_categories(session: Session, keyword: str, limit: int = 20) -> list[dict[str, Any]]:
    """关键词搜索 L3 叶子，附父级 L2 的 description_category_id（与旧 SQL 一致）。"""
    like = f"%{keyword}%"
    c3_table = OzonCategory.__table__
    c2 = alias(OzonCategory.__table__, "c2")
    stmt = (
        select(
            c3_table,
            func.coalesce(c3_table.c.description_category_id, c2.c.description_category_id).label(
                "resolved_description_category_id"
            ),
            c2.c.category_name.label("parent_category_name"),
            c2.c.category_name_zh.label("parent_category_name_zh"),
        )
        .select_from(c3_table.join(c2, c3_table.c.parent_id == c2.c.id, isouter=True))
        .where(
            c3_table.c.level == 3,
            (c3_table.c.category_name.like(like))
            | (c3_table.c.category_name_zh.like(like))
            | (c3_table.c.category_name_ru.like(like))
            | (c2.c.category_name.like(like))
            | (c2.c.category_name_zh.like(like)),
        )
        .limit(limit)
    )
    rows = session.execute(stmt).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        # 与旧版一致：L3 结果的 description_category_id 取自父级 L2
        item["description_category_id"] = item.pop("resolved_description_category_id")
        result.append(item)
    return result


def find_l2_by_description_category_id(
    session: Session, desc_cat_id: int
) -> OzonCategory | None:
    return session.scalar(
        select(OzonCategory).where(
            OzonCategory.description_category_id == desc_cat_id, OzonCategory.level == 2
        )
    )


def find_type_candidates(session: Session, type_id: int) -> list[dict[str, Any]]:
    """按 Type ID 返回带 L1/L2 父级上下文的全部有效 L3 候选（与旧 SQL 一致）。"""
    c3 = alias(OzonCategory.__table__, "c3")
    c2 = alias(OzonCategory.__table__, "c2")
    c1 = alias(OzonCategory.__table__, "c1")
    stmt = (
        select(
            c3.c.id,
            c3.c.type_id,
            c3.c.category_name,
            c3.c.category_name_zh,
            c3.c.category_name_ru,
            c3.c.disabled,
            c2.c.description_category_id.label("resolved_description_category_id"),
            c2.c.category_name.label("parent_category_name"),
            c2.c.category_name_zh.label("parent_category_name_zh"),
            c2.c.category_name_ru.label("parent_category_name_ru"),
            c1.c.category_name.label("root_category_name"),
            c1.c.category_name_zh.label("root_category_name_zh"),
            c1.c.category_name_ru.label("root_category_name_ru"),
        )
        .select_from(
            c3.join(c2, c2.c.id == c3.c.parent_id).join(
                c1, c1.c.id == c2.c.parent_id, isouter=True
            )
        )
        .where(
            c3.c.level == 3,
            c3.c.type_id == type_id,
            c3.c.disabled == 0,
        )
        .order_by(c2.c.description_category_id, c3.c.id)
    )
    rows = session.execute(stmt).mappings().all()
    return [dict(row) for row in rows]


def find_l3_child(session: Session, parent_id: int, type_id: int) -> OzonCategory | None:
    return session.scalar(
        select(OzonCategory).where(
            OzonCategory.parent_id == parent_id,
            OzonCategory.type_id == type_id,
            OzonCategory.level == 3,
        )
    )


def validate_category_pair_db(
    session: Session, desc_cat_id: int, type_id: int
) -> dict[str, Any]:
    """基于本地类目库校验 (description_category_id, type_id) 并生成层级标签。

    与旧版 validate_category_pair 语义一致，但数据源是已同步的本地类目库
    （旧版优先读 Ozon API 树，Phase B 接入后可切回）。
    """
    try:
        target_desc_id = int(desc_cat_id)
        target_type_id = int(type_id)
    except (TypeError, ValueError):
        return {"valid": False, "reason": "类目 ID 格式无效"}

    if category_count(session) == 0:
        return {"valid": False, "reason": "本地类目库为空，请先执行类目树同步"}

    l2 = find_l2_by_description_category_id(session, target_desc_id)
    if not l2:
        return {"valid": False, "reason": "descriptionCategoryId 不在当前 Ozon 类目库中"}

    l3 = find_l3_child(session, l2.id, target_type_id)
    if not l3:
        return {"valid": False, "reason": "typeId 不属于 descriptionCategoryId"}

    l1 = session.get(OzonCategory, l2.parent_id) if l2.parent_id else None
    parts = [
        l1.category_name_zh or l1.category_name if l1 else "",
        l2.category_name_zh or l2.category_name,
        l3.category_name_zh or l3.category_name,
    ]
    return {
        "valid": True,
        "description_category_id": target_desc_id,
        "type_id": target_type_id,
        "label": " / ".join(str(part) for part in parts if part),
        "source": "category_db_pair",
    }


# ===== CategoryMapping（动态映射缓存） =====


def find_mapping_by_key(session: Session, cache_key: str) -> CategoryMapping | None:
    return session.scalar(select(CategoryMapping).where(CategoryMapping.cache_key == cache_key))


def upsert_mapping(
    session: Session,
    *,
    cache_key: str,
    source_category: str,
    title: str,
    description_category_id: int | None,
    type_id: int | None,
    label: str,
    confidence: str,
    matched: bool,
    manual: int = 0,
) -> None:
    row = find_mapping_by_key(session, cache_key)
    if row is None:
        row = CategoryMapping(cache_key=cache_key)
        session.add(row)
    row.source_category = source_category or ""
    row.title = title or ""
    row.description_category_id = description_category_id
    row.type_id = type_id
    row.label = label or ""
    row.confidence = confidence or "medium"
    row.matched = 1 if matched else 0
    row.manual = manual
    row.hit_count = 0
    session.flush()


def get_mapping_cached(session: Session, source_category: str, title: str = "") -> dict[str, Any] | None:
    """带 TTL 与命中计数的缓存读取（语义与旧 category_mapping_cache.get_mapping 一致）。"""
    key = generate_key(source_category, title)
    entry = find_mapping_by_key(session, key)
    if not entry:
        return None
    if entry.updated_at:
        age = datetime.now() - entry.updated_at
        if age.total_seconds() > CACHE_TTL_SECONDS:
            session.delete(entry)
            session.flush()
            return None
    if not entry.matched:
        return None
    entry.hit_count = (entry.hit_count or 0) + 1
    session.flush()
    return {
        "description_category_id": entry.description_category_id,
        "type_id": entry.type_id,
        "label": entry.label,
        "confidence": entry.confidence or "medium",
        "matched": True,
        "candidates": [],
        "_from_cache": True,
    }


def _evict_mappings_if_needed(session: Session) -> None:
    total = int(session.scalar(select(func.count()).select_from(CategoryMapping)) or 0)
    if total <= MAX_MAPPINGS:
        return
    evict_ids = session.scalars(
        select(CategoryMapping.id)
        .order_by(CategoryMapping.hit_count.asc(), CategoryMapping.updated_at.asc())
        .limit(total - MAX_MAPPINGS)
    ).all()
    if evict_ids:
        session.execute(delete(CategoryMapping).where(CategoryMapping.id.in_(evict_ids)))
        session.flush()


def set_mapping_cached(
    session: Session, source_category: str, title: str, result: dict[str, Any]
) -> None:
    if not result or not result.get("matched"):
        return
    upsert_mapping(
        session,
        cache_key=generate_key(source_category, title),
        source_category=source_category or "",
        title=title or "",
        description_category_id=result.get("description_category_id"),
        type_id=result.get("type_id"),
        label=result.get("label", ""),
        confidence=result.get("confidence", "medium"),
        matched=True,
        manual=0,
    )
    _evict_mappings_if_needed(session)


def list_mappings(session: Session, limit: int = 500, offset: int = 0) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(CategoryMapping)
        .order_by(CategoryMapping.updated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    entries = []
    for row in rows:
        item = row_dict(row)
        item["matched"] = bool(item["matched"])
        item["manual"] = bool(item["manual"])
        entries.append(item)
    return entries


def delete_mapping(session: Session, source_category: str, title: str = "") -> bool:
    row = find_mapping_by_key(session, generate_key(source_category, title))
    if not row:
        return False
    session.delete(row)
    session.flush()
    return True


def clear_mappings(session: Session) -> None:
    session.execute(delete(CategoryMapping))


def mapping_stats(session: Session) -> dict[str, Any]:
    total = int(session.scalar(select(func.count()).select_from(CategoryMapping)) or 0)
    matched = int(
        session.scalar(
            select(func.count()).select_from(CategoryMapping).where(CategoryMapping.matched == 1)
        )
        or 0
    )
    manual = int(
        session.scalar(
            select(func.count()).select_from(CategoryMapping).where(CategoryMapping.manual == 1)
        )
        or 0
    )
    total_hits = int(
        session.scalar(select(func.coalesce(func.sum(CategoryMapping.hit_count), 0))) or 0
    )
    return {
        "total_entries": total,
        "expired_entries": 0,
        "matched_entries": matched,
        "manual_entries": manual,
        "total_hits": total_hits,
        "cache_file": "(PostgreSQL: category_mappings)",
        "ttl_days": CACHE_TTL_SECONDS // (24 * 3600),
        "max_entries": MAX_MAPPINGS,
    }


def add_manual_mapping(
    session: Session,
    source_category: str,
    title: str,
    description_category_id: int,
    type_id: int,
    label: str,
    confidence: str = "high",
) -> str:
    key = generate_key(source_category, title)
    upsert_mapping(
        session,
        cache_key=key,
        source_category=source_category or "",
        title=title or "",
        description_category_id=description_category_id,
        type_id=type_id,
        label=label,
        confidence=confidence,
        matched=True,
        manual=1,
    )
    return key


def promote_candidates(
    session: Session,
    existing_general: set[tuple[int, int]],
    min_hits: int = 5,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(CategoryMapping)
        .where(
            CategoryMapping.matched == 1,
            CategoryMapping.manual == 0,
            CategoryMapping.hit_count >= min_hits,
        )
        .order_by(CategoryMapping.hit_count.desc(), CategoryMapping.updated_at.desc())
        .limit(limit)
    ).all()
    candidates = []
    for row in rows:
        if (row.description_category_id, row.type_id) in existing_general:
            continue
        candidates.append(
            {
                "source_category": row.source_category,
                "title": row.title,
                "description_category_id": row.description_category_id,
                "type_id": row.type_id,
                "label": row.label,
                "confidence": row.confidence,
                "hit_count": row.hit_count,
                "updated_at": row.updated_at.isoformat(sep=" ", timespec="seconds")
                if row.updated_at
                else None,
                "general_entry": {
                    "source_keywords": row.title.split()[:3] if row.title else [row.source_category],
                    "description_category_id": row.description_category_id,
                    "type_id": row.type_id,
                    "label": row.label,
                },
            }
        )
    return candidates


# ===== CategorySyncLog =====


def sync_log_create(session: Session, sync_type: str = "category_tree") -> int:
    row = CategorySyncLog(sync_type=sync_type, status="running")
    session.add(row)
    session.flush()
    return row.id


def sync_log_update(
    session: Session,
    log_id: int,
    status: str,
    total_count: int = 0,
    duration_seconds: float = 0,
    error_message: str | None = None,
) -> None:
    row = session.get(CategorySyncLog, log_id)
    if row:
        row.status = status
        row.total_count = total_count
        row.duration_seconds = duration_seconds
        row.error_message = error_message
        row.finished_at = datetime.now()
        session.flush()


def sync_log_last(session: Session, sync_type: str, only_success: bool = False) -> dict[str, Any] | None:
    stmt = select(CategorySyncLog).where(CategorySyncLog.sync_type == sync_type)
    if only_success:
        stmt = stmt.where(CategorySyncLog.status == "success")
    row = session.scalar(stmt.order_by(CategorySyncLog.created_at.desc()).limit(1))
    return row_dict(row) if row else None


def sync_log_recent(session: Session, limit: int = 10) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(CategorySyncLog).order_by(CategorySyncLog.created_at.desc()).limit(limit)
    ).all()
    return [row_dict(row) for row in rows]


# ===== CategoryAttribute / AttributeDictionaryValue =====


def _map_attr_type(ozon_type: str) -> str:
    type_map = {
        "String": "text",
        "Text": "textarea",
        "Integer": "number",
        "Decimal": "number",
        "Boolean": "boolean",
        "Color": "color",
        "URL": "url",
    }
    return type_map.get(ozon_type, "text")


def find_attributes(session: Session, description_category_id: int, type_id: int) -> list[CategoryAttribute]:
    return list(
        session.scalars(
            select(CategoryAttribute)
            .where(
                CategoryAttribute.description_category_id == description_category_id,
                CategoryAttribute.type_id == type_id,
            )
            .order_by(
                CategoryAttribute.is_required.desc(),
                CategoryAttribute.group_name,
                CategoryAttribute.name,
            )
        )
    )


def get_attributes_with_dict(
    session: Session, description_category_id: int, type_id: int
) -> list[dict[str, Any]]:
    """属性列表 + 前端字段兼容（与旧 get_attributes_with_dict 一致）。"""
    result = []
    for row in find_attributes(session, description_category_id, type_id):
        attr = row_dict(row)
        attr["id"] = attr["attribute_id"]
        attr["type"] = _map_attr_type(attr.get("attr_type") or "String")
        attr["ozon_type"] = attr.get("attr_type") or "String"
        attr["required"] = bool(attr.get("is_required"))
        if (attr.get("dictionary_id") or 0) > 0:
            attr["type"] = "select"
        result.append(attr)
    return result


def attribute_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(CategoryAttribute)) or 0)


def attribute_type_count(session: Session) -> int:
    return int(
        session.scalar(select(func.count(func.distinct(CategoryAttribute.type_id)))) or 0
    )


def find_attribute(
    session: Session, description_category_id: int, type_id: int, attribute_id: int
) -> CategoryAttribute | None:
    return session.scalar(
        select(CategoryAttribute).where(
            CategoryAttribute.description_category_id == description_category_id,
            CategoryAttribute.type_id == type_id,
            CategoryAttribute.attribute_id == attribute_id,
        )
    )


def find_attributes_by_ids(
    session: Session, description_category_id: int, type_id: int, attribute_ids: list[int]
) -> list[CategoryAttribute]:
    ids = list(dict.fromkeys(int(a) for a in attribute_ids if a))
    if not ids:
        return []
    return list(
        session.scalars(
            select(CategoryAttribute).where(
                CategoryAttribute.description_category_id == description_category_id,
                CategoryAttribute.type_id == type_id,
                CategoryAttribute.attribute_id.in_(ids),
            )
        )
    )


def find_dict_values(
    session: Session,
    dictionary_id: int,
    type_id: int = 0,
    description_category_id: int = 0,
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(AttributeDictionaryValue)
        .where(
            AttributeDictionaryValue.dictionary_id == dictionary_id,
            AttributeDictionaryValue.type_id == type_id,
            AttributeDictionaryValue.description_category_id == description_category_id,
        )
        .order_by(AttributeDictionaryValue.value)
    ).all()
    return [row_dict(row) for row in rows]


def find_dict_values_by_ids(
    session: Session,
    dictionary_ids: set[int],
    type_id: int = 0,
    description_category_id: int = 0,
) -> dict[int, list[dict[str, Any]]]:
    if not dictionary_ids:
        return {}
    rows = session.scalars(
        select(AttributeDictionaryValue)
        .where(
            AttributeDictionaryValue.description_category_id == description_category_id,
            AttributeDictionaryValue.type_id == type_id,
            AttributeDictionaryValue.dictionary_id.in_(dictionary_ids),
        )
        .order_by(AttributeDictionaryValue.dictionary_id, AttributeDictionaryValue.value)
    ).all()
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row.dictionary_id, []).append(row_dict(row))
    return grouped


def dict_value_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(AttributeDictionaryValue)) or 0)


def replace_for_category(
    session: Session, description_category_id: int, type_id: int, attrs: list[dict[str, Any]]
) -> None:
    """全量替换指定类目上下文的属性（先删后插，语义与旧版一致）。"""
    session.execute(
        delete(CategoryAttribute).where(
            CategoryAttribute.description_category_id == description_category_id,
            CategoryAttribute.type_id == type_id,
        )
    )
    for a in attrs:
        session.add(
            CategoryAttribute(
                description_category_id=description_category_id,
                type_id=type_id,
                attribute_id=a.get("attribute_id"),
                name=a.get("name", ""),
                name_zh=a.get("name_zh", ""),
                name_ru=a.get("name_ru", ""),
                description=a.get("description", ""),
                attr_type=a.get("attr_type", "String"),
                is_required=1 if a.get("is_required") else 0,
                is_collection=1 if a.get("is_collection") else 0,
                is_aspect=1 if a.get("is_aspect") else 0,
                group_name=a.get("group_name", "") or "基本信息",
                group_id=a.get("group_id", 0),
                dictionary_id=a.get("dictionary_id", 0),
                max_value_count=a.get("max_value_count", 0),
            )
        )
    session.flush()


def replace_for_dictionary(
    session: Session,
    dictionary_id: int,
    attribute_id: int,
    values: list[dict[str, Any]],
    type_id: int = 0,
    description_category_id: int = 0,
) -> None:
    """全量替换某个字典在指定类目上下文下的值（避免共享字典污染）。"""
    session.execute(
        delete(AttributeDictionaryValue).where(
            AttributeDictionaryValue.dictionary_id == dictionary_id,
            AttributeDictionaryValue.type_id == type_id,
            AttributeDictionaryValue.description_category_id == description_category_id,
        )
    )
    for v in values:
        session.add(
            AttributeDictionaryValue(
                dictionary_id=dictionary_id,
                attribute_id=attribute_id,
                description_category_id=description_category_id,
                type_id=type_id,
                value_id=v.get("value_id"),
                value=v.get("value", ""),
                value_zh=v.get("value_zh", ""),
                value_ru=v.get("value_ru", ""),
                info=v.get("info", ""),
                picture_url=v.get("picture_url", ""),
            )
        )
    session.flush()


# ===== AttrSyncProgress =====


def attr_progress_get(session: Session) -> dict[str, Any] | None:
    row = session.scalar(
        select(AttrSyncProgress).order_by(AttrSyncProgress.id.desc()).limit(1)
    )
    return row_dict(row) if row else None


def attr_progress_is_running(session: Session) -> bool:
    progress = attr_progress_get(session)
    return bool(progress) and progress.get("status") == "running"


# ===== 通用映射数据文件（backend/data/category_mapping_general.py，纯数据直接复用） =====


def general_mappings_info() -> dict[str, Any]:
    from data.category_mapping_general import (  # noqa: PLC0415 - 旧数据文件按 backend 路径导入
        get_category_groups,
        get_general_mappings,
        get_synonym_map,
    )

    synonym_map = get_synonym_map()
    general_mappings = get_general_mappings()
    groups = get_category_groups()
    return {
        "synonym_count": len(synonym_map),
        "general_mappings_count": len(general_mappings),
        "general_mappings": general_mappings,
        "category_groups": groups,
        "synonym_keys": list(synonym_map.keys()),
    }
