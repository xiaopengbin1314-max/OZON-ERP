"""BCS 2.6.4 智选快照适配；不执行采集或外部请求。"""
from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

FIELDS = set("""
product_sku product_name product_image product_link brand seller category product_code
original_price current_price discount rating daily_avg_sales
follow_seller_count follow_min_price follow_min_link follow_max_price follow_max_link follow_price_list
length_mm width_mm height_mm weight ozon_length_mm ozon_width_mm ozon_height_mm ozon_weight
offer_id offer_image_url offer_weight offer_spec_name product_price other_offer_list
offer_length_mm offer_width_mm offer_height_mm inquiry_weight
freight domestic_freight commission_fee commission_fee_scale label_fee ad_fee ad_fee_rate
other_fee other_fee_rate last_mile_fee carrier_brand service_type freight_mode freight_formula
profit_formula formula_id sale_price profit profit_rate target_profit target_profit_rate cny_to_rub
confidence_level source_verify_status inquiry_status reply_status created_at updated_at task_name
""".split())
CANDIDATE_FIELDS = set("offerId offerImageUrl details offerTitle productPrice monthSold repurchaseRate profit filterOutReason resourceType confidenceLevel specName".split())
VERIFY_STATUSES = {"unconfirmed", "confirmed", "mismatch"}


class IntakeError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.code, self.field = code, field
        super().__init__(message)


def number(value, field: str, *, percentage=False, positive=False, signed=False):
    if value is None or value in ("", "-", "暂无数据"):
        return None
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        result = Decimal(str(value).strip().rstrip("%"))
        if not result.is_finite() or abs(result) >= Decimal("1e12"):
            raise InvalidOperation
        if percentage:
            result /= 100
            if abs(result) >= 10000:
                raise InvalidOperation
            if not signed and not 0 <= result <= 1:
                raise InvalidOperation
        if not signed and result < 0:
            raise InvalidOperation
        if positive and result <= 0:
            return None
        return result
    except (InvalidOperation, ValueError):
        raise IntakeError("invalid_number", field, f"{field} 数值或比例格式无效") from None


def safe_url(value):
    if not value:
        return ""
    try:
        parts = urlsplit(str(value))
        if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password:
            return ""
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return ""


def identifier(value, field):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise IntakeError("invalid_identity", field, f"{field} 必须是字符串或整数")
    value = str(value).strip()
    if not value.isascii() or not value.isdigit() or len(value) > 128:
        raise IntakeError("invalid_identity", field, f"{field} 必须是数字 ID")
    return value


def source_key(offer_id, spec_name):
    return hashlib.sha256(json.dumps([offer_id, spec_name], ensure_ascii=False).encode()).hexdigest()


