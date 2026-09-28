"""AI 类目语义匹配（兜底层）。

自旧 services/ai_category_matcher.py 平移：关键词预筛选（retrieval）→
AI 精排（reranking）的两段式逻辑逐行保留；缓存复用 category 模块的
动态映射表（会话化）。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from sqlalchemy.orm import Session

from ...shared.ai_config import get_ai_config
from . import service


def _load_cached_match(session: Session, source_category: str, title: str) -> dict[str, Any] | None:
    cached = service.get_mapping_cached(session, source_category or "", title or "")
    if cached:
        cached["_source"] = "ai_cache"
    return cached


def _save_cached_match(session: Session, source_category: str, title: str, result: dict[str, Any]) -> None:
    service.set_mapping_cached(session, source_category or "", title or "", result)


def _call_ai_api(messages: list[dict[str, str]], temperature: float = 0.1) -> str:
    """调用 AI API（OpenAI 兼容接口），返回文本内容。"""
    config = get_ai_config()
    if not config["api_key"]:
        raise ValueError("AI API Key 未配置，请在「店铺管理 > 模型管理」页面中设置")

    url = f"{config['base_url']}/chat/completions"
    payload = {
        "model": config["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 1000,
        "response_format": {"type": "json_object"},
    }

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"))
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {config['api_key']}")

    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        return result["choices"][0]["message"]["content"]


def _build_category_list(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从类目树构建精简类目列表（含中俄文路径，供预筛选与 prompt）。"""
    categories = []
    for l1 in tree:
        l1_zh = l1.get("category_name_zh") or l1.get("category_name", "")
        l1_ru = l1.get("category_name_ru") or ""
        for l2 in l1.get("children") or []:
            l2_zh = l2.get("category_name_zh") or l2.get("category_name", "")
            l2_ru = l2.get("category_name_ru") or ""
            desc_cat_id = l2.get("description_category_id")
            if not desc_cat_id:
                continue
            for l3 in l2.get("children") or []:
                l3_zh = l3.get("type_name_zh") or l3.get("type_name", "")
                l3_ru = l3.get("type_name_ru") or ""
                type_id = l3.get("type_id")
                if not type_id:
                    continue
                categories.append(
                    {
                        "path": f"{l1_zh} > {l2_zh} > {l3_zh}",
                        "path_ru": f"{l1_ru} > {l2_ru} > {l3_ru}",
                        "search_text": f"{l1_zh} {l1_ru} {l2_zh} {l2_ru} {l3_zh} {l3_ru}".lower(),
                        "description_category_id": desc_cat_id,
                        "type_id": type_id,
                    }
                )
    return categories


def _filter_candidates_by_keywords(
    categories: list[dict[str, Any]],
    source_category: str,
    title: str,
    description: str,
    top_n: int = 100,
) -> list[dict[str, Any]]:
    """关键词预筛选：7400+ 类目不直接全量发给 AI，先筛 Top-N 再精排。"""
    all_text = " ".join(filter(None, [source_category or "", title or "", description or ""]))
    if not all_text.strip():
        return categories[:top_n]

    raw_words = re.split(r"[>/、|，,\s\-_;:.!?\(\)（）【】\[\]]+", all_text.lower())
    keywords: list[str] = []
    seen: set[str] = set()
    for word in raw_words:
        word = word.strip()
        if len(word) >= 2 and word not in seen:
            if word in (
                "the", "and", "for", "with", "это", "или", "для", "как", "но", "при", "что",
                "商品", "描述", "采集", "分类", "标题", "规格", "型号",
            ):
                continue
            seen.add(word)
            keywords.append(word)

    if not keywords:
        return categories[:top_n]

    scored = []
    for cat in categories:
        search_text = cat.get("search_text", "")
        path = cat.get("path", "").lower()
        path_ru = cat.get("path_ru", "").lower()
        score = 0
        for kw in keywords:
            if kw in search_text:
                l3_zh = path.rsplit(">", 1)[-1].strip()
                l3_ru = path_ru.rsplit(">", 1)[-1].strip()
                if kw == l3_zh or kw == l3_ru:
                    score += 20
                elif kw in l3_zh or kw in l3_ru:
                    score += 10
                else:
                    score += 3
        if score > 0:
            scored.append((score, cat))

    if not scored:
        return categories[:top_n]

    scored.sort(key=lambda item: item[0], reverse=True)
    return [cat for _, cat in scored[:top_n]]


