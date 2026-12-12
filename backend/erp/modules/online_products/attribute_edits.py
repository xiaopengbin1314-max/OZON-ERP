"""同店同类目的在线特征更新：按字段提交，平台处理后逐商品回读。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from . import service
from .models import OnlineAttributeEdit

MAX_ITEMS = 20
MAX_VALUES = 20
# 这些属性有各自的商品信息、分组或媒体提交路径。
SPECIAL_IDS = {4191, 4195, 9048, 11254, 21841, 21845, 23171}
FREE_TYPES = {"string", "text", "integer", "decimal", "boolean", "url"}
PENDING = {"submitting", "pending", "waiting_readback", "unknown"}

Positive = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
InputValue = Annotated[str, Field(strict=True, min_length=1, max_length=1000)] | Positive


class AttributeEditError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Positive] = Field(min_length=1, max_length=MAX_ITEMS)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Positive
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    values: list[InputValue] = Field(min_length=1, max_length=MAX_VALUES)


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requestId: UUID
    attributeId: Positive
    changes: list[Change] = Field(min_length=1, max_length=MAX_ITEMS)
    dictionaryQueries: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(default_factory=list, max_length=12)


def _id(value: Any) -> int:
    if type(value) is int:
        return value if value > 0 else 0
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        return int(value)
    return 0


def _digest(value: Any) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Scope:
    store_id: int
    category_id: int
    type_id: int
    credentials: dict[str, str]
    items: list[dict[str, Any]]
    snapshots: dict[str, dict[str, Any]]


def _credentials(session: Session, store_id: int) -> dict[str, str]:
    client_id, api_key, _, resolved_id = service.get_store_info(session, store_id)
    if not client_id or not api_key or resolved_id != store_id:
        raise AttributeEditError("当前商品店铺未配置 Ozon API 凭证。", 409)
    return {"client_id": client_id, "api_key": api_key}


def _snapshot_map(items: list[dict[str, Any]], credentials: dict[str, str]) -> dict[str, dict[str, Any]]:
    product_ids = {i["productId"] for i in items}
    rows = ozon_client.get_products_attributes(sorted(product_ids), **credentials)
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        product_id = str(row.get("id") or row.get("product_id") or "")
        if product_id in product_ids:
            if product_id in result:
                raise OzonAPIError("Ozon 返回了重复的商品属性记录。", 502)
            result[product_id] = row
    return result


def _category(row: dict[str, Any]) -> tuple[int, int]:
    return _id(row.get("description_category_id")), _id(row.get("type_id"))


ProductIdentity = tuple[int, str, str]


def _scope(session: Session, ids: list[int], *, expected: ProductIdentity | None = None) -> Scope:
    if len(set(ids)) != len(ids):
        raise AttributeEditError("所选商品存在重复。")
    items = []
    for item_id in ids:
        row = service.find_by_id(session, item_id)
        if not row:
            raise AttributeEditError(f"商品 #{item_id} 不存在，请重新选择。", 404)
        item = {"id": item_id, "title": row.get("title") or "", "sku": row.get("sku") or "",
                "storeId": _id(row.get("storeId")), "offerId": str(row.get("ozonOfferId") or ""),
                "productId": str(row.get("ozonProductId") or "")}
        if not all((item["storeId"], item["offerId"], _id(item["productId"]))):
            raise AttributeEditError(f"商品 #{item_id} 缺少店铺或 Ozon 商品标识，请先同步。", 409)
        if expected is not None and (item["storeId"], item["productId"], item["offerId"]) != expected:
            raise AttributeEditError("商品与原优化记录不一致，未修改属性。", 409)
        items.append(item)
    store_id = items[0]["storeId"]
    if any(i["storeId"] != store_id for i in items):
        raise AttributeEditError("请选择同一店铺的商品。")
    if len({i["offerId"] for i in items}) != len(items) or len({i["productId"] for i in items}) != len(items):
        raise AttributeEditError("选择中存在重复的 Ozon 商品，请先同步。", 409)
    credentials = _credentials(session, store_id)
    snapshots = _snapshot_map(items, credentials)
    categories = set()
    for item in items:
        row = snapshots.get(item["productId"])
        if not _matches_product(row, item) or not all(_category(row)):
            raise AttributeEditError(f"{item['offerId']} 的线上标识或类目未能核对，请先同步。", 409)
        categories.add(_category(row))
    if len(categories) != 1:
        raise AttributeEditError("请选择同一 Ozon 类目、同一商品类型的商品。")
    category_id, type_id = categories.pop()
    return Scope(store_id, category_id, type_id, credentials, items, snapshots)


def _matches_product(row: dict[str, Any] | None, item: dict[str, Any]) -> bool:
    return bool(row is not None and str(row.get("offer_id") or "") == item["offerId"]
                and isinstance(row.get("attributes"), list))


def field_definition(raw: dict[str, Any], *, allow_hashtags: bool = False) -> dict[str, Any] | None:
    attr_id = _id(raw.get("id") or raw.get("attribute_id"))
    special = attr_id in SPECIAL_IDS and not (attr_id == 23171 and allow_hashtags)
    if not attr_id or special or _id(raw.get("attribute_complex_id") or raw.get("complex_id")):
        return None
    dictionary_id = _id(raw.get("dictionary_id"))
    kind = "dictionary" if dictionary_id else str(raw.get("ozon_type") or raw.get("type") or "").lower()
    if kind not in FREE_TYPES and kind != "dictionary":
        return None
    multiple = bool(raw.get("is_collection"))
    max_values = min(_id(raw.get("max_value_count")) or MAX_VALUES, MAX_VALUES) if multiple else 1
    return {"id": attr_id, "name": str(raw.get("name_zh") or raw.get("name") or attr_id),
            "kind": kind, "required": bool(raw.get("is_required")), "multiple": multiple,
            "maxValues": max_values}


def _definitions(scope: Scope) -> dict[int, dict[str, Any]]:
    body = ozon_client.get_category_attributes(scope.category_id, scope.type_id, **scope.credentials)
    rows = body.get("result") or []
    if not isinstance(rows, list) or not rows:
        raise OzonAPIError("Ozon 未返回对应类目属性定义。", 502)
    return {f["id"]: f for raw in rows if isinstance(raw, dict) and (f := field_definition(raw))}


def flat_values(row: dict[str, Any], field_id: int) -> tuple[bool, list[dict[str, Any]]]:
    entries = [a for a in row["attributes"] if isinstance(a, dict) and _id(a.get("id") or a.get("attribute_id")) == field_id]
    if len(entries) > 1 or any(_id(a.get("complex_id") or a.get("complexId")) for a in entries):
        return False, []
    values = entries[0].get("values") if entries else []
    if not isinstance(values, list) or any(not isinstance(v, dict) for v in values):
        return False, []
    return True, [{"dictionary_value_id": _id(v.get("dictionary_value_id")), "value": str(v.get("value") or "")}
                  for v in values if _id(v.get("dictionary_value_id")) or str(v.get("value") or "").strip()]


def values_key(values: list[dict[str, Any]], kind: str) -> list[tuple[str, str]]:
    # 字典按 ID，平台翻译和多选排序变化不算差异。
    parts = []
    for value in values:
        vid = _id(value.get("dictionary_value_id"))
        if vid:
            parts.append(("id", str(vid)))
        else:
            text = value.get("value", "").strip()
            if kind in {"decimal", "integer", "boolean"}:
                try:
                    text = free_value(kind, text)
                except AttributeEditError:
                    pass  # 未识别的原值保留原文，不假定相等。
            parts.append(("text", text))
    return sorted(set(parts))


def _revision(scope: Scope, item: dict[str, Any], field: dict[str, Any], values: list[dict[str, Any]]) -> str:
    return _digest([scope.store_id, scope.category_id, scope.type_id, item["productId"], item["offerId"],
                    field["id"], field["kind"], field["maxValues"], values_key(values, field["kind"])])


def preview(session: Session, ids: list[int], *, expected: ProductIdentity | None = None) -> dict[str, Any]:
    scope = _scope(session, ids, expected=expected)
    definitions = sorted(_definitions(scope).values(), key=lambda f: (not f["required"], f["name"], f["id"]))
    rows = []
    for item in scope.items:
        row = {k: item[k] for k in ("id", "title", "sku", "offerId")}
        row["fields"] = {}
        for field in definitions:
            editable, values = flat_values(scope.snapshots[item["productId"]], field["id"])
            if editable:
                row["fields"][str(field["id"])] = {"values": values, "revision": _revision(scope, item, field, values)}
        rows.append(row)
    return {"rows": rows, "fields": definitions, "categoryId": scope.category_id, "typeId": scope.type_id}


def dictionary_candidates(category_id: int, type_id: int, attr_id: int, credentials: dict[str, str],
                          query: str = "", language: str = "ZH_HANS") -> list[dict[str, Any]]:
    if query:
        result = ozon_client.search_attribute_values(category_id, type_id, attr_id, query,
                                                     limit=50, language=language, **credentials)
    else:
        result = ozon_client.get_attribute_values(category_id, type_id, attr_id,
                                                  limit=100, language=language, **credentials)
    rows = result.get("result") or []
    return [{"id": vid, "value": str(v.get("value") or "")}
            for v in rows if isinstance(v, dict) and (vid := _id(v.get("id") or v.get("value_id")))]


def candidates(session: Session, item_id: int, attr_id: int, query: str) -> list[dict[str, Any]]:
    scope = _scope(session, [item_id])
    field = _definitions(scope).get(attr_id)
    if not field or field["kind"] != "dictionary":
        raise AttributeEditError("此商品类型没有该字典属性。")
    return dictionary_candidates(scope.category_id, scope.type_id, attr_id, scope.credentials, query)


def free_value(kind: str, raw: Any) -> str:
    if not isinstance(raw, str) or not (text := raw.strip()) or len(text) > 1000 or "\0" in text:
        raise AttributeEditError("请输入有效值；空值不会删除已有属性。")
    if kind == "boolean":
        text = text.casefold()
        if text not in {"true", "false"}:
            raise AttributeEditError("布尔属性只能选择是或否。")
    if kind in {"integer", "decimal"}:
        pattern = r"[-+]?\d{1,18}" if kind == "integer" else r"[-+]?\d{1,18}(?:[.,]\d{1,12})?"
        if not re.fullmatch(pattern, text, flags=re.ASCII):
            raise AttributeEditError("请输入有效的属性数值。")
        text = format(Decimal(text.replace(",", ".")), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        if text == "-0":
            text = "0"
    if kind == "url":
        try:
            parsed = urlsplit(text)
        except ValueError as exc:
            raise AttributeEditError("请输入有效的 HTTP(S) 链接。") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or any(c.isspace() for c in text):
            raise AttributeEditError("请输入有效的 HTTP(S) 链接。")
    return text


def validate_values(field: dict[str, Any], raw_values: list[Any], candidates_by_id: set[int]) -> list[dict[str, Any]]:
    if not raw_values or len(raw_values) > field["maxValues"]:
        raise AttributeEditError(f"{field['name']}须填写 1–{field['maxValues']} 个值。")
    if field["kind"] == "dictionary":
        # Candidate list/search is never client authority: validate against the same official dictionary on submit.
        if any(type(raw) is not int or raw not in candidates_by_id for raw in raw_values):
            raise AttributeEditError(f"请重新从 Ozon「{field['name']}」字典里选择有效选项。")
        values = [{"dictionary_value_id": v} for v in raw_values]
    else:
        values = [{"value": free_value(field["kind"], raw)} for raw in raw_values]
    if len(values_key(values, field["kind"])) != len(values):
        raise AttributeEditError("请移除重复选项。")
    return values


def serialize(edit: OnlineAttributeEdit) -> dict[str, Any]:
    return {"requestId": edit.id, "taskId": edit.task_id, "status": edit.status, "message": edit.message,
            "storeId": edit.store_id, "createdAt": edit.created_at.replace(tzinfo=timezone.utc).isoformat() if edit.created_at else None,
            "items": edit.items}


def _replay(edit: OnlineAttributeEdit, request_hash: str) -> dict[str, Any]:
    if edit.request_hash != request_hash:
        raise AttributeEditError("请求编号已被使用，请重新预览后提交。", 409)
    return serialize(edit)


def submit(session: Session, body: EditRequest, *, reviewed_product: ProductIdentity | None = None,
           review_record_id: int | None = None) -> dict[str, Any]:
    request_id = str(body.requestId)
    request_hash = _digest([body.attributeId, sorted((c.model_dump() for c in body.changes), key=lambda c: c["id"])])
    if reviewed_product is not None:
        request_hash = _digest(["optimizer-review", review_record_id, reviewed_product, request_hash])
        if len(body.changes) != 1:
            raise AttributeEditError("每次只能确认一个商品的一项属性。")
    existing = session.get(OnlineAttributeEdit, request_id)
    if existing:
        return _replay(existing, request_hash)
    scope = _scope(session, [c.id for c in body.changes], expected=reviewed_product)
    field = _definitions(scope).get(body.attributeId)
    if not field or (reviewed_product is not None and field["kind"] != "dictionary"):
        raise AttributeEditError("此商品类型不适用该属性。")
    baselines = []
    for item, change in zip(scope.items, body.changes, strict=True):
        editable, old = flat_values(scope.snapshots[item["productId"]], field["id"])
        if reviewed_product is not None and old:
            raise AttributeEditError(f"{item['offerId']} 线上已有值，本次保留原值。", 409)
        if not editable or change.revision != _revision(scope, item, field, old):
            raise AttributeEditError(f"{item['offerId']} 的属性已变化或不适用，请重新预览。", 409)
        baselines.append(old)
    candidates_by_id: set[int] = set()
    if field["kind"] == "dictionary":
        wanted = {v for c in body.changes for v in c.values if type(v) is int}
        # Bounded official lookups. IDs beyond the first page must be returned by an explicit lookup.
        for query in ["", *dict.fromkeys(q.strip() for q in body.dictionaryQueries if q.strip())]:
            if not wanted - candidates_by_id:
                break
            candidates_by_id.update(v["id"] for v in dictionary_candidates(
                scope.category_id, scope.type_id, field["id"], scope.credentials, query,
                **({"language": "DEFAULT"} if reviewed_product is not None else {})))
    payload, rows = [], []
    for item, change, old in zip(scope.items, body.changes, baselines, strict=True):
        values = validate_values(field, change.values, candidates_by_id)
        same = values_key(old, field["kind"]) == values_key(values, field["kind"])
        rows.append({**item, "categoryId": scope.category_id, "typeId": scope.type_id,
                     "attributeId": field["id"], "fieldName": field["name"], "kind": field["kind"],
                     "before": old, "expected": values, "status": "unchanged" if same else "pending"})
        if review_record_id is not None:
            rows[-1]["optimizerRecordId"] = review_record_id
        if not same:
            payload.append({"offer_id": item["offerId"], "attributes": [{"id": field["id"], "complex_id": 0, "values": values}]})

    edit = OnlineAttributeEdit(id=request_id, request_hash=request_hash, store_id=scope.store_id, items=rows,
                               created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                               status="submitting" if payload else "unchanged",
                               message="正在向 Ozon 提交。" if payload else "新值与线上一致，未提交。")
    session.add(edit)
    try:
        session.commit()  # 先记录意图；同一编号的并发提交只有一个可以调用 Ozon。
    except IntegrityError:
        session.rollback()
        existing = session.get(OnlineAttributeEdit, request_id)
        if existing:
            return _replay(existing, request_hash)
        raise
    if not payload:
        return serialize(edit)
    try:
        reply = ozon_client.update_product_attributes(payload, **scope.credentials)
        nested = reply.get("result")
        task_id = _id(reply.get("task_id") or (nested.get("task_id") if isinstance(nested, dict) else None))
        if task_id:
            edit.task_id = str(task_id)
            edit.status, edit.message = "pending", "Ozon 已受理，等待处理及属性回读。"
        else:
            edit.status, edit.message = "unknown", "平台未返回任务编号。请刷新线上结果，系统不会自动重发。"
    except OzonAPIError as exc:
        if exc.status_code in {400, 401, 403, 404, 422, 429}:
            edit.status, edit.message = "failed", exc.message
            edit.items = [{**r, "status": "failed", "message": exc.message} if r["status"] == "pending" else r for r in rows]
        else:
            edit.status, edit.message = "unknown", f"提交结果待核对：{exc.message}。系统不会自动重发。"
    session.commit()
    return serialize(edit)


def recent(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(OnlineAttributeEdit).order_by(OnlineAttributeEdit.created_at.desc()).limit(20))
    return [serialize(row) for row in rows]


def refresh(session: Session, request_id: str) -> dict[str, Any]:
    edit = session.get(OnlineAttributeEdit, request_id)
    if not edit:
        raise AttributeEditError("找不到该属性修改记录。", 404)
    if edit.status not in PENDING:
        return serialize(edit)
    if edit.status == "submitting" and (datetime.now(timezone.utc) - edit.created_at.replace(tzinfo=timezone.utc)).total_seconds() < 90:
        return serialize(edit)
    credentials = _credentials(session, edit.store_id)
    task_rows = {}
    if edit.task_id:
        result = ozon_client.get_import_info(int(edit.task_id), **credentials).get("result") or {}
        task_rows = {str(r.get("offer_id")): r for r in result.get("items") or [] if isinstance(r, dict) and r.get("offer_id")}
    rows = []
    for source in edit.items:
        row = dict(source)
        rows.append(row)
        if row["status"] in {"unchanged", "verified", "failed"}:
            continue
        platform = task_rows.get(row["offerId"], {})
        reported = str(platform.get("status") or "").lower()
        errors = [e for e in platform.get("errors") or [] if isinstance(e, dict)]
        severe = [e for e in errors if str(e.get("level") or "").lower() not in {"warning", "info"}]
        if severe or reported in {"failed", "error", "rejected", "skipped"}:
            message = "; ".join(str(e.get("description") or e.get("message") or e.get("code") or "") for e in severe)
            row.update(status="failed", message=message or f"Ozon：{reported}")
        elif reported in {"imported", "updated", "success"}:
            row.update(status="waiting_readback", message="平台已处理，等待回读一致。")
        elif not edit.task_id:
            row.update(status="unknown", message="平台受理状态未知，等待回读。")
    lookups = [r for r in rows if r["status"] in {"waiting_readback", "unknown"}]
    if lookups:
        snapshots = _snapshot_map(lookups, credentials)
        for row in lookups:
            snapshot = snapshots.get(row["productId"])
            if not _matches_product(snapshot, row) or _category(snapshot) != (row["categoryId"], row["typeId"]):
                continue
            editable, actual = flat_values(snapshot, row["attributeId"])
            if editable:
                row["actual"] = actual
                if values_key(actual, row["kind"]) == values_key(row["expected"], row["kind"]):
                    row.update(status="verified", message="Ozon 线上值已与期望一致。")
    # Do not overwrite a newer result from a concurrent status refresh or the POST itself.
    previous_status, previous_items, previous_task_id = edit.status, edit.items, edit.task_id
    session.refresh(edit, with_for_update=True)
    if (edit.status, edit.items, edit.task_id) != (previous_status, previous_items, previous_task_id):
        return serialize(edit)
    edit.items = rows
    active = [r for r in rows if r["status"] != "unchanged"]
    failed = sum(r["status"] == "failed" for r in active)
    verified = sum(r["status"] == "verified" for r in active)
    if failed + verified == len(active):
        edit.status = ("partial" if verified else "failed") if failed else "verified"
    elif not edit.task_id:
        edit.status = "unknown"
    elif any(r["status"] == "waiting_readback" for r in rows):
        edit.status = "waiting_readback"
    else:
        edit.status = "pending"
    edit.message = f"回读一致 {verified} 条，平台失败 {failed} 条，待核对 {len(active)-verified-failed} 条。"
    session.commit()
    return serialize(edit)