def normalize(data):
    if set(data) - FIELDS:
        raise IntakeError("unknown_fields", "data", "data 含非业务白名单字段")
    raw = dict(data)
    # JSON snapshots contain only scalar business fields and a strictly bounded candidate list.
    for key, value in raw.items():
        if isinstance(value, float) and not math.isfinite(value):
            raise IntakeError("invalid_number", key, f"{key} 数值应为有限值")
        if key not in {"other_offer_list", "follow_price_list"} and isinstance(value, (dict, list)):
            raise IntakeError("invalid_field", key, f"{key} 应为标量")
        if isinstance(value, str) and len(value) > 100000:
            raise IntakeError("field_too_large", key, f"{key} 内容过长")
        if key.endswith(("_link", "_image", "_url")):
            raw[key] = safe_url(value)
    # Historical follow_price_list has no verified schema yet; do not persist opaque nested content.
    if raw.get("follow_price_list") is not None:
        raise IntakeError("unsupported_field", "follow_price_list", "请暂时省略跟卖价格明细，保留最低/最高价")
    sku = identifier(raw.get("product_sku"), "product_sku")
    title = str(raw.get("product_name") or "").strip()
    if not title:
        raise IntakeError("required_field", "product_name", "商品名称为空")
    candidates = raw.get("other_offer_list") or []
    if isinstance(candidates, str):
        try:
            candidates = json.loads(candidates)
        except (ValueError, TypeError):
            raise IntakeError("invalid_json", "other_offer_list", "候选货源 JSON 格式错误") from None
    if not isinstance(candidates, list) or len(candidates) > 200:
        raise IntakeError("invalid_sources", "other_offer_list", "候选货源应为至多 200 项的数组")
    sources = {}
    clean_candidates = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) - CANDIDATE_FIELDS:
            raise IntakeError("invalid_source", "other_offer_list", "货源包含未知字段或格式错误")
        if any(isinstance(v, (dict, list)) for v in candidate.values()):
            raise IntakeError("invalid_source", "other_offer_list", "货源字段应为标量")
        if any(isinstance(v, float) and not math.isfinite(v) for v in candidate.values()):
            raise IntakeError("invalid_number", "other_offer_list", "货源数值应为有限值")
        item = dict(candidate)
        offer_id = identifier(item.get("offerId"), "offerId")
        spec = str(item.get("specName") or "").strip()
        item["offerId"] = offer_id
        if "offerImageUrl" in item:
            item["offerImageUrl"] = safe_url(item["offerImageUrl"])
        key = source_key(offer_id, spec)
        sources[key] = dict(source_key=key, offer_id=offer_id, spec_name=spec,
                            title=str(item.get("offerTitle") or item.get("details") or ""),
                            image_url=item.get("offerImageUrl", ""),
                            price_cny=number(item.get("productPrice"), "productPrice"), data=item)
        clean_candidates.append(item)
    raw["other_offer_list"] = clean_candidates
    selected = ""
    if raw.get("offer_id"):
        offer_id = identifier(raw["offer_id"], "offer_id")
        spec = str(raw.get("offer_spec_name") or "").strip()
        matching = [key for key, item in sources.items() if item["offer_id"] == offer_id and (not spec or item["spec_name"] == spec)]
        selected = matching[0] if len(matching) == 1 else source_key(offer_id, spec)
        if selected not in sources:
            sources[selected] = dict(source_key=selected, offer_id=offer_id, spec_name=spec, title="",
                                     image_url=safe_url(raw.get("offer_image_url")),
                                     price_cny=number(raw.get("product_price"), "product_price"), data={})
    warnings = []

    def dims(keys):
        return {name: str(value) if value is not None else None
                for name, key in zip(("length_mm", "width_mm", "height_mm", "weight_g"), keys)
                for value in [number(raw.get(key), key, positive=True)]}

    competitor = dims(("ozon_length_mm", "ozon_width_mm", "ozon_height_mm", "ozon_weight"))
    if not all(competitor.values()):
        if raw.get("reply_status") == "未回盘":
            competitor = dims(("length_mm", "width_mm", "height_mm", "weight"))
        else:
            warnings.append("竞品原始尺寸不完整，未采用可能已经回盘的通用尺寸")
    package = dims(("offer_length_mm", "offer_width_mm", "offer_height_mm", "inquiry_weight"))
    if not selected:
        warnings.append("尚未选择货源")
    fields = dict(competitor_sku=sku, title=title, category=str(raw.get("category") or ""),
                  task_name=str(raw.get("task_name") or "")[:255],
                  product_url=safe_url(raw.get("product_link")), image_url=safe_url(raw.get("product_image")),
                  competitor_dimensions=competitor, supplier_package=package, selected_source_key=selected,
                  inquiry_status=str(raw.get("inquiry_status") or "未询盘")[:32],
                  reply_status=str(raw.get("reply_status") or "未回盘")[:32])
    for target, origin in {"current_price_rub": "current_price", "follow_min_price_rub": "follow_min_price",
                           "purchase_price_cny": "product_price", "domestic_freight_cny": "domestic_freight",
                           "suggested_price_rub": "sale_price", "profit_cny": "profit",
                           "cny_to_rub": "cny_to_rub", "label_fee_cny": "label_fee",
                           "ad_fee_rate": "ad_fee_rate", "other_fee_rate": "other_fee_rate",
                           "target_profit_rate": "target_profit_rate", "target_profit_cny": "target_profit",
                           "freight_cny": "freight", "last_mile_fee_cny": "last_mile_fee",
                           "commission_fee_cny": "commission_fee", "ad_fee_cny": "ad_fee",
                           "other_fee_cny": "other_fee",
                           "commission_rate": "commission_fee_scale", "profit_rate": "profit_rate"}.items():
        fields[target] = number(
            raw.get(origin), origin,
            percentage=target.endswith("rate"),
            signed=origin in {"profit", "profit_rate"},
        )
    follow_count = raw.get("follow_seller_count")
    fields["follow_seller_count"] = int(follow_count) if isinstance(follow_count, (int, float)) and not isinstance(follow_count, bool) and follow_count >= 0 else None
    return fields, list(sources.values()), raw, warnings
