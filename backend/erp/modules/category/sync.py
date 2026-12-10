"""类目树同步与双语树服务（Phase B）。

自旧 services/category_sync_service.py + ozon_api.get_category_tree_bilingual 平移：
- 双语树：优先本地类目库（已同步），为空或强制刷新时从 Ozon API 拉取中/俄两棵树合并；
- 树同步：拉取 → 扁平化单趟写入（parent 用递归返回的本表 id，等价旧版两阶段插入）；
- 后台执行走 jobs 体系（不再用裸线程）。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...core.database import session_scope
from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from . import service
from .models import OzonCategory

SYNC_INTERVAL_DAYS = 30

_sync_lock = threading.Lock()
_sync_running = False


def is_syncing() -> bool:
    return _sync_running


def should_sync(session: Session) -> tuple[bool, str]:
    if service.category_count(session) == 0:
        return True, "数据库为空，需要首次同步"
    last = service.sync_log_last(session, "category_tree", only_success=True)
    if not last:
        return True, "从未成功同步过"
    created_at = last.get("created_at")
    try:
        last_time = created_at if isinstance(created_at, datetime) else datetime.fromisoformat(created_at)
        days_passed = (datetime.now() - last_time).days
        if days_passed >= SYNC_INTERVAL_DAYS:
            return True, f"距上次同步已 {days_passed} 天，超过 {SYNC_INTERVAL_DAYS} 天阈值"
    except (TypeError, ValueError):
        return True, "无法解析上次同步时间"
    return False, f"数据最新（上次同步: {created_at}）"


def get_category_tree_bilingual(session: Session, use_cache: bool = True) -> list[dict[str, Any]]:
    """双语类目树：本地库优先，为空或强制刷新时从 Ozon API 拉取并合并中/俄名。"""
    if use_cache and service.category_count(session) > 0:
        db_tree = service.get_tree(session)
        if db_tree:
            return db_tree

    zh_result = ozon_client.get_category_tree(language="ZH_HANS", use_cache=use_cache) or {}
    ru_result = ozon_client.get_category_tree(language="DEFAULT", use_cache=use_cache) or {}
    zh_tree = zh_result.get("result", []) or []
    ru_tree = ru_result.get("result", []) or []

    ru_l1_map = {l1["description_category_id"]: l1 for l1 in ru_tree}

    def get_ru_l2_name(l1_id, l2_id):
        ru_l1 = ru_l1_map.get(l1_id) or {}
        for l2 in ru_l1.get("children", []) or []:
            if l2["description_category_id"] == l2_id:
                return l2.get("category_name", "")
        return ""

    def get_ru_l3_name(l1_id, l2_id, l3_type_id):
        ru_l1 = ru_l1_map.get(l1_id) or {}
        for l2 in ru_l1.get("children", []) or []:
            if l2["description_category_id"] == l2_id:
                for l3 in l2.get("children", []) or []:
                    if l3.get("type_id") == l3_type_id:
                        return l3.get("type_name", "")
        return ""

    def merge_name(zh_name, ru_name):
        if ru_name and ru_name != zh_name:
            return f"{zh_name}（{ru_name}）"
        return zh_name

    merged_tree: list[dict[str, Any]] = []
    for l1 in zh_tree:
        l1_id = l1["description_category_id"]
        ru_l1 = ru_l1_map.get(l1_id, {})
        ru_l1_name = ru_l1.get("category_name", "")
        merged_l1 = {
            "description_category_id": l1_id,
            "category_name": merge_name(l1["category_name"], ru_l1_name),
            "category_name_zh": l1["category_name"],
            "category_name_ru": ru_l1_name,
            "disabled": l1.get("disabled", False),
            "children": [],
        }
        for l2 in l1.get("children", []) or []:
            l2_id = l2["description_category_id"]
            ru_l2_name = get_ru_l2_name(l1_id, l2_id)
            merged_l2 = {
                "description_category_id": l2_id,
                "category_name": merge_name(l2["category_name"], ru_l2_name),
                "category_name_zh": l2["category_name"],
                "category_name_ru": ru_l2_name,
                "disabled": l2.get("disabled", False),
                "children": [],
            }
            for l3 in l2.get("children", []) or []:
                l3_type_id = l3.get("type_id")
                ru_l3_name = get_ru_l3_name(l1_id, l2_id, l3_type_id) if l3_type_id else ""
                merged_l2["children"].append(
                    {
                        "type_id": l3_type_id,
                        "type_name": merge_name(l3.get("type_name", ""), ru_l3_name),
                        "type_name_zh": l3.get("type_name", ""),
                        "type_name_ru": ru_l3_name,
                        "disabled": l3.get("disabled", False),
                        "children": [],
                    }
                )
            merged_l1["children"].append(merged_l2)
        merged_tree.append(merged_l1)
    return merged_tree


def _insert_tree(session: Session, tree: list[dict[str, Any]]) -> int:
    """全量替换类目树；单趟递归插入，parent 直接取父节点本表 id。"""
    session.execute(delete(OzonCategory))

    def _walk(nodes: list[dict[str, Any]], parent_id: int | None, level: int) -> int:
        count = 0
        for node in nodes:
            if level == 3:
                row = OzonCategory(
                    parent_id=parent_id,
                    level=level,
                    category_name=node.get("type_name", ""),
                    category_name_zh=node.get("type_name_zh", ""),
                    category_name_ru=node.get("type_name_ru", ""),
                    disabled=1 if node.get("disabled") else 0,
                    type_id=node.get("type_id"),
                )
            else:
                row = OzonCategory(
                    parent_id=parent_id,
                    level=level,
                    category_name=node.get("category_name", ""),
                    category_name_zh=node.get("category_name_zh", ""),
                    category_name_ru=node.get("category_name_ru", ""),
                    disabled=1 if node.get("disabled") else 0,
                    description_category_id=node.get("description_category_id"),
                )
            session.add(row)
            session.flush()
            this_id = row.id
            count += 1 + _walk(node.get("children", []) or [], this_id, level + 1)
        return count

    return _walk(tree, None, 1)


def _invalidate_category_label_index() -> None:
    """类目树落库后让在线商品的「ID→中文路径」索引重建（失败不影响同步结果）。"""
    try:
        from ..online_products import category_label

        category_label.invalidate()
    except Exception as exc:  # noqa: BLE001
        print(f"[类目同步] 类目名索引失效失败（非致命）: {exc}")


def sync_category_tree(session: Session, force: bool = False) -> dict[str, Any]:
    """同步 Ozon 类目树到数据库（阻塞执行；后台执行见 submit_sync_job）。"""
    global _sync_running
    if not _sync_lock.acquire(blocking=False):
        return {"success": False, "message": "已有同步任务正在运行", "total_count": 0, "duration": 0}
    _sync_running = True
    start_time = time.time()
    log_id = service.sync_log_create(session, sync_type="category_tree")
    try:
        if not force:
            need, reason = should_sync(session)
            if not need:
                total = service.category_count(session)
                service.sync_log_update(
                    session, log_id, status="success", total_count=total,
                    duration_seconds=0, error_message="跳过（数据已最新）",
                )
                return {"success": True, "message": reason, "total_count": total, "duration": 0}

        tree = get_category_tree_bilingual(session, use_cache=False)
        if not tree:
            raise RuntimeError("Ozon API 返回空类目树")

        total = _insert_tree(session, tree)
        _invalidate_category_label_index()
        duration = round(time.time() - start_time, 2)
        service.sync_log_update(
            session, log_id, status="success", total_count=total,
            duration_seconds=duration, error_message=None,
        )
        return {
            "success": True,
            "message": f"同步成功，共 {total} 个类目",
            "total_count": total,
            "duration": duration,
        }
    except Exception as exc:
        duration = round(time.time() - start_time, 2)
        service.sync_log_update(
            session, log_id, status="failed", total_count=0,
            duration_seconds=duration, error_message=str(exc),
        )
        return {
            "success": False,
            "message": f"同步失败: {exc}",
            "total_count": 0,
            "duration": duration,
        }
    finally:
        _sync_running = False
        _sync_lock.release()


def submit_sync_job(force: bool = False) -> dict[str, Any]:
    """把树同步提交到 jobs 体系后台执行。"""
    from ...core.jobs import jobs

    def _worker():
        with session_scope() as session:
            return sync_category_tree(session, force=force)

    return jobs.submit("category", "同步 Ozon 类目树", _worker)


def get_sync_status(session: Session) -> dict[str, Any]:
    need, reason = should_sync(session)
    return {
        "is_syncing": is_syncing(),
        "needs_sync": need,
        "reason": reason,
        "last_success": service.sync_log_last(session, "category_tree", only_success=True),
        "last_sync": service.sync_log_last(session, "category_tree"),
        "category_count": service.category_count(session),
        "l1_count": service.category_count_by_level(session, 1),
        "l2_count": service.category_count_by_level(session, 2),
        "l3_count": service.category_count_by_level(session, 3),
        "sync_interval_days": SYNC_INTERVAL_DAYS,
    }


def validate_category_pair(session: Session, desc_cat_id: int, type_id: int) -> dict[str, Any]:
    """本地类目库优先；库为空时回退 Ozon API 树校验（与旧版行为一致）。"""
    if service.category_count(session) > 0:
        return service.validate_category_pair_db(session, desc_cat_id, type_id)
    try:
        tree = get_category_tree_bilingual(session, use_cache=True)
    except OzonAPIError as exc:
        return {"valid": False, "reason": f"类目树加载失败: {exc}"}
    for l1 in tree or []:
        for l2 in l1.get("children") or []:
            if int(l2.get("description_category_id") or 0) != int(desc_cat_id):
                continue
            for l3 in l2.get("children") or []:
                if int(l3.get("type_id") or 0) == int(type_id):
                    parts = [
                        l1.get("category_name_zh") or l1.get("category_name"),
                        l2.get("category_name_zh") or l2.get("category_name"),
                        l3.get("type_name_zh") or l3.get("type_name"),
                    ]
                    return {
                        "valid": True,
                        "description_category_id": int(desc_cat_id),
                        "type_id": int(type_id),
                        "label": " / ".join(str(part) for part in parts if part),
                        "source": "category_tree_pair",
                    }
            return {"valid": False, "reason": "typeId 不属于 descriptionCategoryId"}
    return {"valid": False, "reason": "descriptionCategoryId 不在当前 Ozon 类目树中"}


# ===== 属性 / 字典值按需同步 =====

_attr_sync_lock = threading.Lock()
_attr_values_syncing: set[str] = set()
_attr_values_lock = threading.Lock()


def sync_single_category_attributes(
    session: Session, description_category_id: int, type_id: int, force: bool = False
) -> dict[str, Any]:
    """同步单个类目的属性（中/俄双语合并，全量替换）。"""
    if not force:
        cached = service.find_attributes(session, description_category_id, type_id)
        if cached:
            return {
                "success": True,
                "message": "属性已存在（从数据库读取）",
                "attr_count": len(cached),
                "from_cache": True,
            }
    try:
        result_zh = ozon_client.get_category_attributes(
            description_category_id=description_category_id,
            type_id=type_id,
            language="ZH_HANS",
            refresh=force,
        )
        result_ru = ozon_client.get_category_attributes(
            description_category_id=description_category_id,
            type_id=type_id,
            language="DEFAULT",
            refresh=force,
        )
        raw_zh = (result_zh or {}).get("result", []) or []
        raw_ru = (result_ru or {}).get("result", []) or []
        if not raw_zh and not raw_ru:
            return {
                "success": False,
                "message": "Ozon 未返回任何类目属性，已保留本地属性库",
                "attr_count": 0,
                "from_cache": False,
            }

        zh_by_id = {a.get("id"): a for a in raw_zh if a.get("id") is not None}
        ru_by_id = {a.get("id"): a for a in raw_ru if a.get("id") is not None}
        attribute_ids = list(zh_by_id)
        attribute_ids.extend(attr_id for attr_id in ru_by_id if attr_id not in zh_by_id)

        attrs = []
        for attr_id in attribute_ids:
            zh_attr = zh_by_id.get(attr_id, {})
            ru_attr = ru_by_id.get(attr_id, {})
            source_attr = zh_attr or ru_attr
            zh_name = zh_attr.get("name", "")
            ru_name = ru_attr.get("name", "")
            merged = f"{zh_name}（{ru_name}）" if zh_name and ru_name and ru_name != zh_name else zh_name or ru_name
            attrs.append(
                {
                    "attribute_id": attr_id,
                    "name": merged,
                    "name_zh": zh_name,
                    "name_ru": ru_name,
                    "description": zh_attr.get("description") or ru_attr.get("description") or "",
                    "attr_type": source_attr.get("type", "String"),
                    "is_required": source_attr.get("is_required", False),
                    "is_collection": source_attr.get("is_collection", False),
                    "is_aspect": source_attr.get("is_aspect", False),
                    "group_name": source_attr.get("group_name", "") or "基本信息",
                    "group_id": source_attr.get("group_id", 0),
                    "dictionary_id": source_attr.get("dictionary_id", 0),
                    "max_value_count": source_attr.get("max_value_count", 0),
                }
            )

        service.replace_for_category(session, description_category_id, type_id, attrs)
        return {
            "success": True,
            "message": f"同步成功，共 {len(attrs)} 个属性",
            "attr_count": len(attrs),
            "from_cache": False,
        }
    except Exception as exc:
        return {"success": False, "message": f"同步失败: {exc}", "attr_count": 0, "from_cache": False}


def sync_single_attribute_values(
    session: Session,
    description_category_id: int,
    type_id: int,
    attribute_id: int,
    dictionary_id: int,
    force: bool = False,
) -> dict[str, Any]:
    """同步单个属性字典的值（按类目上下文存储，中/俄合并）。"""
    if not dictionary_id:
        return {"success": False, "message": "无 dictionary_id", "value_count": 0, "from_cache": False}

    if not force:
        cached = service.find_dict_values(
            session, dictionary_id, type_id=type_id, description_category_id=description_category_id
        )
        if cached:
            return {
                "success": True,
                "message": "字典值已存在（从数据库读取）",
                "value_count": len(cached),
                "from_cache": True,
            }
    try:
        result_zh = ozon_client.get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language="ZH_HANS",
        )
        result_ru = ozon_client.get_attribute_values_full(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            language="DEFAULT",
        )
        vals_zh = (result_zh or {}).get("result", []) or []
        vals_ru = (result_ru or {}).get("result", []) or []
        ru_val_map = {v.get("id"): v for v in vals_ru}

        values = []
        for v in vals_zh:
            val_id = v.get("id")
            zh_val = v.get("value", "")
            ru_val = (ru_val_map.get(val_id) or {}).get("value", "")
            merged_val = f"{zh_val}（{ru_val}）" if ru_val and ru_val != zh_val else zh_val
            values.append(
                {
                    "value_id": val_id,
                    "value": merged_val,
                    "value_zh": zh_val,
                    "value_ru": ru_val,
                    "info": v.get("info", "") or "",
                    "picture_url": v.get("picture", "") or "",
                }
            )

        service.replace_for_dictionary(
            session,
            dictionary_id,
            attribute_id,
            values,
            type_id=type_id,
            description_category_id=description_category_id,
        )
        return {
            "success": True,
            "message": f"同步成功，共 {len(values)} 个字典值",
            "value_count": len(values),
            "from_cache": False,
        }
    except Exception as exc:
        return {"success": False, "message": f"同步失败: {exc}", "value_count": 0, "from_cache": False}


def is_attr_values_syncing(sync_key: str) -> bool:
    with _attr_values_lock:
        return sync_key in _attr_values_syncing


def submit_attr_values_sync_job(
    sync_key: str,
    description_category_id: int,
    type_id: int,
    attribute_id: int,
    dictionary_id: int,
    force: bool = False,
) -> None:
    """把字典值同步提交到 jobs 后台执行，完成后从进行中集合移除。"""
    from ...core.jobs import jobs

    with _attr_values_lock:
        if sync_key in _attr_values_syncing:
            return
        _attr_values_syncing.add(sync_key)

    def _worker():
        try:
            with session_scope() as session:
                sync_single_attribute_values(
                    session, description_category_id, type_id, attribute_id, dictionary_id, force=force
                )
        except Exception as exc:
            print(f"[属性同步] 后台同步失败 {sync_key}: {exc}")
        finally:
            with _attr_values_lock:
                _attr_values_syncing.discard(sync_key)

    jobs.submit("category", f"同步属性字典值 {sync_key}", _worker)


def submit_all_attributes_sync_job() -> dict[str, Any]:
    """全量同步所有 L3 类目的属性（后台 jobs 执行）。

    首次部署时需要，老版对应 /api/categories/attributes/sync。数千个类目，
    worker_count=1 顺序执行避免 Ozon 限流；进度写 AttrSyncProgress 单行表。
    """
    from ...core.jobs import jobs

    with session_scope() as check_session:
        if service.attr_progress_is_running(check_session):
            return {"started": False, "is_syncing": True, "message": "已有属性同步任务正在运行"}

    def _worker():
        from sqlalchemy import select as _select

        from .models import AttrSyncProgress, OzonCategory

        with session_scope() as session:
            pairs = session.execute(
                _select(OzonCategory.description_category_id, OzonCategory.type_id)
                .where(
                    OzonCategory.level == 3,
                    OzonCategory.type_id.is_not(None),
                    OzonCategory.description_category_id.is_not(None),
                )
            ).all()

            progress = session.scalar(
                _select(AttrSyncProgress).order_by(AttrSyncProgress.id.desc()).limit(1)
            )
            if progress is None:
                progress = AttrSyncProgress()
                session.add(progress)
            progress.total_type_ids = len(pairs)
            progress.synced_count = 0
            progress.failed_count = 0
            progress.status = "running"
            progress.started_at = datetime.now()
            progress.finished_at = None
            session.flush()

            synced = failed = 0
            for desc_cat_id, type_id in pairs:
                progress.current_type_id = int(type_id)
                try:
                    result = sync_single_category_attributes(
                        session, int(desc_cat_id), int(type_id), force=False
                    )
                    if result.get("success"):
                        synced += 1
                    else:
                        failed += 1
                except Exception as exc:  # noqa: BLE001 - 单个类目失败不中断整体
                    failed += 1
                    print(f"[属性同步] 类目 {desc_cat_id}/{type_id} 失败: {exc}")
                progress.synced_count = synced
                progress.failed_count = failed
                session.flush()

            progress.status = "idle"
            progress.current_type_id = None
            progress.finished_at = datetime.now()
            session.flush()
            return {"synced": synced, "failed": failed, "total": len(pairs)}

    return jobs.submit("category", "全量同步类目属性", _worker)
