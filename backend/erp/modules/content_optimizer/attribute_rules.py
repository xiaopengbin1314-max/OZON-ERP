"""Deterministic attribute rules: derive values from the product's own text.

The rule layer runs before the LLM. A value is produced only when the title,
description, an explicit specification line, or the Ozon card itself states it.
Everything else stays unresolved, so the model (or the operator) sees an
honest ``no_evidence`` instead of an invented number.

Returned shape (all keys optional except ``kind``):

    {"kind": "text", "value": "12.5", "origin": "description", "quote": "..."}
    {"kind": "labels", "labels": ["Золотой"], "origin": "title", "quote": "..."}
    {"kind": "status", "status": "no_evidence", "reason": "..."}

``labels`` are official dictionary labels; the caller resolves them to
``dictionary_value_id`` against the real option list and drops unknown ones.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

# ---------------------------------------------------------------- text helpers

def _plain(value: Any) -> str:
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


_APPROX = re.compile(
    r"\b(?:до|примерно|около|порядка|from|about|approx|approximately)\b|约|大约|左右|上下|"
    r"\d\s*[-–—~]\s*\d|[×xх]\s*\d"
)
_NEGATIVE = re.compile(r"\bне\s+(?:является|входит|включ|предусмотрен|содержит)|без\s+\w+|不含|没有|无\s*\w+")

# Units accepted in "Name, unit" attribute labels. Factor normalises to the
# attribute's own unit, so a 12 cm source can fill a "мм" field.
_UNIT_FACTORS: dict[str, dict[str, Decimal]] = {
    "length": {"мм": Decimal("0.1"), "mm": Decimal("0.1"), "毫米": Decimal("0.1"),
               "см": Decimal(1), "cm": Decimal(1), "厘米": Decimal(1),
               "м": Decimal(100), "m": Decimal(100), "米": Decimal(100)},
    "volume": {"мл": Decimal(1), "ml": Decimal(1), "毫升": Decimal(1),
               "л": Decimal(1000), "l": Decimal(1000), "升": Decimal(1000)},
    "mass": {"г": Decimal(1), "g": Decimal(1), "克": Decimal(1),
             "кг": Decimal(1000), "kg": Decimal(1000), "千克": Decimal(1000)},
    "time": {"ч": Decimal(1), "ч.": Decimal(1), "час": Decimal(1), "小时": Decimal(1),
             "мин": Decimal(1) / Decimal(60), "min": Decimal(1) / Decimal(60), "分钟": Decimal(1) / Decimal(60)},
}
_UNIT_ALL = {unit: factor for factors in _UNIT_FACTORS.values() for unit, factor in factors.items()}

# Attribute-name stems mapped to (dimension, canonical unit, hard upper bound).
_NUMERIC_FIELDS: dict[str, tuple[str, str, Decimal]] = {
    "объем": ("volume", "мл", Decimal(500_000)),
    "диаметр": ("length", "см", Decimal(300)),
    "ширина": ("length", "см", Decimal(300)),
    "высота": ("length", "см", Decimal(300)),
    "длина": ("length", "см", Decimal(300)),
    "глубина": ("length", "см", Decimal(300)),
    "толщина": ("length", "мм", Decimal(1000)),
    "вес": ("mass", "г", Decimal(500_000)),
    "масса": ("mass", "г", Decimal(500_000)),
    "время горения": ("time", "ч", Decimal(2000)),
    "время работы": ("time", "ч", Decimal(100_000)),
}

_NUM = r"([0-9]{1,7}(?:[.,][0-9]{1,4})?)"


def _split_label(name: str) -> tuple[str, str]:
    text = _plain(name)
    parts = re.match(r"(.*?)\s*[,，(（]\s*([^\s,，()（）]+)\s*[)）]?\s*$", text)
    if parts:
        return parts[1].strip(), parts[2].strip()
    return text, ""


def numeric_definition(field: dict[str, Any]) -> tuple[str, str, Decimal] | None:
    """Return (dimension, target_unit, maximum) for a numeric-looking attribute."""
    name, unit = _split_label(field.get("name") or "")
    if field.get("kind") not in {"string", "integer", "decimal"} or field.get("multiple"):
        return None
    for stem, (dimension, canonical, maximum) in _NUMERIC_FIELDS.items():
        if name == stem or name.startswith(stem + " ") or name.startswith(stem + ","):
            target = unit if unit in _UNIT_FACTORS[dimension] else canonical
            return dimension, target, maximum
    return None


def _convert(amount: str, source_unit: str, target_unit: str, dimension: str) -> str | None:
    factors = _UNIT_FACTORS.get(dimension) or {}
    if source_unit not in factors or target_unit not in factors:
        return None
    try:
        base = Decimal(amount.replace(",", ".")) * factors[source_unit]
        result = base / factors[target_unit]
    except (InvalidOperation, ZeroDivisionError):
        return None
    if base <= 0:
        return None
    text = format(result.normalize(), "f")
    return text if len(text) <= 12 else None


def _numbers_from_specs(specs: Iterable[tuple[str, str, str, str]], names: set[str],
                        dimension: str, target: str, maximum: Decimal):
    out: list[tuple[str, str, str]] = []
    unit_rx = "|".join(sorted(_UNIT_FACTORS[dimension], key=len, reverse=True))
    for origin, label, raw_value, quote in specs:
        label_name, label_unit = _split_label(label)
        if label_name not in names:
            continue
        match = re.fullmatch(_NUM + rf"\s*({unit_rx})?", _plain(raw_value))
        if not match or _APPROX.search(str(raw_value)):
            continue
        unit = match[2] or label_unit or target
        value = _convert(match[1], unit, target, dimension)
        if value and Decimal(value.replace(",", ".")) <= maximum:
            out.append((value, origin, quote))
    return out


def _numbers_from_text(source: str, origin: str, names: set[str],
                       dimension: str, target: str, maximum: Decimal):
    out: list[tuple[str, str, str]] = []
    if not source:
        return out
    unit_rx = "|".join(sorted(_UNIT_FACTORS[dimension], key=len, reverse=True))
    for raw_line in re.split(r"(?<=[.!?])\s+|\n+|[;；]", source):
        line = _plain(raw_line)
        if not line or _APPROX.search(line) or _NEGATIVE.search(line):
            continue
        for name in names:
            pattern = (
                r"(?<!\w)" + re.escape(name) + r"(?!\w)\s*(?:[:：=—–-]|составляет|равен|is)?\s*"
                + _NUM + rf"\s*({unit_rx})?(?!\w)"
            )
            match = re.search(pattern, line)
            if not match:
                continue
            value = _convert(match[1], match[2] or target, target, dimension)
            if value and Decimal(value.replace(",", ".")) <= maximum:
                out.append((value, origin, raw_line.strip()))
            break
    return out


# ------------------------------------------------------------- lexicon rules
# Attribute-name stem -> [(pattern, official label)]. Labels must exist in the
# real option list; the caller drops anything that does not match.
_LEXICON: dict[str, list[tuple[str, str]]] = {
    "цвет товара": [
        (r"мультиколор|разноцвет|multicolor", "Мультиколор"),
        (r"золот|gold", "Золотой"),
        (r"серебр|silver", "Серебряный"),
        (r"бронз|bronze", "Бронзовый"),
        (r"бел(?:ый|ая|ое|ые)|white", "Белый"),
        (r"черн|black", "Черный"),
        (r"красн|red", "Красный"),
        (r"розов|pink", "Розовый"),
        (r"голуб|light blue", "Голубой"),
        (r"син|blue", "Синий"),
        (r"зелен|green", "Зеленый"),
        (r"желт|yellow", "Желтый"),
        (r"оранж|orange", "Оранжевый"),
        (r"фиолетов|сиренев|purple|violet", "Фиолетовый"),
        (r"бежев|beige", "Бежевый"),
        (r"коричнев|brown", "Коричневый"),
        (r"сер(?:ый|ая|ое|ые)|grey|gray", "Серый"),
        (r"прозрачн|transparent", "Прозрачный"),
    ],
    "аромат": [
        (r"без\s+(?:аромата|запаха)|не\s+ароматизирован|unscented|无香", "Без отдушки"),
        (r"ванил|vanilla|香草", "Ваниль"),
        (r"кокос|coconut|椰子", "Кокос"),
        (r"лаванд|lavender|薰衣草", "Лаванда"),
        (r"мят|mint|薄荷", "Мята"),
        (r"клубник|strawberry|草莓", "Клубника"),
        (r"шоколад|chocolate|巧克力", "Шоколад"),
        (r"цитрус|лимон|апельсин|citrus|lemon|orange", "Цитрус"),
        (r"кориц|cinnamon|肉桂", "Корица"),
        (r"роза|розов(?:ый|ое)\s+аромат|rose", "Роза"),
    ],
    "вид фитиля": [
        (r"деревянн|wood(?:en)?\s*wick", "Деревянный"),
        (r"хлопков|cotton", "Хлопковый"),
        (r"кручен|twisted", "Крученый"),
        (r"металлическ|metal", "Металлический"),
    ],
    "состав свечи": [
        (r"соев|soy", "Соевый воск"),
        (r"пальмов|palm", "Пальмовый воск"),
        (r"парафин|paraffin", "Парафин"),
        (r"стеарин|stearin", "Стеарин"),
        (r"гель|gel", "Гель"),
        (r"пчелин|beeswax", "Пчелиный воск"),
    ],
    "материал подсвечника": [
        (r"металл|metal|сталь|steel|желез", "Металл"),
        (r"дерев|wood", "Дерево"),
        (r"керамик|ceramic", "Керамика"),
        (r"стекл|glass", "Стекло"),
        (r"пластик|plastic", "Пластик"),
        (r"мрамор|marble", "Мрамор"),
        (r"гипс|gypsum", "Гипс"),
    ],
    "материал": [
        (r"нержавеющ| stainless", "Нержавеющая сталь"),
        (r"металл|metal|сталь|steel|желез", "Металл"),
        (r"дерев|wood", "Дерево"),
        (r"пластик|plastic", "Пластик"),
        (r"силикон|silicone", "Силикон"),
        (r"стекл|glass", "Стекло"),
        (r"керамик|ceramic", "Керамика"),
        (r"текстил|ткан|хлопок|cotton|fabric", "Текстиль"),
        (r"бумаг|картон|paper|cardboard", "Бумага"),
        (r"резин|rubber", "Резина"),
    ],
}


def _stem(name: str) -> str:
    return _split_label(name)[0]


def lexicon_candidates(name: str, text: str) -> list[tuple[str, str]]:
    """Return [(official label, matched snippet)] for the attribute's lexicon."""
    name = _stem(name)
    entries = _LEXICON.get(name)
    if entries is None:
        for stem, values in _LEXICON.items():
            if name.startswith(stem):
                entries = values
                break
    if not entries:
        return []
    plain = _plain(text)
    found: list[tuple[str, str]] = []
    for pattern, label in entries:
        match = re.search(pattern, plain)
        if match and all(item[0] != label for item in found):
            found.append((label, match.group(0)))
    return found


