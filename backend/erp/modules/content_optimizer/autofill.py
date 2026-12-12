"""资料驱动的自动填写（autofill）：把卖家资料包变成可核对的 Ozon 属性写入。

与 ``service.optimize_one`` 的分工：

- 不调用 AI，不猜值：只接受资料里明确写出的「属性名: 值」，交给
  ``attributes.build_plan`` 做类目字典与类型校验；未命中的字段留给人工。
- 不计算评分：写入后只回读 Ozon 的线上值（``verified`` / ``partial``），
  评分由 Ozon 后台回传，本地不重算。
- 自动提交：``ready`` 字段直接走 ``service._submit_scoped_attributes``，
  复用其中「只写空字段 + 先落 intent 再提交 + 任务号回读」的成熟通道。

资料格式（全部可选，按需给）::

    {
      "title": "商品标题（可省略，省略则用线上标题）",
      "description": "自由文本；每行 "属性名: 值" 会被解析成事实",
      "notes": "同上，追加解析",
      "attributes": [{"name": "Материал", "values": ["хлопок"]}]
    }
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ...shared.ozon_client import OzonAPIError
from . import attributes as attribute_plan, rating, service
from .models import ContentOptimizeRecord

MAX_TEXT = 8000
MAX_SOURCE_ATTRIBUTES = 200
MAX_ATTRIBUTE_VALUES = 4
MAX_BATCH = 10

# 属性写入结果 → 记录状态（不引入新的状态机，沿用 optimize_one 的词汇）。
_APPLY_STATUS = {
    "verified": "done",
    "partial": "partial",
    "skipped": "skipped",
    "failed": "failed",
    "unknown": "pending_submission",
    "pending_submission": "pending_submission",
    "pending_readback": "pending_submission",
}


def normalize_materials(raw: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """把外部资料收敛成 ``attributes.build_plan(source=...)`` 认得的形状。"""
    raw = raw if isinstance(raw, dict) else {}
    problems: list[str] = []
    title = raw.get("title") if isinstance(raw.get("title"), str) else ""
    description = raw.get("description") if isinstance(raw.get("description"), str) else ""
    notes = raw.get("notes") if isinstance(raw.get("notes"), str) else ""
    text = "\n".join(part.strip() for part in (description, notes) if part.strip())[:MAX_TEXT]

    attributes: list[dict[str, Any]] = []
    rows = raw.get("attributes")
    for index, row in enumerate(rows[:MAX_SOURCE_ATTRIBUTES] if isinstance(rows, list) else []):
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        values = row.get("values")
        if isinstance(values, list):
            values = [str(value).strip() for value in values]
        elif row.get("value") is not None:
            values = [str(row.get("value")).strip()]
        else:
            values = []
        values = [value for value in values if value]
        if not (1 <= len(name) <= 120):
            problems.append(f"第 {index + 1} 条属性缺少可用的俄文/中文属性名，已跳过。")
            continue
        if not values or len(values) > MAX_ATTRIBUTE_VALUES:
            problems.append(f"属性「{name}」需要 1–{MAX_ATTRIBUTE_VALUES} 个值，已跳过。")
            continue
        bad = [value for value in values if not attribute_plan.valid_fact(value)]
        if bad:
            problems.append(f"属性「{name}」的值不符合资料规范（1–160 字、不含链接），已跳过。")
            continue
        attributes.append({"name": name, "values": [{"value": value} for value in values]})

    source: dict[str, Any] = {"attributes": attributes}
    if title.strip():
        source["title"] = title.strip()[:MAX_TEXT]
    if text:
        source["description"] = text
    return source, problems


def _plan(session: Session, item: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """拉线上事实并生成计划；不写任何东西。"""
    data = service.fetch_product_data(session, item)
    credentials = {"client_id": data["client_id"], "api_key": data["api_key"]}
    sku = rating.primary_sku(data["info"], str(item.get("sku") or ""))
    try:
        official = rating.fetch(sku, credentials)
    except OzonAPIError:
        official = {}
    try:
        fields, report = attribute_plan.build_plan(
            data, official, credentials, source=source, propose=None,
            image_count=0, historical_copy=frozenset(),
        )
        error = ""
    except (OzonAPIError, RuntimeError, ValueError) as exc:
        fields, report, error = [], {"status": "unavailable", "message": str(exc), "fields": []}, str(exc)
    return {"data": data, "credentials": credentials, "sku": sku, "fields": fields,
            "report": report, "error": error}


def preview(session: Session, item: dict[str, Any], materials: dict[str, Any] | None) -> dict[str, Any]:
    """只看计划：哪些字段会被写、依据是什么、哪些没命中。"""
    source, problems = normalize_materials(materials)
    planned = _plan(session, item, source)
    report = planned["report"]
    return {
        "sku": str(planned["sku"]),
        "offerId": str(item.get("ozonOfferId") or ""),
        "readyCount": int(report.get("readyCount") or 0),
        "report": report,
        "fields": planned["fields"],
        "problems": problems,
        "sourceLines": _source_lines(source),
    }


def _source_lines(source: dict[str, Any]) -> int:
    text = source.get("description") or ""
    lines = [line for line in text.splitlines() if ":" in line or "：" in line]
    return len(lines) + len(source.get("attributes") or [])


def _status_for(platform: dict[str, Any]) -> str:
    state = platform.get("attributes") or {}
    if not state:
        return "skipped"
    return _APPLY_STATUS.get(str(state.get("status") or ""), "pending_submission")


def apply_one(session: Session, item: dict[str, Any], materials: dict[str, Any] | None,
              *, dry_run: bool = False) -> dict[str, Any]:
    """预览 + 自动提交；每一步都落库，失败也能从记录里看到原因。"""
    source, problems = normalize_materials(materials)
    planned = _plan(session, item, source)
    report = planned["report"]
    record = service.new_record(item)
    record.status = "autofill"
    record.flags = json.dumps({"autoFill": True, "dryRun": bool(dry_run)}, ensure_ascii=False)
    record.started_at = datetime.utcnow()
    record.report_before = json.dumps({"sourceLines": _source_lines(source), "problems": problems},
                                      ensure_ascii=False)
    platform: dict[str, Any] = {"version": 1, "sku": str(planned["sku"]),
                                "attributeCompletion": report, "attributes": {}}
    session.add(record)
    session.flush()
    service._checkpoint(record, platform)
    session.commit()

    fields = planned["fields"]
    if planned["error"]:
        record.status = "failed"
        record.error = planned["error"]
        record.finished_at = datetime.utcnow()
        session.commit()
        return {"recordId": record.id, "status": "failed", "error": planned["error"],
                "report": report, "problems": problems}

    if dry_run or not fields:
        record.status = "skipped"
        record.result_note = report.get("message") or (
            "预览：未写入任何属性。" if dry_run else "资料未产生可提交的属性。")
        record.finished_at = datetime.utcnow()
        service._checkpoint(record, platform)
        session.commit()
        return {"recordId": record.id, "status": record.status, "report": report,
                "fields": fields, "problems": problems}

    identity = attribute_plan.identity(planned["data"]["attr_info"])
    service._submit_scoped_attributes(session, record, platform, identity, fields, planned["credentials"])
    status = _status_for(platform)
    state = platform.get("attributes") or {}
    record.status = status
    record.result_note = str(state.get("message") or f"已提交 {len(fields)} 项属性，等待 Ozon 回读。")
    record.finished_at = datetime.utcnow()
    service._checkpoint(record, platform)
    session.commit()
    return {"recordId": record.id, "status": status, "submitted": len(fields),
            "attributes": state, "report": report, "problems": problems}


def apply_many(session: Session, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """顺序处理，逐条隔离失败；一次最多 ``MAX_BATCH`` 条，避免单请求超时。"""
    results: list[dict[str, Any]] = []
    for entry in entries[:MAX_BATCH]:
        item = entry.get("item") or {}
        try:
            results.append({"id": item.get("id"), **apply_one(session, item, entry.get("materials"),
                                                               dry_run=bool(entry.get("dryRun")))})
        except Exception as exc:  # 单条失败不影响后续
            session.rollback()
            results.append({"id": item.get("id"), "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}"})
    return results
