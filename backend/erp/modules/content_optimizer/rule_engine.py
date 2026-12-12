"""Ozon 内容评分规则引擎（bcserp ratingDetail 同款结构本地版）。

规则依据（bcserp /userShop/ratingDetail 实测抓包，docs/bcserp-batch-optimize-spec.md §3.2）：
三组评分：
- media（Медиа，weight 45）：视频/封面 cost 40；图 1-2 张 cost 10；3-4 张 cost 30；
  5-7 张 cost 50；8+ 张 cost 60
- text（Текстовое описание，weight 25）：描述 ≥100 字 cost 100；≥500 字 cost 50；
  富内容 cost 50
- attributes（Остальные атрибуты，weight 30）：填充率 15-50% cost 25；50-70% cost 50；
  70%+ cost 100

conditions 是「达标可加分」的阶梯：fulfilled=true 计分，总分 = 已达成 condition 的
cost 按组内权重折算。improve_attributes = 三组缺口属性并集（bcserp pending_attributes）。

首次上线用默认表；后续可用 rating-by-sku 抽样校准（见 plan §10.3）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).resolve().parent / "rating_rules.json"

DEFAULT_RULES: dict[str, Any] = {
    "version": "1.0",
    "groups": [
        {
            "key": "media",
            "name": "Медиа",
            "weight": 45,
            "conditions": [
                {"key": "media_video_or_video_cover", "cost": 40, "check": "video"},
                {"key": "media_images_1_2", "cost": 10, "check": "images_1_2"},
                {"key": "media_images_3_4", "cost": 30, "check": "images_3_4"},
                {"key": "media_images_5_7", "cost": 50, "check": "images_5_7"},
                {"key": "media_images_8+", "cost": 60, "check": "images_8"},
            ],
        },
        {
            "key": "text",
            "name": "Текстовое описание",
            "weight": 25,
            "conditions": [
                {"key": "text_annotation_100_chars", "cost": 100, "check": "annotation_100"},
                {"key": "text_annotation_500_chars", "cost": 50, "check": "annotation_500"},
                {"key": "text_rich", "cost": 50, "check": "rich"},
            ],
        },
        {
            "key": "attributes",
            "name": "Остальные атрибуты",
            "weight": 30,
            "conditions": [
                {"key": "other__15_to_50_percent", "cost": 25, "check": "attrs_15_50"},
                {"key": "other__50_to_70_percent", "cost": 50, "check": "attrs_50_70"},
                {"key": "other_70_percent", "cost": 100, "check": "attrs_70"},
            ],
        },
    ],
    # media 组图片阶梯的判定阈值
    "image_thresholds": {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 7},
}

# 属性 id → 缺口归属组（bcserp improve_attributes 实测分布 + Ozon 惯例）
ATTR_GROUP_HINTS: dict[str, str] = {
    "4191": "text",      # 简介/描述（annotation）
    "4195": "text",      # 富文本补充描述
    "21841": "media",    # 视频
    "21845": "media",    # 视频背景
    "11254": "text",     # 富内容 JSON
    "10096": "attributes",  # 颜色
    "10097": "attributes",  # 颜色名称
}


def load_rules() -> dict[str, Any]:
    if RULES_PATH.exists():
        try:
            return json.loads(RULES_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return json.loads(json.dumps(DEFAULT_RULES, ensure_ascii=False))


def _video_present(info: dict[str, Any], attrs: list[dict[str, Any]]) -> bool:
    if any(info.get(key) for key in ("video", "videos", "video_cover")):
        return True
    for attr in attrs:
        if str(attr.get("id")) in ("21841", "21845"):
            if attr.get("values"):
                return True
    return False


def _count_images(info: dict[str, Any]) -> int:
    urls: list[str] = []
    for key in ("primary_image", "images", "color_image"):
        value = info.get(key)
        if not value:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            url = item if isinstance(item, str) else (item.get("file_name") if isinstance(item, dict) else "")
            if url and url not in urls:
                urls.append(url)
    return len(urls)


def _annotation_length(info: dict[str, Any], description: dict[str, Any]) -> int:
    text = description.get("description") or info.get("description") or ""
    return len(re.sub(r"\s+", "", str(text)))


def _rich_present(info: dict[str, Any], attrs: list[dict[str, Any]], description: dict[str, Any]) -> bool:
    for attr in attrs:
        if str(attr.get("id")) == "11254" and attr.get("values"):
            return True
    desc = description.get("rich_content_json") or description.get("rich_content") or info.get("rich_content")
    return bool(str(desc or "").strip())


def _attributes_fill_ratio(attrs: list[dict[str, Any]]) -> tuple[float, int, int]:
    filled = sum(1 for attr in attrs if attr.get("values"))
    total = max(len(attrs), 1)
    return filled / total, filled, total


def check_product(info: dict[str, Any], attrs: list[dict[str, Any]],
                  description: dict[str, Any]) -> dict[str, Any]:
    """对单个商品算三组评分与缺口。返回 bcserp ratingDetail 同构报告。"""
    rules = load_rules()
    image_count = _count_images(info)
    ann_len = _annotation_length(info, description)
    rich = _rich_present(info, attrs, description)
    video = _video_present(info, attrs)
    ratio, filled, total = _attributes_fill_ratio(attrs)

    thresholds = rules.get("image_thresholds", DEFAULT_RULES["image_thresholds"])

    checker_inputs = {
        "video": video,
        "images_1_2": thresholds["a"] <= image_count <= thresholds["b"],
        "images_3_4": thresholds["c"] <= image_count <= thresholds["d"],
        "images_5_7": thresholds["e"] <= image_count <= thresholds["f"],
        "images_8": image_count > thresholds["f"],
        "annotation_100": ann_len >= 100,
        "annotation_500": ann_len >= 500,
        "rich": rich,
        "attrs_15_50": 0.15 <= ratio < 0.50,
        "attrs_50_70": 0.50 <= ratio < 0.70,
        "attrs_70": ratio >= 0.70,
    }

    groups_out: list[dict[str, Any]] = []
    improve_ids: set[str] = set()
    total_score = 0.0
    total_possible = 0.0

    for group in rules["groups"]:
        gkey = group["key"]
        g_score = 0.0
        g_possible = 0.0
        if gkey == "media":
            # media 组：视频一档 + 图片阶梯「互斥取最高满足档」（8 图只算 images_8+）
            img_conditions = [c for c in group["conditions"] if c["check"].startswith("images_")]
            other_conditions = [c for c in group["conditions"] if not c["check"].startswith("images_")]
            best = None
            for cond in img_conditions:
                if bool(checker_inputs.get(cond["check"])):
                    best = cond  # 阶梯按 cost 升序，最后一个满足的即最高档
            for cond in other_conditions:
                g_possible += cond["cost"]
                if bool(checker_inputs.get(cond["check"])):
                    g_score += cond["cost"]
            if best is not None:
                g_possible += best["cost"]
                g_score += best["cost"]
            group_conds = group["conditions"]
        else:
            # text/attributes 组：所有条件独立计分
            for cond in group["conditions"]:
                fulfilled = bool(checker_inputs.get(cond["check"]))
                g_possible += cond["cost"]
                if fulfilled:
                    g_score += cond["cost"]
            group_conds = group["conditions"]
        # 缺口 → 归属属性 id（视频/描述/富内容）
        for cond in group["conditions"]:
            if not bool(checker_inputs.get(cond["check"])):
                for attr_id in ("21841", "21845", "4191", "4195", "11254"):
                    if ATTR_GROUP_HINTS.get(attr_id) == gkey and _attr_missing(attr_id, attrs, info, description):
                        improve_ids.add(attr_id)
        if g_possible:
            g_rating = round(g_score / g_possible * 100, 1)
        else:
            g_rating = 0.0
        groups_out.append({
            "key": gkey,
            "name": group["name"],
            "weight": group["weight"],
            "rating": g_rating,
            "conditions": [
                {"key": c["key"], "cost": c["cost"], "fulfilled": bool(checker_inputs.get(c["check"]))}
                for c in group_conds
            ],
        })
        total_score += g_rating / 100 * group["weight"]
        total_possible += group["weight"]

    overall = round(total_score, 1)
    # 图片数量缺口 → 提示补图（不映射属性 id，走套图补图流程）
    suggestions: list[str] = []
    image_target = thresholds["f"] + 1
    if image_count < image_target:
        suggestions.append(f"images:{image_count}/{image_target}+")
    if not video:
        suggestions.append("video")
    if ann_len < 100:
        suggestions.append("description")
    if ann_len < 500 and ann_len >= 100:
        suggestions.append("description_long")
    if not rich:
        suggestions.append("rich_content")
    if ratio < 0.70:
        suggestions.append("attributes")

    return {
        "overall": overall,
        "image_count": image_count,
        "image_target": image_target,
        "image_gap": max(0, image_target - image_count),
        "annotation_length": ann_len,
        "rich_content": rich,
        "video": video,
        "attributes_filled": filled,
        "attributes_total": total,
        "improve_attributes": sorted(improve_ids, key=lambda x: int(x)),
        "suggestions": suggestions,
        "groups": groups_out,
    }


def _attr_missing(attr_id: str, attrs: list[dict[str, Any]], info: dict[str, Any],
                  description: dict[str, Any]) -> bool:
    if attr_id == "4191":
        return _annotation_length(info, description) < 100
    if attr_id == "4195":
        return _annotation_length(info, description) < 100
    if attr_id == "11254":
        return not _rich_present(info, attrs, description)
    if attr_id in ("21841", "21845"):
        return not _video_present(info, attrs)
    return False
