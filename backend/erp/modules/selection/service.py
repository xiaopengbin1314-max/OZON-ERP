from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import and_, delete, false, func, or_, select, text
from sqlalchemy.orm import Session

from ...core import crypto
from .adapter import IntakeError, VERIFY_STATUSES, normalize
from .models import (SelectionAsset, SelectionConnector, SelectionInquiryConfig, SelectionInquiryRecord,
                     SelectionObservation, SelectionSafetyConfig, SelectionSource)
from .schemas import IntakeBatch


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _lock(session):
    # Serialize selection mutations across API workers; source/event/asset uniqueness is also in SQL.
    # Lock is released by each per-event commit or rollback.
    if session.bind.dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(724916203)"))


def _result(event_id, status, observation, warnings=None):
    return {"event_id": event_id, "status": status, "asset_id": observation.asset_id,
            "observation_id": observation.id, "warnings": warnings or observation.warnings, "errors": []}


def ingest_event(session, connector_id, event):
    if event.adapter != "bcs.smart_selection.v264":
        raise IntakeError("unsupported_adapter", "adapter", "当前支持 bcs.smart_selection.v264")
    fields, candidates, raw, warnings = normalize(event.data)
    payload = event.model_dump(mode="json")
    payload["data"] = raw
    payload["observed_at"] = _utc(event.observed_at).isoformat()
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    event_id = str(event.event_id)
    existing = session.scalar(select(SelectionObservation).where(
        SelectionObservation.connector_id == connector_id, SelectionObservation.event_id == event_id))
    if existing:
        if existing.digest != digest:
            raise IntakeError("idempotency_conflict", "event_id", "相同事件 ID 的内容发生变化")
        return _result(event_id, "duplicate", existing)
    previous = session.scalar(select(SelectionObservation).where(
        SelectionObservation.connector_id == connector_id, SelectionObservation.adapter == event.adapter,
        SelectionObservation.row_id == event.source.row_id).order_by(SelectionObservation.revision.desc()).limit(1))
    same_revision = session.scalar(select(SelectionObservation).where(
        SelectionObservation.connector_id == connector_id, SelectionObservation.adapter == event.adapter,
        SelectionObservation.row_id == event.source.row_id, SelectionObservation.revision == event.source.revision))
    if same_revision:
        raise IntakeError("revision_conflict", "source.revision", "该外部行版本已接收，请复用原事件重试")
    asset = session.scalar(select(SelectionAsset).where(SelectionAsset.platform == "ozon",
                                                       SelectionAsset.competitor_sku == fields["competitor_sku"]))
    if previous:
        previous_asset = session.get(SelectionAsset, previous.asset_id)
        if previous_asset.competitor_sku != fields["competitor_sku"]:
            raise IntakeError("identity_conflict", "product_sku", "同一外部行的竞品身份发生变化")
    status = "created" if asset is None else "updated"
    historical = bool(asset and (_utc(event.observed_at) < _utc(asset.observed_at)
                                  or previous and previous.revision > event.source.revision))
    if asset is None:
        asset = SelectionAsset(id=uuid4().hex, **fields, task_id=event.source.task_id,
                               observed_at=_utc(event.observed_at), version=1)
        session.add(asset)
        session.flush()
    elif not historical:
        for key, value in fields.items():
            setattr(asset, key, value)
        asset.task_id = event.source.task_id
        asset.observed_at = _utc(event.observed_at)
        asset.version += 1
    if historical:
        status = "historical"
    else:
        for candidate in candidates:
            source = session.scalar(select(SelectionSource).where(
                SelectionSource.asset_id == asset.id, SelectionSource.source_key == candidate["source_key"]))
            if source is None:
                source = SelectionSource(id=uuid4().hex, asset_id=asset.id, **candidate)
                session.add(source)
            else:
                for key, value in candidate.items():
                    setattr(source, key, value)
            if source.verification_origin != "manual" and candidate["source_key"] == fields["selected_source_key"]:
                state = raw.get("source_verify_status")
                source.verify_status = state if state in VERIFY_STATUSES else "unconfirmed"
    observation = SelectionObservation(id=uuid4().hex, asset_id=asset.id, connector_id=connector_id,
        event_id=event_id, adapter=event.adapter, row_id=event.source.row_id, task_id=event.source.task_id,
        revision=event.source.revision, digest=digest, observed_at=_utc(event.observed_at),
        data=raw, warnings=warnings, result_status=status)
    session.add(observation)
    session.flush()
    return _result(event_id, status, observation, warnings)


def ingest_batch(session: Session, batch: IntakeBatch):
    results = []
    connector_id = str(batch.connector_id)
    for event in batch.events:
        try:
            _lock(session)
            result = ingest_event(session, connector_id, event)
            session.commit()  # Acknowledgement only after durable per-event commit.
            results.append(result)
        except IntakeError as exc:
            session.rollback()
            results.append({"event_id": str(event.event_id), "status": "rejected", "warnings": [],
                            "errors": [{"code": exc.code, "field": exc.field,
                                        "message": str(exc), "retryable": False}]})
    _touch_connector(session, connector_id, len(batch.events))
    return {"batch_id": str(batch.batch_id), "results": results}


def _touch_connector(session: Session, connector_id: str, event_count: int) -> None:
    """记录采集器最近活动（仅在注册表已登记时更新，不影响 .env 兼容模式）。"""
    try:
        connector = session.get(SelectionConnector, connector_id)
        if connector is None:
            return
        now = datetime.now(timezone.utc)
        connector.last_seen_at = now
        connector.last_batch_at = now
        connector.event_count = int(connector.event_count or 0) + max(0, int(event_count or 0))
        session.commit()
    except Exception:  # noqa: BLE001 - 统计失败不应影响入库结果
        session.rollback()


# ---------------- 采集器注册表 ----------------

def connector_dict(row: SelectionConnector, *, with_token: bool = False) -> dict:
    data = {"connector_id": row.connector_id, "name": row.name, "note": row.note,
            "enabled": bool(row.enabled), "eventCount": int(row.event_count or 0),
            "lastSeenAt": _utc(row.last_seen_at).isoformat() if row.last_seen_at else None,
            "lastBatchAt": _utc(row.last_batch_at).isoformat() if row.last_batch_at else None,
            "createdAt": _utc(row.created_at).isoformat() if row.created_at else None}
    if with_token:
        data["token"] = crypto.decrypt(row.token_cipher or "")
    return data


