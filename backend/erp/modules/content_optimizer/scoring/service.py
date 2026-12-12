"""评分服务层：商品行 + 上游数据 → 评分卡 / 补分计划 / 复测对比。

三件事的分工：

* :mod:`adapter`  —— 把 ERP 行、Ozon product-info、attributes、描述拼成“证据快照”；
* :mod:`engine`   —— 纯公式：状态 → 三模块得分 → 总分；再挂 :mod:`gaps` 的缺口；
* 本模块          —— 组织 IO（取凭据、拉官方评级、失败标记）与短时缓存。

**官方评级拿不到时不拦路**：``rating.fetch`` 抛错只写进 ``snapshot["officialError"]``，
卡片照出（``source="unrated"``），前端据此提示“暂无法出分”，而不是整条 500。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Iterable

from sqlalchemy.orm import Session

from ....shared.ozon_client import OzonAPIError
from ...online_products import service as op_service
from .. import rating, service as optimizer_service
from . import adapter, contract, engine

CACHE_TTL = 300.0
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()

_NETWORK_ERRORS = (OzonAPIError, PermissionError, ValueError)


# ---------------------------------------------------------------- 缓存

def clear_cache() -> None:
    """测试与手动刷新用：清空进程内缓存。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _cache_key(item: dict[str, Any]) -> str:
    return f"item:{item.get('id')}"


