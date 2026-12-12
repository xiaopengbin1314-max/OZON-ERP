"""Review a saved optimizer suggestion via the normal durable attribute writer."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..online_products import attribute_edits as editor
from ..online_products.models import OnlineAttributeEdit, OnlineProduct
from .models import ContentOptimizeRecord


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def offered_values(field: dict[str, Any]) -> tuple[list[int], list[str]] | None:
    if field.get("status") != "needs_review" or field.get("id") in editor.SPECIAL_IDS:
        return None
    ids, labels = field.get("dictionaryIds"), field.get("values")
    if not isinstance(ids, list) or not isinstance(labels, list) or not 1 <= len(ids) == len(labels) <= editor.MAX_VALUES:
        return None
    if (not all(type(v) is int and 0 < v < 2**63 for v in ids) or len(set(ids)) != len(ids)
            or not all(isinstance(v, str) and v.strip() and len(v) <= 120 for v in labels)):
        return None
    return ids, labels


@dataclass(frozen=True)
class Review:
    record_id: int
    field: dict[str, Any]
    listing: OnlineProduct
    identity: editor.ProductIdentity
    ids: list[int]
    labels: list[str]
    request_id: UUID


def _load(session: Session, record_id: int, field_id: int) -> Review:
    row = session.get(ContentOptimizeRecord, record_id)
    if row is None:
        raise editor.AttributeEditError("优化记录不存在。", 404)
    if not row.finished_at or not row.store_id or not row.ozon_product_id or not row.offer_id:
        raise editor.AttributeEditError("优化记录尚未结束，或缺少原店铺商品标识。", 409)
    flags, state = json.loads(row.flags or "{}"), json.loads(row.report_after or "{}")
    plan = state.get("attributeCompletion") or {} if isinstance(state, dict) and state.get("version") == 1 else {}
    matches = [field for field in plan.get("fields", []) if isinstance(field, dict) and field.get("id") == field_id]
    if not flags.get("optimizeAttributes") or len(matches) != 1 or (values := offered_values(matches[0])) is None:
        raise editor.AttributeEditError("这条记录没有该属性可供确认的官方候选。", 404)
    identity = row.store_id, row.ozon_product_id, row.offer_id
    listings = session.scalars(select(OnlineProduct).where(
        OnlineProduct.store_id == identity[0], OnlineProduct.ozon_product_id == identity[1],
        OnlineProduct.ozon_offer_id == identity[2],
    ).limit(2)).all()
    if len(listings) != 1:
        raise editor.AttributeEditError("原优化商品在在线列表中不存在或不唯一，请先同步。", 409)
    request_id = uuid5(NAMESPACE_URL, json.dumps(["geekozon/optimizer-review/v1", record_id, field_id, identity]))
    return Review(record_id, matches[0], listings[0], identity, *values, request_id)


def _photo(value: str) -> str | None:
    try:
        url = urlsplit(value or "")
        if url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
            return value
    except ValueError:
        pass
    return None


def preview(session: Session, record_id: int, field_id: int) -> dict[str, Any]:
    review = _load(session, record_id, field_id)
    info = {"name": review.field.get("name"), "offerId": review.identity[2], "sku": review.listing.sku,
            "title": review.listing.title, "currentImage": _photo(review.listing.image),
            "reason": review.field.get("reason"), "evidence": review.field.get("evidence"),
            "source": review.field.get("source"),
            "options": [{"id": v, "value": label} for v, label in zip(review.ids, review.labels, strict=True)]}
    existing = session.get(OnlineAttributeEdit, str(review.request_id))
    if existing is not None:
        return {**info, "result": editor.serialize(existing)}
    current = editor.preview(session, [review.listing.id], expected=review.identity)
    field = next((f for f in current["fields"] if f["id"] == field_id and f["kind"] == "dictionary"), None)
    snapshot = current["rows"][0]["fields"].get(str(field_id))
    if not field or snapshot is None:
        raise editor.AttributeEditError("当前类目已不适用该字典属性，未提交。", 409)
    editor.validate_values(field, review.ids, set(review.ids))  # Shape only. Writer checks the current official dictionary.
    return {**info, "name": field["name"], "currentValues": snapshot["values"],
            "revision": None if snapshot["values"] else snapshot["revision"]}


def confirm(session: Session, record_id: int, field_id: int, body: Confirmation) -> dict[str, Any]:
    review = _load(session, record_id, field_id)
    request = editor.EditRequest(requestId=review.request_id, attributeId=field_id,
                                 changes=[editor.Change(id=review.listing.id, revision=body.revision, values=review.ids)],
                                 dictionaryQueries=list(dict.fromkeys(review.labels))[:12])
    return editor.submit(session, request, reviewed_product=review.identity, review_record_id=record_id)
