"""富内容（rich content，属性 11254）AI 生成器。

对齐 bcserp「生成富内容」：给 AI 商品上下文，产出模块化俄语富内容 JSON
（raTextBlock 段落 + 可选图片列），经 sanitize_rich_content 清洗后写入 11254。
失败返回 None，不阻断主编排（与 title/description 一致的宁缺勿错策略）。

rich content JSON 结构（见 catalog/normalize.py）：{"version":"0.3","content":[{widgetName,...}]}
- raTextBlock: {"widgetName":"raTextBlock","title":{...}|null,"text":{"items":[{"type":"text","content":"..."}]}}
- raImageList: {"widgetName":"raImageList","images":["url",...]}（纯展示，无 AI 成本）
"""
from __future__ import annotations

import json
from typing import Any

from ..catalog.normalize import rich_content_to_json, sanitize_rich_content

MIN_BLOCKS = 2      # 富内容至少 2 个文本块才算有效
MAX_BLOCKS = 8      # 上限，防失控


def ai_generate_rich_content(title: str, description: str,
                             attrs: list[dict[str, Any]],
                             images: list[str] | None = None) -> dict[str, Any] | None:
    """LLM 生成俄语富内容段落 JSON。失败返回 None（不阻断）。"""
    attrs_text = "; ".join(
        str(a.get("value")) for a in attrs[:15] if isinstance(a, dict) and a.get("value")
    )
    prompt = (
        f"商品标题：{title}\n关键属性：{attrs_text}\n原描述：{description[:600]}\n"
        "要求：为 Ozon 商品富内容页生成 3~5 个俄语内容块。每个块是一个 JSON 对象："
        '{"title":"块标题（简短，无标点）","text":"块正文（2~4 句俄语）"}。'
        "按营销结构组织：卖点概览 → 规格与材质 → 使用场景 → 包装与保障。"
        "只输出 JSON 数组（形如 [{...},{...}]），不要解释、不要 markdown。"
    )
    from ...shared import ai_service
    try:
        raw = ai_service.generate("description", prompt, {"purpose": "text", "language": "ru"})
    except RuntimeError as exc:
        print(f"[content_optimizer] 富内容 AI 失败: {exc}")
        return None
    blocks = _parse_blocks(raw)
    return build_rich_content(blocks, images)


def build_rich_content(blocks: list[dict[str, str]] | None, images: list[str] | None) -> dict[str, Any] | None:
    if not blocks:
        return None
    widgets: list[dict[str, Any]] = []
    if images:
        widgets.append({"widgetName": "raImageList", "images": images[:5]})
    for block in blocks:
        widgets.append({
            "widgetName": "raTextBlock",
            "title": {"items": [{"type": "text", "content": block["title"]}]},
            "text": {"items": [{"type": "text", "content": block["text"]}]},
        })
    doc = {"version": "0.3", "content": widgets}
    payload = rich_content_to_json(doc)  # 返回规范化 JSON 字符串（str/dict 多层包裹）
    if not payload:
        return None
    try:
        cleaned = sanitize_rich_content(json.loads(payload))
    except ValueError:
        return None
    if not isinstance(cleaned, dict) or not (cleaned.get("content") or []):
        return None
    if len([w for w in cleaned["content"] if w.get("widgetName") == "raTextBlock"]) < MIN_BLOCKS:
        return None
    return cleaned


def _parse_blocks(raw: Any) -> list[dict[str, str]] | None:
    """宽容解析 LLM 输出：剥 markdown 围栏、找首个 [ 到最后一个 ]。"""
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        first_nl = text.find("\n")
        text = text[first_nl + 1:] if first_nl >= 0 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    blocks: list[dict[str, str]] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        t = str(row.get("title") or "").strip()
        b = str(row.get("text") or "").strip()
        if not t or not b:
            continue
        blocks.append({"title": t[:120], "text": b[:2000]})
    return blocks[:MAX_BLOCKS] if len(blocks) >= MIN_BLOCKS else None


def sync_rich_content(attrs: list[dict[str, Any]],
                      rich: dict[str, Any]) -> list[dict[str, Any]]:
    """把富内容 JSON 落到 11254 属性（存在则替换，缺失则追加）。"""
    payload = json.dumps(rich, ensure_ascii=False)
    for attr in attrs:
        if isinstance(attr, dict) and str(attr.get("id")) == "11254":
            attr["values"] = [{"value": payload}]
            return attrs
    return attrs + [{"id": "11254", "values": [{"value": payload}]}]


__all__ = ["ai_generate_rich_content", "sync_rich_content"]
