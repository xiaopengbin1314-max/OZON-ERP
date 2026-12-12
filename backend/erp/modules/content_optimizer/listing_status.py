"""Read-only optimization status for the online-product page, scoped to its rows."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
from typing import Any, NotRequired, TypedDict

from sqlalchemy import and_, func, inspect, or_, select, tuple_
from sqlalchemy.orm import Session

from .models import ContentOptimizeGroup as Group, ContentOptimizeItem as Item, ContentOptimizeRecord as Record


class ListingStatus(TypedDict):
    status: str
    at: str | None
    recordId: int | None
    # Official total before the run and the projection shown as "预计" until Ozon resyncs (~5 min).
    scoreBefore: NotRequired[float | None]
    scoreExpected: NotRequired[float | None]
    scoreSynced: NotRequired[bool]


_RECORD_ACTIVE = {"pending": "queued", "checking": "running", "ai_running": "running", "writing": "running"}
_RECORD_SETTLED = {"done", "partial", "skipped", "failed", "pending_submission", "interrupted", "cancelled"}
_BATCH_ACTIVE = ("pending", "running", "cancelling")
_ABORTED = ("cancelled", "interrupted", "failed")
_PAGE_CHUNK = 250  # Bound the number of SQL parameters even when legacy clients ask for 5,000 rows.


def _status(status: str, at: datetime | None = None, record_id: int | None = None,
            scores: dict[str, Any] | None = None) -> ListingStatus:
    payload: ListingStatus = {"status": status,
                              "at": at.isoformat(sep=" ", timespec="seconds") if at else None,
                              "recordId": record_id}
    if scores:
        payload.update(scores)
    return payload


def _score_fields(rating_before: Any, rating_after: Any, report_after: Any) -> dict[str, Any]:
    """Projection is a promise, not a score: only the official readback clears scoreSynced."""
    plan: dict[str, Any] = {}
    if isinstance(report_after, str) and report_after:
        try:
            stored = json.loads(report_after)
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict) and isinstance(stored.get("scorePlan"), dict):
            plan = stored["scorePlan"]
    before = _as_score(rating_before)
    if before is None:
        before = _as_score(plan.get("before"))
    after = _as_score(rating_after)
    expected = after if after is not None else _as_score(plan.get("expected"))
    if before is None and expected is None:
        return {}
    payload: dict[str, Any] = {}
    if before is not None:
        payload["scoreBefore"] = before
    if expected is not None:
        payload["scoreExpected"] = expected
        payload["scoreSynced"] = after is not None
    return payload


def _as_score(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), 1)


def list_statuses(session: Session, rows: list[dict[str, Any]]) -> dict[int, ListingStatus]:
    """Use the latest ERP attempt for the exact shop/Ozon product/offer, never a score or a SKU alone."""
    result = {row["id"]: _status("unavailable") for row in rows}
    product_keys: dict[tuple[int, str, str], list[int]] = defaultdict(list)
    for row in rows:
        store = row.get("storeId")
        product = str(row.get("ozonProductId") or "")
        offer = str(row.get("ozonOfferId") or "")
        if isinstance(store, int) and store > 0 and product and offer:
            product_keys[(store, product, offer)].append(row["id"])
    if not product_keys:
        return result

    inspector = inspect(session.connection())
    if not inspector.has_table(Record.__tablename__):
        return result  # An installation without the optimizer should still list online products.
    with_batch = inspector.has_table(Item.__tablename__) and inspector.has_table(Group.__tablename__)
    if with_batch:
        with_batch = {"record_id", "offer_id"}.issubset(c["name"] for c in inspector.get_columns(Item.__tablename__))
    by_id = {row["id"]: row for row in rows}
    keys = list(product_keys)
    for offset in range(0, len(keys), _PAGE_CHUNK):
        chunk = keys[offset:offset + _PAGE_CHUNK]
        current = {item_id: None for key in chunk for item_id in product_keys[key]}
        for item_id in current:
            result[item_id] = _status("not_run")
        identity = (Record.store_id, Record.ozon_product_id, Record.offer_id)
        latest_ids = select(func.max(Record.id)).where(tuple_(*identity).in_(chunk)).group_by(*identity)
        attempts = select(*identity, Record.id, Record.status, Record.created_at, Record.started_at,
                          Record.finished_at, Record.rating_before, Record.rating_after,
                          Record.report_after).where(Record.id.in_(latest_ids))
        for (store, product, offer, record_id, status, created, started, finished,
             rating_before, rating_after, report_after) in session.execute(attempts):
            state = status if status in _RECORD_SETTLED else _RECORD_ACTIVE.get(status, "unavailable")
            at = finished or started or created
            scores = _score_fields(rating_before, rating_after, report_after)
            for item_id in product_keys[(store, product, offer)]:
                result[item_id] = _status(state, at, record_id, scores)
                current[item_id] = started or created
        if not with_batch:
            continue

        # A queued job has no record yet. An interrupted worker can leave a record at its last running stage.
        queued = and_(Item.status.in_(("pending", "running")), Group.status.in_(_BATCH_ACTIVE))
        unlinked_abort = and_(Item.status.in_(_ABORTED), Item.record_id.is_(None))
        active_record_ids = [result[i]["recordId"] for i in current if result[i]["status"] in {"queued", "running"}]
        linked_abort = and_(Item.status.in_(_ABORTED), Item.record_id.in_(active_record_ids))
        batch_rows = select(Item.product_id, Item.sku, Item.offer_id, Item.record_id, Item.status,
                            Group.status, Group.created_at, Group.started_at, Group.finished_at).join(
            Group, Group.id == Item.group_id).where(Item.product_id.in_(list(current)),
                                                   or_(queued, unlinked_abort, linked_abort)).order_by(Item.id.desc())
        seen: set[int] = set()
        for item_id, sku, offer, record_id, state, group_state, created, started, finished in session.execute(batch_rows):
            row = by_id[item_id]
            if item_id in seen or (sku, offer) != (row.get("sku") or "", row.get("ozonOfferId")):
                continue
            summary = result[item_id]
            group_started = started or created
            if record_id is not None:
                if record_id != summary["recordId"] or summary["status"] not in {"queued", "running"}:
                    continue
            elif current[item_id] and group_started < current[item_id]:
                continue
            if state in _ABORTED:
                result[item_id] = _status(state, finished or group_started, record_id)
            else:
                status = "cancelling" if group_state == "cancelling" else ("queued" if state == "pending" else "running")
                result[item_id] = _status(status, group_started, record_id)
            seen.add(item_id)
    return result
