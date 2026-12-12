"""类目域 API（Phase A：数据层 + 查询/映射管理）。

Phase B 待迁（依赖 Ozon API 共享客户端）：
树拉取 /api/categories、匹配 /match /ai-match、
属性与字典值的在线拉取和后台同步、/sync* 触发接口。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...core.database import get_session
from ...shared.ozon_client import OzonAPIError
from . import matcher, service, sync as category_sync

router = APIRouter(prefix="/api/categories", tags=["categories"])

# 与旧版一致：这些通用属性已作为 item 顶层字段提交，不再下发给前端
COMMON_ATTR_IDS = {4180}
COMMON_ATTR_EXACT_NAMES = {
    "名称", "название", "название товара", "name", "title", "标题",
    "描述", "описание", "description",
    "增值税", "ндс", "vat",
}


def _filter_common_attrs(attrs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for attr in attrs:
        name = str(attr.get("name") or "").strip().lower()
        attr_id = attr.get("id") or attr.get("attribute_id")
        if attr_id in COMMON_ATTR_IDS or name in COMMON_ATTR_EXACT_NAMES:
            continue
        result.append(attr)
    return result


def _sorted_attrs(attrs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        attrs,
        key=lambda x: (0 if x.get("is_required") else 1, x.get("group_name") or "", x.get("name") or ""),
    )


@router.get("", summary="Ozon 双语类目树（本地库优先，空库回退 Ozon API）")
def get_category_tree(
    refresh: str = "0", session: Session = Depends(get_session)
) -> dict[str, Any]:
    # 老前端「刷新」按钮传 refresh=1 强制重拉（collect.js:5527 Api.getCategories(true)）
    use_cache = refresh not in ("1", "true", "True")
    try:
        tree = category_sync.get_category_tree_bilingual(session, use_cache=use_cache)
    except OzonAPIError as exc:
        raise HTTPException(status_code=exc.status_code or 500, detail=exc.message) from exc
    return {"tree": tree, "total": len(tree)}


@router.get("/tree", summary="本地类目库树（已同步数据）")
def local_tree(session: Session = Depends(get_session)) -> dict[str, Any]:
    return {"tree": service.get_tree(session)}


@router.post("/sync", summary="触发类目树同步（后台 jobs 执行）")
def trigger_sync(body: dict[str, Any] | None = None, session: Session = Depends(get_session)):
    if category_sync.is_syncing():
        return {"started": False, "is_syncing": True, "message": "已有同步任务正在运行"}
    force = bool((body or {}).get("force", False))
    if not force:
        need, reason = category_sync.should_sync(session)
        if not need:
            return {"started": False, "reason": reason, "message": "数据已最新，无需同步"}
    return category_sync.submit_sync_job(force=force)


@router.post("/sync/run", summary="同步执行类目树同步（阻塞）")
def run_sync(body: dict[str, Any] | None = None, session: Session = Depends(get_session)):
    if category_sync.is_syncing():
        raise HTTPException(status_code=409, detail="已有同步任务正在运行，请稍后")
    force = bool((body or {}).get("force", False))
    result = category_sync.sync_category_tree(session, force=force)
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("message", "同步失败"))
    return result


class MatchRequest(BaseModel):
    category: str = ""
    platform: str = "ozon"
    title: str = ""
    description: str = ""


@router.post("/match", summary="自动匹配 Ozon 类目")
def match_category_endpoint(body: MatchRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    # 老版采集编辑器在未填来源类目时也会调用本接口做兜底匹配（按标题推断），
    # 因此不再 400 拒绝：无来源类目时交给 matcher 走标题/关键词打分。
    return matcher.match_category(
        session,
        source_category=body.category,
        source_platform=body.platform,
        title=body.title,
        description=body.description,
    )


@router.post("/ai-match", summary="强制 AI 重新匹配类目")
def ai_match_category_endpoint(body: MatchRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        tree = category_sync.get_category_tree_bilingual(session, use_cache=True)
    except OzonAPIError as exc:
        return {"matched": False, "candidates": [], "reason": f"加载类目树失败: {exc.message}"}
    from .ai_matcher import ai_match_category

    return ai_match_category(
        session,
        source_category=body.category,
        title=body.title,
        description=body.description,
        tree=tree,
    )


@router.get("/search", summary="关键词搜索类目")
def search(
    keyword: str = "",
    limit: int = Query(default=20, le=100),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    keyword = keyword.strip()
    if not keyword:
        raise HTTPException(status_code=400, detail="缺少 keyword 参数")
    rows = service.search_categories(session, keyword, limit=limit)
    return {"list": rows, "total": len(rows)}


@router.get("/attributes", summary="类目属性列表（本地库优先，缺失时从 Ozon API 拉取入库）")
def get_attributes(
    description_category_id: int | None = None,
    type_id: int | None = None,
    refresh: str = "0",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not description_category_id or not type_id:
        raise HTTPException(status_code=400, detail="缺少 description_category_id 或 type_id 参数")
    force = refresh == "1"
    if not force:
        attrs = service.get_attributes_with_dict(session, description_category_id, type_id)
        if attrs:
            return {"list": _sorted_attrs(_filter_common_attrs(attrs)), "total": len(attrs)}

    result = category_sync.sync_single_category_attributes(
        session, description_category_id, type_id, force=force
    )
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("message", "拉取属性失败"))
    attrs = service.get_attributes_with_dict(session, description_category_id, type_id)
    return {"list": _sorted_attrs(_filter_common_attrs(attrs)), "total": len(attrs), "message": result.get("message")}


@router.get("/attribute-values", summary="属性字典值（本地库优先，缺失时后台 jobs 同步）")
def get_attribute_values(
    description_category_id: int | None = None,
    type_id: int | None = None,
    attribute_id: int | None = None,
    refresh: str = "0",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not all([description_category_id, type_id, attribute_id]):
        raise HTTPException(status_code=400, detail="缺少必要参数")
    force = refresh == "1"

    attr = service.find_attribute(session, description_category_id, type_id, attribute_id)
    dictionary_id = (attr.dictionary_id or 0) if attr else 0

    if dictionary_id and not force:
        values = service.find_dict_values(
            session, dictionary_id, type_id=type_id, description_category_id=description_category_id
        )
        if values:
            return {"list": values, "total": len(values), "syncing": False}

    if dictionary_id:
        sync_key = f"{description_category_id}_{type_id}_{attribute_id}"
        category_sync.submit_attr_values_sync_job(
            sync_key, description_category_id, type_id, attribute_id, dictionary_id, force
        )
        return {"list": [], "total": 0, "syncing": True, "message": "字典值同步中，请稍后重试"}

    raise HTTPException(status_code=404, detail="该属性无字典（自由输入）或属性库未同步")


@router.get("/attribute-values/search", summary="在线搜索属性字典值（品牌等大字典）")
def search_attribute_values(
    description_category_id: int | None = None,
    type_id: int | None = None,
    attribute_id: int | None = None,
    query: str = "",
    lang: str = "ZH_HANS",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not all([description_category_id, type_id, attribute_id]):
        raise HTTPException(status_code=400, detail="缺少必要参数")
    from ...shared import ozon_client

    try:
        full = ozon_client.get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language=lang,
        )
    except OzonAPIError as exc:
        raise HTTPException(status_code=exc.status_code or 500, detail=exc.message) from exc

    all_values = full.get("result", []) or []
    keyword = query.strip().lower()
    if not keyword:
        return {"list": all_values[:50], "total": len(all_values)}
    matched = [
        v for v in all_values
        if keyword in (v.get("value") or "").lower() or keyword in (v.get("info") or "").lower()
    ]
    return {"list": matched[:50], "total": len(matched)}


@router.post("/attribute-values/batch", summary="批量读取属性字典值（缺失项后台 jobs 同步）")
def batch_attribute_values(
    body: dict[str, Any], session: Session = Depends(get_session)
) -> dict[str, Any]:
    description_category_id = body.get("description_category_id")
    type_id = body.get("type_id")
    attribute_ids = body.get("attribute_ids") or []
    if not description_category_id or not type_id or not attribute_ids:
        raise HTTPException(status_code=400, detail="缺少必要参数")

    attrs = service.find_attributes_by_ids(session, description_category_id, type_id, attribute_ids)
    attrs_by_id = {int(attr.attribute_id): attr for attr in attrs}
    dictionary_ids = {
        int(attr.dictionary_id) for attr in attrs if int(attr.dictionary_id or 0) > 0
    }
    cached_by_dictionary = service.find_dict_values_by_ids(
        session, dictionary_ids, type_id=type_id, description_category_id=description_category_id
    )

    results: dict[str, list[dict[str, Any]]] = {}
    pending: list[str] = []
    for raw_attr_id in attribute_ids:
        attr_id = int(raw_attr_id)
        attr = attrs_by_id.get(attr_id)
        dictionary_id = int(attr.dictionary_id or 0) if attr else 0
        cached = cached_by_dictionary.get(dictionary_id, []) if dictionary_id else []
        if dictionary_id and cached:
            results[str(attr_id)] = cached
        elif dictionary_id:
            sync_key = f"{description_category_id}_{type_id}_{attr_id}"
            category_sync.submit_attr_values_sync_job(
                sync_key, description_category_id, type_id, attr_id, dictionary_id, False
            )
            pending.append(str(attr_id))
            results[str(attr_id)] = []
        else:
            results[str(attr_id)] = []

    return {
        "values": results,
        "syncing": bool(pending),
        "pending": pending,
        "message": f"批量读取 {len(attribute_ids)} 个属性"
        + (f"，{len(pending)} 个正在同步" if pending else ""),
    }


@router.post("/attributes/sync/single", summary="同步单个类目的属性（阻塞）")
def attr_sync_single(body: dict[str, Any], session: Session = Depends(get_session)):
    desc_cat_id = body.get("description_category_id")
    type_id = body.get("type_id")
    force = bool(body.get("force", False))
    if not desc_cat_id or not type_id:
        raise HTTPException(status_code=400, detail="缺少 description_category_id 或 type_id")
    result = category_sync.sync_single_category_attributes(session, desc_cat_id, type_id, force=force)
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("message", "同步失败"))
    return result


# ===== 类目映射管理 =====


@router.get("/mappings", summary="动态映射列表 + 统计")
def list_mappings(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, le=200),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    entries = service.list_mappings(session, limit=500, offset=0)
    start = (page - 1) * page_size
    return {
        "entries": entries[start : start + page_size],
        "total": len(entries),
        "page": page,
        "page_size": page_size,
        "stats": service.mapping_stats(session),
    }


class MappingCreate(BaseModel):
    source_category: str = ""
    title: str = ""
    source_platform: str = "1688"
    description_category_id: int
    type_id: int
    label: str = ""
    confidence: str = "high"


@router.post("/mappings", summary="手动添加映射")
def add_mapping(body: MappingCreate, session: Session = Depends(get_session)) -> dict[str, Any]:
    pair = category_sync.validate_category_pair(
        session, body.description_category_id, body.type_id
    )
    if not pair.get("valid"):
        raise HTTPException(status_code=400, detail=pair.get("reason") or "Ozon category pair is invalid")
    label = body.label or pair.get("label", "")
    key = service.add_manual_mapping(
        session,
        body.source_category,
        body.title,
        body.description_category_id,
        body.type_id,
        label,
        body.confidence,
    )
    return {"key": key, "label": label}


@router.delete("/mappings", summary="删除一条映射")
def delete_mapping(body: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, str]:
    deleted = service.delete_mapping(
        session, str(body.get("source_category") or ""), str(body.get("title") or "")
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到对应映射")
    return {"message": "映射删除成功"}


@router.post("/mappings/clear", summary="清空动态映射")
def clear_mappings(session: Session = Depends(get_session)) -> dict[str, str]:
    service.clear_mappings(session)
    return {"message": "已清空所有动态映射"}


@router.get("/mappings/stats", summary="动态映射统计")
def mapping_stats(session: Session = Depends(get_session)) -> dict[str, Any]:
    return service.mapping_stats(session)


@router.get("/mappings/promote-candidates", summary="可提升为通用映射的高命中候选")
def promote_candidates(
    min_hits: int = Query(default=5, ge=1),
    limit: int = Query(default=50, le=200),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    general = service.general_mappings_info()
    existing = {
        (m.get("description_category_id"), m.get("type_id"))
        for m in general.get("general_mappings") or []
    }
    candidates = service.promote_candidates(session, existing, min_hits=min_hits, limit=limit)
    return {
        "candidates": candidates,
        "total": len(candidates),
        "min_hits": min_hits,
        "existing_general_count": len(existing),
    }


@router.get("/mappings/general", summary="通用映射表信息")
def general_mappings() -> dict[str, Any]:
    return service.general_mappings_info()


# ===== 同步状态（只读；触发类接口待 Phase B Ozon API 客户端迁入） =====


@router.get("/sync/status", summary="类目库同步状态")
def sync_status(session: Session = Depends(get_session)) -> dict[str, Any]:
    return category_sync.get_sync_status(session)


@router.get("/sync/history", summary="同步历史")
def sync_history(
    limit: int = Query(default=10, le=50),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    rows = service.sync_log_recent(session, limit=limit)
    return {"list": rows, "total": len(rows)}


@router.post("/attributes/sync", summary="全量同步类目属性（后台 jobs）")
def attr_sync_all() -> dict[str, Any]:
    """首次部署时全量同步所有 L3 类目属性。老版对应 /api/categories/attributes/sync。"""
    return category_sync.submit_all_attributes_sync_job()


@router.get("/attributes/sync/status", summary="属性库同步状态")
def attr_sync_status(session: Session = Depends(get_session)) -> dict[str, Any]:
    progress = service.attr_progress_get(session)
    # 同时给出前端友好的 {done,total}，前端进度条不依赖内部列名
    if progress:
        progress = {
            **progress,
            "done": int(progress.get("synced_count") or 0),
            "total": int(progress.get("total_type_ids") or 0),
        }
    return {
        "is_syncing": service.attr_progress_is_running(session),
        "attr_count": service.attribute_count(session),
        "synced_type_count": service.attribute_type_count(session),
        "dict_value_count": service.dict_value_count(session),
        "progress": progress,
    }
