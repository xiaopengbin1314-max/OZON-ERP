"""Durable batch orchestration for content optimization."""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session, sessionmaker

from . import service
from .models import ContentOptimizeGroup, ContentOptimizeItem, ContentOptimizeRecord

_TERMINAL = {"done", "skipped", "failed", "partial", "cancelled", "interrupted"}
# 本地已停止处理、但仍等 Ozon 确认的状态；不参与 100% 完成度计算。
_SETTLED = _TERMINAL | {"pending_submission"}

_FINAL_STAGE = {"done": "finished", "skipped": "finished",
                "pending_submission": "confirming"}  # 其余状态保留本次 worker 最后一次真实阶段

_STAGE = {
    "queued": (0, "等待执行…"), "reading": (5, "拉取在线商品详情…"),
    "planning": (15, "读取评分缺口和类目候选…"), "ai": (25, "AI 优化中…"),
    "media": (50, "处理中：商品图片或视频…"), "submitting": (65, "校验变更并提交 Ozon…"),
    "confirming": (75, "等待 Ozon 确认写入…"), "attributes": (85, "提交并回读商品属性…"),
    "rating": (95, "读取 Ozon 内容评级…"),
}


def start_batch(factory: sessionmaker, items: list[dict[str, Any]], flags: dict[str, Any],
                item_flags: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Persist task and item snapshots before dispatching the worker thread.

    ``item_flags`` 允许逐商品覆盖开关：批量勾选时每个商品的评分缺口不同，
    共用一份并集会让无关动作也跑（白烧 AI 调用、把能跑完的商品拖成超时）。
    """
    group_id = uuid.uuid4().hex
    normalized = service.normalize_flags(flags)
    overrides = item_flags or {}

    def _item_flags(item: dict[str, Any]) -> dict[str, Any]:
        extra = overrides.get(int(item["id"])) or {}
        return service.normalize_flags({**normalized, **extra}) if extra else normalized

    with factory() as db:
        group = ContentOptimizeGroup(id=group_id, status="running", total=len(items),
                                     flags=json.dumps(normalized, ensure_ascii=False), started_at=datetime.now())
        db.add(group)
        db.add_all(ContentOptimizeItem(
            group_id=group_id, product_id=int(item["id"]), sku=str(item.get("sku") or ""),
            title=str(item.get("title") or ""), image=str(item.get("image") or ""), status="pending",
            offer_id=str(item.get("ozonOfferId") or ""),
            flags=json.dumps(_item_flags(item), ensure_ascii=False),
            previously_optimized=service.has_successful_history(db, str(item.get("sku") or ""), item.get("storeId")),
        ) for item in items)
        db.commit()
    thread = threading.Thread(target=_run_group, args=(group_id, factory, normalized),
                              daemon=True, name=f"content-optimize-{group_id[:12]}")
    thread.start()
    return {"groupId": group_id, "total": len(items)}


def _refresh_counts(db: Session, group: ContentOptimizeGroup) -> None:
    counts: dict[str, int] = {}
    for status, count in db.query(ContentOptimizeItem.status, func.count()).filter(
        ContentOptimizeItem.group_id == group.id
    ).group_by(ContentOptimizeItem.status).all():
        counts[status] = count
    group.done = counts.get("done", 0)
    group.running = counts.get("running", 0)
    group.skipped = counts.get("skipped", 0)
    group.failed = counts.get("failed", 0)
    group.partial = counts.get("partial", 0)
    group.cancelled = counts.get("cancelled", 0)
    group.pending_submission = counts.get("pending_submission", 0)


def _run_group(group_id: str, factory: sessionmaker, flags: dict[str, Any]) -> None:
    with factory() as db:
        group = db.get(ContentOptimizeGroup, group_id)
        if not group:
            return
        item_ids = [row.id for row in db.query(ContentOptimizeItem).filter_by(group_id=group_id).order_by(ContentOptimizeItem.id)]
    for item_row_id in item_ids:
        with factory() as db:
            group = db.get(ContentOptimizeGroup, group_id)
            entry = db.get(ContentOptimizeItem, item_row_id)
            if not group or not entry:
                return
            if group.status in ("cancelling", "cancelled"):
                entry.status = "cancelled"
                entry.note = "任务已取消，尚未开始处理。"
                _refresh_counts(db, group)
                db.commit()
                continue
            entry.status = "running"
            entry.stage = "reading"
            entry.note = _STAGE[entry.stage][1]
            db.commit()
            product_id = entry.product_id
            effective_flags = flags
            try:
                stored = json.loads(entry.flags or "{}")
            except ValueError:
                stored = {}
            if stored:
                # 逐商品快照优先：只沿用合法开关，避免历史脏键污染 optimize_one。
                effective_flags = {**flags, **{k: bool(v) for k, v in stored.items() if k in service.VALID_FLAGS}}
                if stored.get("retouchTemplateId") and effective_flags.get("optimizeImages"):
                    effective_flags["retouchTemplateId"] = stored["retouchTemplateId"]

        result: dict[str, Any]
        try:
            with factory() as db:
                from ..online_products import service as op_service
                item = op_service.find_by_id(db, product_id)
                if not item:
                    result = {"status": "failed", "note": "在线商品已删除或不存在。"}
                else:
                    record = service.new_record(item)
                    db.add(record)
                    db.flush()
                    db.get(ContentOptimizeItem, item_row_id).record_id = record.id

                    def checkpoint(stage: str, rating_before: float | None) -> None:
                        current = db.get(ContentOptimizeItem, item_row_id)
                        if current and current.status == "running":
                            current.stage = stage
                            current.note = _STAGE[stage][1]
                            current.rating_before = rating_before
                            db.commit()
                    result = service.optimize_one(db, item, effective_flags, record=record, on_stage=checkpoint)
                    db.commit()
        except Exception as exc:  # one product failure must not cancel the group
            result = {"status": "failed", "note": f"{type(exc).__name__}: {exc}"}
        status = result.get("status", "failed")
        if status not in _SETTLED:
            status = "failed"
        with factory() as db:
            entry = db.get(ContentOptimizeItem, item_row_id)
            group = db.get(ContentOptimizeGroup, group_id)
            if not entry or not group:
                continue
            entry.status = status
            entry.stage = _FINAL_STAGE.get(status, entry.stage or "finished")
            entry.note = str(result.get("note") or "")
            entry.warning = str(result.get("warning") or "")
            entry.task_id = str(result.get("taskId") or "")
            _refresh_counts(db, group)
            db.commit()
    with factory() as db:
        group = db.get(ContentOptimizeGroup, group_id)
        if group:
            _refresh_counts(db, group)
            if group.cancelled:
                group.status = "cancelled"
            elif group.pending_submission:
                group.status = "finished_pending"
            else:
                group.status = "finished"
            group.finished_at = datetime.now()
            db.commit()


def progress(group_id: str, db: Session) -> dict[str, Any] | None:
    group = db.get(ContentOptimizeGroup, group_id)
    if not group:
        return None
    entries = db.query(ContentOptimizeItem).filter_by(group_id=group_id).order_by(ContentOptimizeItem.id).all()
    record_ids = [row.record_id for row in entries if row.record_id is not None]
    records = {row.id: row for row in db.query(ContentOptimizeRecord).filter(ContentOptimizeRecord.id.in_(record_ids))} if record_ids else {}
    items = [_progress_item(row, records.get(row.record_id)) for row in entries]
    counts: dict[str, int] = {}
    for row in items:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    status = group.status
    if status in {"finished", "finished_pending"}:
        status = "finished_pending" if counts.get("pending_submission") else "finished"
    return {
        "groupId": group.id, "status": status, "total": group.total,
        "previouslyOptimized": sum(row.previously_optimized for row in entries),
        "percent": sum(100 if row["status"] in _TERMINAL else _STAGE.get(row["stage"], (0, ""))[0]
                       for row in items) // len(items) if items else 0,
        "done": counts.get("done", 0), "running": counts.get("running", 0), "skipped": counts.get("skipped", 0),
        "failed": counts.get("failed", 0), "partial": counts.get("partial", 0), "cancelled": counts.get("cancelled", 0),
        "pending_submission": counts.get("pending_submission", 0),
        "createdAt": group.created_at.strftime("%Y-%m-%d %H:%M:%S") if group.created_at else "",
        "finishedAt": group.finished_at.strftime("%Y-%m-%d %H:%M:%S") if group.finished_at else "",
        "items": items,
    }


def _progress_item(row: ContentOptimizeItem, record: ContentOptimizeRecord | None) -> dict[str, Any]:
    result = {"id": row.product_id, "sku": row.sku, "title": row.title, "image": row.image,
              "offerId": row.offer_id, "ratingBefore": row.rating_before, "stage": row.stage,
              "status": row.status, "note": row.note, "warning": row.warning, "taskId": row.task_id}
    if record is not None:
        report = service.history_row(record)
        result.update(historyId=record.id, attributeGroup=report["attributeGroup"],
                      media=report["media"], scoreGroups=report["scoreGroups"])
        if row.status in _SETTLED and record.finished_at:
            result.update({key: report[key] for key in ("ratingAfter", "scoreBefore", "scoreExpected", "scoreSynced",
                                                        "platformRating", "attributes", "attributeCompletion", "canRefresh")})
            if row.status in {"pending_submission", "done", "partial", "failed"} and report["status"] in _SETTLED:
                result.update(status=report["status"], note=report["resultNote"] or result["note"], warning=report["error"])
    if result["status"] == "pending_submission":
        result["stage"] = "confirming"
    elif row.status == "pending_submission":
        result["stage"] = "finished"
    return result


def cancel(group_id: str, db: Session) -> bool:
    group = db.get(ContentOptimizeGroup, group_id)
    if not group or group.status not in ("pending", "running"):
        return False
    group.status = "cancelling"
    db.commit()
    return True


def mark_interrupted(factory: sessionmaker) -> int:
    """Mark tasks left active by a process restart; never claim they resumed."""
    changed = 0
    with factory() as db:
        groups = db.query(ContentOptimizeGroup).filter(ContentOptimizeGroup.status.in_(("pending", "running", "cancelling"))).all()
        for group in groups:
            for item in db.query(ContentOptimizeItem).filter(ContentOptimizeItem.group_id == group.id,
                                                               ContentOptimizeItem.status.in_(("pending", "running"))).all():
                item.status = "interrupted"
                item.note = "服务重启时任务未完成；需重新选择并启动。"
                changed += 1
            _refresh_counts(db, group)
            group.status = "interrupted"
            group.finished_at = datetime.now()
        db.commit()
    return changed


def has_database_tables(db: Session) -> bool:
    from sqlalchemy import inspect
    inspector = inspect(db.connection())
    names = set(inspector.get_table_names())
    if not {"content_optimize_records", "content_optimize_groups", "content_optimize_items"}.issubset(names):
        return False
    columns = {row["name"] for row in inspector.get_columns("content_optimize_items")}
    return {"offer_id", "rating_before", "stage", "previously_optimized", "record_id"}.issubset(columns)
