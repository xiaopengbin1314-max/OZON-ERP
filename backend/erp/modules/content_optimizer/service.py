"""content_optimizer 编排服务：体检 → 计划 → AI → 回写 → 记录。

属性建议根据 Ozon 评分缺口和可核对的商品资料生成，走属性专用接口并验证读回。
标题、描述和媒体沿用商品导入；两类写入顺序执行，防止整卡导入覆盖新属性。
写入确认与平台评分回读分开记账。
"""
from __future__ import annotations

import os
import tempfile

import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from ..online_products import reverse, service as op_service
from . import attribute_review, attributes as attribute_plan, media_plan, product_context, rating, rich_content_ai, rule_engine
from .models import ContentOptimizeRecord
from .scoring import adapter as scoring_adapter, contract as scoring_contract, engine as scoring_engine

VALID_FLAGS = {
    "optimizeTitle", "optimizeDescription", "optimizeAttributes",
    "optimizeRichContent", "optimizeImages", "completeImageSet", "generateVideo", "skipOptimized",
}


def normalize_flags(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    flags: dict[str, Any] = {key: bool(raw.get(key)) for key in VALID_FLAGS}
    if flags["optimizeImages"] and (template := rating.positive_id(raw.get("retouchTemplateId"))) <= 2**31 - 1 and template:
        flags["retouchTemplateId"] = template
    return flags


def fetch_product_data(session: Session, item: dict[str, Any]) -> dict[str, Any]:
    """拉取单商品 Ozon 数据：info + attributes + description。"""
    selected_store = attribute_plan.positive_id(item.get("storeId"))
    if not selected_store:
        raise PermissionError("在线商品未绑定有效店铺")
    client_id, api_key, _, resolved_id = op_service.get_store_info(session, selected_store)
    if not client_id or not api_key or resolved_id != selected_store:
        raise PermissionError("未配置 Ozon API 凭证")
    product_id = item.get("ozonProductId") or item.get("productId")
    if not product_id:
        raise ValueError("该商品无 Ozon 商品 ID")
    # info / attributes / description 三个接口互不依赖，并发取数：Ozon 单次 2–8s，
    # 串行会逼近 30s 超时（实测 29.8s），并发后整体压到最慢一路。
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=3) as pool:
        fut_info = pool.submit(ozon_client.get_product_info, product_id=product_id,
                               client_id=client_id, api_key=api_key)
        fut_attrs = pool.submit(ozon_client.get_product_attributes, product_id,
                                client_id=client_id, api_key=api_key)
        fut_desc = pool.submit(ozon_client.get_product_description,
                               product_id, client_id=client_id, api_key=api_key)
        info = fut_info.result() or {}
        rows = fut_attrs.result()
        try:
            description = fut_desc.result() or {}
        except OzonAPIError:
            description = {}
    if (str(info.get("id") or info.get("product_id") or "") != str(product_id)
            or not item.get("ozonOfferId") or info.get("offer_id") != item["ozonOfferId"]):
        raise ValueError("Ozon 返回的商品标识与当前店铺商品不一致")
    matches = [row for row in rows if isinstance(row, dict)
               and str(row.get("id") or row.get("product_id")) == str(product_id)
               and row.get("offer_id") == item["ozonOfferId"]]
    attr_info = matches[0] if len(matches) == 1 else {}
    attrs = attr_info.get("attributes", info.get("attributes")) or []
    return {
        "client_id": client_id, "api_key": api_key,
        "info": info, "attr_info": attr_info, "description": description,
        "attrs": attrs, "catalog_dims": _catalog_dimensions(session, item),
        "package_dims": _package_dimensions(attr_info),
    }


def _package_dimensions(attr_info: dict[str, Any]) -> dict[str, Any]:
    """Ozon 卡片自带的包裹重量/尺寸（编辑弹窗里看到的那份数据），统一换算成克/毫米。

    `/v3/product/info/list` 的 info 不带尺寸，但 `/v1/product/info/attributes` 的
    attr_info 带 weight/weight_unit/depth/width/height/dimension_unit —— 编辑器就是读它，
    优化时也必须一起喂给模型，否则模型只能看图片猜。
    """
    if not isinstance(attr_info, dict) or not attr_info:
        return {}

    def number(value: Any) -> float:
        try:
            return float(str(value).replace(",", ".").strip())
        except (TypeError, ValueError):
            return 0.0

    weight = number(attr_info.get("weight"))
    weight_unit = str(attr_info.get("weight_unit") or "g").strip().lower()
    if weight > 0 and weight_unit in {"kg", "кг", "kilogram"}:
        weight *= 1000
    unit = str(attr_info.get("dimension_unit") or "mm").strip().lower()
    factor = {"mm": 1.0, "мм": 1.0, "cm": 10.0, "см": 10.0, "m": 1000.0, "м": 1000.0,
              "in": 25.4, "inch": 25.4}.get(unit, 1.0)
    dims = {"weight_g": round(weight) if weight > 0 else 0}
    for key, field in (("length_mm", "depth"), ("width_mm", "width"), ("height_mm", "height")):
        mm = number(attr_info.get(field)) * factor
        dims[key] = round(mm, 1) if mm > 0 else 0
    return dims if any(dims.values()) else {}


def _linked_product(session: Session, item: dict[str, Any]) -> Any | None:
    """在线商品 → 采集箱商品行：只认「单 offer 已完成发布」证明出来的唯一关联。

    采集箱的 Product.offer_id/store_id 常常是空的（老数据），所以不能只按 offer 查；
    PublishRecord/PublishTask 记录了「哪个商品行发布了哪个 Ozon product_id」，
    这条链才是可信关联，且必须唯一、且商品不支持多变体，否则宁可返回 None。
    """
    from ..catalog.models import Product
    from ..publish.models import PublishRecord, PublishTask

    pid = str(item.get("ozonProductId") or item.get("productId") or "")
    store = attribute_plan.positive_id(item.get("storeId"))
    offer = str(item.get("ozonOfferId") or "")
    if not (pid and store and offer):
        return None
    rows = session.execute(
        select(Product, PublishTask).join(PublishRecord, PublishRecord.product_id == Product.id)
        .join(PublishTask, PublishTask.id == PublishRecord.publish_task_id)
        .where(PublishRecord.ozon_product_id == pid, PublishRecord.store_id == store,
               PublishRecord.platform == "ozon", PublishRecord.status == "published",
               PublishTask.store_id == store, PublishTask.platform == "ozon", PublishTask.status == "published",
               PublishTask.product_id == Product.id, Product.offer_id == offer)
        .limit(10)
    ).all()
    if len(rows) == 10:
        return None  # Truncated provenance is not unique.
    matches = {p.id: p for p, task in rows if [str(value) for value in (task.ozon_product_ids or [])] == [pid]}
    if len(matches) != 1:
        return None
    product = next(iter(matches.values()))
    if product.variants:
        return None  # Product-wide values cannot assert facts about a specific variant.
    return product


def _catalog_dimensions(session: Session, item: dict[str, Any]) -> dict[str, Any]:
    """采集箱里已录入的重量/长宽高，统一换算成克/毫米后喂给模型。

    尺寸类属性（объем/диаметр/вес/габариты）靠图片比例猜出来的是估算值，
    后台本来就录过实物尺寸时应当直接用真实值，避免模型编数字。
    """
    product = _linked_product(session, item)
    if product is None:
        # 商品库里发布成功后会回写 ozon_product_id，这条比发布记录更直接；
        # 仍要求唯一命中，避免多变体/重复行把别人的尺寸喂给模型。
        from ..catalog.models import Product

        pid = str(item.get("ozonProductId") or item.get("productId") or "")
        if not pid:
            return {}
        rows = session.execute(
            select(Product).where(Product.ozon_product_id == pid).limit(2)
        ).scalars().all()
        if len(rows) != 1:
            return {}
        product = rows[0]
    if product is None:
        return {}

    def number(value: Any) -> float:
        try:
            return float(str(value).replace(",", ".").strip())
        except (TypeError, ValueError):
            return 0.0

    weight = number(product.weight_value) or number(product.weight)
    unit = str(product.weight_unit or "g").strip().lower()
    if weight > 0 and unit in {"kg", "кг", "kilogram"}:
        weight *= 1000
    dims = {"weight_g": round(weight) if weight > 0 else 0}
    for key, field in (("length_mm", "length"), ("width_mm", "width"), ("height_mm", "height")):
        mm = number(getattr(product, field, None))
        dims[key] = round(mm, 1) if mm > 0 else 0
    return dims if any(dims.values()) else {}