def get_connector(session: Session, connector_id: str) -> SelectionConnector | None:
    if not connector_id:
        return None
    try:
        return session.get(SelectionConnector, str(connector_id))
    except Exception:  # noqa: BLE001 - 迁移未跑时回退 .env 兼容模式
        session.rollback()
        return None


def list_connectors(session: Session, *, with_token: bool = True):
    try:
        rows = session.scalars(select(SelectionConnector).order_by(SelectionConnector.created_at)).all()
    except Exception:  # noqa: BLE001 - 迁移未跑时返回空表
        session.rollback()
        return []
    return [connector_dict(row, with_token=with_token) for row in rows]


def _new_token() -> tuple[str, str, str]:
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest(), crypto.encrypt(token)


def create_connector(session: Session, *, name: str, note: str = ""):
    connector_id = str(uuid4())
    token, token_hash, token_cipher = _new_token()
    row = SelectionConnector(connector_id=connector_id, name=str(name)[:64], note=str(note)[:255],
                             token_hash=token_hash, token_cipher=token_cipher, enabled=1, event_count=0)
    session.add(row)
    session.commit()
    return {**connector_dict(row, with_token=True), "token": token}


def update_connector(session: Session, connector_id: str, *, name=None, note=None, enabled=None):
    row = session.get(SelectionConnector, str(connector_id))
    if row is None:
        return None
    if name is not None:
        row.name = str(name)[:64]
    if note is not None:
        row.note = str(note)[:255]
    if enabled is not None:
        row.enabled = 1 if enabled else 0
    session.commit()
    return connector_dict(row, with_token=True)


def rotate_connector_token(session: Session, connector_id: str):
    row = session.get(SelectionConnector, str(connector_id))
    if row is None:
        return None
    token, token_hash, token_cipher = _new_token()
    row.token_hash = token_hash
    row.token_cipher = token_cipher
    session.commit()
    return {**connector_dict(row, with_token=True), "token": token}


def delete_connector(session: Session, connector_id: str) -> bool:
    row = session.get(SelectionConnector, str(connector_id))
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def scalar(value):
    return str(value) if isinstance(value, Decimal) else value


def source_dict(row):
    return {"id": row.id, "source_key": row.source_key, "offer_id": row.offer_id,
            "spec_name": row.spec_name, "title": row.title, "image_url": row.image_url,
            "url": f"https://detail.1688.com/offer/{row.offer_id}.html", "price_cny": scalar(row.price_cny),
            "verify_status": row.verify_status, "verification_origin": row.verification_origin, "data": row.data}


def asset_dict(row, source=None):
    fields = ("id", "competitor_sku", "title", "category", "product_url", "image_url", "task_id", "task_name",
              "current_price_rub", "follow_min_price_rub", "purchase_price_cny", "domestic_freight_cny",
              "suggested_price_rub", "profit_cny", "commission_rate", "profit_rate", "cny_to_rub",
              "label_fee_cny", "ad_fee_rate", "other_fee_rate", "target_profit_rate", "target_profit_cny",
              "freight_cny", "last_mile_fee_cny", "commission_fee_cny", "ad_fee_cny", "other_fee_cny",
              "follow_seller_count",
              "listing_success_count", "listing_pending_count", "listing_total_count",
              "listing_fail_reason", "catalog_status", "is_favorite",
              "competitor_dimensions",
              "supplier_package", "selected_source_key", "inquiry_status", "reply_status", "version")
    return {**{key: scalar(getattr(row, key)) for key in fields},
            "observed_at": _utc(row.observed_at).isoformat(),
            "selected_source": source_dict(source) if source else None}