def _cache_get(key: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        stamp, card = hit
        if now - stamp > CACHE_TTL:
            _CACHE.pop(key, None)
            return None
        return card


def _cache_put(key: str, card: dict[str, Any]) -> None:
    now = time.monotonic()
    with _CACHE_LOCK:
        for stale in [k for k, (stamp, _) in _CACHE.items() if now - stamp > CACHE_TTL]:
            _CACHE.pop(stale, None)
        _CACHE[key] = (now, card)


# ---------------------------------------------------------------- 取行

def resolve_items(session: Session, ids: Iterable[Any] | None = None,
                  skus: Iterable[Any] | None = None) -> list[dict[str, Any]]:
    """按本地 id / offer_id(sku) 取商品行，去重且保持入参顺序。"""
    items: list[dict[str, Any]] = []
    seen: set[int] = set()

    def push(row: dict[str, Any] | None) -> None:
        if not row:
            return
        try:
            pk = int(row.get("id"))
        except (TypeError, ValueError):
            return
        if pk in seen:
            return
        seen.add(pk)
        items.append(row)

    for raw in ids or []:
        try:
            pk = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        push(op_service.find_by_id(session, pk))

    wanted = {str(raw).strip() for raw in (skus or []) if str(raw).strip()}
    if wanted:
        products, _total = op_service.find_all(session, page=1, page_size=100000)
        for row in products:
            offer = str(row.get("ozonOfferId") or row.get("sku") or "").strip()
            product_id = str(row.get("ozonProductId") or "").strip()
            if offer in wanted or product_id in wanted:
                push(row)

    return items


# ---------------------------------------------------------------- 单条评分

def _credentials(data: dict[str, Any]) -> dict[str, Any]:
    return {"client_id": data.get("client_id"), "api_key": data.get("api_key")}


def _evidence(snapshot: dict[str, Any]) -> dict[str, Any]:
    media = snapshot.get("media") or {}
    text = snapshot.get("text") or {}
    attrs = snapshot.get("attributes") or {}
    missing = list(attrs.get("missing") or [])
    return {
        "imageCount": media.get("image_count"),
        "imageUrls": list(media.get("image_urls") or [])[:8],
        "hasVideo": media.get("has_video"),
        "descriptionLength": text.get("description_len"),
        "hasRichContent": text.get("has_rich_content"),
        "annotationFilled": text.get("annotation_filled"),
        "attributesFilled": attrs.get("required_filled"),
        "attributesTotal": attrs.get("required_total"),
        "ratioSource": attrs.get("ratio_source"),
        "missingAttributes": [
            {
                "id": row.get("id"),
                "name": row.get("name"),
                "dictionary": row.get("dictionary"),
                "dictionaryHit": row.get("dictionaryHit"),
            }
            for row in missing[:10]
        ],
        "capabilities": snapshot.get("capabilities") or {},
        "capabilityDetails": snapshot.get("capabilityDetails") or {},
    }


def score_item(session: Session, item: dict[str, Any], *, refresh: bool = False) -> dict[str, Any]:
    """一条商品 → 评分卡（含公式分、缺口、下一步动作）。"""
    key = _cache_key(item)
    if not refresh:
        cached = _cache_get(key)
        if cached is not None:
            hit = dict(cached)
            hit["cached"] = True
            return hit

    data = optimizer_service.fetch_product_data(session, item)
    snapshot = adapter.build_snapshot(item, data)
    snapshot["syncedAt"] = snapshot.get("fetchedAt") or ""

    sku = snapshot.get("sku") or 0
    official: dict[str, Any] = {}
    error: str | None = None
    if sku:
        try:
            official = rating.fetch(int(sku), _credentials(data)) or {}
        except _NETWORK_ERRORS as exc:  # 评级接口失败不影响公式分与缺口
            error = str(exc)
    snapshot["official"] = official
    if error:
        snapshot["officialError"] = error

    card = engine.score(snapshot)
    card["itemId"] = item.get("id")
    card["offerId"] = snapshot.get("offerId")
    card["title"] = snapshot.get("title")
    card["image"] = snapshot.get("image")
    card["evidence"] = _evidence(snapshot)
    card["checkedAt"] = snapshot.get("fetchedAt")
    card["cached"] = False
    _cache_put(key, card)
    return card


NOT_FOUND = "商品不存在，或该 offer_id 不在本地商品库中。"


def _unresolved_errors(items: list[dict[str, Any]], ids: Iterable[Any] | None,
                       skus: Iterable[Any] | None) -> list[dict[str, Any]]:
    """入参里有、库里没找到的选择器：明确回报，不静默丢掉。"""
    found_ids: set[int] = set()
    found_keys: set[str] = set()
    for row in items:
        try:
            found_ids.add(int(row.get("id")))
        except (TypeError, ValueError):
            pass
        for value in (row.get("ozonOfferId"), row.get("ozonProductId")):
            text = str(value or "").strip()
            if text:
                found_keys.add(text)

    errors: list[dict[str, Any]] = []
    for raw in ids or []:
        try:
            pk = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if pk not in found_ids:
            errors.append({"id": pk, "sku": None, "error": NOT_FOUND})
    for raw in skus or []:
        text = str(raw).strip()
        if text and text not in found_keys:
            errors.append({"id": None, "sku": text, "error": NOT_FOUND})
    return errors


def score_batch(session: Session, ids: Iterable[Any] | None = None,
                skus: Iterable[Any] | None = None, *, refresh: bool = False) -> dict[str, Any]:
    """批量评分：单条失败进 ``errors``，不拖垮整批，也不静默吞掉。"""
    items = resolve_items(session, ids, skus)
    cards: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = _unresolved_errors(items, ids, skus)
    for item in items:
        try:
            cards.append(score_item(session, item, refresh=refresh))
        except _NETWORK_ERRORS as exc:
            errors.append({"id": item.get("id"), "sku": item.get("ozonOfferId"), "error": str(exc)})
    return {"items": cards, "errors": errors}


# ---------------------------------------------------------------- 计划与复测

def plan_item(session: Session, item: dict[str, Any], codes: Iterable[str] | None = None,
              *, refresh: bool = False) -> dict[str, Any]:
    """补分计划：默认排全部缺口，传 ``codes`` 只算指定缺口。"""
    card = score_item(session, item, refresh=refresh)
    chosen = {str(code) for code in (codes or []) if str(code).strip()}
    gap_list = [gap for gap in card.get("gaps") or [] if not chosen or gap.get("code") in chosen]
    plan = engine.plan(gap_list, card)
    return {
        "itemId": card.get("itemId"),
        "sku": card.get("sku"),
        "offerId": card.get("offerId"),
        "title": card.get("title"),
        "image": card.get("image"),
        "source": card.get("source"),
        "ready": card.get("ready"),
        "total": card.get("total"),
        "formulaTotal": card.get("formulaTotal"),
        "grade": card.get("grade"),
        "plan": plan,
        "checkedAt": card.get("checkedAt"),
    }


def _total_of(card: dict[str, Any] | None) -> float:
    payload = card if isinstance(card, dict) else {}
    value = payload.get("total")
    if value is None:
        value = payload.get("formulaTotal")
    try:
        return round(float(value or 0.0), 1)
    except (TypeError, ValueError):
        return 0.0


def _module_points(card: dict[str, Any] | None) -> dict[str, float]:
    sums: dict[str, float] = {}
    for row in (card or {}).get("modules") or []:
        key = str(row.get("key") or "")
        if not key:
            continue
        try:
            sums[key] = round(sums.get(key, 0.0) + float(row.get("points") or 0.0), 1)
        except (TypeError, ValueError):
            continue
    return sums


def plan_batch(session: Session, ids: Iterable[int], modules: Iterable[str] | None = None,
               max_actions: int | None = None) -> dict[str, Any]:
    """批量补分计划：``modules`` 过滤模块，``maxActions`` 截断到增量最高的前 N 条。"""
    wanted_ids = [int(value) for value in ids or []]
    items = resolve_items(session, ids=wanted_ids)
    wanted_keys = {str(key) for key in (modules or []) if str(key).strip()}
    limit = int(max_actions) if max_actions else 0
    plans: list[dict[str, Any]] = []
    for item in items:
        card = score_item(session, item, refresh=False)
        gap_list = list(card.get("gaps") or [])
        if wanted_keys:
            gap_list = [gap for gap in gap_list if str(gap.get("module") or "") in wanted_keys]
        gap_list.sort(key=lambda gap: -float(gap.get("deltaPoints") or 0.0))
        if limit > 0:
            gap_list = gap_list[:limit]
        plans.append({
            "itemId": card.get("itemId"),
            "sku": card.get("sku"),
            "offerId": card.get("offerId"),
            "title": card.get("title"),
            "image": card.get("image"),
            "source": card.get("source"),
            "ready": card.get("ready"),
            "total": card.get("total"),
            "formulaTotal": card.get("formulaTotal"),
            "grade": card.get("grade"),
            "plan": engine.plan(gap_list, card),
            "checkedAt": card.get("checkedAt"),
        })
    return {"items": plans, "errors": _unresolved_errors(items, wanted_ids, None)}


def recheck_batch(session: Session, ids: Iterable[int],
                  before: dict[str, Any] | None = None) -> dict[str, Any]:
    """批量复测：``before`` 为 {商品id: 总分}（客户端传入），缺省用服务端缓存。"""
    wanted_ids = [int(value) for value in ids or []]
    items = resolve_items(session, ids=wanted_ids)
    provided = {str(key): value for key, value in (before or {}).items()}
    rows: list[dict[str, Any]] = []
    for item in items:
        prior = _cache_get(_cache_key(item))
        after = score_item(session, item, refresh=True)
        after_total = _total_of(after)
        given = provided.get(str(item.get("id")))
        try:
            before_total = round(float(given), 1) if given is not None else _total_of(prior)
        except (TypeError, ValueError):
            before_total = _total_of(prior)
        before_modules = _module_points(prior)
        after_modules = _module_points(after)
        by_module = {
            key: round(after_modules.get(key, 0.0) - before_modules.get(key, 0.0), 1)
            for key in set(before_modules) | set(after_modules)
        }
        delta = round(after_total - before_total, 1)
        rows.append({
            "id": int(after.get("itemId") or item.get("id") or 0),
            "sku": "" if after.get("sku") in (None, "") else str(after.get("sku")),
            "before": before_total,
            "after": after_total,
            "delta": delta,
            "changed": abs(delta) >= 0.05,
            "byModule": by_module,
        })
    return {"items": rows, "errors": _unresolved_errors(items, wanted_ids, None)}


# ---------------------------------------------------------------- 一键自动优化

#: 缺口动作 → 既有批量优化的开关（只映射可自动执行的动作）。
ACTION_FLAGS: dict[str, tuple[str, ...]] = {
    "add_images": ("optimizeImages", "completeImageSet"),
    "add_video": ("generateVideo",),
    "extend_description": ("optimizeDescription",),
    "add_rich_content": ("optimizeRichContent",),
    "fill_attributes": ("optimizeAttributes",),
    "rewrite_title": ("optimizeTitle",),
}


def _auto_gaps(card: dict[str, Any], modules: set[str] | None = None) -> list[dict[str, Any]]:
    """可自动执行的缺口：``auto`` 为真、未被 blocked、有增益。"""
    rows: list[dict[str, Any]] = []
    for gap in card.get("gaps") or []:
        if not gap.get("auto") or gap.get("blocked"):
            continue
        if float(gap.get("deltaPoints") or 0.0) <= 0:
            continue
        if modules and str(gap.get("module") or "") not in modules:
            continue
        if _action_kind(gap) not in ACTION_FLAGS:
            continue
        rows.append(gap)
    return rows


def _action_kind(gap: dict[str, Any]) -> str:
    """缺口动作类型 → 对外 7 类动作（内部名与契约名都接受）。"""
    kind = str((gap.get("action") or {}).get("type") or "")
    return str(contract.ACTION_TYPE_MAP.get(kind, kind))


def flags_for(cards: Iterable[dict[str, Any]], modules: Iterable[str] | None = None) -> dict[str, Any]:
    """评分卡上的自动缺口 → 批量优化 ``flags``（多个缺口的开关取并集）。"""
    wanted = {str(key) for key in (modules or []) if str(key).strip()}
    flags: dict[str, Any] = {}
    for card in cards:
        for gap in _auto_gaps(card, wanted or None):
            for flag in ACTION_FLAGS.get(_action_kind(gap), ()):
                flags[flag] = True
    return flags


def auto_optimize(session: Session, ids: Iterable[Any] | None = None,
                  skus: Iterable[Any] | None = None, modules: Iterable[str] | None = None,
                  *, dry_run: bool = False) -> dict[str, Any]:
    """一键：评分 → 汇总自动缺口 → 按开关直接启动既有优化流水线（AI 生成并提交 Ozon）。

    不经过人工勾选：只有 ``auto`` 且未被能力探测阻塞的缺口会进入执行，
    ``blocked`` 项（缺 ffmpeg、属性占比不可算等）留给人看，不静默跳过。
    """
    items = resolve_items(session, ids, skus)
    if not items:
        raise ValueError(NOT_FOUND)

    cards: list[dict[str, Any]] = []
    scoring_errors: dict[int, str] = {}
    for item in items:
        try:
            cards.append(score_item(session, item, refresh=False))
        except Exception as exc:  # 单个商品取数失败不能拖垮整批
            cards.append({})
            scoring_errors[int(item.get("id") or 0)] = f"{type(exc).__name__}: {exc}"
    wanted = {str(key) for key in (modules or []) if str(key).strip()}
    flags = flags_for([card for card in cards if card], wanted)
    per_item_flags: dict[int, dict[str, Any]] = {}

    rows: list[dict[str, Any]] = []
    expected = 0.0
    for item, card in zip(items, cards):
        item_id = int(card.get("itemId") or item.get("id") or 0)
        if item_id in scoring_errors:
            rows.append({
                "id": item_id, "sku": str(item.get("sku") or ""),
                "offerId": str(item.get("ozonOfferId") or ""), "title": str(item.get("title") or ""),
                "before": None, "scoreSource": "unrated", "plannedGain": 0.0, "actions": [],
                "blocked": [{"code": "scoring_failed", "reason": scoring_errors[item_id]}],
            })
            continue
        chosen = _auto_gaps(card, wanted or None)
        item_flags = flags_for([card], wanted)
        if item_flags:
            per_item_flags[item_id] = item_flags
        gain = round(sum(float(gap.get("deltaPoints") or 0.0) for gap in chosen), 1)
        expected += gain
        rows.append({
            "id": item_id,
            "sku": "" if card.get("sku") in (None, "") else str(card.get("sku")),
            "offerId": str(card.get("offerId") or ""),
            "title": str(card.get("title") or ""),
            "before": _total_of(card),
            "scoreSource": "official" if card.get("source") == "official" else "unrated",
            "plannedGain": gain,
            "actions": [str((gap.get("action") or {}).get("type") or "") for gap in chosen],
            "blocked": [
                {"code": gap.get("code"), "reason": gap.get("blocked")}
                for gap in card.get("gaps") or [] if gap.get("blocked")
            ],
        })

    payload: dict[str, Any] = {
        "started": False,
        "total": len(items),
        "flags": flags,
        "expectedGain": round(expected, 1),
        "items": rows,
    }
    runnable = [item for item in items if int(item.get("id") or 0) in per_item_flags]
    for row in rows:
        if row["id"] not in per_item_flags and not row.get("blocked"):
            row["note"] = "已达标或暂无可自动执行的缺口，本次跳过。"
    if not flags:
        payload["reason"] = "没有可自动执行的缺口；剩余项需人工确认或补齐本机能力。"
        return payload
    if not runnable:
        payload["reason"] = "选中商品都已达标或暂无可自动执行的缺口。"
        return payload
    if dry_run:
        payload["reason"] = "dryRun：只返回将要执行的动作。"
        return payload

    from sqlalchemy.orm import sessionmaker

    from ....core.database import engine
    from .. import batch

    group = batch.start_batch(sessionmaker(bind=engine(), expire_on_commit=False), runnable, flags,
                              item_flags=per_item_flags)
    payload.update({"started": True, "groupId": group.get("groupId"), "total": group.get("total")})
    payload["recheck"] = {"endpoint": "/api/content-optimizer/recheck", "ids": [row["id"] for row in rows]}
    return payload


def recheck_item(session: Session, item: dict[str, Any], before: dict[str, Any] | None = None,
                 *, refresh: bool = True) -> dict[str, Any]:
    """复测：重新拉一次评分，与 ``before``（或缓存里的上一次）对比。"""
    baseline = before if isinstance(before, dict) and "modules" in before else _cache_get(_cache_key(item))
    after = score_item(session, item, refresh=refresh)
    result = engine.recheck(baseline, after)
    result.update({
        "itemId": after.get("itemId"),
        "sku": after.get("sku"),
        "offerId": after.get("offerId"),
        "grade": after.get("grade"),
        "card": after,
    })
    return result