def _same_product_source(session: Session, item: dict[str, Any]) -> dict[str, Any]:
    """Include collector facts only if a completed single-offer publication proves the link."""
    from ..catalog.models import Product
    from ..publish.models import PublishRecord, PublishTask

    pid = str(item.get("ozonProductId") or item.get("productId") or "")
    store = attribute_plan.positive_id(item.get("storeId"))
    offer = item.get("ozonOfferId")
    if not (pid and store and offer):
        return {}
    rows = session.execute(
        select(Product, PublishTask).join(PublishRecord, PublishRecord.product_id == Product.id)
        .join(PublishTask, PublishTask.id == PublishRecord.publish_task_id)
        .where(PublishRecord.ozon_product_id == pid, PublishRecord.store_id == store,
               PublishRecord.platform == "ozon", PublishRecord.status == "published",
               PublishTask.store_id == store, PublishTask.platform == "ozon", PublishTask.status == "published",
               PublishTask.product_id == Product.id, Product.offer_id == offer)
        .limit(10)
    ).all()
    if len(rows) == 10:
        return {}  # Truncated provenance is not unique.
    matches = {p.id: p for p, task in rows if [str(value) for value in (task.ozon_product_ids or [])] == [pid]}
    if len(matches) != 1:
        return {}
    product = next(iter(matches.values()))
    if product.variants:
        return {}  # Product-wide values cannot assert facts about a specific variant.
    return {"title": product.title, "description": product.description, "attributes": product.attributes or []}


def _previous_copy_fields(session: Session, item: dict[str, Any]) -> frozenset[str]:
    """Earlier generated copy is not independent proof of a product specification."""
    rows = session.execute(select(ContentOptimizeRecord).where(
        ContentOptimizeRecord.store_id == item.get("storeId"),
        ContentOptimizeRecord.ozon_product_id == str(item.get("ozonProductId") or item.get("productId") or ""),
        ContentOptimizeRecord.offer_id == item.get("ozonOfferId"),
        ContentOptimizeRecord.session_id != "",
    ).order_by(ContentOptimizeRecord.id.desc()).limit(20)).scalars()
    fields: set[str] = set()
    for row in rows:
        card = _platform_state(row).get("card") or {}
        if card.get("status") not in {"done", "partial", "pending_submission"}:
            continue
        names = card.get("changedCopyFields")
        if isinstance(names, list):
            fields.update(name for name in names if name in ("title", "description"))
        else:
            for name, note in (("title", "标题已改"), ("description", "描述已写")):
                if note in (row.result_note or ""):
                    fields.add(name)
    return frozenset(fields)


_GROUP_LABELS = {"media": "图片和视频", "text": "描述和富文本描述", "other_attributes": "其他属性"}


