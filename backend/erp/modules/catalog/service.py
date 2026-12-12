"""商品池（catalog）数据服务：
- Product ORM <-> 旧前端 JSON 字段映射；
- 采集入库的去重、非破坏式合并、类目匹配；
- 收藏与选品规则。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..category import matcher as category_matcher
from ..category import service as category_service
from . import normalize
from .models import Product, ProductFavorite, SelectionRule

DB_TO_FRONTEND = {
    "old_price": "oldPrice", "price_range": "priceRange", "currency_code": "currencyCode",
    "original_url": "originalUrl", "product_id": "productId", "category_id": "categoryId",
    "publish_status": "publishStatus", "publish_task_id": "publishTaskId", "ozon_product_id": "ozonProductId",
    "ai_description": "aiDescription", "source_id": "sourceId", "source_name": "sourceName",
    "source_link": "sourceLink", "source_price": "sourcePrice", "description_category_id": "descriptionCategoryId",
    "type_id": "typeId", "category_match": "categoryMatch", "store_id": "storeId",
    "claimed_at": "claimedAt", "weight_value": "weightValue", "weight_unit": "weightUnit",
    "vat_rate": "vatRate", "merge_code": "mergeCode", "package_mode": "packageMode",
    "points_for_reviews": "pointsForReviews", "content_type": "contentType", "rich_content": "richContent",
    "content_evidence": "contentEvidence", "scanner_version": "scannerVersion",
    "variant_detail_coverage": "variantDetailCoverage", "cover_video_url": "coverVideoUrl",
    "detail_images": "detailImages", "video_list": "videoList", "sku_list": "skuList",
    "sku_attrs": "skuAttrs", "source_links": "sourceLinks", "created_at": "createdAt", "updated_at": "updatedAt",
    "grp": "group", "cleaned": "_cleaned",
}
FRONTEND_TO_DB = {value: key for key, value in DB_TO_FRONTEND.items()}

JSON_FIELDS = {
    "seller", "category_match", "dimensions", "content_evidence", "variant_detail_coverage",
    "images", "detail_images", "videos", "video_list", "sku_list", "variants", "skus",
    "attributes", "sku_attrs", "source_links", "barcodes", "extra",
}
KNOWN_COLUMNS = {column.name for column in Product.__table__.columns}

PRODUCT_DEFAULTS: dict[str, Any] = {
    "status": "unpublished", "publishStatus": None, "publishTaskId": None, "ozonProductId": None,
    "aiDescription": None, "title": "", "price": 0, "priceRange": "", "originalUrl": "",
    "platform": "ozon", "productId": "", "description": "", "category": "", "categoryId": "",
    "brand": "", "images": [], "detailImages": [], "skuList": [], "variants": [], "skus": [],
    "attributes": [], "seller": None, "weight": "", "group": "未分组", "store": "", "storeId": None,
    "assignee": "", "sourcePrice": None, "sourceId": "", "sourceLink": "", "sourceName": "",
    "note": "", "claimedAt": None, "skuAttrs": [], "descriptionCategoryId": None, "typeId": None,
    "categoryMatch": None, "weightValue": None, "weightUnit": "g", "dimensions": {}, "vatRate": "",
    "offerId": "", "barcodes": [], "videos": [], "videoList": [], "coverVideoUrl": "", "sourceLinks": [],
}

ALLOWED_UPDATE_FIELDS = {
    "title", "price", "priceRange", "oldPrice", "description", "brand", "barcode", "currencyCode", "currency", "vatRate", "mergeCode", "offerId", "model_id", "modelId", "publishMode", "publish_mode", "status", "publishStatus", "publishTaskId", "ozonProductId", "aiDescription", "originalUrl", "platform", "productId", "sourceId", "sourceName", "sourceLink", "sourcePrice", "seller", "sourceLinks", "category", "categoryPath", "categoryName", "categoryId", "sourceCategoryId", "descriptionCategoryId", "typeId", "categoryMatch", "images", "detailImages", "videos", "coverVideoUrl", "videoList", "skuList", "skuAttrs", "skus", "variants", "attributes", "barcodes", "weight", "weightValue", "weightUnit", "dimensions", "width", "height", "length", "packageMode", "pointsForReviews", "group", "store", "storeId", "assignee", "note", "claimedAt", "richContent", "contentType", "contentEvidence", "scannerVersion", "variantDetailCoverage", "_cleaned",
}
BATCH_FIELDS = {"status", "group", "store", "storeId", "assignee", "note"}


def _now() -> datetime:
    return datetime.now()


def _product_to_dict(row: Product) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for column in Product.__table__.columns:
        key = column.name
        value = getattr(row, key)
        data[DB_TO_FRONTEND.get(key, key)] = value
    data.update(row.extra or {})
    return data


def _set_product_fields(row: Product, data: dict[str, Any], *, include_unknown: bool = True) -> None:
    extras = dict(row.extra or {})
    for front_key, value in data.items():
        db_key = FRONTEND_TO_DB.get(front_key, front_key)
        if db_key in KNOWN_COLUMNS and db_key not in {"id", "created_at", "updated_at", "extra"}:
            setattr(row, db_key, value)
        elif include_unknown and front_key not in {"id", "createdAt", "updatedAt"}:
            extras[front_key] = value
    row.extra = extras


def _new_id() -> str:
    return f"id_{uuid.uuid4().hex[:10]}"


def create_product(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    payload = {**PRODUCT_DEFAULTS, **data}
    product_id = str(payload.pop("id", "") or _new_id())
    row = Product(id=product_id)
    _set_product_fields(row, payload)
    session.add(row)
    session.flush()
    return _product_to_dict(row)


def find_by_id(session: Session, product_id: str) -> dict[str, Any] | None:
    row = session.get(Product, str(product_id))
    return _product_to_dict(row) if row else None


def _row_by_id(session: Session, product_id: str) -> Product | None:
    return session.get(Product, str(product_id))


def find_by_original_url(session: Session, url: str) -> dict[str, Any] | None:
    if not url:
        return None
    base = url.split("?")[0].split("#")[0].rstrip("/")
    rows = session.scalars(select(Product).where(Product.original_url != "")).all()
    for row in rows:
        saved = row.original_url or ""
        if saved == url or saved.split("?")[0].split("#")[0].rstrip("/") == base:
            return _product_to_dict(row)
    return None


def find_by_sku(session: Session, sku: str) -> dict[str, Any] | None:
    if not sku:
        return None
    rows = session.scalars(select(Product).where((Product.sku == sku) | (Product.product_id == sku))).all()
    if rows:
        return _product_to_dict(rows[0])
    # JSON SKU rows are not safely portable between PG/SQLite for containment queries; bounded scan keeps semantics.
    for row in session.scalars(select(Product)).all():
        for entry in row.sku_list or []:
            if isinstance(entry, dict) and (entry.get("sku") == sku or entry.get("skuId") == sku):
                return _product_to_dict(row)
    return None


def list_products(session: Session, *, status: str = "", group: str = "", keyword: str = "", page: int = 1, page_size: int = 50) -> tuple[list[dict[str, Any]], int]:
    stmt = select(Product)
    if status:
        stmt = stmt.where(Product.status == status)
    if group:
        stmt = stmt.where(Product.grp == group)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            (Product.title.ilike(like)) | (Product.source_id.ilike(like)) | (Product.source_name.ilike(like)) |
            (Product.assignee.ilike(like)) | (Product.category.ilike(like)) | (Product.note.ilike(like))
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(stmt.order_by(Product.created_at.desc()).limit(page_size).offset((page - 1) * page_size)).all()
    return [_product_to_dict(row) for row in rows], total


def product_stats(session: Session) -> dict[str, int]:
    result = {"unpublished": 0, "scheduled": 0, "published": 0}
    for status, count in session.execute(select(Product.status, func.count()).group_by(Product.status)).all():
        result[status] = count
    return result


def _resolve_type(session: Session, type_id: Any, description_category_id: Any = None) -> dict[str, Any]:
    try:
        normalized_type = int(type_id)
    except (TypeError, ValueError):
        return {"matched": False, "reason": "Type ID 无效", "candidates": []}
    rows = category_service.find_type_candidates(session, normalized_type)
    if not rows:
        return {"matched": False, "reason": f"Type ID {normalized_type} 不在本地 Ozon 类目库中", "candidates": []}
    candidates = []
    for row in rows:
        desc_id = int(row.get("resolved_description_category_id") or 0)
        label = " / ".join(str(name).strip() for name in [row.get("root_category_name"), row.get("parent_category_name"), row.get("category_name")] if str(name or "").strip())
        candidates.append({"description_category_id": desc_id, "type_id": normalized_type, "label": label, "type_name": row.get("category_name") or ""})
    selected = None
    try:
        wanted = int(description_category_id) if description_category_id not in (None, "") else None
    except (TypeError, ValueError):
        wanted = None
    if wanted is not None:
        selected = next((item for item in candidates if item["description_category_id"] == wanted), None)
    if selected is None and len(candidates) == 1:
        selected = candidates[0]
    if selected:
        return {**selected, "matched": True, "confidence": "high", "_source": "type_id_database", "reason": f"通过 Type ID {normalized_type} 从本地 Ozon 类目库精确匹配", "candidates": candidates}
    return {"matched": False, "confidence": "medium", "_source": "type_id_ambiguous", "reason": f"Type ID {normalized_type} 对应多个类目，需要 descriptionCategoryId 消歧", "candidates": candidates}


def _accept_category_match(result: dict[str, Any], platform: str) -> bool:
    if not isinstance(result, dict) or not result.get("matched"):
        return False
    confidence = str(result.get("confidence") or "low").lower()
    if confidence == "high":
        return True
    return confidence == "medium" and not (str(platform or "").lower() == "ozon" and str(result.get("_source") or "keyword").lower() == "keyword")


def _match_category(session: Session, payload: dict[str, Any], source_category: str) -> None:
    if payload.get("platform") == "manual":
        payload.setdefault("categoryMatch", {"matched": False, "confidence": "low", "sourceCategory": source_category, "candidates": [], "reason": "手动创建商品，请在编辑页选择类目"})
        return
    raw_type_id = payload.get("typeId") or payload.get("type_id")
    raw_desc_id = payload.get("descriptionCategoryId")
    if raw_type_id:
        resolution = _resolve_type(session, raw_type_id, raw_desc_id)
        if resolution.get("matched"):
            payload["descriptionCategoryId"] = resolution["description_category_id"]
            payload["typeId"] = resolution["type_id"]
            payload["categoryMatch"] = {**resolution, "sourceCategory": source_category}
            return
        if resolution.get("candidates"):
            payload["categoryMatch"] = {**resolution, "sourceCategory": source_category}
            return
    if source_category:
        result = category_matcher.match_category(session, source_category, payload.get("platform", "ozon"), title=payload.get("title", ""), description=payload.get("description", ""))
        if _accept_category_match(result, payload.get("platform", "")):
            payload["descriptionCategoryId"] = result["description_category_id"]
            payload["typeId"] = result["type_id"]
            payload["categoryMatch"] = {"matched": True, "confidence": result.get("confidence", "medium"), "label": result.get("label", ""), "sourceCategory": source_category, "description_category_id": result["description_category_id"], "type_id": result["type_id"], "reason": result.get("reason", ""), "_source": result.get("_source", "keyword")}
        else:
            payload["categoryMatch"] = {"matched": False, "confidence": result.get("confidence", "low"), "sourceCategory": source_category, "candidates": result.get("candidates", []), "reason": result.get("reason", "")}
    else:
        payload.setdefault("categoryMatch", {"matched": False, "confidence": "low", "sourceCategory": "", "candidates": [], "reason": "缺少产品类目信息"})


def _source_links(payload: dict[str, Any]) -> None:
    if "originalUrl" not in payload:
        payload["originalUrl"] = payload.pop("sourceUrl", "") or payload.pop("url", "") or ""
    source_url = payload.pop("source_url", "") or ""
    source_remark = payload.pop("source_remark", "") or ""
    if source_url:
        if not isinstance(payload.get("sourceLinks"), list) or not payload["sourceLinks"]:
            payload["sourceLinks"] = [{"remark": source_remark or payload.get("sourceName", ""), "url": source_url}]
        payload["sourceLink"] = source_url
        if source_remark: payload["sourceName"] = source_remark
    elif (not isinstance(payload.get("sourceLinks"), list) or not payload["sourceLinks"]):
        fallback = payload.get("sourceLink") or payload.get("originalUrl") or ""
        if fallback: payload["sourceLinks"] = [{"remark": payload.get("sourceName") or "货源链接", "url": fallback}]


def _merge_existing(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    preserve = {"id", "createdAt", "status", "publishStatus", "publishTaskId", "ozonProductId"}
    user_fields = {"title", "description", "images", "detailImages", "weight", "length", "width", "height", "price", "oldPrice", "sourcePrice", "brand", "attributes", "skuAttrs", "skus", "videos", "coverVideoUrl", "sourceLinks"}
    refresh = {"skuList", "variants", "category", "categoryPath", "sourceLink", "sourceName", "descriptionCategoryId", "typeId", "currency", "currencyCode", "richContent", "contentType", "scannerVersion", "variantDetailCoverage", "mergeCode"}
    list_fields = {"images", "detailImages", "videos", "videoList", "attributes", "skuAttrs", "skus", "rows", "sourceLinks"}
    dimension_fields = {"weight", "weightValue", "weightUnit", "dimensions", "width", "height", "length"}
    is_selection_import = incoming.get("scanVersion") == "selection-asset"

    for key, value in incoming.items():
        if key in preserve: continue
        if key in list_fields:
            if key == "attributes":
                merged[key] = normalize.merge_attributes_with_rich_content(merged.get(key), value)
            elif key == "images" and is_selection_import and len(value or []) > len(merged.get(key) or []):
                merged[key] = value
                merged["detailImages"] = value[1:] if len(value or []) > 1 else []
            elif key == "sourceLinks" and is_selection_import and value:
                # 智选商品导入：优先使用最新的 1688 货源链接列表
                merged[key] = value
            else:
                merged[key] = normalize.merge_product_field(key, merged.get(key), value)
        elif key in refresh:
            if not normalize.is_empty_value(value): merged[key] = value
        elif key in user_fields:
            if is_selection_import and key in dimension_fields:
                # 重量/尺寸属于质检物流数据：导入采集箱时只补空值，不覆盖已有的
                # 人工或质检结果；dimensions 允许逐字段补齐，找不到的字段保持空。
                if key == "dimensions" and isinstance(value, dict):
                    current_dimensions = merged.get(key) if isinstance(merged.get(key), dict) else {}
                    merged[key] = {
                        **current_dimensions,
                        **{name: item for name, item in value.items()
                           if normalize.is_empty_value(current_dimensions.get(name)) and not normalize.is_empty_value(item)},
                    }
                elif normalize.is_empty_value(merged.get(key)) and not normalize.is_empty_value(value):
                    merged[key] = value
            elif is_selection_import and key in ("price", "oldPrice", "sourcePrice", "sourceId", "sourceName", "sourceLink", "description", "richContent", "videos", "coverVideoUrl", "videoList", "tags", "hashtags", "mergeCode"):
                if not normalize.is_empty_value(value): merged[key] = value
            elif normalize.is_empty_value(merged.get(key)) and not normalize.is_empty_value(value):
                merged[key] = value
        elif normalize.is_empty_value(merged.get(key)) and not normalize.is_empty_value(value):
            merged[key] = value
    if isinstance(merged.get("skus"), list) and merged["skus"]:
        merged["skuList"] = json.loads(json.dumps(merged["skus"], ensure_ascii=False)); merged["variants"] = json.loads(json.dumps(merged["skus"], ensure_ascii=False))
    return merged


def collect_product(session: Session, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    if not data: raise ValueError("请求体不能为空")
    payload = normalize.clean_marketplace_product(dict(data))
    if not payload.get("title"): raise ValueError("商品标题不能为空")
    source_category = normalize.normalize_source_category(payload)
    normalize.sync_rich_content_attribute(payload); normalize.classify_ozon_content(payload); normalize.normalize_publish_fields(payload)
    _source_links(payload)
    existing = find_by_original_url(session, payload.get("originalUrl", ""))
    if not existing:
        main_sku = payload.get("sku", "")
        if main_sku: existing = find_by_sku(session, main_sku)
    if not existing:
        first = next((x for x in (payload.get("skuList") or []) if isinstance(x, dict)), {})
        if first.get("sku") or first.get("skuId"): existing = find_by_sku(session, first.get("sku") or first.get("skuId"))
    if existing:
        merged = _merge_existing(existing, payload)
        normalize.sync_rich_content_attribute(merged); normalize.classify_ozon_content(merged); normalize.normalize_publish_fields(merged)
        updated = update_product(session, existing["id"], merged, restrict=False)
        return updated or merged, True
    payload.setdefault("originalUrl", ""); payload.setdefault("platform", "ozon"); payload.setdefault("images", []); payload.setdefault("detailImages", []); payload.setdefault("skuList", []); payload.setdefault("skuAttrs", []); payload.setdefault("variants", []); payload.setdefault("skus", []); payload.setdefault("attributes", []); payload.setdefault("category", ""); payload.setdefault("brand", ""); payload.setdefault("seller", None)
    _match_category(session, payload, source_category)
    normalize.normalize_publish_fields(payload)
    return create_product(session, payload), False


def update_product(session: Session, product_id: str, updates: dict[str, Any], *, restrict: bool = True) -> dict[str, Any] | None:
    row = _row_by_id(session, product_id)
    if not row: return None
    data = {k: v for k, v in updates.items() if not restrict or k in ALLOWED_UPDATE_FIELDS}
    if not data: return _product_to_dict(row)
    candidate = _product_to_dict(row); candidate.update(data)
    # Ozon 的普通描述与属性 11254（Rich Content）互斥：用户明确切回普通描述时
    # 必须先移除历史富内容，不能再被旧 attributes 反向恢复。
    explicit_plain = data.get("contentType") == "plain_description"
    explicit_empty_rich = "richContent" in data and not normalize.rich_content_to_json(data.get("richContent"))
    if explicit_plain or (explicit_empty_rich and str(data.get("description") or "").strip()):
        candidate["richContent"] = ""
        candidate["attributes"] = [attr for attr in (candidate.get("attributes") or []) if not normalize.is_rich_content_attr(attr)]
    normalize.sync_rich_content_attribute(candidate); normalize.classify_ozon_content(candidate); normalize.normalize_publish_fields(candidate)
    _set_product_fields(row, candidate)
    row.updated_at = _now(); session.flush()
    return _product_to_dict(row)


def delete_product(session: Session, product_id: str) -> bool:
    row = _row_by_id(session, product_id)
    if not row: return False
    session.delete(row); session.flush(); return True


def batch_update_products(session: Session, ids: list[str], updates: dict[str, Any]) -> int:
    allowed = {k: v for k, v in updates.items() if k in BATCH_FIELDS}
    count = 0
    for product_id in ids:
        if update_product(session, product_id, allowed): count += 1
    return count


def batch_delete_products(session: Session, ids: list[str]) -> int:
    count = 0
    for product_id in ids:
        if delete_product(session, product_id): count += 1
    return count

# ===== 收藏 =====
def favorite_dict(row: ProductFavorite) -> dict[str, Any]:
    return {"id": row.id, "sku": row.sku, "title": row.title, "coverImage": row.cover_image, "priceInfo": row.price_info or {}, "ruleIds": row.rule_ids or [], "autoFavorite": bool(row.auto_favorite), "createdAt": row.created_at, "updatedAt": row.updated_at}

def toggle_favorite(session: Session, sku: str, product_info: dict[str, Any], status: bool | None) -> dict[str, Any]:
    sku = str(sku or "").strip()
    if not sku: raise ValueError("sku 不能为空")
    row = session.scalar(select(ProductFavorite).where(ProductFavorite.sku == sku))
    if status is None: status = row is None
    if status:
        if row is None: row = ProductFavorite(sku=sku); session.add(row)
        row.title = str(product_info.get("title") or "").strip(); row.cover_image = str(product_info.get("coverImage") or "").strip()
        price_info = product_info.get("priceInfo", {}); row.price_info = price_info if isinstance(price_info, (dict, list)) else {}
        rule_ids = product_info.get("ruleIds", []); row.rule_ids = rule_ids if isinstance(rule_ids, list) else []
        row.auto_favorite = 1 if product_info.get("autoFavorite") else 0; row.updated_at = _now(); session.flush()
        return {"sku": sku, "favorited": True}
    if row: session.delete(row); session.flush()
    return {"sku": sku, "favorited": False}

def favorite_skus(session: Session) -> list[str]: return list(session.scalars(select(ProductFavorite.sku).order_by(ProductFavorite.created_at.desc())))
def list_favorites(session: Session, keyword: str = "", auto_favorite: str = "", page: int = 1, page_size: int = 10) -> tuple[list[dict[str, Any]], int]:
    stmt = select(ProductFavorite)
    if keyword:
        like=f"%{keyword}%"; stmt=stmt.where((ProductFavorite.sku.ilike(like)) | (ProductFavorite.title.ilike(like)))
    if auto_favorite in ("0", "1"): stmt=stmt.where(ProductFavorite.auto_favorite == int(auto_favorite))
    total=int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows=session.scalars(stmt.order_by(ProductFavorite.created_at.desc()).limit(page_size).offset((page-1)*page_size)).all()
    return [favorite_dict(r) for r in rows], total

def delete_favorite(session: Session, sku: str) -> bool:
    row=session.scalar(select(ProductFavorite).where(ProductFavorite.sku==sku))
    if not row: return False
    session.delete(row); session.flush(); return True

# ===== 选品规则 =====
def rule_dict(row: SelectionRule) -> dict[str, Any]:
    return {"id":row.id,"name":row.name,"label":row.label,"priority":row.priority,"cardColor":row.card_color,"isAutoFavorite":bool(row.is_auto_favorite),"isOpen":bool(row.is_open),"conditions":row.conditions or [],"createdAt":row.created_at,"updatedAt":row.updated_at}
def list_rules(session: Session, keyword: str="", is_open: str="", auto_favorite: str="") -> list[dict[str, Any]]:
    stmt=select(SelectionRule)
    if keyword:
        like=f"%{keyword}%"; stmt=stmt.where((SelectionRule.name.ilike(like)) | (SelectionRule.label.ilike(like)))
    if is_open in ("0","1"): stmt=stmt.where(SelectionRule.is_open==int(is_open))
    if auto_favorite in ("0","1"): stmt=stmt.where(SelectionRule.is_auto_favorite==int(auto_favorite))
    return [rule_dict(x) for x in session.scalars(stmt.order_by(SelectionRule.priority.desc(),SelectionRule.id.asc())).all()]
def create_rule(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    name=str(data.get("name") or "").strip()
    if not name: raise ValueError("规则名称不能为空")
    if session.scalar(select(SelectionRule).where(SelectionRule.name==name)): raise ValueError(f"规则名称 {name} 已存在")
    conditions=data.get("conditions",[])
    if not isinstance(conditions,(list,dict)): raise ValueError("conditions 必须为数组或对象")
    row=SelectionRule(name=name,label=str(data.get("label") or "").strip() or name,priority=int(data.get("priority") or 0),card_color=str(data.get("cardColor") or "").strip(),is_auto_favorite=1 if data.get("isAutoFavorite") else 0,is_open=1 if data.get("isOpen") else 0,conditions=conditions)
    session.add(row);session.flush();return rule_dict(row)
def update_rule(session: Session, rule_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    row=session.get(SelectionRule,rule_id)
    if not row:return None
    if "name" in data and str(data["name"] or "").strip() and str(data["name"]).strip()!=row.name:
        name=str(data["name"]).strip()
        if session.scalar(select(SelectionRule).where(SelectionRule.name==name,SelectionRule.id!=rule_id)): raise ValueError(f"规则名称 {name} 已存在")
        row.name=name
    maps={"label":"label","priority":"priority","cardColor":"card_color","isAutoFavorite":"is_auto_favorite","isOpen":"is_open","conditions":"conditions"}
    for front,db in maps.items():
        if front not in data:continue
        value=data[front]
        if front=="conditions" and not isinstance(value,(list,dict)):raise ValueError("conditions 必须为数组或对象")
        if front in {"isAutoFavorite","isOpen"}:value=1 if value else 0
        if front=="priority":value=int(value)
        setattr(row,db,value)
    row.updated_at=_now();session.flush();return rule_dict(row)
def delete_rule(session: Session, rule_id: int) -> bool:
    row=session.get(SelectionRule,rule_id)
    if not row:return False
    session.delete(row);session.flush();return True
def toggle_rule(session: Session, rule_id: int, is_open: bool | None) -> dict[str, Any] | None:
    row=session.get(SelectionRule,rule_id)
    if not row:return None
    row.is_open=(1 if is_open else 0) if is_open is not None else (0 if row.is_open else 1);row.updated_at=_now();session.flush();return rule_dict(row)