def ai_match_category(
    session: Session,
    source_category: str,
    title: str = "",
    description: str = "",
    tree: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """AI 语义匹配（与 match_category 结果格式一致）。"""
    cached = _load_cached_match(session, source_category, title)
    if cached:
        print("[AI匹配] 命中缓存")
        return cached

    config = get_ai_config()
    if not config["api_key"]:
        print("[AI匹配] API Key 未配置，跳过 AI 匹配")
        return {
            "matched": False,
            "candidates": [],
            "reason": "AI API Key 未配置，请在「店铺管理 > 模型管理」页面中设置",
        }

    if tree is None:
        return {"matched": False, "candidates": [], "reason": "类目树为空"}
    if not tree:
        return {"matched": False, "candidates": [], "reason": "类目树为空"}

    all_categories = _build_category_list(tree)
    if not all_categories:
        return {"matched": False, "candidates": [], "reason": "类目列表为空"}

    categories = _filter_candidates_by_keywords(
        all_categories, source_category, title, description, top_n=100
    )
    if len(all_categories) > 100 and len(categories) <= 100:
        print(f"[AI匹配] 关键词预筛选: {len(all_categories)} → {len(categories)} 个候选")

    cat_list_text = "\n".join(
        f"{i + 1}. [{c['description_category_id']}_{c['type_id']}] {c['path']}"
        + (f" ({c['path_ru']})" if c.get("path_ru") else "")
        for i, c in enumerate(categories)
    )
    if len(cat_list_text) > 30000:
        cat_list_text = cat_list_text[:30000] + "\n... (类目列表已截断)"
        print(f"[AI匹配] 类目列表过长，已截断（共 {len(categories)} 个类目）")

    product_info_parts = [f"采集分类: {source_category or '无'}"]
    if title:
        product_info_parts.append(f"商品标题: {title[:200]}")
    if description:
        product_info_parts.append(f"商品描述: {description[:300]}")
    product_info = "\n".join(product_info_parts)

    has_category = bool(source_category and source_category.strip())
    if has_category:
        system_prompt = """你是一个跨境电商类目匹配专家。你的任务是根据商品的采集分类信息（辅以标题和描述），从Ozon平台的类目列表中选择最匹配的类目。

规则：
1. 以采集分类为主信号，标题和描述为辅助信号，理解商品的真正品类
2. 从提供的Ozon类目列表中选择最匹配的类目
3. 如果有多个候选，选择最精准（最深层级）的匹配
4. 返回JSON格式，包含以下字段：
   - matched: 是否匹配成功 (true/false)
   - description_category_id: Ozon二级类目ID (数字)
   - type_id: Ozon三级类型ID (数字)
   - label: 匹配的类目路径 (如 "服装和鞋类 > 男士服装 > T恤")
   - confidence: 置信度 ("high"/"medium"/"low")
   - reason: 匹配理由 (简短说明)
   - candidates: 候选类目列表 (最多3个，每个含description_category_id, type_id, label)

只返回JSON，不要其他文字。"""
    else:
        system_prompt = """你是一个跨境电商类目匹配专家。采集器未抓到商品的原始分类，你需要根据商品标题和描述，从Ozon平台的类目列表中选择最匹配的类目。

规则：
1. 仔细分析商品标题和描述，理解商品的真正品类（注意标题可能是俄文）
2. 从提供的Ozon类目列表中选择最匹配的类目
3. 如果有多个候选，选择最精准（最深层级）的匹配
4. 即使不确定也要给出最可能的候选，返回JSON格式，包含以下字段：
   - matched: 是否匹配成功 (true/false)
   - description_category_id: Ozon二级类目ID (数字)
   - type_id: Ozon三级类型ID (数字)
   - label: 匹配的类目路径 (如 "服装和鞋类 > 男士服装 > T恤")
   - confidence: 置信度 ("high"/"medium"/"low")
   - reason: 匹配理由 (简短说明)
   - candidates: 候选类目列表 (最多3个，每个含description_category_id, type_id, label)

只返回JSON，不要其他文字。"""

    user_prompt = f"""{product_info}

Ozon类目列表（格式: [二级类目ID_三级类型ID] 类目路径）:
{cat_list_text}

请为该商品选择最匹配的Ozon类目。"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        print(f'[AI匹配] 调用 {config["model"]} 匹配类目: source={source_category[:30]}...')
        ai_response = _call_ai_api(messages, temperature=0.1)
        result = json.loads(ai_response)

        matched = result.get("matched", False)
        confidence = result.get("confidence", "low")
        final_result = {
            "matched": matched and confidence in ("high", "medium"),
            "confidence": confidence,
            "label": result.get("label", ""),
            "description_category_id": result.get("description_category_id"),
            "type_id": result.get("type_id"),
            "reason": result.get("reason", ""),
            "candidates": result.get("candidates", []),
            "_source": "ai",
        }
        if final_result["matched"]:
            if final_result.get("description_category_id"):
                final_result["description_category_id"] = int(final_result["description_category_id"])
            if final_result.get("type_id"):
                final_result["type_id"] = int(final_result["type_id"])

        _save_cached_match(session, source_category, title, final_result)
        return final_result

    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        print(f"[AI匹配] API请求失败: HTTP {exc.code} - {error_body[:200]}")
        return {"matched": False, "candidates": [], "reason": f"API请求失败: HTTP {exc.code}"}
    except json.JSONDecodeError as exc:
        print(f"[AI匹配] AI返回解析失败: {exc}")
        return {"matched": False, "candidates": [], "reason": f"AI返回解析失败: {exc}"}
    except Exception as exc:
        print(f"[AI匹配] 匹配失败: {exc}")
        return {"matched": False, "candidates": [], "reason": str(exc)}