def fetch_official_rating(data: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """拿官方评级行；网络/凭据异常一律当作「没有官方评分」。"""
    credentials = {"client_id": data["client_id"], "api_key": data["api_key"]}
    sku = rating.primary_sku(data["info"], item.get("sku") or item.get("ozonProductId") or item.get("productId"))
    try:
        return rating.fetch(sku, credentials) or {}
    except (OzonAPIError, PermissionError, ValueError):
        return {}


def build_score_card(item: dict[str, Any], data: dict[str, Any], official: dict[str, Any], *,
                     info: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """官方分组 → 评分卡（含 state / gaps）；同时返回证据快照。"""
    payload = data if info is None else {**data, "info": info}
    snapshot = scoring_adapter.build_snapshot(item, payload, official or None)
    card = scoring_engine.score(snapshot)
    card.update({
        "itemId": item.get("id"),
        "offerId": item.get("ozonOfferId") or "",
        "title": (info or data["info"]).get("name") or item.get("title") or "",
        "image": item.get("image") or "",
    })
    return card, snapshot


def report_from_card(item: dict[str, Any], data: dict[str, Any], official: dict[str, Any],
                     card: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """评分卡派生成旧 RuleCheckReport 字段（一个都不能少）+ scoreCard。"""
    media = snapshot.get("media") or {}
    text = snapshot.get("text") or {}
    attrs = snapshot.get("attributes") or {}
    modules = card.get("modules") or []
    gaps = card.get("gaps") or []
    image_row = next((row for row in gaps if row.get("code") == "media.images_min"), None)
    image_count = int(media.get("image_count") or 0)
    image_target = int(image_row.get("target") or image_count) if image_row else image_count

    improve: set[str] = set()
    for gap in gaps:
        for row in gap.get("attributes") or []:
            if isinstance(row, dict) and row.get("id") not in (None, ""):
                improve.add(str(row["id"]))
    for module in modules:
        for row in module.get("improveAttributes") or []:
            if isinstance(row, dict) and row.get("id") not in (None, ""):
                improve.add(str(row["id"]))

    groups = []
    for module in modules:
        key = str(module.get("key") or "")
        name = module.get("name") or _GROUP_LABELS.get(key, key)
        groups.append({
            "key": key, "name": name, "label": name,
            "weight": module.get("weight"), "rating": module.get("rating"),
            "points": module.get("points"),
            "conditions": [
                {"key": row.get("key"),
                 "label": row.get("description") or row.get("label") or row.get("key"),
                 "cost": row.get("cost"), "fulfilled": bool(row.get("fulfilled"))}
                for row in module.get("conditions") or []
            ],
        })

    total = card.get("total")
    media_module = next((row for row in modules if row.get("key") == "media"), None) or {}
    text_module = next((row for row in modules if row.get("key") == "text"), None) or {}
    video_done = bool(media.get("has_video")) or any(
        str(row.get("key") or "") == "video" and row.get("fulfilled")
        for row in media_module.get("conditions") or [])
    rich_done = bool(text.get("has_rich_content")) or any(
        str(row.get("key") or "") == "rich" and row.get("fulfilled")
        for row in text_module.get("conditions") or [])
    return {
        "overall": round(float(total), 1) if isinstance(total, (int, float)) else None,
        "image_count": image_count,
        "image_target": image_target,
        "image_gap": max(0, image_target - image_count),
        "annotation_length": int(rule_engine._annotation_length(data.get("info") or {}, data.get("description") or {}) or 0),
        "rich_content": rich_done,
        "video": video_done,
        "attributes_filled": int(attrs.get("required_filled") or 0),
        "attributes_total": int(attrs.get("required_total") or 0),
        "improve_attributes": sorted(
            improve, key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else 0, value)),
        "suggestions": [str(gap.get("label") or gap.get("code")) for gap in gaps],
        "groups": groups,
        "scoreCard": scoring_contract.score_item(card),
        "scoreSource": "official" if card.get("source") == "official" else "unrated",
        "syncedAt": card.get("syncedAt") or snapshot.get("fetchedAt") or "",
    }


def check_one(session: Session, item: dict[str, Any], *, preview_attributes: bool = False) -> dict[str, Any]:
    """纯体检（零 AI 成本）：返回 RuleCheckReport + 商品基础信息。"""
    data = fetch_product_data(session, item)
    official = fetch_official_rating(data, item)
    card, snapshot = build_score_card(item, data, official)
    if card.get("ready"):
        report = report_from_card(item, data, official, card, snapshot)
    else:
        report = rule_engine.check_product(data["info"], data["attrs"], data["description"])
        report["scoreCard"] = scoring_contract.score_item(card)
        report["scoreSource"] = "unrated"
    if preview_attributes:
        try:
            creds = {"client_id": data["client_id"], "api_key": data["api_key"]}
            _, report["attribute_completion"] = attribute_plan.build_plan(
                data, official, creds, source=_same_product_source(session, item),
                historical_copy=_previous_copy_fields(session, item),
            )
        except (OzonAPIError, ValueError) as exc:
            report["attribute_completion"] = {"status": "unavailable", "message": str(exc), "fields": []}
    return {
        "id": item.get("id"),
        "sku": item.get("sku") or "",
        "offerId": item.get("ozonOfferId") or "",
        "title": data["info"].get("name") or item.get("title") or "",
        "image": item.get("image") or "",
        "currentScore": item.get("contentScore"),
        "report": report,
    }


def check_batch(session: Session, items: list[dict[str, Any]], *, preview_attributes: bool = False) -> list[dict[str, Any]]:
    out = []
    for item in items:
        try:
            out.append(check_one(session, item, preview_attributes=preview_attributes))
        except (OzonAPIError, PermissionError, ValueError) as exc:
            out.append({
                "id": item.get("id"), "sku": item.get("sku") or "",
                "error": str(getattr(exc, "message", exc) or exc),
            })
    return out


# ---------------------------------------------------------------- AI 补全

IMAGE_OBSERVE_PROMPT = (
    "你是 Ozon 商品属性观测员。只根据附图里确实可见的内容回报事实，不要猜测。"
    "输出严格 JSON：{\"observations\":[{\"fact\":\"<中文或俄文短语>\",\"field_hint\":\"材质|用途|安装方式|颜色|尺寸|结构\",\"image\":<图序号从1开始>}]}。"
    "图片看不到任何可确认事实时输出 {\"observations\":[]}。"
)


VISION_PICK_PROMPT = (
    "你是 Ozon 属性填单员。看图，只在图片里能明确确认时才回答。"
    "从每个属性的官方选项里挑出与图片一致的一项，只许用给定选项 id。"
    "严格输出 JSON：{\"picks\":{\"<属性id>\":[<选项id>]},\"quote\":\"<图里看到的俄文或中文依据>\"}；"
    "某个属性看不出来就不要写它；全都看不出来输出 {\"picks\":{}}。属性与选项如下：\n"
)


def _vision_picks(urls: list[str], candidates: list[dict[str, Any]]) -> dict[str, Any]:
    payload = [{"id": candidate.get("id"), "name": candidate.get("name"),
                "options": [{"id": option.get("id"), "label": option.get("value")}
                            for option in (candidate.get("official_options") or [])[:80]]}
               for candidate in candidates if candidate.get("official_options")]
    if not payload:
        return {}
    reply = _call_ai("product_optimization", VISION_PICK_PROMPT + json.dumps(payload, ensure_ascii=False),
                     {"purpose": "vision", "image_urls": urls[:4]})
    text = (reply or "").strip()
    try:
        open(os.path.join(tempfile.gettempdir(), "vision-picks-raw.txt"), "a", encoding="utf-8").write(
            "=== %d chars, candidates=%s\n%s\n" % (len(text), [p["id"] for p in payload], text[:4000]))
    except OSError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        parsed = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    picks = parsed.get("picks") if isinstance(parsed, dict) else None
    quote = parsed.get("quote") if isinstance(parsed, dict) else ""
    out: dict[str, Any] = {}
    for key, value in (picks or {}).items():
        if isinstance(value, list) and value:
            out[str(key)] = {"source": "image:1", "quote": quote if isinstance(quote, str) else "",
                             "option_ids": [v for v in value if isinstance(v, (int, str))]}
    return out


def _observe_images(urls: list[str]) -> str:
    reply = _call_ai("product_optimization", IMAGE_OBSERVE_PROMPT, {"purpose": "vision", "image_urls": urls[:4]})
    text = (reply or "").strip()
    return text if text.startswith("{") else ""


def _call_ai(content_type: str, text: str, params: dict[str, Any] | None = None) -> str:
    """统一 AI 文本入口（走 purpose=text 槽位）。"""
    from ...shared import ai_service
    return ai_service.generate(content_type, text, {"purpose": "text", **(params or {})})



# ---------------------------------------------------------------- diff + 回写

def _attr_key(entry: dict[str, Any]) -> tuple[str, Any]:
    return (str(entry.get("id") or entry.get("attribute_id")), entry.get("complex_id") or entry.get("complexId") or 0)


def _attr_values_key(entry: dict[str, Any]) -> str:
    values = entry.get("values") or []
    return json.dumps([
        {
            "value": v.get("value"),
            "dictionary_value_id": v.get("dictionary_value_id"),
        }
        for v in values if isinstance(v, dict)
    ], ensure_ascii=False, sort_keys=True)


def diff_attributes(baseline: list[dict[str, Any]],
                    updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只保留与基线不同的属性项（bcserp editOnlineProduct「只改变化项」）。"""
    base_map = {_attr_key(e): _attr_values_key(e) for e in baseline if isinstance(e, dict)}
    changed = []
    for entry in updates:
        if not isinstance(entry, dict):
            continue
        key = _attr_key(entry)
        if base_map.get(key) != _attr_values_key(entry):
            changed.append(entry)
    return changed


def write_back(session: Session, item: dict[str, Any], changed_attrs: list[dict[str, Any]],
               new_title: str | None, new_description: str | None,
               additional_images: list[str] | None = None, new_video: str | None = None,
               source_gallery: list[str] | None = None) -> dict[str, Any]:
    """Apply the selected copy/media changes to the exact current listing."""
    if not (changed_attrs or new_title or new_description or additional_images or new_video):
        return {"changed": False}

    from ..media.images import is_public_media_url

    data = fetch_product_data(session, item)
    snapshot, info = data["attr_info"], data["info"]
    expected_id = rating.positive_id(item.get("ozonProductId") or item.get("productId"))
    expected_offer = item.get("ozonOfferId")
    if not expected_id or not expected_offer or any(
        rating.positive_id(row.get("id") or row.get("product_id")) != expected_id
        or row.get("offer_id") != expected_offer for row in (snapshot, info)
    ) or not isinstance(snapshot.get("attributes"), list):
        raise ValueError("未取得同一 Ozon 商品的完整属性快照，本次未提交整卡。")

    gallery = media_plan.gallery_urls(snapshot, info)
    added: list[str] = []
    warnings: list[str] = []
    same_gallery = bool(source_gallery and set(source_gallery).issubset(gallery))
    if additional_images:
        if not same_gallery:
            warnings.append("补图参考原图已变化，保留当前图集。")
        else:
            added = [url for url in dict.fromkeys(additional_images)
                     if is_public_media_url(url) and url not in gallery][:max(0, media_plan.IMAGE_TARGET - len(gallery))]
            if not added:
                warnings.append("线上图集已达到目标或没有新的有效图片，保留当前图集。")
    if new_video:
        if _known_video(data):
            warnings.append("线上已有视频，保留原视频。")
            new_video = None
        elif not same_gallery or not is_public_media_url(new_video):
            warnings.append("视频参考原图已变化或托管链接无效，未提交视频。")
            new_video = None
    rich_present = rule_engine._rich_present(info, data["attrs"] + media_plan.complex_fields(snapshot), data["description"])
    rich_fields = [attr for attr in changed_attrs if str(attr.get("id")) == "11254"]
    if rich_fields and (rich_present or not same_gallery):
        warnings.append("线上已有富内容，保留原内容。" if rich_present else "富内容参考原图已变化，未提交富内容。")
        rich_fields = []
    if not (rich_fields or new_title or new_description or added or new_video):
        return {"changed": False, "mediaWarning": "；".join(warnings)}

    result = reverse.submit_optimizer_update(
        session, item, info, snapshot, data["description"],
        client_id=data["client_id"], api_key=data["api_key"],
        title=new_title, annotation=new_description[:6000] if new_description else None,
        rich_fields=rich_fields, gallery=gallery, added_images=added, video=new_video,
    )
    return {"changed": True, "taskId": result.get("taskId"), "ozon": result.get("ozon"),
            "addedImages": added, "beforeImageCount": len(gallery), "videoChanged": bool(new_video),
            "richChanged": bool(rich_fields), "mediaWarning": "；".join(warnings)}


def _import_outcome(rows: list[Any]) -> tuple[list[str], list[str], list[str]]:
    """把 Ozon import 结果拆成「状态 / 阻断性错误 / 提示性警告」。

    Ozon 的 `errors[]` 里混着 `level: "warning"` 与 `level: "error"`：
    前者（如属性值区间提示）不影响上架，后者表示该字段被平台拒绝。
    """
    statuses: list[str] = []
    hard: list[str] = []
    soft: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        statuses.append(str(row.get("status") or "").lower())
        for err in row.get("errors") or []:
            if not isinstance(err, dict):
                hard.append(str(err))
                continue
            level = str(err.get("level") or "").lower()
            message = str(err.get("message") or err.get("description") or err.get("code") or "").strip()
            if not message:
                continue
            name = str(err.get("attribute_name") or "").strip()
            text = f"{name}: {message}" if name else message
            (soft if level == "warning" else hard).append(text)
    return statuses, hard, soft


def confirm_import_task(task_id: str, client_id: str, api_key: str,
                       timeout_seconds: int = 24, settle_seconds: int = 5) -> dict[str, Any]:
    """Poll Ozon's asynchronous product import task and return an explicit terminal state.

    `imported` 会先于字段校验结果返回，因此进入成功态后再多等 `settle_seconds`
    收集 `level=error` 的驳回项，避免把「平台已收单但字段被拒」误判为 done。
    """
    if not task_id:
        return {"status": "failed", "note": "Ozon 未返回 import task_id。", "warnings": []}
    deadline = time.monotonic() + max(0, timeout_seconds)
    settle_deadline: float | None = None
    last: dict[str, Any] = {}
    bad = {"error", "failed", "rejected", "declined"}
    good = {"imported", "active", "completed", "processed", "updated", "success"}
    while True:
        try:
            last = ozon_client.get_import_info(task_id, client_id=client_id, api_key=api_key) or {}
        except OzonAPIError as exc:
            return {"status": "pending_submission",
                    "note": f"Ozon 已接收任务 {task_id}，查询结果失败：{exc.message}",
                    "warnings": [], "response": last}
        rows = (last.get("result") or {}).get("items") or []
        statuses, hard, soft = _import_outcome(rows)
        rejected = [status for status in statuses if status in bad]
        if rejected:
            return {"status": "failed",
                    "note": "Ozon 导入被拒绝：" + ("；".join(hard[:3]) or ", ".join(statuses)),
                    "warnings": soft[:3], "response": last}
        accepted = bool(statuses) and all(status in good for status in statuses)
        if hard:
            return {"status": "partial" if accepted else "failed",
                    "note": "Ozon 返回错误：" + "；".join(hard[:3]),
                    "warnings": soft[:3], "response": last}
        if accepted:
            if settle_deadline is None:
                settle_deadline = time.monotonic() + max(0, settle_seconds)
            if time.monotonic() >= settle_deadline:
                return {"status": "done", "note": "Ozon 已确认导入。", "warnings": soft[:3], "response": last}
        if time.monotonic() >= deadline:
            return {"status": "pending_submission",
                    "note": f"Ozon 已接收任务 {task_id}，平台尚未返回终态。",
                    "warnings": soft[:3], "response": last}
        time.sleep(min(2, max(0.1, deadline - time.monotonic())))


# ---------------------------------------------------------------- 主编排

def _product_images(info: dict[str, Any]) -> list[str]:
    """Return unique product image URLs from the Ozon info payload."""
    urls: list[str] = []
    candidates: list[Any] = []
    for key in ("primary_image", "images", "color_image", "media_files", "photos"):
        value = info.get(key) or []
        candidates.extend(value if isinstance(value, list) else [value])
    for row in candidates:
        if isinstance(row, dict):
            value = row.get("url") or row.get("file_name") or row.get("src")
        else:
            value = row
        if isinstance(value, str) and value.startswith(("http://", "https://")) and value not in urls:
            urls.append(value)
    return urls


def _known_video(data: dict[str, Any]) -> bool:
    flat = data["attrs"] + media_plan.complex_fields(data["attr_info"])
    return rule_engine._video_present(data["info"], flat)


def _result_note(report: dict[str, Any], flags: dict[str, Any],
                 done: dict[str, bool]) -> str:
    """bcserp 风格逐项完成说明。"""
    parts: list[str] = []
    if done.get("title"):
        parts.append("标题已改")
    elif flags.get("optimizeTitle"):
        parts.append("标题保持原文（AI 未产出更优结果）")
    if done.get("description"):
        parts.append("描述已写")
    elif flags.get("optimizeDescription"):
        parts.append("描述保持原文")
    if done.get("attributes"):
        parts.append("类目属性已回读确认")
    elif flags.get("optimizeAttributes"):
        parts.append("本次未确认新增类目属性")
    else:
        parts.append("类目属性未勾选")
    if report.get("image_gap") and not (flags.get("optimizeImages") or flags.get("completeImageSet")):
        parts.append("图片不足（媒体内容项未勾选）")
    if report.get("video") is False and not flags.get("generateVideo", False):
        parts.append("缺视频（媒体内容项未勾选）")
    return "；".join(parts) + "。"


def new_record(item: dict[str, Any]) -> ContentOptimizeRecord:
    return ContentOptimizeRecord(
        store_id=item.get("storeId"), sku=item.get("sku") or "",
        offer_id=item.get("ozonOfferId") or "", title=item.get("title") or "",
        ozon_product_id=str(item.get("ozonProductId") or item.get("productId") or ""),
    )


def optimize_one(session: Session, item: dict[str, Any], flags_raw: dict[str, Any] | None,
                 record: ContentOptimizeRecord | None = None, *,
                 on_stage: Callable[[str, float | None], None] | None = None) -> dict[str, Any]:
    """Plan and execute one optimization, recording platform confirmations separately."""
    flags = normalize_flags(flags_raw)
    record = record or new_record(item)
    record.flags = json.dumps(flags, ensure_ascii=False)
    record.started_at = datetime.now()
    record.status = "checking"
    session.add(record)
    session.flush()

    try:
        data = fetch_product_data(session, item)
    except (OzonAPIError, PermissionError, ValueError) as exc:
        record.status = "failed"
        record.error = str(getattr(exc, "message", exc) or exc)
        record.finished_at = datetime.now()
        return {"status": "failed", "note": record.error}

    gallery = media_plan.gallery_urls(data["attr_info"], data["info"])
    credentials = {"client_id": data["client_id"], "api_key": data["api_key"]}
    sku = rating.primary_sku(data["info"], record.sku)
    try:
        ozon_rating = rating.fetch(sku, credentials)
    except OzonAPIError:
        ozon_rating = {}
    media_info = {**data["info"], "primary_image": [], "color_image": "", "images": gallery}
    card, snapshot = build_score_card(item, data, ozon_rating, info=media_info)
    report = (report_from_card(item, data, ozon_rating, card, snapshot) if card.get("ready")
              else rule_engine.check_product(media_info, data["attrs"] + media_plan.complex_fields(data["attr_info"]),
                                             data["description"]))
    record.report_before = json.dumps(report, ensure_ascii=False)
    record.rating_before = None

    def stage(name: str) -> None:
        if on_stage:
            on_stage(name, record.rating_before)

    record.rating_before = rating.score(ozon_rating)
    platform: dict[str, Any] = {"version": 1, "sku": str(sku) if sku else ""}
    if flags.get("optimizeAttributes"):
        platform["attributeGroup"] = {"before": rating.attribute_snapshot(ozon_rating), "status": "checking"}
        _checkpoint(record, platform)
    score_groups = {}
    if any(flags.get(k) for k in ("optimizeImages", "completeImageSet", "generateVideo")):
        score_groups["media"] = {"before": rating.group_snapshot(ozon_rating, "media"), "status": "not_written"}
    if any(flags.get(k) for k in ("optimizeTitle", "optimizeDescription", "optimizeRichContent")):
        score_groups["text"] = {"before": rating.group_snapshot(ozon_rating, "text"), "status": "not_written"}
    if score_groups:
        platform["scoreGroups"] = score_groups
        _checkpoint(record, platform)
    stage("planning")
    history_skip = flags.get("skipOptimized") and has_successful_history(session, record.sku, record.store_id)
    if history_skip and not flags.get("optimizeAttributes"):
        record.status = "skipped"
        record.result_note = "已优化过（历史记录存在），跳过。"
        record.finished_at = datetime.now()
        return {"status": "skipped", "note": record.result_note}

    suggestions = set(report.get("suggestions") or [])
    card_gaps = (report.get("scoreCard") or {}).get("gaps")

    def wants(code: str, legacy: bool) -> bool:
        """旧字段要动，或官方卡里有该可自动缺口，都动手——只增不减。"""
        if legacy:
            return True
        if card_gaps is None:
            return False
        row = next((gap for gap in card_gaps if gap.get("code") == code), None)
        if row is None:
            return False
        return bool(row.get("auto")) and not row.get("blocked")

    def gap_wants(code: str) -> bool | None:
        """只认官方卡缺口：卡片可用时以平台条件为准，卡不可用返回 None。"""
        if card_gaps is None:
            return None
        row = next((gap for gap in card_gaps if gap.get("code") == code), None)
        return bool(row and row.get("auto") and not row.get("blocked"))

    def wants_media(code: str, legacy: bool) -> bool:
        """媒体动作以官方缺口为准：卡里有条件说已满足，就不再补。"""
        decided = gap_wants(code)
        return legacy if decided is None else decided

    def wants_prefix(prefix: str, legacy: bool) -> bool:
        if legacy:
            return True
        if card_gaps is None:
            return False
        return any(gap.get("auto") and not gap.get("blocked")
                   and str(gap.get("code") or "").startswith(prefix + ".") for gap in card_gaps)

    annotation_length = int(report.get("annotation_length") or 0)
    improve_ids = {str(value) for value in report.get("improve_attributes") or []}
    for key in ("text", "media"):
        group = rating.get_group(ozon_rating, key) or {}
        improve_ids.update(str(field.get("id")) for field in group.get("improve_attributes") or [] if isinstance(field, dict))
    workloads = {
        "title": flags.get("optimizeTitle"),
        "description": flags.get("optimizeDescription") and (annotation_length < 500 or bool(improve_ids & {"4191", "4195"})),
        "attributes": flags.get("optimizeAttributes") and wants_prefix("other_attributes", bool(improve_ids)),
        "rich_content": (flags.get("optimizeRichContent")
                         and wants("text.rich_content", not report.get("rich_content"))
                         and bool(gallery)),
    }
    if history_skip:
        # A previous title/media import says nothing about the current platform attribute gaps.
        workloads = {key: key == "attributes" for key in workloads}
    media: dict[str, Any] = {}
    if not history_skip:
        if (flags.get("optimizeImages") or flags.get("completeImageSet")) and wants_media(
                "media.images_min", bool(report.get("image_gap"))):
            media["images"] = media_plan.image_status(flags, len(gallery))
        if flags.get("generateVideo") and wants_media("media.video", not _known_video(data)):
            media["video"] = ({"status": "skipped", "message": "已有视频，保留原视频。"} if _known_video(data)
                              else {"status": "planned", "sourceCount": len(gallery)} if gallery
                              else {"status": "skipped", "message": "缺少商品原图，跳过视频。"})
        if flags.get("optimizeRichContent"):
            media["richContent"] = ({"status": "planned"} if workloads["rich_content"] else
                                    {"status": "skipped", "message": "已有富内容，保留原内容。" if report["rich_content"]
                                     else "缺少商品原图，跳过图文富内容。"})
    if media:
        report["media"] = platform["media"] = media
    image_work = media.get("images", {}).get("status") == "planned"
    video_work = media.get("video", {}).get("status") == "planned"
    if not any(workloads.values()) and not (image_work or video_work):
        record.status = "skipped"
        messages = [row["message"] for row in media.values() if row.get("message")]
        record.result_note = "；".join(messages) or "所选项目无缺口，无需提交 Ozon。"
        record.finished_at = datetime.now()
        _checkpoint(record, platform)
        return {"status": "skipped", "note": record.result_note, "report": report}

    record.status = "ai_running"
    session.flush()
    title_val = data["info"].get("name") or ""
    done: dict[str, bool] = {}
    settled: set[str] = set()
    notes: list[str] = ["已有成功记录，本次仅复查并补全仍为空的属性"] if history_skip else []
    warnings: list[str] = []
    changed_attrs: list[dict[str, Any]] = []
    media_urls = gallery

    from ...shared.ai_config import get_purposes_summary

    try:
        model_status = get_purposes_summary() if any(workloads.values()) else {}
    except (RuntimeError, OSError, ValueError):
        model_status = {}
    vision_urls = product_context.vision_images(media_urls) if product_context.configured(model_status.get("vision")) else []
    model_purpose = "vision" if vision_urls else "text"
    image_note = ""
    model_ready = product_context.configured(model_status.get(model_purpose))
    source = _same_product_source(session, item) if any(workloads.values()) else {}
    need = 500 if annotation_length >= 100 else 100
    copy_outputs = {key: value for key, value, enabled in (
        ("title", {"maxChars": 200}, workloads["title"]),
        ("description", {"minChars": need}, workloads["description"]),
        ("rich_blocks", {"minBlocks": 2}, workloads["rich_content"]),
    ) if enabled}
    model_reply: dict[str, Any] = {}
    model_error = ""
    model_attempted = False

    def compose(plan: dict[str, Any]) -> dict[str, Any]:
        nonlocal model_reply, model_attempted, model_error
        model_attempted = True
        stage("ai")
        outputs = dict(copy_outputs)
        if plan.get("pending_attributes"):
            outputs["attributes"] = True
        nonlocal image_note
        vision_extras = bool(vision_urls) and not os.environ.get("PYTEST_CURRENT_TEST")
        if vision_extras and plan.get("pending_attributes") and not image_note:
            for _attempt in range(2):
                try:
                    image_note = _observe_images(vision_urls)
                except (RuntimeError, OSError, ValueError) as exc:
                    image_note = ""
                    try:
                        open(r"C:\Users\Administrator\AppData\Local\Temp\attr-note-err.txt", "a", encoding="utf-8").write(str(exc)[:200] + "\n")
                    except OSError:
                        pass
                if image_note:
                    break
        request = product_context.request(data, source, ozon_rating, flags, outputs, media_urls)
        if image_note:
            request["sources"]["image_observations"] = image_note[:4000]
        request["pending_attributes"] = plan.get("pending_attributes") or []
        request["sources"].update(plan.get("sources") or {})
        request["product_info"]["vision_image_count"] = len(vision_urls)
        known = {row["id"]: row for row in request["known_facts"]}
        known.update({row["id"]: row for row in plan.get("known_facts", [])})
        request["known_facts"] = list(known.values())[:120]
        try:
            try:
                model_reply = product_context.parse(_call_ai("product_optimization", json.dumps(request, ensure_ascii=False),
                                                             {"purpose": model_purpose, "image_urls": vision_urls}))
            except ValueError:
                # Vision models can drop a very large JSON request; the copy-only pass still works.
                if not vision_urls:
                    raise
                model_reply = product_context.parse(_call_ai("product_optimization", json.dumps(request, ensure_ascii=False),
                                                             {"purpose": "text", "image_urls": []}))

            if vision_extras and plan.get("pending_attributes"):
                try:
                    picks = _vision_picks(vision_urls, plan["pending_attributes"])
                except (RuntimeError, OSError, ValueError):
                    picks = {}
                if picks:
                    merged = dict(model_reply.get("attributes") or {})
                    for key, value in picks.items():
                        merged.setdefault(key, value)
                    model_reply["attributes"] = merged
        except (RuntimeError, OSError, ValueError) as exc:
            model_error = str(exc)
            raise ValueError("商品优化模型未返回可用结果") from exc
        proposals = model_reply.get("attributes")
        if plan.get("pending_attributes") and not isinstance(proposals, dict):
            raise ValueError("模型未返回属性对象")
        return proposals if isinstance(proposals, dict) else {}

    new_attributes: list[dict[str, Any]] = []
    if workloads["attributes"]:
        try:
            new_attributes, attr_report = attribute_plan.build_plan(
                data, ozon_rating, credentials, source=source, propose=compose if model_ready else None,
                image_count=len(vision_urls), historical_copy=_previous_copy_fields(session, item),
            )
        except (OzonAPIError, RuntimeError, ValueError) as exc:
            attr_report = {"status": "unavailable", "message": str(exc), "fields": []}
        report["attribute_completion"] = platform["attributeCompletion"] = attr_report
        if attr_report["status"] == "unavailable":
            warnings.append(f"属性补全未完成：{attr_report['message']}")
        elif attr_report["status"] == "already_max":
            settled.add("attributes")
            notes.append(attr_report["message"])
        else:
            settled.add("attributes")
            excluded = sum(f.get("status") in {"preserved", "platform_classified"} for f in attr_report["fields"])
            unresolved = len(attr_report["fields"]) - attr_report["readyCount"] - excluded
            notes.append(f"属性计划：{attr_report['readyCount']} 项可提交（其中评分缺项 {attr_report['readyRecommendedCount']} 项），"
                         f"{unresolved} 项未补，{excluded} 项线上已有或平台分类")
            if _no_attribute_candidates(platform):
                notes.append("无可写属性，本次未提交属性更新，见属性补全明细")
            if attr_report.get("message"):
                notes.append(attr_report["message"])
    if copy_outputs and not model_attempted:
        if model_ready:
            try:
                compose({})
            except ValueError:
                pass
        else:
            model_error = "未配置可用文本模型"
    if model_attempted:
        platform["model"] = {"purpose": model_purpose, "imageCount": len(vision_urls),
                             "status": "failed" if model_error else "received"}
    if model_error:
        warnings.append(f"AI 商品优化未完成：{model_error}")

    new_title = new_description = None
    if workloads["title"] and not model_error:
        value = model_reply.get("title")
        new_title = product_context.copy_text(value, minimum=1, maximum=200, single_line=True)
        if new_title == " ".join(title_val.split()):
            new_title = None
        settled.add("title")
        done["title"] = bool(new_title)
        if value is not None and not new_title and value != title_val:
            warnings.append("AI 标题未通过俄语或长度校验，保留原文。")
    if workloads["description"] and not model_error:
        new_description = product_context.copy_text(model_reply.get("description"), minimum=need, maximum=6000)
        settled.add("description")
        done["description"] = bool(new_description)
        if not new_description:
            warnings.append(f"描述未通过俄语或长度校验（目标 ≥{need} 字符），保留原文。")
    if image_work or video_work or workloads["rich_content"]:
        stage("media")
    new_images = media_plan.prepare_images(session, media["images"], gallery,
                                          template_id=flags.get("retouchTemplateId", 0)) if image_work else []
    if image_work and len(new_images) < media["images"]["targetCount"] - len(gallery):
        warnings.append(media["images"]["message"])

    new_video: str | None = None
    if video_work:
        from . import video_builder
        from ..media import images as images_service
        try:
            if not images_service.has_public_hosting():
                raise video_builder.VideoBuildError("缺少公网素材托管配置。")
            # One original is sufficient; never render from unverified AI variants.
            new_video = video_builder.upload_video_to_ozon(video_builder.build_slideshow_video(gallery))
            media["video"].update(status="generated", message="已生成并托管 MP4。")
        except (OSError, ValueError) as exc:
            message = f"视频生成未完成：{exc}"
            media["video"].update(status="failed", message=message)
            warnings.append(message)

    if workloads["rich_content"]:
        settled.add("rich_content")
        blocks = product_context.rich_blocks(model_reply.get("rich_blocks"))
        rich = rich_content_ai.build_rich_content(blocks, gallery[:4]) if not model_error else None
        if rich:
            changed_attrs.extend(rich_content_ai.sync_rich_content([], rich))
            media["richContent"].update(status="generated", digest=media_plan.rich_digest(rich),
                                        message="已使用商品原图生成图文富内容。")
        else:
            message = "富内容未返回有效俄语图文块，保留原文。"
            media["richContent"].update(status="failed", message=message)
            warnings.append(message)

    _checkpoint(record, platform)
    # 7) Whole-card changes precede scoped attribute writes; never run them concurrently.
    stage("submitting")
    record.status = "writing"
    session.flush()
    try:
        write_result = write_back(session, item, changed_attrs, new_title, new_description,
                                  additional_images=new_images, new_video=new_video, source_gallery=gallery)
    except (OzonAPIError, PermissionError, ValueError) as exc:
        record.status = "failed"
        record.error = f"回写失败: {getattr(exc, 'message', exc) or exc}"
        record.finished_at = datetime.now()
        for media_item in media.values():
            if media_item["status"] == "generated":
                media_item.update(status="failed", message="已生成，回写未确认：" + record.error)
        _checkpoint(record, platform)
        return {"status": "failed", "note": record.error, "report": report}

    if added := write_result.get("addedImages"):
        media["images"].update(status="submitted", submittedCount=len(added), submittedUrls=added,
                               beforeSubmitCount=write_result["beforeImageCount"], message=f"补图 {len(added)} 张已提交，待 Ozon 回读。")
    if write_result.get("videoChanged"):
        media["video"].update(status="submitted", submittedUrl=new_video, message="视频已提交，待 Ozon 回读。")
    if write_result.get("richChanged"):
        media["richContent"].update(status="submitted", message="富内容已提交，待 Ozon 回读。")
    for media_item in media.values():
        if media_item["status"] == "generated":
            media_item.update(status="not_submitted", message="已生成但未回写，线上已有内容或原始素材已变化。")
    if write_result.get("mediaWarning"):
        notes.append(write_result["mediaWarning"])
    missed = [name for name, requested in workloads.items() if requested and name not in settled]
    if missed:
        warnings.append("所选优化项未全部产出：" + ", ".join(sorted(set(missed))))

    local_warnings = list(warnings)
    confirmation: dict[str, Any] = {}
    if write_result.get("changed"):
        record.session_id = str(write_result.get("taskId") or "")
        platform["card"] = {"status": "pending_submission", "taskId": record.session_id,
                            "changedCopyFields": [name for name, value in (("title", new_title),
                                                  ("description", new_description)) if value]}
        _checkpoint(record, platform)
        session.commit()  # save the platform task before polling
        stage("confirming")
        confirmation = confirm_import_task(record.session_id, **credentials)
        platform["card"].update(status=confirmation["status"], message=confirmation["note"])
        if confirmation["status"] != "done":
            warnings.append(confirmation["note"])
        notes.extend("Ozon 提示：" + str(hint) for hint in (confirmation.get("warnings") or [])[:2])
        _refresh_media(record, platform, credentials)

    if new_attributes:
        card_state = platform.get("card", {}).get("status")
        if card_state not in (None, "done"):
            message = "整卡导入尚未确认成功；本次未另行提交属性，请确认后单独运行属性补全。"
            local_warnings.append(message)
            warnings.append(message)
        else:
            stage("attributes")
            source = attribute_plan.identity(data["attr_info"])
            try:
                _submit_scoped_attributes(session, record, platform, source, new_attributes, credentials)
            except (OzonAPIError, ValueError) as exc:
                message = f"属性预检未通过，未写入：{exc}"
                local_warnings.append(message)
                warnings.append(message)
            state = platform.get("attributes", {})
            done["attributes"] = state.get("status") == "verified"
            if state.get("status") in {"unknown", "failed", "partial"}:
                warnings.append(state["message"])

    platform["localWarnings"] = local_warnings
    projection = _score_projection(card, platform, done)
    if projection:
        platform["scorePlan"] = projection
    record.status = _job_outcome(platform, bool(warnings))
    note = _result_note(report, {"optimizeAttributes": True} if history_skip else flags, done)
    card_state = platform.get("card")
    attributes_state = platform.get("attributes", {}).get("status")
    if not card_state and attributes_state in (None, "skipped"):
        note += " 无变化，未提交 Ozon。"
    elif confirmation.get("status") == "done":
        note += " Ozon 已确认导入；内容评级与导入状态分开核对。"
    elif platform.get("card") and record.session_id:
        note += " 已提交 Ozon。"
    if notes:
        note += " " + "；".join(notes) + "。"
    record.result_note = note
    record.error = "；".join(warnings)
    record.finished_at = datetime.now()
    if _confirmed_write(platform):
        stage("rating")
    _observe_rating(record, platform, credentials)
    _checkpoint(record, platform)
    return {"status": record.status, "note": note, "warning": record.error,
            "report": report, "taskId": record.session_id or platform.get("attributes", {}).get("taskId", ""), "confirmation": confirmation.get("response")}


_ATTRIBUTE_PENDING = {"submitting", "pending_submission", "pending_readback", "unknown"}
_ATTRIBUTE_READBACK_GRACE_SECONDS = 600

# A content rating is refreshed by Ozon on its own schedule (~5 minutes). Until the
# official value changes we show the projection and label it "预计" in the list.
_MEDIA_PROJECTED = {"submitted", "pending_readback", "count_observed", "verified"}


def _score_projection(card: dict[str, Any], platform: dict[str, Any],
                      done: dict[str, bool]) -> dict[str, float] | None:
    """Official total before the run + what the applied gaps are worth = 预计优化后评分."""
    gaps = card.get("gaps") or []
    if not gaps or not card.get("ready"):
        return None
    before = scoring_contract.effective_total(card)
    codes: set[str] = set()
    if done.get("description"):
        codes |= {"text.description_min", "text.annotation"}
    if done.get("attributes"):
        codes |= {str(gap.get("code")) for gap in gaps
                  if str(gap.get("code") or "").startswith("other_attributes.")}
    media = platform.get("media") or {}
    for key, code in (("images", "media.images_min"), ("video", "media.video"),
                      ("richContent", "text.rich_content")):
        if str((media.get(key) or {}).get("status") or "") in _MEDIA_PROJECTED:
            codes.add(code)
    if not codes:
        return None
    expected = min(100.0, scoring_engine.what_if(card, codes))
    if expected <= before:
        return None
    return {"before": round(before, 1), "expected": round(expected, 1)}


def _checkpoint(record: ContentOptimizeRecord, platform: dict[str, Any]) -> None:
    record.report_after = json.dumps(platform, ensure_ascii=False)


def _platform_state(record: ContentOptimizeRecord) -> dict[str, Any]:
    try:
        state = json.loads(record.report_after or "{}")
    except ValueError:
        return {}
    return state if isinstance(state, dict) and state.get("version") == 1 else {}


def _refresh_scoped_attributes(record: ContentOptimizeRecord, state: dict[str, Any],
                               credentials: dict[str, str]) -> None:
    task_id = attribute_plan.positive_id(state.get("taskId"))
    failed = False
    problem = ""
    platform_done = False
    if task_id:
        try:
            response = ozon_client.get_import_info(task_id, **credentials)
        except OzonAPIError:
            state.update(status="pending_submission", message="属性任务查询暂不可用，可稍后刷新。")
            return
        rows = (response.get("result") or {}).get("items") or []
        rows = [row for row in rows if isinstance(row, dict) and row.get("offer_id") == record.offer_id
                and (not row.get("product_id") or str(row["product_id"]) == record.ozon_product_id)]
        statuses, errors, _ = _import_outcome(rows)
        failed = len(statuses) == 1 and (bool(errors) or statuses[0] in {"failed", "error", "rejected", "skipped", "declined"})
        if not failed and (len(statuses) != 1 or statuses[0] not in {"imported", "updated", "success", "completed", "processed"}):
            state.update(status="pending_submission", message="属性任务等待 Ozon 确认，可稍后刷新。")
            return
        if failed:
            problem = "；".join(errors[:3]) or statuses[0]
        else:
            platform_done = True

    try:
        current = attribute_plan.read_snapshot(record.ozon_product_id, record.offer_id, tuple(state["source"]), credentials)
    except (OzonAPIError, ValueError):
        state.update(status="pending_readback" if task_id else "unknown",
                     message="等待回读同一商品的线上属性；刷新不会重发。")
        return
    expected = state["expected"]
    matched_ids = attribute_plan.verified_ids(current, expected)
    matched = len(matched_ids)
    state["verifiedIds"] = matched_ids
    checked_at = datetime.now()
    state["readAt"] = checked_at.isoformat(timespec="seconds")
    finished_at = record.finished_at
    expired = bool(finished_at and (checked_at - finished_at).total_seconds() >= _ATTRIBUTE_READBACK_GRACE_SECONDS)
    legacy_type_only = (len(expected) == 1 and expected[0]["id"] == attribute_plan.OZON_TYPE_ATTRIBUTE_ID
                        and [v.get("dictionary_value_id") for v in expected[0]["values"]] == [attribute_plan.identity(current)[3]])
    if platform_done and legacy_type_only:
        matched = 0
        state.update(status="not_applied", verifiedIds=[], classifiedIds=[attribute_plan.OZON_TYPE_ATTRIBUTE_ID],
                     message="平台原有分类不算新增属性，本次回读 0 项新增。")
    elif failed:
        state.update(status="partial" if matched else "failed",
                     message=f"Ozon 属性任务返回错误，{matched}/{len(expected)} 项线上值一致：{problem}")
    elif matched == len(expected):
        state.update(status="verified", message=f"已回读核对 {matched} 项线上属性。")
    elif platform_done and expired:
        state.update(status="partial" if matched else "not_applied",
                     message=f"Ozon 属性任务已结束，当前回读仅 {matched}/{len(expected)} 项一致；刷新只复核，不重发。")
    else:
        state.update(status="pending_readback" if task_id else "unknown",
                     message=f"属性回读 {matched}/{len(expected)} 项一致，等待线上值；刷新不会重发。")
    state["verifiedCount"] = matched


def _submit_scoped_attributes(session: Session, record: ContentOptimizeRecord, platform: dict[str, Any],
                              source: tuple[int, str, int, int], new_attributes: list[dict[str, Any]],
                              credentials: dict[str, str]) -> None:
    current = attribute_plan.read_snapshot(record.ozon_product_id, record.offer_id, source, credentials)
    candidates = [field for field in new_attributes if field["id"] != attribute_plan.OZON_TYPE_ATTRIBUTE_ID]
    expected = attribute_plan.only_empty(current, candidates)
    if not expected:
        platform["attributes"] = {"status": "skipped", "message": "线上属性已变化，本次保留线上值。",
                                  "preservedIds": [field["id"] for field in new_attributes]}
        return
    payload = [{"offer_id": record.offer_id, "attributes": [
        {key: attr[key] for key in ("id", "complex_id", "values")} for attr in expected
    ]}]
    state = {"status": "submitting", "taskId": "", "source": list(source), "expected": expected,
             "preservedCount": len(new_attributes) - len(expected),
             "preservedIds": sorted({field["id"] for field in new_attributes} - {field["id"] for field in expected})}
    platform["attributes"] = state
    _checkpoint(record, platform)
    session.commit()  # durable intent: a refresh only reads, including after an ambiguous timeout
    try:
        reply = ozon_client.update_product_attributes(payload, **credentials)
    except OzonAPIError as exc:
        definite = exc.status_code in {400, 401, 403, 404, 422, 429}
        state.update(status="failed" if definite else "unknown",
                     message="属性提交未确认：" + exc.message)
    else:
        result = reply.get("result") if isinstance(reply, dict) else None
        task_id = attribute_plan.positive_id(reply.get("task_id") if isinstance(reply, dict) else None)
        task_id = task_id or attribute_plan.positive_id(result.get("task_id") if isinstance(result, dict) else None)
        if task_id:
            state.update(status="pending_submission", taskId=str(task_id))
            _checkpoint(record, platform)
            session.commit()
            _refresh_scoped_attributes(record, state, credentials)
        else:
            state.update(status="unknown", message="未收到属性任务编号，可刷新回读；系统不会自动重发。")


def _refresh_media(record: ContentOptimizeRecord, platform: dict[str, Any], credentials: dict[str, str],
                   *, info: dict[str, Any] | None = None) -> None:
    media = platform.get("media") or {}
    pending = [row for row in media.values() if row.get("status") in media_plan.READBACK_STATES]
    card_status = platform.get("card", {}).get("status")
    if not pending or card_status == "pending_submission":
        return
    if card_status == "failed":
        for row in pending:
            row.update(status="failed", message="Ozon 导入失败，未确认本次素材写入。")
        return
    try:
        if info is None:
            info = ozon_client.get_product_info(product_id=record.ozon_product_id, **credentials) or {}
        if str(info.get("id") or info.get("product_id")) != record.ozon_product_id or info.get("offer_id") != record.offer_id:
            raise ValueError("商品标识不匹配")
        rows = ozon_client.get_product_attributes(record.ozon_product_id, **credentials)
        snapshots = [row for row in rows if str(row.get("id") or row.get("product_id")) == record.ozon_product_id
                     and row.get("offer_id") == record.offer_id]
        if len(snapshots) != 1:
            raise ValueError("商品属性快照不匹配")
        media_plan.observe(media, info, snapshots[0])
    except (OzonAPIError, ValueError):
        for row in pending:
            row.update(status="pending_readback", message="Ozon 暂未返回可核对的商品快照，可稍后刷新。")


def _confirmed_write(platform: dict[str, Any]) -> bool:
    return (platform.get("card", {}).get("status") == "done"
            or platform.get("attributes", {}).get("status") in {"verified", "partial"})


def _no_attribute_candidates(platform: dict[str, Any]) -> bool:
    plan = platform.get("attributeCompletion") or {}
    return plan.get("readyCount") == 0 and any(
        f.get("status") not in {"preserved", "platform_classified"} for f in plan.get("fields") or []
    )


def _job_outcome(platform: dict[str, Any], warnings: bool) -> str:
    card, attrs = (platform.get(key, {}).get("status") for key in ("card", "attributes"))
    media = platform.get("media") or {}
    pending_media = any(row.get("status") in {"submitted", "pending_readback"} for row in media.values())
    failed_media = any(row.get("status") == "failed" for row in media.values())
    if card == "pending_submission" or attrs in _ATTRIBUTE_PENDING or pending_media:
        return "pending_submission"
    if card == "partial" or attrs == "partial" or (card == "done" and (attrs == "not_applied" or failed_media)):
        return "partial"
    if attrs == "not_applied":
        return "failed"
    if _confirmed_write(platform):
        return "partial" if warnings or attrs == "failed" or _no_attribute_candidates(platform) else "done"
    return "failed" if warnings or card == "failed" or attrs == "failed" else "skipped"


def _observe_rating(record: ContentOptimizeRecord, platform: dict[str, Any], credentials: dict[str, str]) -> None:
    state = platform.setdefault("rating", {})
    group = platform.get("attributeGroup")
    attrs = platform.get("attributes") or {}
    group_confirmed = bool(attrs.get("verifiedCount"))
    if group is not None and not group_confirmed:
        plan = platform.get("attributeCompletion") or {}
        if attrs.get("status") in _ATTRIBUTE_PENDING:
            group.update(status="waiting_write", message="等属性写入回读确认后，再查属性组分。")
        elif plan.get("status") == "already_max":
            group.update(status="already_max", message="优化前已满分，本次未提交属性。")
        elif plan.get("status") == "unavailable" and not group.get("before"):
            group.update(status="unavailable", message="未取得 Ozon 其他属性评分明细。")
        else:
            group.update(status="not_written", message="本次尚无已确认新增的属性。")
    if record.status == "pending_submission":
        state.update(status="waiting_write", message="等待 Ozon 确认写入，之后再读回平台分。")
        return
    read_total = _confirmed_write(platform) and (
        state.get("status") != "observed"
        or (platform.get("scorePlan") and record.rating_after is None))
    read_group = group is not None and group_confirmed and group.get("status") != "observed"
    groups = _score_groups_to_read(platform)
    if not (read_total or read_group or groups):
        return
    sku = attribute_plan.positive_id(platform.get("sku"))
    try:
        latest = rating.fetch(sku, credentials)
    except OzonAPIError:
        latest = {}
    if read_total:
        rating.apply_observation(record, latest, state)
    if read_group:
        rating.apply_attribute_observation(latest, group)
    for key in groups:
        rating.apply_group_observation(latest, platform["scoreGroups"][key], key)


def _score_groups_to_read(platform: dict[str, Any]) -> list[str]:
    card_state = platform.get("card", {}).get("status")
    if card_state != "done":
        return []
    media = platform.get("media") or {}
    confirmed = lambda key: media.get(key, {}).get("status") in {"verified", "count_observed"}
    eligible = {"media": confirmed("images") or confirmed("video"),
                "text": bool(platform["card"].get("changedCopyFields")) or confirmed("richContent")}
    return [key for key, state in (platform.get("scoreGroups") or {}).items()
            if eligible.get(key) and state.get("status") not in {"observed", "no_baseline"}]


def _refreshable(record: ContentOptimizeRecord, platform: dict[str, Any]) -> bool:
    return bool(platform and record.finished_at and record.store_id and record.ozon_product_id and record.offer_id and (
        record.status == "pending_submission"
        or any(row.get("status") in media_plan.READBACK_STATES for row in (platform.get("media") or {}).values())
        or platform.get("attributes", {}).get("status") == "not_applied"
        # 预计分还在等官方同步：允许刷新把真实评级读回来。
        or (platform.get("scorePlan") and record.rating_after is None)
        or (_confirmed_write(platform) and attribute_plan.positive_id(platform.get("sku"))
            and (_score_groups_to_read(platform) or platform.get("rating", {}).get("status") != "observed"
                 or (platform.get("attributes", {}).get("verifiedCount") and "attributeGroup" in platform
                     and platform["attributeGroup"].get("status") != "observed")))
    ))


def refresh_history_record(session: Session, record_id: int) -> dict[str, Any] | None:
    record = session.get(ContentOptimizeRecord, record_id, with_for_update=True)
    if record is None:
        return None
    platform = _platform_state(record)
    if not _refreshable(record, platform):
        return history_row(record)
    client_id, api_key, _, store_id = op_service.get_store_info(session, record.store_id)
    if not client_id or not api_key or store_id != record.store_id:
        raise ValueError("原店铺凭证不可用，未查询 Ozon。")
    credentials = {"client_id": client_id, "api_key": api_key}
    newer = session.query(ContentOptimizeRecord.id).filter(
        ContentOptimizeRecord.id > record.id, ContentOptimizeRecord.store_id == record.store_id,
        ContentOptimizeRecord.ozon_product_id == record.ozon_product_id, ContentOptimizeRecord.status != "skipped",
    ).first()
    if newer:
        raise ValueError("该商品已有更新的优化记录，请刷新最新一条。")
    sku = attribute_plan.positive_id(platform.get("sku"))
    info = None
    if sku:
        info = ozon_client.get_product_info(product_id=record.ozon_product_id, **credentials)
        if (not info or str(info.get("id") or info.get("product_id")) != record.ozon_product_id
                or info.get("offer_id") != record.offer_id or rating.primary_sku(info, record.sku) != sku):
            raise ValueError("商品或 SKU 与原记录不一致，未关联本次平台读数。")

    card = platform.get("card", {})
    if card.get("status") == "pending_submission" and card.get("taskId"):
        outcome = confirm_import_task(card["taskId"], **credentials, timeout_seconds=4, settle_seconds=2)
        card.update(status=outcome["status"], message=outcome["note"])
    _refresh_media(record, platform, credentials, info=info)
    attrs = platform.get("attributes", {})
    if attrs.get("status") in _ATTRIBUTE_PENDING | {"not_applied"}:
        _refresh_scoped_attributes(record, attrs, credentials)
    if attrs.get("classifiedIds") and (plan := platform.get("attributeCompletion")):
        for field in plan.get("fields", []):
            if field.get("id") in attrs["classifiedIds"] and field.get("status") == "ready":
                field.update(status="platform_classified", reason="此值与 Ozon 原有分类相同，不计入新增。")
        plan["readyCount"] = sum(f.get("status") == "ready" for f in plan.get("fields", []))
        plan["readyRecommendedCount"] = sum(f.get("status") == "ready" and f.get("recommended") for f in plan.get("fields", []))
    previous = record.status
    record.status = _job_outcome(platform, bool(platform.get("localWarnings")))
    if previous == "pending_submission" and record.status != previous:
        record.result_note += " 已刷新 Ozon 处理结果，见任务明细。"
        if attrs.get("status") == "not_applied":
            record.result_note += " 属性回读确认 0 项新增。"
        record.error = "；".join(platform.get("localWarnings") or [])
    _observe_rating(record, platform, credentials)
    _checkpoint(record, platform)
    session.commit()
    return history_row(record)


def has_successful_history(session: Session, sku: str, store_id: int | None = None) -> bool:
    if not sku:
        return False
    q = session.query(ContentOptimizeRecord).filter(
        ContentOptimizeRecord.sku == sku, ContentOptimizeRecord.status.in_(("done", "partial")),
        ContentOptimizeRecord.store_id == store_id,
    )
    for row in q:
        platform = _platform_state(row)
        if row.status == "done" and (row.session_id or _confirmed_write(platform)):
            return True
        card_state = platform.get("card", {}).get("status")
        if row.status == "partial" and card_state == "done" and _no_attribute_candidates(platform):
            return True  # The confirmed card still counts; missing attributes are rechecked separately.
    return False


def record_history(session: Session, rec: ContentOptimizeRecord) -> ContentOptimizeRecord:
    session.add(rec)
    session.commit()
    session.refresh(rec)
    return rec


def list_history(session: Session, skus: list[str] | None = None,
                 limit: int = 200) -> list[dict[str, Any]]:
    q = session.query(ContentOptimizeRecord).order_by(ContentOptimizeRecord.id.desc())
    if skus:
        q = q.filter(ContentOptimizeRecord.sku.in_(skus))
    return [history_row(row) for row in q.limit(max(1, min(limit, 500))).all()]


def history_row(row: ContentOptimizeRecord) -> dict[str, Any]:
    platform = _platform_state(row)
    attrs = platform.get("attributes", {})
    card = platform.get("card", {})
    completion = platform.get("attributeCompletion")
    flags = json.loads(row.flags or "{}")
    if completion and row.finished_at and flags.get("optimizeAttributes"):
        completion = {**completion, "fields": [
            {**field, "reviewable": attribute_review.offered_values(field) is not None}
            for field in completion.get("fields", [])
        ]}
    status = row.status
    if status == "done" and card.get("status") == "done" and _no_attribute_candidates(platform):
        status = "partial"  # Historical records used the card result alone.
    plan = platform.get("scorePlan") if isinstance(platform.get("scorePlan"), dict) else {}
    score_before = row.rating_before if row.rating_before is not None else plan.get("before")
    score_expected = row.rating_after if row.rating_after is not None else plan.get("expected")
    return {
        "id": row.id, "sku": row.sku, "offerId": row.offer_id,
        "title": row.title, "status": status,
        "resultNote": row.result_note, "error": row.error,
        "ratingBefore": row.rating_before, "ratingAfter": row.rating_after,
        "scoreBefore": round(float(score_before), 1) if score_before is not None else None,
        "scoreExpected": round(float(score_expected), 1) if score_expected is not None else None,
        "scoreSynced": row.rating_after is not None,
        "platformRating": platform.get("rating") or None, "canRefresh": _refreshable(row, platform),
        "attributes": {key: attrs[key] for key in ("status", "taskId", "message", "verifiedCount", "preservedCount", "verifiedIds", "preservedIds", "readAt")
                       if key in attrs} if attrs else None,
        "attributeCompletion": completion,
        "attributeGroup": platform.get("attributeGroup"),
        "scoreGroups": platform.get("scoreGroups") or None,
        "card": card or None,
        "media": {key: {k: v for k, v in state.items() if k not in {"submittedUrls", "submittedUrl", "digest"}}
                  for key, state in (platform.get("media") or {}).items()} or None,
        "flags": flags, "sessionId": row.session_id,
        "createdAt": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
        "finishedAt": row.finished_at.strftime("%Y-%m-%d %H:%M:%S") if row.finished_at else "",
    }
