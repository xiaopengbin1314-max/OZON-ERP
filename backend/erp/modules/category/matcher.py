"""Ozon 类目匹配引擎。

自旧 services/category_matcher.py 平移，严格分层、不短路：
  层 1: 动态映射缓存（category_mappings 表）
  层 2: 静态精确映射表（GENERAL_MAPPINGS，子串匹配）
  层 3: 语言感知的精确名称匹配（中文/俄文/混合，L3→L2→包含匹配）
  层 4: 同义词扩展 + 关键词打分匹配（仅对中文做同义词扩展）
  层 5: AI 语义匹配（兜底）

与旧版差异：缓存读写走 ORM session；类目树由调用方/sync 模块提供。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from . import ai_matcher, service, sync as category_sync

# 通用映射表（backend/data/category_mapping_general.py，纯数据文件直接复用）
from data.category_mapping_general import GENERAL_MAPPINGS, SYNONYM_MAP


# ============================================================================
# 1. 语言检测与文本归一化
# ============================================================================


def _detect_language(text: str) -> str:
    """检测文本主要语言：ru / zh / mixed / unknown。"""
    if not text:
        return "unknown"

    cyrillic = sum(1 for c in text if "\u0400" <= c <= "\u04ff")
    cjk = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")

    if cyrillic > 0 and cjk > 0:
        return "mixed"
    if cyrillic > 0:
        return "ru"
    if cjk > 0:
        return "zh"
    return "unknown"


def _normalize_ru_word(w: str) -> str:
    """俄文复数归一化（简单版）。例：газонокосилки → газонокосилка"""
    w = w.lower().strip()
    if w.endswith("ки"):
        return w[:-2] + "ка"
    if w.endswith("и") and len(w) > 3:
        return w[:-1] + "а"
    if w.endswith("ы") and len(w) > 3:
        return w[:-1]
    return w


def _split_keywords(text: str) -> list[str]:
    """分类路径拆为关键词（含空格），用于层 4 打分。"""
    if not text:
        return []
    parts = re.split(r"[>/、|，,\s]+", text)
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        p = p.strip().lower()
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _split_path_segments(text: str) -> list[str]:
    """分类路径拆为路径段（不拆空格），用于层 3 精确名称匹配。

    逗号不能作为路径分隔符，因为大量真实类目名称本身含逗号。
    """
    if not text:
        return []
    parts = re.split(r"[>/、|]+", text)
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        p = p.strip().lower()
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


# ============================================================================
# 2. 类目树扁平化
# ============================================================================


def _build_flat_categories(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """将三级嵌套树展开为列表，每个元素含 L1/L2/L3 中俄文名。"""
    flat: list[dict[str, Any]] = []
    for l1 in tree:
        l1_zh = (l1.get("category_name_zh") or "").strip()
        l1_ru = (l1.get("category_name_ru") or "").strip().lower()
        for l2 in l1.get("children") or []:
            l2_id = l2.get("description_category_id")
            if not l2_id:
                continue
            l2_zh = (l2.get("category_name_zh") or "").strip()
            l2_ru = (l2.get("category_name_ru") or "").strip().lower()
            for l3 in l2.get("children") or []:
                type_id = l3.get("type_id")
                if not type_id:
                    continue
                l3_zh = (l3.get("type_name_zh") or "").strip()
                l3_ru = (l3.get("type_name_ru") or "").strip().lower()
                flat.append(
                    {
                        "description_category_id": l2_id,
                        "type_id": type_id,
                        "l1_name_zh": l1_zh,
                        "l1_name_ru": l1_ru,
                        "l2_name_zh": l2_zh,
                        "l2_name_ru": l2_ru,
                        "l3_name_zh": l3_zh,
                        "l3_name_ru": l3_ru,
                        "label": f"{l1_zh} / {l2_zh} / {l3_zh}",
                    }
                )
    return flat


# ============================================================================
# 3. 配件类排除（俄文）
# ============================================================================

_ACCESSORY_KEYWORDS_RU = {
    "для",
    "запчасть",
    "ограничитель",
    "механическая",
    "принадлежность",
    "аксессуар",
    "ремонт",
    "комплект",
}


def _is_accessory_name_ru(name: str) -> bool:
    n = name.lower()
    return any(kw in n for kw in _ACCESSORY_KEYWORDS_RU)


# ============================================================================
# 层 1: 动态映射缓存
# ============================================================================


def _try_cache(session: Session, source_category: str, source_platform: str = "") -> dict[str, Any] | None:
    try:
        if not str(source_category or "").strip():
            return None
        cached = service.get_mapping_cached(session, source_category or "", source_platform or "")
        if cached:
            cached["_source"] = "cache"
            return cached
    except Exception as exc:
        print(f"[类目匹配] 缓存查询异常: {exc}")
    return None


def _save_to_cache(
    session: Session, source_category: str, result: dict[str, Any], source_platform: str = ""
) -> None:
    if (
        not str(source_category or "").strip()
        or not result
        or not result.get("matched")
        or str(result.get("confidence") or "low").lower() not in ("high", "medium")
    ):
        return
    try:
        service.set_mapping_cached(session, source_category or "", source_platform or "", result)
    except Exception as exc:
        print(f"[类目匹配] 缓存写入异常: {exc}")


# ============================================================================
# 层 2: 静态精确映射表
# ============================================================================


def _try_general_mappings(source_category: str) -> dict[str, Any] | None:
    """GENERAL_MAPPINGS 子串匹配，命中即返回高置信度结果。"""
    if not source_category:
        return None
    match_text = source_category.lower()
    for mapping in GENERAL_MAPPINGS:
        if not mapping.get("description_category_id") or not mapping.get("type_id"):
            continue
        for pattern in mapping.get("source_patterns", []):
            if pattern.lower() in match_text:
                return {
                    "matched": True,
                    "description_category_id": mapping["description_category_id"],
                    "type_id": mapping["type_id"],
                    "label": mapping.get("label", ""),
                    "confidence": "high",
                    "candidates": [],
                    "_source": "general",
                }
    return None


# ============================================================================
# 层 3: 语言感知的精确名称匹配
# ============================================================================


def _try_exact_name_match(
    source_category: str, flat_cats: list[dict[str, Any]], lang: str
) -> dict[str, Any] | None:
    if not source_category or not flat_cats:
        return None

    segments = _split_path_segments(source_category)
    if not segments:
        return None
    main_kw = segments[-1]
    main_kw_norm = _normalize_ru_word(main_kw)

    if lang == "ru":
        suffixes = ["_ru"]
    elif lang == "zh":
        suffixes = ["_zh"]
    else:
        suffixes = ["_ru", "_zh"]

    # === 优先级 1: L3 精确匹配（含俄文复数归一化）===
    exact_l3_matches: list[tuple] = []
    exact_seen: set[tuple] = set()
    for suffix in suffixes:
        l3_field = f"l3_name{suffix}"
        for cat in flat_cats:
            l3_name = (cat.get(l3_field) or "").lower().strip()
            if not l3_name:
                continue
            is_exact = l3_name == main_kw
            is_normalized = suffix == "_ru" and _normalize_ru_word(l3_name) == main_kw_norm
            if is_exact or is_normalized:
                key = (cat["description_category_id"], cat["type_id"])
                if key not in exact_seen:
                    exact_seen.add(key)
                    exact_l3_matches.append((cat, suffix, is_normalized and not is_exact))

    if exact_l3_matches:
        selected = None
        if len(exact_l3_matches) == 1:
            selected = exact_l3_matches[0]
        elif len(segments) > 1:
            parent_segments = set(segments[:-1])
            scored = []
            for candidate in exact_l3_matches:
                cat, suffix, _ = candidate
                parent_names = {
                    str(cat.get(f"l1_name{suffix}") or "").lower().strip(),
                    str(cat.get(f"l2_name{suffix}") or "").lower().strip(),
                }
                score = len(parent_segments & parent_names)
                scored.append((score, candidate))
            scored.sort(key=lambda item: -item[0])
            if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                selected = scored[0][1]

        if selected:
            cat, suffix, normalized_only = selected
            return {
                "matched": True,
                "description_category_id": cat["description_category_id"],
                "type_id": cat["type_id"],
                "label": cat["label"],
                "confidence": "high",
                "candidates": [],
                "_source": "exact_l3_ru_norm" if normalized_only else f"exact_l3{suffix}",
            }

        return {
            "matched": False,
            "confidence": "medium",
            "candidates": [
                {
                    "description_category_id": cat["description_category_id"],
                    "type_id": cat["type_id"],
                    "label": cat["label"],
                }
                for cat, _, _ in exact_l3_matches[:10]
            ],
            "reason": "存在多个同名 L3 类目，请根据完整父级路径选择",
            "_source": "ambiguous_exact_l3",
        }

    # === 优先级 2: L2 精确匹配 ===
    for suffix in suffixes:
        l2_field = f"l2_name{suffix}"
        for cat in flat_cats:
            l2_name = (cat.get(l2_field) or "").lower().strip()
            if not l2_name:
                continue
            matched_l2 = l2_name == main_kw
            if not matched_l2 and suffix == "_ru":
                matched_l2 = _normalize_ru_word(l2_name) == main_kw_norm
            if matched_l2:
                l2_id = cat["description_category_id"]
                l3_candidates = []
                seen_ids: set = set()
                for c in flat_cats:
                    if c["description_category_id"] == l2_id and c["type_id"] not in seen_ids:
                        seen_ids.add(c["type_id"])
                        l3_candidates.append(
                            {
                                "description_category_id": c["description_category_id"],
                                "type_id": c["type_id"],
                                "label": c["label"],
                            }
                        )
                        if len(l3_candidates) >= 10:
                            break
                parent_label = cat["label"].rsplit(" / ", 1)[0] if " / " in cat["label"] else cat["label"]
                return {
                    "matched": False,
                    "description_category_id": l2_id,
                    "label": parent_label,
                    "confidence": "medium",
                    "candidates": l3_candidates[:10],
                    "reason": "L2 类目精确匹配，请选择具体的 L3 类型",
                    "_source": f"exact_l2{suffix}",
                }

    # === 优先级 3: L3 包含匹配（排除配件类 + 比例阈值）===
    candidates_partial = []
    seen_keys: set[str] = set()
    for suffix in suffixes:
        l3_field = f"l3_name{suffix}"
        for cat in flat_cats:
            l3_name = (cat.get(l3_field) or "").lower().strip()
            if not l3_name:
                continue
            if suffix == "_ru" and _is_accessory_name_ru(l3_name):
                continue
            if not (main_kw in l3_name or l3_name in main_kw):
                continue

            ratio = len(main_kw) / max(len(l3_name), 1)
            if main_kw in l3_name and ratio < 0.5:
                continue

            cat_key = f"{cat['description_category_id']}_{cat['type_id']}"
            if cat_key in seen_keys:
                continue
            seen_keys.add(cat_key)

            if main_kw == l3_name:
                score = 100
            elif suffix == "_ru" and _normalize_ru_word(l3_name) == main_kw_norm:
                score = 95
            elif main_kw in l3_name:
                score = int(60 + ratio * 30)
            else:
                score = int(50 + ratio * 20)

            candidates_partial.append(
                {
                    "description_category_id": cat["description_category_id"],
                    "type_id": cat["type_id"],
                    "label": cat["label"],
                    "score": score,
                }
            )

    if candidates_partial:
        candidates_partial.sort(key=lambda x: -x["score"])
        best = candidates_partial[0]
        confidence = "high" if best["score"] >= 80 else ("medium" if best["score"] >= 60 else "low")
        if confidence == "low":
            return {
                "matched": False,
                "confidence": "low",
                "candidates": candidates_partial[:10],
                "reason": "L3 包含匹配置信度低，请选择具体类目",
                "_source": "partial_l3",
            }
        return {
            "matched": True,
            "description_category_id": best["description_category_id"],
            "type_id": best["type_id"],
            "label": best["label"],
            "confidence": confidence,
            "candidates": candidates_partial[:5],
            "_source": "partial_l3",
        }

    return None


# ============================================================================
# 层 4: 同义词扩展 + 关键词打分匹配
# ============================================================================


def _try_keyword_scoring(
    source_category: str, flat_cats: list[dict[str, Any]], lang: str
) -> dict[str, Any] | None:
    if not source_category or not flat_cats:
        return None

    keywords = _split_keywords(source_category)
    if not keywords:
        return None

    expanded_keywords = list(keywords)
    if lang in ("zh", "mixed", "unknown"):
        for kw in keywords:
            if kw in SYNONYM_MAP:
                for syn in SYNONYM_MAP[kw].split():
                    syn_l = syn.lower()
                    if syn_l not in expanded_keywords:
                        expanded_keywords.append(syn_l)

    scored = []
    for cat in flat_cats:
        l3_zh = (cat.get("l3_name_zh") or "").lower()
        l3_ru = (cat.get("l3_name_ru") or "").lower()
        l2_zh = (cat.get("l2_name_zh") or "").lower()
        l2_ru = (cat.get("l2_name_ru") or "").lower()
        l1_zh = (cat.get("l1_name_zh") or "").lower()
        l1_ru = (cat.get("l1_name_ru") or "").lower()

        search_text = " ".join(t for t in [l1_zh, l1_ru, l2_zh, l2_ru, l3_zh, l3_ru] if t)

        score = 0
        matched_original = 0
        matched_expanded = 0
        has_exact_l3 = False

        for i, kw in enumerate(expanded_keywords):
            if len(kw) < 2:
                continue
            if kw not in search_text:
                continue

            is_original = i < len(keywords)
            weight = 1.0 if is_original else 0.6

            if kw == l3_zh or kw == l3_ru:
                score += 25 * weight
                has_exact_l3 = True
            elif kw in l3_zh or kw in l3_ru:
                l3_len = max(len(l3_zh), len(l3_ru))
                if l3_len > 0 and len(kw) / l3_len >= 0.5:
                    score += 12 * weight
                else:
                    score += 6 * weight
            elif kw == l2_zh or kw == l2_ru:
                score += 10 * weight
            elif kw in l2_zh or kw in l2_ru:
                score += 5 * weight
            elif kw in l1_zh or kw in l1_ru:
                score += 3 * weight
            else:
                score += 2 * weight

            if is_original:
                matched_original += 1
            else:
                matched_expanded += 1

        if has_exact_l3:
            score += 15
        if matched_original == len(keywords) and matched_original > 1:
            score += 10
        elif matched_original > 0 and matched_expanded > 0:
            score += 5

        if score > 0:
            cat_copy = dict(cat)
            cat_copy["score"] = score
            scored.append(cat_copy)

    if not scored:
        return None

    scored.sort(key=lambda x: x["score"], reverse=True)
    best = scored[0]
    max_score = best["score"]

    if max_score >= 20:
        confidence = "high"
    elif max_score >= 10:
        confidence = "medium"
    else:
        confidence = "low"

    matched = confidence in ("high", "medium")
    result: dict[str, Any] = {
        "matched": matched,
        "confidence": confidence,
        "candidates": [],
        "_source": "keyword",
    }
    if matched:
        result["description_category_id"] = best["description_category_id"]
        result["type_id"] = best["type_id"]
        result["label"] = best["label"]

    seen: set[str] = set()
    for item in scored[:10]:
        key = f"{item['description_category_id']}_{item['type_id']}"
        if key not in seen:
            seen.add(key)
            result["candidates"].append(
                {
                    "description_category_id": item["description_category_id"],
                    "type_id": item["type_id"],
                    "label": item["label"],
                    "score": item["score"],
                }
            )
            if len(result["candidates"]) >= 5:
                break

    return result


# ============================================================================
# 层 5: AI 语义匹配（兜底）
# ============================================================================


def _try_ai_match(
    session: Session,
    source_category: str,
    tree: list[dict[str, Any]],
    title: str = "",
    description: str = "",
) -> dict[str, Any] | None:
    try:
        return ai_matcher.ai_match_category(
            session,
            source_category=source_category,
            title=title or "",
            description=description or "",
            tree=tree,
        )
    except Exception as exc:
        print(f"[类目匹配] AI 匹配异常: {exc}")
        return None


# ============================================================================
# 候选合并
# ============================================================================


def _merge_candidates(*results, max_count: int = 5) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for res in results:
        if not res:
            continue
        for c in res.get("candidates", []) or []:
            key = f"{c.get('description_category_id')}_{c.get('type_id')}"
            if key in seen:
                continue
            seen.add(key)
            merged.append(
                {
                    "description_category_id": c.get("description_category_id"),
                    "type_id": c.get("type_id"),
                    "label": c.get("label", ""),
                    "score": c.get("score", 0),
                }
            )
            if len(merged) >= max_count:
                break
        if len(merged) >= max_count:
            break
    return merged


# ============================================================================
# 主入口
# ============================================================================


def match_category(
    session: Session,
    source_category: str,
    source_platform: str = "ozon",
    title: str = "",
    tree: list[dict[str, Any]] | None = None,
    description: str = "",
) -> dict[str, Any]:
    """根据采集的原始分类名称，自动匹配 Ozon 类目树中的类目。"""
    if not source_category:
        if not (title or "").strip() and not (description or "").strip():
            return {"matched": False, "candidates": [], "reason": "缺少产品类目信息"}
        print(
            f"[类目匹配] source_category 为空，启用多信号 AI 匹配 "
            f"(title={title[:40]!r}, platform={source_platform})"
        )
        try:
            if tree is None:
                tree = category_sync.get_category_tree_bilingual(session, use_cache=True)
        except Exception as exc:
            print(f"[类目匹配] 加载类目树失败: {exc}")
            return {"matched": False, "candidates": [], "reason": f"加载类目树失败: {exc}"}
        if not tree:
            return {"matched": False, "candidates": [], "reason": "类目树为空"}
        ai_result = _try_ai_match(session, "", tree, title=title, description=description)
        if ai_result and ai_result.get("matched"):
            ai_result.setdefault("_source", "ai_multi_signal")
            print(f"[类目匹配] 多信号 AI 匹配成功: {ai_result.get('label', '')}")
            _save_to_cache(session, source_category or "", ai_result, source_platform)
            return ai_result
        if ai_result and ai_result.get("candidates"):
            return ai_result
        return {
            "matched": False,
            "candidates": [],
            "reason": "多信号 AI 匹配未找到候选",
            "_source": "no_match_multi_signal",
        }

    # === 层 1: 缓存查询 ===
    cached = _try_cache(session, source_category, source_platform)
    if cached:
        print(f"[类目匹配] 命中缓存: {cached.get('label', '')}")
        return cached

    # === 层 2: 静态精确映射表 ===
    general_result = _try_general_mappings(source_category)
    if general_result and general_result.get("matched"):
        print(f"[类目匹配] 命中通用映射表: {general_result.get('label', '')}")
        _save_to_cache(session, source_category, general_result, source_platform)
        return general_result

    # 加载类目树（层 3+ 需要）
    if tree is None:
        try:
            tree = category_sync.get_category_tree_bilingual(session, use_cache=True)
        except Exception as exc:
            print(f"[类目匹配] 加载类目树失败: {exc}")
            return {"matched": False, "candidates": [], "reason": f"加载类目树失败: {exc}"}

    if not tree:
        return {"matched": False, "candidates": [], "reason": "类目树为空"}

    flat_cats = _build_flat_categories(tree)
    if not flat_cats:
        return {"matched": False, "candidates": [], "reason": "类目列表为空"}

    lang = _detect_language(source_category)
    print(f"[类目匹配] 源语言={lang}, platform={source_platform}, source={source_category[:60]!r}")

    # === 层 3: 语言感知的精确名称匹配 ===
    exact_result = _try_exact_name_match(source_category, flat_cats, lang)
    if (
        exact_result
        and exact_result.get("matched")
        and exact_result.get("confidence") in ("high", "medium")
    ):
        print(
            f"[类目匹配] 精确名称匹配成功: {exact_result.get('label', '')} "
            f"(置信度 {exact_result.get('confidence', '')}, 来源 {exact_result.get('_source', '')})"
        )
        _save_to_cache(session, source_category, exact_result, source_platform)
        return exact_result

    # === 层 4: 同义词扩展 + 关键词打分匹配 ===
    keyword_result = _try_keyword_scoring(source_category, flat_cats, lang)
    if keyword_result and keyword_result.get("matched"):
        print(
            f"[类目匹配] 关键词匹配成功: {keyword_result.get('label', '')} "
            f"(置信度 {keyword_result.get('confidence', '')})"
        )
        _save_to_cache(session, source_category, keyword_result, source_platform)
        return keyword_result

    # === 层 5: AI 语义匹配（兜底）===
    print(
        f"[类目匹配] 前 4 层未成功，尝试 AI 匹配... "
        f"(附带 title={bool(title)}, description={bool(description)})"
    )
    ai_result = _try_ai_match(session, source_category, tree, title=title, description=description)
    if ai_result and ai_result.get("matched"):
        merged = _merge_candidates(exact_result, keyword_result, max_count=3)
        ai_result.setdefault("candidates", [])
        for c in merged:
            key = f"{c.get('description_category_id')}_{c.get('type_id')}"
            if not any(
                f"{x.get('description_category_id')}_{x.get('type_id')}" == key
                for x in ai_result["candidates"]
            ):
                ai_result["candidates"].append(c)
        print(f"[类目匹配] AI 匹配成功: {ai_result.get('label', '')}")
        _save_to_cache(session, source_category, ai_result, source_platform)
        return ai_result

    all_candidates = _merge_candidates(exact_result, keyword_result, ai_result, max_count=10)

    reason = "所有匹配层均未找到候选"
    if ai_result and ai_result.get("reason"):
        reason = ai_result["reason"]
    elif keyword_result and keyword_result.get("reason"):
        reason = keyword_result["reason"]
    elif exact_result and exact_result.get("reason"):
        reason = exact_result["reason"]

    print(f"[类目匹配] 全部未成功，返回 {len(all_candidates)} 个候选")

    return {
        "matched": False,
        "confidence": "low",
        "candidates": all_candidates,
        "reason": reason,
        "_source": "no_match",
    }