# ------------------------------------------------------------------- colours

# Colour adjectives share a stem; Ozon dictionaries list the canonical shade.
_COLOR_ROOTS: tuple[tuple[str, str], ...] = (
    ("серебр", "серебр"), ("золот", "золот"), ("бордов", "бордов"), ("фиолет", "фиолет"),
    ("сирен", "сирен"), ("лилов", "лилов"), ("бирюз", "бирюз"), ("голуб", "голуб"),
    ("розов", "розов"), ("оранж", "оранж"), ("желт", "желт"), ("зелен", "зелен"),
    ("коричн", "коричн"), ("беж", "беж"), ("персик", "персик"), ("молочн", "молочн"),
    ("прозрач", "прозрач"), ("мятн", "мятн"), ("красн", "красн"), ("син", "син"),
    ("бел", "бел"), ("черн", "черн"), ("сер", "сер"), ("хаки", "хаки"),
)


def color_family(text: Any) -> str | None:
    """Map a colour word (or shade adjective) to a shared family stem."""
    token = _plain(text)
    if not token:
        return None
    for root, family in _COLOR_ROOTS:
        if token.startswith(root) or f" {root}" in token:
            return family
    return None


def nearest_option(label: str, options: Iterable[dict[str, Any]]) -> list[int]:
    """Approximate match for shade words: same colour family, unique option only."""
    family = color_family(label)
    if not family:
        return []
    hits = [option["id"] for option in options
            if color_family(option.get("value")) == family]
    return hits[:1] if len(hits) == 1 else []