def list_assets(session, *, page=1, page_size=30, keyword="", category="", task_id="",
                verify_status="", inquiry_status="", reply_status="", listing_status="",
                offer_id="", has_source=None, price_min=None, price_max=None,
                profit_min=None, profit_max=None, sort="", favorite=None, safety_level="",
                connector_id=""):
    selected = (SelectionSource.asset_id == SelectionAsset.id) & (SelectionSource.source_key == SelectionAsset.selected_source_key)
    stmt = select(SelectionAsset, SelectionSource).outerjoin(SelectionSource, selected)
    if keyword:
        stmt = stmt.where(or_(
            SelectionAsset.title.icontains(keyword, autoescape=True),
            SelectionAsset.competitor_sku.icontains(keyword, autoescape=True),
            SelectionAsset.task_name.icontains(keyword, autoescape=True),
        ))
    if category:
        stmt = stmt.where(SelectionAsset.category.icontains(category, autoescape=True))
    if task_id:
        stmt = stmt.where(SelectionAsset.id.in_(
            select(SelectionObservation.asset_id).where(SelectionObservation.task_id == task_id)))
    if verify_status:
        stmt = stmt.where(func.coalesce(SelectionSource.verify_status, "unconfirmed") == verify_status)
    if inquiry_status:
        stmt = stmt.where(SelectionAsset.inquiry_status == inquiry_status)
    if reply_status:
        stmt = stmt.where(SelectionAsset.reply_status == reply_status)
    if listing_status == "listed":
        stmt = stmt.where(SelectionAsset.listing_success_count > 0)
    elif listing_status == "pending":
        stmt = stmt.where(SelectionAsset.listing_pending_count > 0)
    elif listing_status == "imported_ozon":
        stmt = stmt.where(SelectionAsset.catalog_status == "ozon", SelectionAsset.listing_success_count == 0)
    elif listing_status == "failed":
        stmt = stmt.where(SelectionAsset.listing_total_count > 0, SelectionAsset.listing_success_count == 0,
                          SelectionAsset.listing_pending_count == 0)
    elif listing_status == "none":
        stmt = stmt.where(
            SelectionAsset.listing_total_count == 0,
            SelectionAsset.listing_success_count == 0,
            or_(SelectionAsset.catalog_status.is_(None), SelectionAsset.catalog_status == "")
        )
    if offer_id:
        stmt = stmt.where(SelectionAsset.id.in_(
            select(SelectionSource.asset_id).where(SelectionSource.offer_id.icontains(offer_id, autoescape=True))))
    if connector_id:
        stmt = stmt.where(SelectionAsset.id.in_(
            select(SelectionObservation.asset_id).where(SelectionObservation.connector_id == str(connector_id))))
    if has_source is True:
        stmt = stmt.where(SelectionSource.id.is_not(None))
    if has_source is False:
        stmt = stmt.where(SelectionSource.id.is_(None))
    if favorite is True:
        stmt = stmt.where(SelectionAsset.is_favorite == 1)
    if price_min is not None:
        stmt = stmt.where(SelectionAsset.purchase_price_cny >= price_min)
    if price_max is not None:
        stmt = stmt.where(SelectionAsset.purchase_price_cny <= price_max)
    if profit_min is not None:
        stmt = stmt.where(SelectionAsset.profit_cny >= profit_min)
    if profit_max is not None:
        stmt = stmt.where(SelectionAsset.profit_cny <= profit_max)
    tiers = normalize_tiers(get_safety_config(session)["tiers"])
    # 安全度按“预设售价 ÷ 市场参考价”计算，用 SQL 等价条件在数据库侧筛选。
    if safety_level:
        reference = func.coalesce(
            func.nullif(SelectionAsset.follow_min_price_rub, 0),
            func.nullif(SelectionAsset.current_price_rub, 0))
        has_data = (SelectionAsset.suggested_price_rub.is_not(None)
                    & (SelectionAsset.suggested_price_rub > 0)
                    & reference.is_not(None))
        if safety_level == "unknown":
            stmt = stmt.where(~has_data)
        else:
            bounds = []
            upper = None
            for tier in tiers:
                bounds.append((tier["minPriceRatio"], upper, tier["level"]))
                upper = tier["minPriceRatio"]
            bounds.append((None, upper, "danger"))
            clauses = []
            for lower, ceiling, level in bounds:
                if level != safety_level:
                    continue
                parts = [has_data]
                if lower is not None:
                    parts.append(SelectionAsset.suggested_price_rub >= reference * lower)
                if ceiling is not None:
                    parts.append(SelectionAsset.suggested_price_rub < reference * ceiling)
                clauses.append(and_(*parts))
            stmt = stmt.where(or_(*clauses) if clauses else false())
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    order = {
        "price_asc": SelectionAsset.suggested_price_rub.asc(),
        "price_desc": SelectionAsset.suggested_price_rub.desc(),
        "profit_asc": SelectionAsset.profit_cny.asc(),
        "profit_desc": SelectionAsset.profit_cny.desc(),
        "purchase_asc": SelectionAsset.purchase_price_cny.asc(),
        "purchase_desc": SelectionAsset.purchase_price_cny.desc(),
    }.get(sort, SelectionAsset.observed_at.desc())
    rows = session.execute(stmt.order_by(order, SelectionAsset.id)
                           .offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for asset, source in rows:
        item = asset_dict(asset, source)
        item["safety"] = evaluate_safety(asset, tiers)
        items.append(item)
    return {"list": items, "total": total, "page": page, "pageSize": page_size}


def task_options(session):
    """筛选栏任务下拉：任务 + 条数（任务名优先取快照，缺失回退任务 ID）。"""
    rows = session.execute(
        select(SelectionAsset.task_id, SelectionAsset.task_name, func.count())
        .group_by(SelectionAsset.task_id, SelectionAsset.task_name)
        .order_by(func.count().desc())
    ).all()
    return [{"taskId": task_id or "", "taskName": task_name or task_id or "未命名任务", "count": count}
            for task_id, task_name, count in rows]


def offer_options(session, keyword="", limit=50):
    """筛选栏货源下拉/提示：按货号聚合。"""
    stmt = select(SelectionSource.offer_id, func.count()).group_by(SelectionSource.offer_id)
    if keyword:
        stmt = stmt.where(SelectionSource.offer_id.icontains(keyword, autoescape=True))
    return [{"offerId": offer_id, "count": count}
            for offer_id, count in session.execute(stmt.limit(limit)).all()]


STATUS_OPTIONS = {
    "verifyStatus": ["unconfirmed", "confirmed", "mismatch"],
    "inquiryStatus": ["未询盘", "询盘中", "待解析", "解析中", "询盘成功", "询盘失败"],
    "replyStatus": ["未回盘", "回盘中", "已回盘", "回盘失败"],
    "listingStatus": ["none", "pending", "listed", "failed"],
}


def filter_options(session):
    """筛选栏选项：任务、状态、类目、采集器。"""
    categories = [value for (value,) in session.execute(
        select(SelectionAsset.category).distinct().order_by(SelectionAsset.category).limit(200)).all() if value]
    return {"tasks": task_options(session), "categories": categories, "statuses": STATUS_OPTIONS,
            "connectors": list_connectors(session)}


def detail(session, asset_id):
    asset = session.get(SelectionAsset, asset_id)
    if asset is None:
        return None
    sources = session.scalars(select(SelectionSource).where(SelectionSource.asset_id == asset_id)
                              .order_by(SelectionSource.offer_id, SelectionSource.source_key)).all()
    observations = session.scalars(select(SelectionObservation).where(SelectionObservation.asset_id == asset_id)
        .order_by(SelectionObservation.observed_at.desc(), SelectionObservation.id).limit(20)).all()
    selected = next((item for item in sources if item.source_key == asset.selected_source_key), None)
    tiers = normalize_tiers(get_safety_config(session)["tiers"])
    return {**asset_dict(asset, selected), "safety": evaluate_safety(asset, tiers),
            "sources": [source_dict(item) for item in sources],
            "observations": [{"id": item.id, "task_id": item.task_id, "revision": item.revision,
                              "observed_at": _utc(item.observed_at).isoformat(), "status": item.result_status,
                              "warnings": item.warnings, "data": item.data} for item in observations]}


def verify_source(session, asset_id, source_id, status, version):
    _lock(session)
    asset = session.get(SelectionAsset, asset_id)
    source = session.get(SelectionSource, source_id)
    if not asset or not source or source.asset_id != asset_id:
        raise LookupError("资产或货源不存在")
    if asset.version != version:
        raise ValueError("资料已更新，请刷新后重新核验")
    source.verify_status, source.verification_origin = status, "manual"
    asset.version += 1
    session.flush()
    return detail(session, asset_id)


VERIFY_STATUSES = {"unconfirmed", "confirmed", "mismatch"}


def verify_batch(session, items):
    """批量核验：逐条按版本落库，返回每条结果，不因单条失败回滚整批。

    与 BCS 一致：前端只提交翻到过的条目，未提交的保持原状；
    未变化时不递增版本，避免与其它会话互相踩踏。
    """
    _lock(session)
    results = []
    for item in items:
        asset = session.get(SelectionAsset, item.asset_id)
        entry = {"assetId": item.asset_id, "status": "failed", "message": ""}
        if asset is None:
            entry["message"] = "资产不存在"
            results.append(entry)
            continue
        if item.version is not None and asset.version != item.version:
            entry["status"] = "conflict"
            entry["message"] = "资料已更新，请刷新后重新核验"
            entry["version"] = asset.version
            results.append(entry)
            continue
        if item.status in VERIFY_STATUSES:
            source_id = item.source_id
            if source_id:
                source = session.get(SelectionSource, source_id)
                if source is None or source.asset_id != asset.id:
                    entry["message"] = "货源不存在"
                    results.append(entry)
                    continue
                if source.verify_status != item.status or source.verification_origin != "manual":
                    source.verify_status, source.verification_origin = item.status, "manual"
                    asset.version += 1
        elif item.selected_source_key is not None:
            asset.selected_source_key = item.selected_source_key
            asset.version += 1
        else:
            entry["message"] = "没有可更新的字段"
            results.append(entry)
            continue
        entry["status"] = "ok"
        entry["version"] = asset.version
        results.append(entry)
    session.flush()
    return {"results": results}


EDITABLE_FIELDS = {
    "sale_price_rub": "suggested_price_rub",
    "domestic_freight_cny": "domestic_freight_cny",
    "label_fee_cny": "label_fee_cny",
    "freight_cny": "freight_cny",
    "last_mile_fee_cny": "last_mile_fee_cny",
    "ad_fee_rate": "ad_fee_rate",
    "other_fee_rate": "other_fee_rate",
    "target_profit_rate": "target_profit_rate",
    "target_profit_cny": "target_profit_cny",
    "cny_to_rub": "cny_to_rub",
    "purchase_price_cny": "purchase_price_cny",
}
RATE_FIELDS = {"ad_fee_rate", "other_fee_rate", "target_profit_rate"}


def _recalculate_profit(asset):
    """用采集器快照口径重算利润与各费用项（均为人民币）。

    与 BCS 的全量引擎口径不完全相同，因此作为核验页的即时概要值。
    """
    rate = asset.cny_to_rub
    purchase = asset.purchase_price_cny
    sale = asset.suggested_price_rub
    if rate is None or purchase is None or sale is None or rate <= 0:
        return
    sale_cny = sale / rate
    commission = sale_cny * (asset.commission_rate or Decimal(0))
    ad = sale_cny * (asset.ad_fee_rate or Decimal(0))
    other = sale_cny * (asset.other_fee_rate or Decimal(0))
    asset.commission_fee_cny = commission.quantize(Decimal("0.01"))
    asset.ad_fee_cny = ad.quantize(Decimal("0.01"))
    asset.other_fee_cny = other.quantize(Decimal("0.01"))
    total = (purchase + (asset.domestic_freight_cny or Decimal(0))
             + (asset.label_fee_cny or Decimal(0)) + (asset.freight_cny or Decimal(0))
             + (asset.last_mile_fee_cny or Decimal(0)) + commission + ad + other)
    asset.profit_cny = (sale_cny - total).quantize(Decimal("0.01"))
    asset.profit_rate = ((sale_cny - total) / sale_cny).quantize(Decimal("0.0001")) if sale_cny else None


def update_fields(session, asset_id, updates):
    """核验工作台内联编辑：白名单字段 + 版本检查 + 重算建议价/利润。"""
    _lock(session)
    asset = session.get(SelectionAsset, asset_id)
    if asset is None:
        raise LookupError("资产不存在")
    for key, value in updates.items():
        if key == "version":
            continue
        if key not in EDITABLE_FIELDS:
            raise ValueError(f"不支持修改 {key}")
        setattr(asset, EDITABLE_FIELDS[key], value)
    _recalculate_profit(asset)
    asset.version += 1
    session.flush()
    return detail(session, asset_id)


def switch_source(session, asset_id, source_key):
    """切换当前选定货源；必须已在候选列表中。"""
    _lock(session)
    asset = session.get(SelectionAsset, asset_id)
    if asset is None:
        raise LookupError("资产不存在")
    source = session.scalar(select(SelectionSource).where(
        SelectionSource.asset_id == asset_id, SelectionSource.source_key == source_key))
    if source is None:
        raise LookupError("候选货源不存在")
    if asset.selected_source_key != source_key:
        asset.selected_source_key = source_key
        asset.purchase_price_cny = source.price_cny if source.price_cny is not None else asset.purchase_price_cny
        _recalculate_profit(asset)
        asset.version += 1
    session.flush()
    return detail(session, asset_id)


def workbench_page(session, *, page=1, page_size=20, task_id="", verify_status="unconfirmed",
                   keyword="", ids=None, hide_no_source=False):
    """核验工作台数据集：只返回本页条目 + 总数，供卡片式逐条核验。

    优先按勾选的资产 ID 顺序取（对应 BCS 的 ids 模式），否则按筛选条件分页。
    """
    stmt = select(SelectionAsset)
    if ids:
        stmt = stmt.where(SelectionAsset.id.in_(ids))
        order = {value: index for index, value in enumerate(ids)}
    else:
        if task_id:
            stmt = stmt.where(SelectionAsset.id.in_(
                select(SelectionObservation.asset_id).where(SelectionObservation.task_id == task_id)))
        if keyword:
            stmt = stmt.where(or_(SelectionAsset.title.icontains(keyword, autoescape=True),
                                  SelectionAsset.competitor_sku.icontains(keyword, autoescape=True)))
        if verify_status:
            stmt = stmt.where(SelectionAsset.id.in_(
                select(SelectionSource.asset_id).where(SelectionSource.verify_status == verify_status)))
        order = None
    assets = session.scalars(stmt).all()
    if hide_no_source:
        assets = [item for item in assets if item.selected_source_key]
    if order is not None:
        assets = sorted(assets, key=lambda item: order.get(item.id, len(order)))
    total = len(assets)
    window = assets[(page - 1) * page_size: page * page_size]
    items = []
    for asset in window:
        source = session.scalar(select(SelectionSource).where(
            SelectionSource.asset_id == asset.id, SelectionSource.source_key == asset.selected_source_key))
        sources = session.scalars(select(SelectionSource).where(
            SelectionSource.asset_id == asset.id).order_by(SelectionSource.offer_id, SelectionSource.source_key)).all()
        items.append({**asset_dict(asset, source), "sources": [source_dict(item) for item in sources]})
    return {"rows": items, "total": total, "page": page, "pageSize": page_size}


def _asset_to_catalog_payload(session, asset, source=None, enriched=None, all_sources=None):
    """把资产映射成采集箱商品字段（供 /products/collect 契约）。

    数据来自：资产本体 + 选定货源 + 竞品/货源尺寸 + 买家前台补全多模态（多图/长描述/标签）。
    不覆盖类目/属性（由采集箱侧 match_category 补），保证与手动采集一致。
    """
    dims = asset.competitor_dimensions if isinstance(asset.competitor_dimensions, dict) else {}
    pack = asset.supplier_package if isinstance(asset.supplier_package, dict) else {}

    def num(value):
        try:
            f = float(value)
            return f if f else None
        except (TypeError, ValueError):
            return None

    offer_id = str(getattr(source, 'offer_id', '') or '').strip()
    source_link = f"https://detail.1688.com/offer/{offer_id}.html" if offer_id else ''
    source_title = str(getattr(source, 'title', '') or '').strip()
    source_name = source_title if source_title else ("1688货源" if offer_id else "")
    source_price = num(getattr(source, 'price_cny', None)) or num(asset.purchase_price_cny) or 0

    # 构建完整的 1688 货源链接候选列表，首选货源排在第一位
    source_links = []
    seen_urls = set()
    for s in (all_sources or ([source] if source else [])):
        s_off = str(getattr(s, 'offer_id', '') or '').strip()
        if s_off:
            s_url = f"https://detail.1688.com/offer/{s_off}.html"
            if s_url not in seen_urls:
                seen_urls.add(s_url)
                remark = str(getattr(s, 'title', '') or '').strip() or f"1688货源 {s_off}"
                source_links.append({"remark": remark, "url": s_url})
    if not source_links and source_link:
        source_links = [{"remark": source_name, "url": source_link}]

    # 图片池：优先使用买家前台抓取的高清多图（限制前30张）
    images = []
    if enriched and isinstance(enriched.get("images"), list) and enriched["images"]:
        images = [url for url in enriched["images"] if url][:30]
    if not images and asset.image_url:
        images = [asset.image_url]

    # 描述、富媒体长图JSON、标签与视频
    description = ""
    rich_content = ""
    hashtags = []
    videos = []
    if enriched:
        description = str(enriched.get("description") or "").strip()
        rich_content = str(enriched.get("richContent") or "").strip()
        if not rich_content and enriched.get("richAnnotationJson"):
            try:
                rich_content = json.dumps(enriched["richAnnotationJson"], ensure_ascii=False)
            except Exception:
                pass
        hashtags = list(enriched.get("tags") or [])
        videos = list(enriched.get("videos") or [])

    # 价格换算：智选资产的售价以卢布（RUB）记录，采集箱以人民币（CNY）为业务基准
    rate = num(asset.cny_to_rub) or 12.5
    price_rub = num(asset.suggested_price_rub) or num(asset.current_price_rub) or 0
    price_cny = round(price_rub / rate, 2) if (price_rub and rate > 0) else 0

    # 划线原价：必须严格大于售价，自动加上 30% 溢价（保障 Ozon 审核通过并显示折扣标签）
    if price_cny > 0:
        old_price_cny = round(price_cny * 1.3, 2)
    else:
        old_price_cny = 0

    title = str((enriched and enriched.get("title")) or asset.title or "")
    category_text = str((enriched and enriched.get("categoryPath")) or asset.category or "")
    characteristics = list((enriched and enriched.get("characteristics")) or [])

    # 质检数据是物流尺寸的唯一来源：优先 Ozon/质检尺寸，其次才使用已核验的
    # 货源包装数据；买家详情补全引擎不负责猜测重量和尺寸，找不到就留空。
    w_g = num(dims.get("weight_g")) or num(pack.get("weight_g")) or None
    l_mm = num(dims.get("length_mm")) or num(pack.get("length_mm")) or None
    w_mm = num(dims.get("width_mm")) or num(pack.get("width_mm")) or None
    h_mm = num(dims.get("height_mm")) or num(pack.get("height_mm")) or None

    product_attrs = []
    # 1. 标签属性 (23171)
    if hashtags:
        tag_str = " ".join(str(t).strip() for t in hashtags if str(t).strip())
        if tag_str:
            product_attrs.append({"id": 23171, "name": "Хештеги", "value": tag_str, "values": [{"value": tag_str}]})
    # 2. 描述属性 (4191)
    if description:
        product_attrs.append({"id": 4191, "name": "Описание", "value": description, "values": [{"value": description}]})
    # 3. 视频属性 (21845 封面 / 21841 描述视频)
    if videos:
        product_attrs.append({"id": 21845, "name": "视频封面", "value": videos[0], "values": [{"value": videos[0]}]})
        if len(videos) > 1:
            product_attrs.append({"id": 21841, "name": "产品描述视频", "value": videos[1], "values": [{"value": v} for v in videos[1:5]]})
    # 4. 前台解析的规格参数（材质、颜色、适用范围等）
    for c in characteristics:
        title_k = str(c.get("title") or "").strip()
        val_v = str(c.get("value") or "").strip()
        if title_k and val_v:
            product_attrs.append({"id": None, "name": title_k, "value": val_v, "values": [{"value": val_v}]})

    # 5. 合并编号（型号名称 / Название модели，用于Ozon同一商品卡多变体合并，格式：AI-{competitor_sku}）
    sku_val = str(asset.competitor_sku or offer_id or 'item').strip()
    merge_code = f"AI-{sku_val}"
    product_attrs.append({"id": 9048, "name": "型号名称", "value": merge_code, "values": [{"value": merge_code}]})

    return {
        "platform": "ozon",
        "title": title,
        "originalUrl": str(asset.product_url or ""),
        "sku": str(asset.competitor_sku or ""),
        "offerId": str(offer_id or asset.competitor_sku or ""),
        "mergeCode": merge_code,
        "modelId": merge_code,
        "images": images,
        "detailImages": images[1:] if len(images) > 1 else [],
        "description": description,
        "richContent": rich_content,
        "rich_content": rich_content,
        "hashtags": hashtags,
        "tags": hashtags,
        "videos": videos,
        "videoList": videos[1:] if len(videos) > 1 else [],
        "coverVideoUrl": videos[0] if videos else "",
        "characteristics": characteristics,
        "attributes": product_attrs,
        "category": category_text,
        "categoryPath": category_text,
        "currency": "CNY",
        "currencyCode": "CNY",
        "price": price_cny,
        "oldPrice": old_price_cny,
        "sourcePrice": source_price,
        "weight": str(w_g) if w_g else "",
        "weightValue": w_g,
        "weight_value": w_g,
        "weightUnit": "g",
        "weight_unit": "g",
        "length": l_mm,
        "width": w_mm,
        "height": h_mm,
        "dimensions": {"length": l_mm, "width": w_mm, "height": h_mm} if (l_mm or w_mm or h_mm) else {},
        "sourceId": str(offer_id or ""),
        "sourceLink": source_link,
        "sourceName": source_name,
        "sourceLinks": source_links,
        "scanVersion": "selection-asset",
    }


def assets_to_catalog(session, ids, *, enrich: bool = True, platform: str = "ozon", enriched_by_sku=None):
    """资产 → 采集箱（生成/合并商品草稿，可自动调用补全引擎拉取大图池、描述和标签）。"""
    from ..catalog import service as catalog_service

    if not ids:
        return {"converted": 0, "skipped": 0, "products": []}
    assets = session.scalars(select(SelectionAsset).where(SelectionAsset.id.in_(ids))).all()

    enriched_by_sku = dict(enriched_by_sku or {})
    if enrich and not enriched_by_sku:
        try:
            from ...shared.ozon_enricher import batch_fetch_product_details
            skus = [str(a.competitor_sku).strip() for a in assets if str(a.competitor_sku or "").strip()]
            if skus:
                enriched_by_sku = batch_fetch_product_details(skus)
        except Exception as exc:
            import logging
            logging.getLogger("erp.selection").warning("[assets_to_catalog] 补全引擎异常（降级回退）: %s", exc)

    products, skipped = [], 0
    for asset in assets:
        # 获取该资产的所有货源备选列表（选中的排在最前）
        all_sources = session.scalars(select(SelectionSource).where(
            SelectionSource.asset_id == asset.id
        ).order_by(
            (SelectionSource.source_key == asset.selected_source_key).desc(),
            SelectionSource.price_cny.asc()
        )).all()

        source = None
        if asset.selected_source_key:
            source = next((s for s in all_sources if s.source_key == asset.selected_source_key), None)
        if source is None and all_sources:
            source = all_sources[0]

        enr = enriched_by_sku.get(str(asset.competitor_sku or "").strip())

        # 方案C默认规则：当开启 enrich 且详情未能有效补全（状态为 failed / error / no_browser / 空内容）时，
        # 不盲目生成残缺草稿进采集箱，留在智选资产库供卖家重试或查看原因。
        if enrich:
            enr_status = (enr and enr.get("status")) or "empty"
            has_images = bool(enr and enr.get("images"))
            has_detail = bool(enr and (
                enr.get("description")
                or enr.get("richContent")
                or enr.get("tags")
                or enr.get("characteristics")
            ))
            if not (has_images and has_detail) or enr_status in ("failed", "error", "partial", "no_browser", "empty"):
                skipped += 1
                asset.catalog_status = "failed"
                asset.listing_fail_reason = (enr and enr.get("error")) or "买家详情补全未就绪(缺少图片或描述/标签/属性)，留在资产库待重试"
                continue

        payload = _asset_to_catalog_payload(session, asset, source, enriched=enr, all_sources=all_sources)
        if not payload["title"] or not payload["sku"]:
            skipped += 1
            asset.catalog_status = "failed"
            asset.listing_fail_reason = "缺少标题或SKU，无法生成采集箱商品"
            continue
        try:
            product, _existed = catalog_service.collect_product(session, payload)
            # 状态更新：标记资产已导入相应平台的采集箱！
            asset.catalog_status = platform
            asset.listing_fail_reason = None
        except Exception as exc:  # noqa: BLE001 - 单条失败不阻断其余
            skipped += 1
            asset.catalog_status = "failed"
            asset.listing_fail_reason = f"采集箱入库异常: {exc}"
            continue
        products.append({
            "assetId": asset.id,
            "productId": product.get("id"),
            "title": product.get("title", "")[:60],
            "imagesCount": len(product.get("images", [])),
            "hasDescription": bool(product.get("description")),
        })
    session.flush()
    return {"converted": len(products), "skipped": skipped, "products": products}


def submit_assets_to_catalog(ids, *, enrich: bool = True, platform: str = "ozon"):
    """后台执行批量导入，HTTP 接口立即返回 jobId，避免大批量补全超时。"""
    from ...core.database import session_scope
    from ...core.jobs import jobs

    selected_ids = list(dict.fromkeys(str(item) for item in (ids or []) if str(item).strip()))
    if not selected_ids:
        return {"status": "completed", "result": {"converted": 0, "skipped": 0, "products": []}}

    def worker(report_progress):
        # 读取 SKU 后释放数据库连接，再执行可能较慢的浏览器抓取。
        from .models import SelectionAsset
        from sqlalchemy import select

        with session_scope() as read_session:
            rows = read_session.scalars(select(SelectionAsset).where(SelectionAsset.id.in_(selected_ids))).all()
            skus = [str(row.competitor_sku).strip() for row in rows if str(row.competitor_sku or "").strip()]

        enriched_by_sku = {}
        if enrich and skus:
            report_progress(0, len(selected_ids), {"stage": "enriching", "message": f"正在补全 {len(skus)} 个商品详情"})
            try:
                from ...shared.ozon_enricher import batch_fetch_product_details
                enriched_by_sku = batch_fetch_product_details(skus)
            except Exception as exc:  # 单次抓取故障回退资产底稿导入
                import logging
                logging.getLogger("erp.selection").warning("[assets_to_catalog_job] 补全引擎异常（降级回退）: %s", exc)

        # 导入阶段用新的短事务会话，不在外部网络/浏览器等待期间占用 DB 连接。
        with session_scope() as worker_session:
            result = assets_to_catalog(
                worker_session, selected_ids, enrich=False, platform=platform,
                enriched_by_sku=enriched_by_sku,
            )
        report_progress(len(selected_ids), len(selected_ids), result)
        return result

    job = jobs.submit("selection", f"导入 {len(selected_ids)} 款商品至采集箱", worker)
    return {"status": job["status"], "jobId": job["id"], "total": len(selected_ids)}


def assets_publish(session, ids, *, store_id=None, warehouse_id=None, stock=None, publisher="",
                   mode="single", targets=None, enrich: bool = False):
    """资产 → 采集箱 → 建发布任务（支持单店模式与多店铺智能分配：配额上满/平均分配/全量铺货/手动微调）。"""
    from ..publish import service as publish_service

    # 规范化 targets 列表
    normalized_targets: list[dict[str, Any]] = []
    if targets:
        for t in targets:
            if hasattr(t, "model_dump"):
                normalized_targets.append(t.model_dump())
            elif isinstance(t, dict):
                normalized_targets.append(dict(t))
    elif store_id is not None:
        normalized_targets = [{
            "storeId": store_id,
            "warehouseId": warehouse_id,
            "stock": stock,
            "count": len(ids or []),
            "assetIds": list(ids or []),
        }]

    if not normalized_targets:
        return {"converted": 0, "skipped": 0, "taskIds": [], "storeSummary": [], "errors": [{"error": "未指定发布店铺"}]}

    raw_ids = list(ids or [])

    # 分配策略
    if mode == "full_copy":
        # 全量铺货模式：选中的所有店铺各自全量上架所有商品
        for t in normalized_targets:
            t["assetIds"] = list(raw_ids)
    else:
        # quota_fill / average / manual / single:
        # 如果 targets 已经指定了 assetIds，直接使用；否则根据 count 进行不重复切片分配
        has_explicit = any(t.get("assetIds") for t in normalized_targets)
        if not has_explicit:
            offset = 0
            for t in normalized_targets:
                c = int(t.get("count") or 0)
                if c <= 0:
                    t["assetIds"] = []
                else:
                    t["assetIds"] = raw_ids[offset : offset + c]
                    offset += c

    all_task_ids = []
    all_errors = []
    store_summary = []
    total_converted = 0
    total_skipped = 0

    for t in normalized_targets:
        t_store_id = t.get("storeId")
        t_wh_id = t.get("warehouseId")
        t_stock = t.get("stock")
        t_asset_ids = t.get("assetIds") or []

        if not t_asset_ids:
            store_summary.append({
                "storeId": t_store_id,
                "warehouseId": t_wh_id,
                "count": 0,
                "taskIds": [],
            })
            continue

        converted = assets_to_catalog(session, t_asset_ids, enrich=enrich)
        total_converted += converted.get("converted", 0)
        total_skipped += len(converted.get("skipped") or []) if isinstance(converted.get("skipped"), list) else int(converted.get("skipped") or 0)

        t_tasks = []
        for item in converted.get("products", []):
            try:
                task, _record = publish_service.create_task(
                    session,
                    item["productId"],
                    t_store_id,
                    "split",
                    0,
                    publisher,
                    warehouse_id=t_wh_id,
                    stock=t_stock,
                )
                t_tasks.append(task.id)
                all_task_ids.append(task.id)
            except (ValueError, TypeError) as exc:
                all_errors.append({
                    "storeId": t_store_id,
                    "productId": item.get("productId"),
                    "error": str(exc),
                })

        store_summary.append({
            "storeId": t_store_id,
            "warehouseId": t_wh_id,
            "count": len(t_tasks),
            "taskIds": t_tasks,
        })

    return {
        "converted": total_converted,
        "skipped": total_skipped,
        "taskIds": all_task_ids,
        "storeSummary": store_summary,
        "errors": all_errors,
    }


def delete_assets(session, ids, *, also_observations=True):
    """删除资产（含货源/快照）。仅删本地记录，不影响采集器与 Ozon。"""
    _lock(session)
    if not ids:
        return {"deleted": 0}
    assets = session.scalars(select(SelectionAsset).where(SelectionAsset.id.in_(ids))).all()
    found = [item.id for item in assets]
    if not found:
        return {"deleted": 0}
    session.execute(delete(SelectionSource).where(SelectionSource.asset_id.in_(found)))
    session.execute(delete(SelectionObservation).where(SelectionObservation.asset_id.in_(found)))
    session.execute(delete(SelectionAsset).where(SelectionAsset.id.in_(found)))
    session.flush()
    return {"deleted": len(found)}


EXPORT_COLUMNS = [
    ("competitor_sku", "竞品SKU"), ("title", "商品标题"), ("task_name", "来源任务"),
    ("category", "类目"), ("current_price_rub", "Ozon售价(RUB)"), ("follow_min_price_rub", "跟卖最低价(RUB)"),
    ("offer_id", "货源货号"), ("purchase_price_cny", "货源价(CNY)"), ("domestic_freight_cny", "国内运费(CNY)"),
    ("freight_cny", "跨境物流(CNY)"), ("last_mile_fee_cny", "尾程费(CNY)"), ("commission_fee_cny", "平台佣金(CNY)"),
    ("suggested_price_rub", "预设售价(RUB)"), ("cny_to_rub", "汇率"), ("profit_cny", "利润(CNY)"),
    ("profit_rate", "利润率"), ("verify_status", "核验状态"), ("inquiry_status", "询盘状态"),
    ("reply_status", "回盘状态"), ("listing_success_count", "上架成功数"), ("listing_total_count", "上架总数"),
]


def export_rows(session, ids=None, **filters):
    """导出当前筛选（或勾选）的数据行，供 CSV 下载。"""
    if ids:
        stmt = (select(SelectionAsset, SelectionSource)
                .outerjoin(SelectionSource, (SelectionSource.asset_id == SelectionAsset.id)
                           & (SelectionSource.source_key == SelectionAsset.selected_source_key))
                .where(SelectionAsset.id.in_(ids)))
        rows = [(asset_dict(asset, source), source_dict(source) if source else {})
                for asset, source in session.execute(stmt).all()]
    else:
        result = list_assets(session, page=1, page_size=5000, **filters)
        rows = [(item, item.get("selected_source") or {}) for item in result["list"]]
    return [{header: _export_value(asset, source, column) for column, header in EXPORT_COLUMNS}
            for asset, source in rows]


def _export_value(asset, source, column):
    if column == "offer_id":
        return source.get("offer_id", "")
    if column == "verify_status":
        return source.get("verify_status", "")
    value = asset.get(column)
    return "" if value is None else value


def get_inquiry_config(session):
    row = session.get(SelectionInquiryConfig, 1)
    if row is None:
        row = SelectionInquiryConfig(id=1, weekdays=[1, 2, 3, 4, 5], question="")
        session.add(row)
        session.flush()
    return {"enabled": bool(row.enabled), "weekdays": row.weekdays or [],
            "startTime": row.start_time, "endTime": row.end_time, "question": row.question,
            "batchSize": row.batch_size, "dailyLimit": row.daily_limit}


def save_inquiry_config(session, payload):
    row = session.get(SelectionInquiryConfig, 1)
    if row is None:
        row = SelectionInquiryConfig(id=1)
        session.add(row)
    row.enabled = 1 if payload.get("enabled") else 0
    row.weekdays = payload.get("weekdays") or []
    row.start_time = str(payload.get("startTime") or "08:00")
    row.end_time = str(payload.get("endTime") or "17:00")
    row.question = str(payload.get("question") or "")
    row.batch_size = int(payload.get("batchSize") or 5)
    row.daily_limit = int(payload.get("dailyLimit") or 200)
    session.flush()
    return get_inquiry_config(session)


DEFAULT_SAFETY_TIERS = [
    {"minPriceRatio": 0.9, "level": "safe"},
    {"minPriceRatio": 0.7, "level": "warn"},
    {"minPriceRatio": 0.5, "level": "risk"},
]
SAFETY_LABELS = {"safe": "安全", "warn": "留意", "risk": "存疑", "danger": "高风险", "unknown": "未知"}


def get_safety_config(session):
    row = session.get(SelectionSafetyConfig, 1)
    if row is None:
        row = SelectionSafetyConfig(id=1, tiers=DEFAULT_SAFETY_TIERS)
        session.add(row)
        session.flush()
    return {"tiers": row.tiers or DEFAULT_SAFETY_TIERS}


def save_safety_config(session, tiers):
    row = session.get(SelectionSafetyConfig, 1)
    if row is None:
        row = SelectionSafetyConfig(id=1)
        session.add(row)
    # 与 BCS 一致：保存时校验并归一（丢弃非法档位、按比例从高到低排序、空则回默认）。
    row.tiers = normalize_tiers(tiers)
    session.flush()
    return {"tiers": row.tiers}


def normalize_tiers(raw):
    """校验并归一安全度档位：非法条目丢弃，按比例从高到低排序。"""
    cleaned = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        try:
            ratio = float(item.get("minPriceRatio"))
        except (TypeError, ValueError):
            continue
        level = str(item.get("level") or "").strip()
        if ratio < 0 or level not in SAFETY_LABELS or level == "unknown":
            continue
        cleaned.append({"minPriceRatio": ratio, "level": level})
    if not cleaned:
        return [dict(tier) for tier in DEFAULT_SAFETY_TIERS]
    return sorted(cleaned, key=lambda tier: tier["minPriceRatio"], reverse=True)


def evaluate_safety(asset, tiers):
    """按 BCS 口径评估单条资产的安全度。

    参考价优先取跟卖最低价，其次商品现价；比率为预设售价 ÷ 参考价。
    档位从高到低匹配，命中第一档即为该等级；低于所有档为 danger。
    """
    sale = _decimal(asset.suggested_price_rub)
    reference = _decimal(asset.follow_min_price_rub)
    reference_source = "跟卖最低价"
    if reference is None or reference <= 0:
        reference = _decimal(asset.current_price_rub)
        reference_source = "商品现价"
    if sale is None or sale <= 0 or reference is None or reference <= 0:
        return {"level": "unknown", "label": SAFETY_LABELS["unknown"],
                "reason": "缺少预设售价或市场参考价，无法评估", "priceRatio": None, "reference": None}
    ratio = sale / reference
    level = "danger"
    for tier in tiers:
        if ratio >= _decimal(tier["minPriceRatio"]):
            level = tier["level"]
            break
    reason = f"预设售价为{reference_source}的 {ratio * 100:.0f}%（{float(sale):.0f}₽ / {float(reference):.0f}₽）"
    if level in ("risk", "danger"):
        reason += "，售价明显低于市场价，货源可能匹配错误"
    return {"level": level, "label": SAFETY_LABELS.get(level, level), "reason": reason,
            "priceRatio": round(float(ratio), 4), "reference": float(reference)}


def _decimal(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None
    return result if result.is_finite() else None


def inquiry_record_dict(row):
    def num(value):
        return scalar(value) if value is not None else None
    return {
        "offerId": row.offer_id, "inquiryStatus": row.inquiry_status, "failReason": row.fail_reason,
        "lengthMm": num(row.length_mm), "widthMm": num(row.width_mm), "heightMm": num(row.height_mm),
        "weight": num(row.weight), "sizeUnit": row.size_unit, "weightUnit": row.weight_unit,
        "taskId": row.task_id, "offerTitle": row.offer_title, "offerLink": row.offer_link,
        "offerImageUrl": row.offer_image_url, "offerPrice": num(row.offer_price),
        "merchantName": row.merchant_name, "memberId": row.member_id, "shopLink": row.shop_link,
        "inquiryRound": row.inquiry_round, "messages": row.messages or [], "summaries": row.summaries or [],
        "createdAt": _utc(row.created_at).isoformat() if row.created_at else None,
        "updatedAt": _utc(row.updated_at).isoformat() if row.updated_at else None,
    }


def list_inquiry_records(session, *, page=1, page_size=20, inquiry_status="", offer_id="", keyword=""):
    stmt = select(SelectionInquiryRecord)
    if inquiry_status:
        stmt = stmt.where(SelectionInquiryRecord.inquiry_status == inquiry_status)
    if offer_id:
        stmt = stmt.where(SelectionInquiryRecord.offer_id.icontains(offer_id, autoescape=True))
    if keyword:
        stmt = stmt.where(or_(SelectionInquiryRecord.offer_title.icontains(keyword, autoescape=True),
                              SelectionInquiryRecord.merchant_name.icontains(keyword, autoescape=True)))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = session.scalars(stmt.order_by(SelectionInquiryRecord.updated_at.desc(), SelectionInquiryRecord.offer_id)
                           .offset((page - 1) * page_size).limit(page_size)).all()
    return {"list": [inquiry_record_dict(row) for row in rows], "total": total,
            "page": page, "pageSize": page_size}


def inquiry_record_detail(session, offer_id):
    row = session.get(SelectionInquiryRecord, offer_id)
    return inquiry_record_dict(row) if row else None


def save_inquiry_dimensions(session, offer_id, *, length_mm, width_mm, height_mm, weight):
    """手改询盘尺寸重量：四个都有值时标记询盘成功，并同步到相关智选资产。"""
    row = session.get(SelectionInquiryRecord, offer_id)
    if row is None:
        raise LookupError("询盘记录不存在")
    values = {"length_mm": length_mm, "width_mm": width_mm, "height_mm": height_mm, "weight": weight}
    for field, value in values.items():
        if value is not None:
            setattr(row, field, value)
    if all(value is not None for value in values.values()):
        row.inquiry_status = "询盘成功"
        row.fail_reason = None
        row.size_unit = "mm"
        row.weight_unit = "g"
    session.flush()
    return inquiry_record_dict(row)


def delete_inquiry_records(session, offer_ids):
    if not offer_ids:
        return {"deleted": 0}
    result = session.execute(delete(SelectionInquiryRecord).where(SelectionInquiryRecord.offer_id.in_(offer_ids)))
    session.flush()
    return {"deleted": result.rowcount or 0}