def match_option(label: str, options: Iterable[dict[str, Any]]) -> list[int]:
    """Resolve a lexicon label to official option ids (exact, prefix, token match)."""
    target = _plain(label)
    if not target:
        return []
    exact, prefix, tokens = [], [], []
    for option in options:
        value = _plain(option.get("value"))
        if not value:
            continue
        if value == target:
            exact.append(option["id"])
        elif len(target) >= 4 and (value.startswith(target) or target.startswith(value[:6])):
            prefix.append(option["id"])
        elif all(word in value for word in target.split()):
            tokens.append(option["id"])
    return exact or prefix or tokens


# ------------------------------------------------------------------- planner

def rule_plan(field: dict[str, Any], sources: dict[str, str],
              specs: Iterable[tuple[str, str, str, str]] = (),
              *, historical_copy: frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """Produce a deterministic value for one attribute, or None to let others decide."""
    aid_name = field.get("name") or ""
    fresh = {key: value for key, value in sources.items() if key not in historical_copy}

    definition = numeric_definition(field)
    if definition:
        dimension, target, maximum = definition
        names = {_stem(aid_name)}
        candidates: list[tuple[str, str, str]] = []
        candidates += _numbers_from_specs(specs, names, dimension, target, maximum)
        for origin in ("description", "sourceDescription", "title", "sourceTitle"):
            candidates += _numbers_from_text(fresh.get(origin, ""), origin, names, dimension, target, maximum)
        unique = {value for value, _, _ in candidates}
        if len(unique) > 1:
            return {"kind": "status", "status": "conflict",
                    "reason": "商品资料给出了不同的数值，需核对实物后填写。"}
        if candidates:
            value, origin, quote = candidates[0]
            return {"kind": "text", "value": value, "origin": origin, "quote": quote[:280]}
        return {"kind": "status", "status": "no_evidence",
                "reason": "需要商品资料里明确标注该项数值与单位，未取得依据。"}

    if field.get("kind") == "dictionary":
        text = " ".join(fresh.get(key, "") for key in ("title", "sourceTitle", "description", "sourceDescription"))
        known = any(_stem(aid_name) == stem or _stem(aid_name).startswith(stem) for stem in _LEXICON)
        if field.get("multiple"):
            labels = [label for label, _ in lexicon_candidates(aid_name, text)]
            if labels:
                return {"kind": "labels", "labels": labels, "origin": "text", "quote": ", ".join(labels)[:280]}
        else:
            found = lexicon_candidates(aid_name, text)
            if found:
                label, snippet = found[0]
                return {"kind": "labels", "labels": [label], "origin": "text", "quote": snippet[:280]}
        if known:
            return {"kind": "status", "status": "no_evidence",
                    "reason": "商品标题与描述没有提到该项，需人工确认后填写，不做推测。"}

    if field.get("kind") in {"string", "text"} and not field.get("multiple"):
        name = _stem(aid_name)
        if name in {"название цвета", "цвет"}:
            match = re.search(r"(?:цвет|оттенок|тон)\s*[№#]?\s*[:\-—]?\s*([\wА-Яа-яЁё0-9 .\"«»-]{2,40})",
                              fresh.get("description", ""), re.I)
            if match and not re.search(r"\bбез\b|не\s+указан", match.group(1), re.I):
                return {"kind": "text", "value": match.group(1).strip(" .\"«»"),
                        "origin": "description", "quote": match.group(0)[:280]}
            return {"kind": "status", "status": "no_evidence",
                    "reason": "商品资料未给出营销色名或色号，保留为空以免编造。"}
    return None
