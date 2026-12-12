"""Plan feature completion from Ozon gaps, product facts and scoped dictionaries."""
from __future__ import annotations

import json

import re
from collections.abc import Callable, Iterable
from decimal import Decimal
from html import unescape
from typing import Any

from ...shared import ozon_client
from ..online_products.attribute_edits import (
    AttributeEditError, dictionary_candidates, field_definition, flat_values, validate_values, values_key,
)

from .attribute_rules import color_family, match_option, nearest_option, numeric_definition, rule_plan
from .rating import attribute_group, attribute_snapshot, positive_id


def _model_dimension_scan(field: dict[str, Any], aliases: set[str],
                          sources: dict[str, str]) -> tuple[set[str], bool]:
    """Collect the numbers the text attaches to this dimension.

    Returns the distinct converted values and whether every hit line was about packaging,
    so the model cannot pick one of two conflicting numbers or borrow a box size.
    The rule layer matches exact attribute names only; inflected forms ("высотой") slip past it.
    """
    from .attribute_rules import _UNIT_FACTORS, _convert

    spec = numeric_definition(field)
    if not spec:
        return set(), False
    dimension, target, _maximum = spec
    unit_rx = "|".join(sorted(_UNIT_FACTORS[dimension], key=len, reverse=True))
    stems = {name.lower()[:5] for name in aliases if len(name) >= 5}
    if not stems:
        return set(), False
    values: set[str] = set()
    hits = packaging_hits = 0
    for text in sources.values():
        for line in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
            low = line.lower()
            found = False
            for stem in stems:
                pattern = (re.escape(stem) + r"\w*[^\d]{0,40}?(\d+(?:[.,]\d+)?)\s*(" + unit_rx + r")?")
                for match in re.finditer(pattern, low):
                    converted = _convert(match.group(1), match.group(2) or target, target, dimension)
                    if converted:
                        values.add(converted)
                        found = True
            if found:
                hits += 1
                if "упаковк" in low:
                    packaging_hits += 1
    return values, bool(hits) and hits == packaging_hits

# Brand and article stay untouched; colour attributes are writable (model may pick the closest official shade).
PROTECTED_IDS = {85, 4389}
MAX_WRITE_FIELDS = 20
MAX_MODEL_FIELDS = 20
MAX_TRACKED_FIELDS = 80
MAX_DICTIONARY_REQUESTS = 32
HASHTAG_ID = 23171
OZON_TYPE_ATTRIBUTE_ID = 8229
OZON_TYPE_DICTIONARY_ID = 1960
CANDLE_DIGITS_ID = 12641
CANDLE_DIGITS_DICTIONARY_ID = 86699133
CAKE_CANDLE_KIND_ID = 23359
CAKE_CANDLE_KIND_DICTIONARY_ID = 124413231
CAKE_CANDLE_OPTION_ID = 972863922
PET_USE_ID = 4958
PET_USE_DICTIONARY_ID = 749
_PET_TOPICS = {"для хорьков", "для собак", "для кошек", "для грызунов", "для птиц", "для кроликов"}
_PET_CARE_TAG = "#уход_за_питомцами"


def identity(row: dict[str, Any]) -> tuple[int, str, int, int]:
    return (positive_id(row.get("id") or row.get("product_id")), str(row.get("offer_id") or ""),
            positive_id(row.get("description_category_id")), positive_id(row.get("type_id")))


def _plain(value: Any) -> str:
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def dimension_lines(data: dict[str, Any]) -> str:
    """后台已录入的尺寸/重量，拼成模型与规则都能读的一行一规格文本。"""
    pattern = re.compile(r"вес|длин|ширин|высот|диаметр|объ[её]м|габарит|размер", re.I)
    lines: list[str] = []
    for row in (data.get("attrs") or [])[:200]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")[:120]
        if not name or not pattern.search(name):
            continue
        raw = [v.get("value") for v in (row.get("values") or []) if isinstance(v, dict)]
        values = [str(v)[:60] for v in (raw or [row.get("value")]) if valid_fact(v)]
        if values:
            lines.append(f"{name}: {' / '.join(values[:2])}")
    lines.extend(_recorded_dimension_lines(data))
    return "\n".join(lines[:12])


def _recorded_dimension_lines(data: dict[str, Any]) -> list[str]:
    """Ozon 卡片包裹尺寸/重量（编辑弹窗那份）+ 商品库尺寸重量，换算成 см/г 后交给模型。

    取值优先级：Ozon attr_info 的包裹数据 → 商品库录过的物流数据 → info 顶层字段。
    逐轴回退，避免某一边缺项时整组丢失；同一轴只出一个值，否则模型侧会判成多值冲突。
    """
    package = data.get("package_dims") if isinstance(data.get("package_dims"), dict) else {}
    catalog = data.get("catalog_dims") if isinstance(data.get("catalog_dims"), dict) else {}
    info = data.get("info") if isinstance(data.get("info"), dict) else {}

    def load(raw: Any) -> float:
        try:
            return float(str(raw).replace(",", ".").strip())
        except (TypeError, ValueError):
            return 0.0

    def cm(mm: Any) -> str:
        value = load(mm) / 10
        if value <= 0:
            return ""
        return f"{value:.1f}".rstrip("0").rstrip(".")

    rows: list[str] = []
    grams = load(package.get("weight_g")) or load(catalog.get("weight_g")) or load(info.get("weight"))
    if grams > 0:
        # 字段名多为「Вес товара」/「Вес товара с упаковкой」，按名首 5 字符匹配，标签要能对上。
        rows.append(f"Вес товара: {grams:.0f} г")
    axes = (("Длина", package.get("length_mm") or catalog.get("length_mm") or info.get("depth")),
            ("Ширина", package.get("width_mm") or catalog.get("width_mm") or info.get("width")),
            ("Высота", package.get("height_mm") or catalog.get("height_mm") or info.get("height")))
    for label, mm in axes:
        value = cm(mm)
        if value:
            rows.append(f"{label}: {value} см")
    sides = [load(x) for _, x in axes]
    if all(side > 0 for side in sides):
        volume = sides[0] * sides[1] * sides[2] / 1000  # мм³ → мл
        # 只给一个体积值：再补 Ozon volume_weight 会让同一维度出现两个数，被判多值冲突。
        rows.append(f"Объем (габариты): {volume:.0f} мл")
    return rows


def source_texts(data: dict[str, Any], source: dict[str, Any]) -> dict[str, str]:
    info = data["info"]
    return {key: unescape(re.sub(r"</?(?:p|li|div|br)\b[^>]{0,120}>", "\n", value[:8000], flags=re.I)).strip()
            for key, value in {
                "title": info.get("name"),
                "description": data["description"].get("description") or info.get("description"),
                "sourceTitle": source.get("title"), "sourceDescription": source.get("description"),
                "dimensions": dimension_lines(data),
            }.items() if isinstance(value, str) and value.strip()}


def _specs(text: str) -> list[tuple[str, str, str]]:
    rows = []
    for line in re.split(r"[\n\r;；]", text):
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) == 2:
            name, value = parts[0].strip(" \t•-*"), parts[1].strip().rstrip(".")
            if 1 <= len(name) <= 120 and valid_fact(value):
                rows.append((_plain(name), value, line.strip()))
    return rows


def valid_fact(value: Any) -> bool:
    return (isinstance(value, str) and 1 <= len(value) <= 160 and bool(value.strip())
            and not any(c in value for c in "<>\0\n\r") and not re.search(r"https?://", value, re.I)
            and _plain(value) not in {"n/a", "unknown", "нет данных", "не указано", "неизвестно", "不详", "未知", "-"})


# Product-title rules require an explicit unit and a product bundle, not an arbitrary digit.
_PACK_COUNT = re.compile(r"(?<![\w\d.,/–—-])([1-9][0-9]{0,3})\s*(?:шт(?:\.?)(?!\w)|pcs?\b|pieces?\b|[件个只支])", re.I)
_PACK_WORD = re.compile(r"\b(?:набор\w*|комплект\w*|упаковк\w*|set|pack)\b|[套组]装", re.I)
_LED_CANDLE = re.compile(r"\b(?:(?:светодиодн\w*|led)[ -]+(?:электронн\w*\s+)?свеч(?:а|и|ей|у|ек)|свеч(?:а|и|ей|у|ек)\s+(?:светодиодн\w*|led))\b|LED(?:电子|仿真)?蜡烛", re.I)
_TITLE_UNCERTAIN = re.compile(r"\b(?:для|без|не|аналог|совместим\w*|вариант\w*|или|without|only|or)\b|适用|可选|不含|仅供", re.I)


def _title_fact(field: dict[str, Any], title: str) -> tuple[str, str] | None:
    if not title or len(title) > 280 or _TITLE_UNCERTAIN.search(title) or "?" in title:
        return None
    led_candle = _LED_CANDLE.search(title)
    if field["id"] == 10019 and field["kind"] == "dictionary" and led_candle:
        return "Светодиодная", led_candle.group(0)
    name = _plain(field["name"])
    pack = field["id"] == 4384 and field["kind"] == "string"
    count_field = (field["kind"] == "integer" and name in {
        "количество в упаковке", "количество в наборе", "количество предметов в наборе",
        "количество предметов в комплекте", "количество в упаковке, шт", "количество в комплекте, шт",
    })
    if not pack and not count_field:
        return None
    counts = list(_PACK_COUNT.finditer(title))
    if len(counts) != 1:
        return None
    count = counts[0]
    tail = title[count.end():].strip(" .,!。 ")
    before = title[:count.start()]
    if not (_PACK_WORD.search(before) or (not tail and before.rstrip().endswith((",", "-", "–", "—", "，")))):
        return None
    if re.search(r"(?:\b(?:до|от|по|up to|from)\s*|\d\s*[-–—x×+/]\s*)$", before, re.I):
        return None
    if count_field:
        return count[1], title
    if led_candle:
        return f"Светодиодные свечи — {count[1]} шт.", title
    return f"{count[1]} шт.", title


def _hashtag_fact(snapshot: dict[str, Any], by_id: dict[int, dict[str, Any]]) -> tuple[str, str] | None:
    # A theme may come from a verified platform characteristic, not a guessed product specification.
    candle = by_id.get(CAKE_CANDLE_KIND_ID, {})
    if positive_id(candle.get("dictionary_id")) == CAKE_CANDLE_KIND_DICTIONARY_ID:
        flat, values = flat_values(snapshot, CAKE_CANDLE_KIND_ID)
        if flat and len(values) == 1 and values[0]["dictionary_value_id"] == CAKE_CANDLE_OPTION_ID:
            return "#декор_праздника", "Тип свечей: Свечи для торта"
    definition = by_id.get(PET_USE_ID, {})
    if positive_id(definition.get("dictionary_id")) != PET_USE_DICTIONARY_ID:
        return None
    is_flat, values = flat_values(snapshot, PET_USE_ID)
    if not is_flat:
        return None
    evidence = next((v["value"] for v in values if v["dictionary_value_id"] and _plain(v["value"]) in _PET_TOPICS), "")
    return (_PET_CARE_TAG, f"{definition.get('name') or 'Предназначено для'}: {evidence}") if evidence else None


# Use complete sentences for verification; short model quotes cannot hide a negation or qualifier.
_MODEL_NEGATIVE = re.compile(r"\b(?:не|якобы|например|вместо|либо|или|может|optional|without|not|or)\b|可能|可选|不确定", re.I)
_MODEL_CLAUSE = r"\s*(?:[:：–—=]|\bэто\b|\bis\b|为|是)\s*"
_OTHER_SUBJECT = re.compile(r"\b(?:упаковк\w*|коробк\w*|аксессуар\w*|чех\w*|имитац\w*|аналог\w*)\b|包装|纸箱|仿制", re.I)


def _clauses(text: str) -> list[str]:
    return re.split(r"[\n\r;；!?。]|\.(?=\s|$)", text)


_CANDLE_NUMBER = re.compile(r"\b(?:цифр(?:а|ы|у|ой)\s*[:№]?\s*|in\s+(?:the\s+)?shape\s+of\s+(?:the\s+)?number\s*[:#]?\s*)([0-9]{1,2})(?![\w/]|\s*(?:[-–—xх×+/,]|и\b|and\b)\s*\d|[.,]\d)", re.I)
_CANDLE_OBJECT = re.compile(r"\b(?:свеч(?:а|и|у|ой|ей|ек)|топпер\w*|candles?|toppers?)\b", re.I)
_DIGIT_OPTION = re.compile(r"цифра\s+([0-9])", re.I)


def _candle_numbers(sources: dict[str, str]) -> list[tuple[str, str, str]]:
    facts = []
    for origin, text in sources.items():
        for clause in _clauses(text):
            if not (_CANDLE_OBJECT.search(clause) and not _MODEL_NEGATIVE.search(clause) and not _OTHER_SUBJECT.search(clause)):
                continue
            for hit in _CANDLE_NUMBER.finditer(clause):
                facts.append((hit[1], origin, clause.strip()))
    return facts


def _digit_choices(number: str, options: list[dict[str, Any]]) -> list[int]:
    by_digit: dict[str, set[int]] = {}
    for candidate in options:
        if m := _DIGIT_OPTION.fullmatch(_plain(candidate["value"])):
            by_digit.setdefault(m[1], set()).add(candidate["id"])
    # Do not encode repeated digits as a single digit or silently omit a missing option.
    if len(set(number)) != len(number) or any(len(by_digit.get(digit, ())) != 1 for digit in number):
        return []
    result = [next(iter(by_digit[digit])) for digit in number]
    return result if len(set(result)) == len(number) else []


def _natural_fact(field: dict[str, Any], value: str, clause: str, titles: tuple[str, ...]) -> bool:
    # Requiring a grammatical product assertion allows common prose without treating an isolated keyword as proof.
    text = _plain(clause)
    chosen = _plain(value)
    label = _plain(field["name"])
    if _OTHER_SUBJECT.search(text) or re.search(r"\b(?:без|для другого|совместим\w*|отдельно)\b|不含|另购", text):
        return False
    part = re.escape(chosen)
    nouns = {match.group() for title in titles if (match := re.match(r"[а-я]{4,}", _plain(title)))}
    # A natural phrase must describe this product, not an accessory or the item it is made for.
    subject = r"^(?:(?:этот|эта|это|данный|данная|данное)\s+)?(?:товар|изделие"
    if nouns:
        subject += "|" + "|".join(re.escape(noun) for noun in sorted(nouns))
    subject += r")\s+"
    if "материал" in label and field["kind"] in ("dictionary", "string"):
        if chosen in {"волокно", "fibers", "fiber"}:
            part = r"волок[он][а-я]*|fibers?"
        elif chosen == "сталь":
            part = r"стал[ьи]"
        return bool(re.search(subject + r"(?:изготовлен\w*|сделан\w*|сплетен\w*|выполнен\w*)\s+из\s+(?:[а-я]+\s+){0,3}(?:" + part + r")(?!\w)", text))
    if ("установк" in label or "размещен" in label or "креплен" in label) and chosen in {"подвесная", "подвесной", "подвесное"}:
        return bool(re.search(subject + r"(?:можно\s+подвесить|подвешивается|предназначен\w*\s+для\s+подвешивания)\b", text)
                    or re.match(r"^(?:его|её|ее)\s+можно\s+подвесить\b", text))
    if field["id"] == 4384 and field["kind"] == "string":
        return bool(re.search(r"\b(?:в\s+комплект\s+вход\w*|в\s+комплекте|комплект\s+включает)\s+" + part + r"(?=$|[ ,.;])", text))
    return False


_DIMENSION_ALIASES = {
    "высота": r"высота(?:\s+(?:изделия|товара))?|в\s+высоту|высотой|product height|height|(?:商品|产品)?高度",
    "ширина": r"ширина(?:\s+(?:изделия|товара))?|в\s+ширину|шириной|product width|width|(?:商品|产品)?宽度",
    "длина": r"длина(?:\s+(?:изделия|товара))?|в\s+длину|длиной|product length|length|(?:商品|产品)?长度",
    "длина большей стороны": r"длина\s+большей\s+стороны|длинная\s+сторона|longer side|长边",
    "длина меньшей стороны": r"длина\s+меньшей\s+стороны|короткая\s+сторона|shorter side|短边",
}
_UNITS_CM = {"мм": Decimal("0.1"), "mm": Decimal("0.1"), "毫米": Decimal("0.1"),
             "см": Decimal(1), "cm": Decimal(1), "厘米": Decimal(1),
             "м": Decimal(100), "m": Decimal(100), "米": Decimal(100)}
_UNITS = "|".join(sorted(_UNITS_CM, key=len, reverse=True))
_MEASURE = r"(\d{1,7}(?:[.,]\d{1,4})?)\s*(" + _UNITS + r")(?!\w)"


def _dimension_label(field: dict[str, Any]) -> tuple[str, str] | None:
    name, _, unit = _plain(field["name"]).partition(",")
    if field["kind"] in {"integer", "decimal"} and name in _DIMENSION_ALIASES and unit.strip() in _UNITS_CM:
        return _DIMENSION_ALIASES[name], unit.strip()
    return None


def _dimension_value(clause: str, definition: tuple[str, str]) -> str | None:
    label, unit = definition
    if _MODEL_NEGATIVE.search(clause) or _OTHER_SUBJECT.search(clause) or re.search(
        r"\b(?:до|примерно|около|from|about|approx)\b|约|左右|[×xх]\s*\d|\d\s*[-–]\s*\d", clause, re.I
    ):
        return None
    text = _plain(clause)
    # The measured axis must be explicit; never use an unlabelled number from a different dimension.
    m = re.search(r"(?<!\w)(?:" + label + r")(?!\w)\s*(?:[:：=—–]|составляет|is)?\s*" + _MEASURE, text)
    if m is None:
        m = re.search(_MEASURE + r"\s+(?:" + label + r")(?!\w)", text)
    if m is None:
        return None
    amount = Decimal(m[1].replace(",", ".")) * _UNITS_CM[m[2]] / _UNITS_CM[unit]
    return format(amount.normalize(), "f") if amount > 0 else None



# Ozon's top-level dimensions and weight are shipping/package measurements.
_PACKAGE_FIELDS = {
    "height": {"высота упаковки", "высота в упаковке", "package height", "包装高度", "包装高"},
    "width": {"ширина упаковки", "ширина в упаковке", "package width", "包装宽度", "包装宽"},
    "depth": {"длина упаковки", "длина в упаковке", "глубина упаковки", "package length", "package depth", "包装长度", "包装长", "包装深度"},
    "weight": {"вес в упаковке", "вес с упаковкой", "вес брутто", "масса брутто", "gross weight", "packaged weight", "包装重量", "含包装重量", "毛重"},
}
# BCS fills these ordinary numeric scoring gaps from the same Ozon card's package dimensions.
# Both side-length labels use depth (length), not min/max across the three axes.
_BCS_PACKAGE_DIMENSION_FIELDS = {
    "height": {"высота", "высота изделия", "высота товара", "height", "product height", "高度", "商品高度", "产品高度"},
    "width": {"ширина", "ширина изделия", "ширина товара", "width", "product width", "宽度", "商品宽度", "产品宽度"},
    "depth": {
        "длина", "длина изделия", "длина товара", "глубина", "глубина изделия", "глубина товара",
        "длина большей стороны", "длина меньшей стороны", "длинная сторона", "короткая сторона",
        "length", "product length", "depth", "product depth", "longer side", "shorter side",
        "长度", "商品长度", "产品长度", "深度", "长边", "短边", "较大边的长度", "较小边的长度", "较长边的长度", "较短边的长度",
    },
}
_UNITS_GRAMS = {"г": Decimal(1), "g": Decimal(1), "克": Decimal(1),
                "кг": Decimal(1000), "kg": Decimal(1000), "千克": Decimal(1000), "公斤": Decimal(1000)}
_POSITIVE_MEASUREMENT = r"([0-9]{1,8}(?:[.,][0-9]{1,4})?)"


def _measurement(raw: Any, source_unit: str, target_unit: str, units: dict[str, Decimal], *, maximum: Decimal) -> str | None:
    match = re.fullmatch(_POSITIVE_MEASUREMENT, _plain(raw))
    if not match or source_unit not in units or target_unit not in units:
        return None
    base = Decimal(match[1].replace(",", ".")) * units[source_unit]
    return format((base / units[target_unit]).normalize(), "f") if 0 < base <= maximum else None


def _package_definition(raw: dict[str, Any], field: dict[str, Any], *,
                        fields: dict[str, set[str]] = _PACKAGE_FIELDS) -> tuple[str, str] | None:
    if field["kind"] not in {"integer", "decimal"} or field["multiple"]:
        return None
    found = set()
    for label in (raw.get("name"), raw.get("name_zh")):
        parts = re.fullmatch(r"(.*?)\s*[,，(（]\s*([\w]+)\s*[)）]?", _plain(label))
        if parts:
            for axis, names in fields.items():
                units = _UNITS_GRAMS if axis == "weight" else _UNITS_CM
                if parts[1] in names and parts[2] in units:
                    found.add((axis, units[parts[2]], parts[2]))
    if found and len({(axis, multiplier) for axis, multiplier, _ in found}) == 1:
        axis, _, unit = sorted(found)[0]
        return axis, unit
    return None


def _package_candidates(definition: tuple[str, str], snapshot: dict[str, Any],
                        specs: Iterable[tuple[str, str, str, str]] = (),
                        historical_copy: frozenset[str] = frozenset()) -> list[tuple[str, str, str]]:
    axis, unit = definition
    units, key, limit = ((_UNITS_GRAMS, "weight_unit", Decimal(100_000)) if axis == "weight"
                         else (_UNITS_CM, "dimension_unit", Decimal(300)))
    unit_rx = "|".join(sorted(units, key=len, reverse=True))
    options = []
    source_unit = _plain(snapshot.get(key))
    if value := _measurement(snapshot.get(axis), source_unit, unit, units, maximum=limit):
        options.append((value, "ozonPackage", f"Ozon 包装 {axis}={snapshot[axis]} {source_unit}"))
    for origin, label, raw_value, quote in specs:
        if origin in historical_copy:
            continue
        # An explicit unit can sit on the label or the value. A range/approximation is not a measurement.
        label_parts = re.fullmatch(r"(.*?)\s*[,，(（]\s*(\w+)\s*[)）]?", label)
        label_unit = label_parts[2] if label_parts else ""
        name = label_parts[1] if label_parts else label
        match = re.fullmatch(_POSITIVE_MEASUREMENT + rf"\s*({unit_rx})?", _plain(raw_value))
        if name not in _PACKAGE_FIELDS[axis] or not match or (label_unit and match[2] and units.get(label_unit) != units[match[2]]):
            continue
        if value := _measurement(match[1], match[2] or label_unit, unit, units, maximum=limit):
            options.append((value, origin, quote))
    return options


def _quote_matches(quote: str, clause: str) -> bool:
    needle = _plain(quote).strip(" .,!。！？")
    return bool(needle and re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", _plain(clause)))


def _named_match(label: str, text: str) -> re.Match[str] | None:
    return re.fullmatch(re.escape(label) + r"(?:\s+изделия|\s+товара)?" + _MODEL_CLAUSE + r"(.{1,160})", text)


def _dictionary_observation(proposal: dict[str, Any], field: dict[str, Any], aliases: tuple[str, ...],
                            sources: dict[str, str], options: list[dict[str, Any]]) -> tuple[list[int], str, str] | None:
    selected = proposal.get("option_ids")
    labels = {v["id"]: v["value"] for v in options}
    if (field["kind"] != "dictionary" or not isinstance(selected, list) or not selected
            or len(selected) > min(field["maxValues"], 5) or any(type(k) is not int or k not in labels for k in selected)
            or len(set(selected)) != len(selected)):
        return None
    source = proposal.get("source")
    quote = proposal.get("quote")
    observed = proposal.get("observed_values")
    if (not isinstance(source, str) or not valid_fact(quote) or not isinstance(observed, list)
            or len(observed) != len(selected) or not all(valid_fact(v) for v in observed)):
        return None
    for key, value in zip(selected, observed):
        exact = {oid for oid, label in labels.items() if _plain(label) == _plain(value)}
        if exact and exact != {key}:
            return None
    # Do not accept a selective quote when another source explicitly gives a competing value.
    for text in sources.values():
        for clause in _clauses(text):
            normalized = _plain(clause).strip(" .,!。")
            named = next((m[1] for alias in aliases if (m := _named_match(alias, normalized))), "")
            if named and (_MODEL_NEGATIVE.search(clause) or not all(_quote_matches(v, named) for v in observed)):
                return None
    for clause in _clauses(sources.get(source, "")):
        # The model may quote a whole sentence or a whole block (title, known_facts list) while the
        # source is split into clauses here; accept when either side contains the other.
        matched = _quote_matches(quote, clause) or (
            len(_plain(clause)) >= 12 and _quote_matches(clause, quote))
        if not matched or _MODEL_NEGATIVE.search(clause) or _OTHER_SUBJECT.search(clause):
            continue
        normalized = _plain(clause).strip(" .,!。")
        named = next((m[1] for alias in aliases if (m := _named_match(alias, normalized))), "")
        titles = (sources.get("title", ""), sources.get("sourceTitle", ""))
        # The model selects a canonical option from the scoped dictionary. Its observed value
        # must be a literal product fact; this permits normalization/translation, not invented evidence.
        if any(not _quote_matches(v, clause) for v in observed):
            continue
        if any(set(re.findall(r"\d+", labels[key])) - set(re.findall(r"\d+", clause)) for key in selected):
            continue
        if any(not all(marker in normalized for marker in re.findall(r"искусственн|натуральн|нержавеющ", _plain(labels[key]))) for key in selected):
            continue
        if all((named and _quote_matches(v, named)) or _natural_fact(field, v, clause, titles)
               or _natural_fact(field, labels[key], clause, titles)
               for key, v in zip(selected, observed)):
            return selected, source, clause.strip()
    return None


def _ground_proposal(proposal: Any, field: dict[str, Any], aliases: tuple[str, ...], sources: dict[str, str]) -> tuple[str, str, str] | None:
    if not isinstance(proposal, dict):
        return None
    source, quote, value = (proposal.get(key) for key in ("source", "quote", "value"))
    if not isinstance(source, str) or not valid_fact(quote) or not valid_fact(value):
        return None
    if not re.search(r"[^\d\W]", value) and not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", value):
        return None
    if field["id"] == 4384 and (_PACK_COUNT.fullmatch(value) or value.isdecimal() or _plain(value) in {"нет", "无"}):
        return None
    dimension = _dimension_label(field)
    if dimension:
        hits = {(k, clause, amount) for k, text in sources.items() for clause in _clauses(text)
                if (amount := _dimension_value(clause, dimension)) is not None}
        if len({hit[2] for hit in hits}) > 1:
            return None
        for key, clause, amount in sorted(hits):
            if source == key and _quote_matches(quote, clause) and re.fullmatch(r"\d{1,7}(?:[.,]\d{1,4})?", value) and Decimal(value.replace(",", ".")) == Decimal(amount):
                return amount, source, clause.strip()
    supporting = ""
    for key, text in sources.items():
        for clause in _clauses(text):
            normalized = _plain(clause).strip(" .,!。")
            quote_matches = key == source and _quote_matches(quote, clause)
            for label in aliases:
                fact = _named_match(label, normalized)
                if not fact:
                    continue
                if fact[1] != _plain(value) or _MODEL_NEGATIVE.search(clause) or _OTHER_SUBJECT.search(fact[1]):
                    return None
                if quote_matches:
                    supporting = clause.strip()
            if quote_matches and not _MODEL_NEGATIVE.search(clause) and _natural_fact(field, value, clause, (sources.get("title", ""), sources.get("sourceTitle", ""))):
                supporting = clause.strip()
    return (value, source, supporting) if supporting else None


def build_plan(data: dict[str, Any], rating: dict[str, Any], credentials: dict[str, str], *,
               source: dict[str, Any] | None = None,
               propose: Callable[[dict[str, Any]], dict[str, Any]] | None = None, image_count: int = 0,
               historical_copy: frozenset[str] = frozenset(),
               ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    other = attribute_group(rating)
    report: dict[str, Any] = {"fields": [], "readyCount": 0, "readyRecommendedCount": 0,
                              "recommendedCount": 0, "improveAtLeast": None}
    if other is None:
        report["message"] = "未取得 Ozon 其他属性评分明细，本次未按估分猜测字段。"
        report["status"] = "unavailable"
        return [], report
    rows = other.get("improve_attributes") or []
    names = {aid: str(row.get("name") or "") for row in rows if isinstance(row, dict)
             and (aid := positive_id(row.get("id")))} if isinstance(rows, list) else {}
    group_snapshot = attribute_snapshot(rating) or {}
    report.update(improveAtLeast=group_snapshot.get("improveAtLeast"), recommendedCount=len(names), status="planned")
    if group_snapshot.get("rating") == 100:
        report.update(status="already_max", message="Ozon 其他属性组已满分，本次跳过属性写入。")
        return [], report
    snapshot = data["attr_info"]
    product_id, offer, category, type_id = identity(snapshot)
    if not all((product_id, offer, category, type_id)) or (product_id, offer) != identity(data["info"])[:2] or not isinstance(snapshot.get("attributes"), list):
        raise ValueError("商品标识、类目或属性快照不一致")
    schema = ozon_client.get_category_attributes(category, type_id, language="DEFAULT", **credentials).get("result")
    if not isinstance(schema, list) or not schema:
        raise ValueError("Ozon 未返回类目属性定义")
    by_id = {aid: raw for raw in schema if isinstance(raw, dict) and (aid := positive_id(raw.get("id") or raw.get("attribute_id")))}
    source = source or {}
    sources = source_texts(data, source)
    specs = [(key, *row) for key, text in sources.items() for row in _specs(text)]
    # Accept source attribute labels, not dictionary IDs from a different catalog or product.
    source_lines: list[str] = []
    source_attrs = source.get("attributes")
    for attr in (source_attrs[:200] if isinstance(source_attrs, list) else []):
        if not isinstance(attr, dict):
            continue
        name = attr.get("name") or attr.get("nameRu") or attr.get("nameZh") or attr.get("name_zh")
        vals = attr.get("values")
        values = [entry.get("value") for entry in vals if isinstance(entry, dict)] if isinstance(vals, list) else []
        if not values:
            values = [attr.get("value")]
        if isinstance(name, str) and 1 <= len(name) <= 120 and all(valid_fact(value) for value in values) and len(values) <= 4:
            joined = " | ".join(values)
            line = f"{name}: {joined}"
            specs.append(("sourceSpecs", _plain(name), joined, line))
            source_lines.append(line)
    if source_lines:
        sources["sourceSpecs"] = "\n".join(source_lines)

    # Ozon score gaps get the available planning/model budget before unrelated required blanks.
    required = {aid for aid, raw in by_id.items() if raw.get("is_required") and flat_values(snapshot, aid) == (True, [])}
    ids = [*names, *(aid for aid in by_id if aid in required and aid not in names)]
    report["omittedCount"] = max(0, len(ids) - MAX_TRACKED_FIELDS)
    output, unresolved = [], []
    decisions: dict[int, dict[str, Any]] = {}
    requests = 0
    offered: dict[int, list[dict[str, Any]]] = {}

    def accept(field: dict[str, Any], text: str, origin: str, quote: str, option_ids: list[int] | None = None) -> None:
        nonlocal requests
        item = decisions[field["id"]]
        item.update(source=origin, evidence=quote[:280])
        tokens = [val.strip() for val in re.split(r"[|、]", text) if val.strip()] if option_ids is None else []
        if option_ids is None and (not tokens or len(tokens) > min(field["maxValues"], 5) or not all(valid_fact(token) for token in tokens)):
            item.update(status="invalid", reason="原文值不符合字段类型或单选/多选数量限制。")
            return
        selected, labels = [], []
        try:
            if option_ids is not None:
                options_by_id = {o["id"]: o["value"] for o in offered.get(field["id"], [])}
                values = validate_values(field, option_ids, set(options_by_id))
                item.update(status="ready", reason="已通过类目和值校验。",
                            values=[options_by_id[key] for key in option_ids], dictionaryIds=option_ids)
                output.append({"id": field["id"], "complex_id": 0, "values": values, "kind": field["kind"]})
                return
            for token in tokens:
                if field["kind"] != "dictionary":
                    selected.append(token)
                    continue
                from_options = {v["id"]: v for v in offered.get(field["id"], []) if _same_word(v["value"], token)}
                if len(from_options) == 1:
                    choice = next(iter(from_options.values()))
                    selected.append(choice["id"])
                    labels.append(choice["value"])
                    continue
                if requests >= MAX_DICTIONARY_REQUESTS:
                    item.update(status="limited", reason="达到本次 Ozon 字典查询上限。")
                    return
                requests += 1
                language = "ZH_HANS" if re.search(r"[\u3400-\u9fff]", token) else "DEFAULT"
                matches = {v["id"]: v for v in dictionary_candidates(category, type_id, field["id"], credentials, token, language)
                           if _same_word(v["value"], token)}
                if len(matches) != 1:
                    item.update(status="dictionary_mismatch", reason="本类目官方字典中没有唯一匹配值。")
                    return
                choice = next(iter(matches.values()))
                selected.append(choice["id"])
                labels.append(choice["value"])
            values = validate_values(field, selected, set(selected) if labels else set())
        except ozon_client.OzonAPIError:
            item.update(status="dictionary_unavailable", reason="Ozon 字典暂未返回，保留该属性。")
        except AttributeEditError:
            item.update(status="invalid", reason="原文值不符合字段类型或单选/多选数量限制。")
        else:
            item.update(status="ready", reason="已通过类目和值校验。", values=labels or [v["value"] for v in values])
            if labels:
                item["dictionaryIds"] = selected
            output.append({"id": field["id"], "complex_id": 0, "values": values, "kind": field["kind"]})

    def _apply_rule(field: dict[str, Any], plan: dict[str, Any], row: dict[str, Any]) -> bool:
        """Land a deterministic rule result; dictionary labels resolve against real options.

        Returns False when the rule found nothing writable, so the field still reaches the model.
        """
        nonlocal requests
        if plan["kind"] == "status":
            if plan["status"] == "no_evidence":
                return False
            row.update(status=plan["status"], reason=plan["reason"])
            return True
        if plan["kind"] == "text":
            accept(field, plan["value"], plan["origin"], plan["quote"])
            return row.get("status") == "ready"
        options = offered.get(field["id"])
        if options is None and field["kind"] == "dictionary" and requests < MAX_DICTIONARY_REQUESTS:
            requests += 1
            try:
                options = [v for v in dictionary_candidates(category, type_id, field["id"], credentials, language="DEFAULT")
                           if valid_fact(v["value"])]
            except (ozon_client.OzonAPIError, ValueError):
                options = []
            offered[field["id"]] = options
        options = options or []
        row["optionCount"] = len(options)
        resolved: list[int] = []
        for label in plan["labels"]:
            for key in match_option(label, options):
                if key not in resolved:
                    resolved.append(key)
                    break
        if not resolved:
            return False
        accept(field, "", plan["origin"], plan["quote"], resolved[: min(field["maxValues"], 5)])
        return row.get("status") == "ready"

    for aid in ids[:MAX_TRACKED_FIELDS]:
        raw = by_id.get(aid, {})
        row = {"id": aid, "name": names.get(aid) or raw.get("name") or str(aid),
               "recommended": aid in names, "required": aid in required}
        decisions[aid] = row
        field = field_definition(raw, allow_hashtags=aid == HASHTAG_ID)
        editable, previous = flat_values(snapshot, aid)
        if previous:
            row.update(status="preserved", reason="线上已有值，保留原值。")
        elif aid == 4382 and raw.get("is_aspect"):
            row.update(status="unsupported", reason="该类目将商品净尺寸用于区分变体，需核对实物长宽高后手动填写；包装尺寸不用于此项。")
        elif not field or aid in PROTECTED_IDS or raw.get("is_aspect") or not editable or field["kind"] == "url":
            row.update(status="unsupported", reason="当前类目无此可写字段，或属于变体/受保护属性。")
        elif package := _package_definition(raw, field):
            candidates = _package_candidates(package, snapshot, specs, historical_copy)
            if len({value for value, _, _ in candidates}) > 1:
                row.update(status="conflict", reason="同商品的包装规格资料不一致，请核对实物。")
            elif candidates:
                accept(field, *candidates[0])
            else:
                row.update(status="no_evidence", reason="包装字段需要同商品的轴向、重量和单位，未取得匹配依据。")
        elif ((dimension := _package_definition(raw, field, fields=_BCS_PACKAGE_DIMENSION_FIELDS))
              and (candidates := _package_candidates(dimension, snapshot))):
            accept(field, *candidates[0])
            if row["status"] == "ready":
                row["reason"] = "按 Ozon 商品卡现有长宽高换算，补入空白尺寸属性。"
        elif (aid == OZON_TYPE_ATTRIBUTE_ID and field["kind"] == "dictionary" and not field["multiple"]
              and positive_id(raw.get("dictionary_id")) == OZON_TYPE_DICTIONARY_ID):
            if requests >= MAX_DICTIONARY_REQUESTS:
                row.update(status="limited", reason="达到本次 Ozon 字典查询上限。")
                continue
            requests += 1
            try:
                options = dictionary_candidates(category, type_id, aid, credentials, language="DEFAULT")
            except (ozon_client.OzonAPIError, ValueError):
                row.update(status="dictionary_unavailable", reason="暂未查到 Ozon 商品类型字典。")
                continue
            offered[aid] = [v for v in options if v["id"] == type_id and valid_fact(v["value"])]
            if len(offered[aid]) == 1:
                label = offered[aid][0]["value"]
                row.update(status="platform_classified", source="ozonType", evidence=f"Ozon type_id={type_id}；{label}",
                           values=[label], reason="当前平台分类已确定；这不是可新增的评分属性，不重复提交。")
            else:
                row.update(status="no_dictionary_match", reason="同类目官方候选未确认当前商品 type_id，不改分类。")
        elif (aid == CANDLE_DIGITS_ID and field["kind"] == "dictionary" and field["multiple"]
              and positive_id(raw.get("dictionary_id")) == CANDLE_DIGITS_DICTIONARY_ID):
            options = []
            if requests >= MAX_DICTIONARY_REQUESTS:
                row.update(status="limited", reason="达到本次 Ozon 字典查询上限。")
                continue
            requests += 1
            try:
                options = dictionary_candidates(category, type_id, aid, credentials, language="DEFAULT")
            except (ozon_client.OzonAPIError, ValueError):
                row.update(status="dictionary_unavailable", reason="暂未取得数字蜡烛的官方字典。")
                continue
            offered[aid] = options
            row["optionCount"] = len(options)
            explicit = _candle_numbers({k: v for k, v in sources.items() if k not in historical_copy})
            preview = _candle_numbers({k: v for k, v in sources.items() if k in historical_copy})
            if len({v[0] for v in explicit}) > 1:
                row.update(status="conflict", reason="原始商品资料给出了不同数字，需核对当前款式。")
            elif explicit:
                number, origin, clause = explicit[0]
                selected = _digit_choices(number, options)
                if selected:
                    accept(field, "", origin, clause, selected)
                else:
                    row.update(status="no_dictionary_match", reason="平台数字选项无法完整表示原文数字，未提交。")
            elif preview and len({v[0] for v in preview}) == 1:
                number, origin, clause = preview[0]
                selected = _digit_choices(number, options)
                if selected:
                    row.update(status="needs_review", source=origin, evidence=clause[:280], dictionaryIds=selected,
                               values=[v["value"] for key in selected for v in options if v["id"] == key],
                               reason="数字可映射到官方多选；线上文案曾被优化，先核对本 SKU 实物图再确认。")
                else:
                    row.update(status="no_dictionary_match", reason="平台数字选项无法完整表示该数字，未提交。")
            else:
                row.update(status="no_evidence", reason="型号中的数字不代表蜡烛造型；需要原始规格或同款商品图。")
                unresolved.append((field, raw, ()))
        elif aid == HASHTAG_ID:
            topic = _hashtag_fact(snapshot, by_id)
            if field["kind"] == "string" and not field["multiple"] and topic:
                accept(field, topic[0], "onlineAttribute", topic[1])
            else:
                row.update(status="no_evidence", reason="没有足够依据生成符合类目的主题标签，保留原值。")
        else:
            aliases = tuple(dict.fromkeys(_plain(name) for name in (raw.get("name"), raw.get("name_zh"), names.get(aid)) if name))
            hits = {_plain(value): (value, origin, quote) for origin, label, value, quote in specs if label in aliases }
            # An explicit same-product specification is preferred, but conflicting named specifications are not guessed.
            explicit_accessories = aid == 4384 and "без дополнительной комплектации" in _plain(raw.get("description"))
            if len(hits) > 1:
                row.update(status="conflict", reason="商品资料中同字段的值不一致。")
            elif hits:
                value, origin, quote = next(iter(hits.values()))
                if explicit_accessories and (_PACK_COUNT.fullmatch(value) or value.isdecimal() or _plain(value) in {"нет", "无"}):
                    row.update(status="no_evidence", reason="套装内容需列明随商品附带的物品，仅有数量或无配件不填写。")
                else:
                    accept(field, value, origin, quote)
            elif explicit_accessories:
                row.update(status="no_evidence", reason="未找到随商品附带的物品清单。Ozon 此字段不是销售数量，无附带物品可留空。")
                if aliases:
                    unresolved.append((field, raw, aliases))
            else:
                title_hits = [(value, key, quote) for key in ("title", "sourceTitle")
                              if (fact := _title_fact(field, sources.get(key, ""))) for value, quote in [fact]]
                if len({_plain(hit[0]) for hit in title_hits}) > 1:
                    row.update(status="conflict", reason="原商品标题与线上标题的规格不一致。")
                elif title_hits:
                    accept(field, *title_hits[0])
                elif rule := rule_plan(field, sources, specs, historical_copy=historical_copy):
                    if not _apply_rule(field, rule, row):
                        row.update(status="no_evidence",
                                   reason="规则未找到可核对的取值，交给模型按图文给出最接近的值。")
                        if aliases:
                            unresolved.append((field, raw, aliases))
                else:
                    row.update(status="no_evidence", reason="未找到适用且能核对的商品规格。")
                    if aliases:
                        unresolved.append((field, raw, aliases))

    ready_recommended = sum(field["id"] in names for field in output)
    model_fields = unresolved[:MAX_MODEL_FIELDS] if ready_recommended < MAX_WRITE_FIELDS else []
    for field, _, _ in unresolved[len(model_fields):]:
        decisions[field["id"]].update(status="limited", reason="超过本次模型待补字段上限。")
    if propose and model_fields and sources:
        known = [{"id": aid, "name": by_id[aid].get("name"), "values": [v["value"][:160] for v in previous[:4] if v["value"]]}
                 for aid in by_id if aid not in PROTECTED_IDS and not by_id[aid].get("is_aspect")
                 and (previous := flat_values(snapshot, aid)[1])][:24]
        candidates = []
        option_budget = 600
        for field, raw, aliases in model_fields:
            options: list[dict[str, Any]] = []
            if field["id"] in offered:
                options = offered[field["id"]][:min(100, option_budget)]
                offered[field["id"]] = options
                option_budget -= len(options)
            elif field["kind"] == "dictionary" and option_budget > 0 and requests < MAX_DICTIONARY_REQUESTS:
                requests += 1
                try:
                    options = [v for v in dictionary_candidates(category, type_id, field["id"], credentials, language="DEFAULT")
                               if valid_fact(v["value"])][:min(100, option_budget)]
                except (ozon_client.OzonAPIError, ValueError):
                    pass  # Targeted exact label lookup is still possible on a grounded suggestion.
                option_budget -= len(options)
                offered[field["id"]] = options
            candidates.append({**field, "labels": aliases, "definition": str(raw.get("description") or "")[:240],
                               "official_options": options})
        for candidate in candidates:
            decisions[candidate["id"]]["optionCount"] = len(candidate["official_options"])
        model_sources = {key: value[:8000] for key, value in sources.items()}
        try:
            proposals = propose({"sources": model_sources, "known_facts": known, "pending_attributes": candidates})
            if not isinstance(proposals, dict):
                raise ValueError("AI 属性格式错误")
        except (RuntimeError, ValueError) as exc:
            report["modelStatus"] = "unavailable"
            report["modelError"] = str(exc)[:300]
            report["message"] = "模型未返回有效属性结果；已确认的规格仍可补全。"
        else:
            report["modelStatus"] = "checked"
            # 模型有时用属性名（俄文/中文）而不是属性 ID 作为键，两种都要认。
            by_label: dict[str, dict[str, Any]] = {}
            for key, value in proposals.items():
                if isinstance(value, dict):
                    by_label.setdefault(_plain(str(key)), value)
            for key in list(by_label):
                key_id = positive_id(key) if key.isdigit() else None
                if key_id and str(key_id) not in proposals:
                    proposals[str(key_id)] = by_label[key]

            for field, raw, aliases in model_fields:
                aid = field["id"]
                decision = decisions[aid]
                proposal = proposals.get(str(aid))
                if not isinstance(proposal, dict):
                    for label in (raw.get("name"), raw.get("name_zh"), *aliases):
                        token = _plain(str(label or ""))
                        if token and isinstance(by_label.get(token), dict):
                            proposal = by_label[token]
                            break
                if isinstance(proposal, dict) and proposal.get("status") == "no_evidence":
                    reason = proposal.get("reason")
                    if isinstance(reason, str) and reason == "no_dictionary_match":
                        decision.update(status="no_dictionary_match", reason="AI 找到资料，但没有合适的官方字典选项。")
                    elif isinstance(reason, str) and reason == "variant_unclear":
                        decision.update(status="no_evidence", reason="资料或图片无法确认规格属于当前款式。")
                    else:
                        decision.update(status="no_evidence", reason="AI 已检查商品资料，未找到该字段的明确规格。")
                elif isinstance(proposal, dict) and (
                        proposal.get("source") == "image"
                        or (isinstance(proposal.get("source"), str) and proposal["source"].startswith("image:"))):
                    index = positive_id(proposal.get("image_index"))
                    if not index and isinstance(proposal.get("source"), str) and ":" in proposal["source"]:
                        index = positive_id(proposal["source"].split(":", 1)[1])
                    if 1 <= index <= image_count and valid_fact(proposal.get("quote")):
                        options_by_id = {v["id"]: v["value"] for v in offered.get(aid, [])}
                        selected = proposal.get("option_ids")
                        keys: list[int] = []
                        if field["kind"] == "dictionary" and isinstance(selected, list) and selected:
                            try:
                                keys = [v["dictionary_value_id"] for v in validate_values(field, selected, set(options_by_id))]
                            except (AttributeEditError, KeyError):
                                keys = []
                        digits_guard = (aid == CANDLE_DIGITS_ID
                                        and positive_id(by_id[aid].get("dictionary_id")) == CANDLE_DIGITS_DICTIONARY_ID)
                        if not keys and field["kind"] == "dictionary":
                            claims = [c for c in (proposal.get("observed_values") or [])
                                      if isinstance(c, str) and c.strip()]
                            matched = _match_option_text(claims, offered.get(aid, []))
                            if len(matched) == 1:
                                try:
                                    keys = [v["dictionary_value_id"]
                                            for v in validate_values(field, matched, set(options_by_id))]
                                except (AttributeEditError, KeyError):
                                    keys = []
                            if not keys and claims and requests < MAX_DICTIONARY_REQUESTS:
                                accept(field, "|".join(claims), f"image:{index}", proposal["quote"], None)
                        if keys and not digits_guard and len(keys) <= min(positive_id(field.get("maxValues")) or 1, 5):
                            accept(field, "", f"image:{index}", proposal["quote"], keys)
                        elif decision["status"] == "ready":
                            pass
                        else:
                            decision.update(status="needs_review", source=f"image:{index}",
                                            evidence=proposal["quote"],
                                            reason="AI 在商品图中找到了线索，需要核对款式与标注后填写；本次未写。",
                                            dictionaryIds=keys,
                                            values=[options_by_id[key] for key in keys if key in options_by_id])
                    else:
                        decision.update(status="unverified", reason="模型影像证据未指向本次实际传入的图片。")
                elif aid == CANDLE_DIGITS_ID and positive_id(by_id[aid].get("dictionary_id")) == CANDLE_DIGITS_DICTIONARY_ID:
                    if proposal is not None:
                        decision.update(status="unverified", reason="没有原始资料明确给出蜡烛造型数字，不从型号或旧生成文案推断。")
                elif isinstance(proposal, dict) and "option_ids" in proposal:
                    options = offered.get(aid, [])
                    selected_ids = proposal["option_ids"]
                    official_ids = {v["id"] for v in options}
                    attempted = isinstance(selected_ids, list) and bool(selected_ids)
                    if attempted and any(type(k) is not int or k not in official_ids for k in selected_ids):
                        decision.update(status="no_dictionary_match", reason="AI 选择的 ID 不在该属性下的官方候选内。")
                    elif not attempted and field["kind"] == "dictionary":
                        claims = [c for c in (proposal.get("observed_values") or [])
                                  if isinstance(c, str) and c.strip()]
                        if isinstance(proposal.get("value"), str) and proposal["value"].strip():
                            claims.append(proposal["value"])
                        matched = _match_option_text(claims, options)
                        try:
                            keys = [v["dictionary_value_id"]
                                    for v in validate_values(field, matched, official_ids)] if len(matched) == 1 else []
                        except (AttributeEditError, KeyError):
                            keys = []
                        if keys:
                            accept(field, "", "model",
                                   proposal.get("quote") or "按型号与资料匹配的官方字典值", keys)
                        else:
                            decision.update(status="no_dictionary_match", reason="AI 未给出可用的官方字典值，本地也未能唯一匹配。")
                    elif fact := _dictionary_observation(proposal, field, aliases, model_sources, options):
                        accept(field, "", fact[1], fact[2], fact[0])
                    else:
                        quote = proposal.get("quote")
                        labels_by_id = {v["id"]: v["value"] for v in options}
                        rival = [oid for oid, label in labels_by_id.items()
                                 if oid not in selected_ids and valid_fact(quote) and _quote_matches(label, quote)]
                        if rival:
                            decision.update(status="unverified",
                                            reason="原文明确写的是另一个官方取值，与 AI 选择不一致。")
                        elif (field["kind"] == "dictionary" and valid_fact(quote)
                                and len(selected_ids) <= min(field["maxValues"], 5)):
                            # Options are already constrained to this attribute's official dictionary;
                            # the model is choosing the closest listing value, which is what Ozon scores.
                            accept(field, "", "model", quote, selected_ids)
                        elif (field["kind"] == "dictionary" and len(selected_ids) == 1
                                and not grounded):
                            accept(field, "", "model", "按类目与商品资料推断的官方字典值", selected_ids)
                        else:
                            decision.update(status="unverified", reason="AI 已选字典值，但原文没有足够证据支持该值。")
                elif value := _ground_proposal(proposal, field, aliases, model_sources):
                    accept(field, *value)
                elif (proposal is not None and field["kind"] in {"string", "text", "decimal", "integer"}
                      and not field.get("multiple")):
                    text_value = proposal.get("value")
                    if isinstance(text_value, str) and text_value.strip():
                        limit = positive_id(field.get("maxLength") or field.get("max_length")) or 200
                        text_value = text_value.strip()[:limit]
                        if numeric_definition(field):
                            # Approximate numbers are allowed, but they must stay single plain values in the field unit.
                            text_value = text_value.replace(",", ".").replace(" ", "")
                            if not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", text_value):
                                decision.update(status="unverified",
                                                reason="模型给出的数值不是单一数字，无法按该字段单位提交。")
                                continue
                            dimension_values, packaging_only = _model_dimension_scan(field, aliases, model_sources)
                            if len(dimension_values) > 1:
                                decision.update(status="unverified",
                                                reason="原文给出多个不同数值，需核对实物后再填。")
                                continue
                            if packaging_only:
                                decision.update(status="unverified",
                                                reason="原文只给出包装尺寸，不能当作商品本身尺寸。")
                                continue
                        accept(field, text_value, "model",
                               proposal.get("quote") or "按商品资料与图片推断的近似值")
                    else:
                        decision.update(status="unverified", reason="AI 给了建议，但字段、单位或原文依据未通过校验。")
                elif proposal is not None:
                    decision.update(status="unverified", reason="AI 给了建议，但字段、单位或原文依据未通过校验。")
                else:
                    decision.update(status="model_omitted", reason="模型返回了结果，但漏答此字段。")
    output.sort(key=lambda field: field["id"] not in names)
    for field in output[MAX_WRITE_FIELDS:]:
        decisions[field["id"]].update(status="limited", reason="达到本次属性补全上限，优先提交 Ozon 评分缺项。")
    output = output[:MAX_WRITE_FIELDS]
    report.update(inputSources=list(sources), imageCount=image_count, fields=list(decisions.values()), readyCount=len(output),
                  readyRecommendedCount=sum(row["status"] == "ready" and row["recommended"] for row in decisions.values()))
    return output, report


def model_claims(proposal: dict[str, Any]) -> list[str]:
    """模型给出的可写取值：observed_values 优先，其次单个 value 字符串。"""
    values = [c for c in (proposal.get("observed_values") or []) if isinstance(c, str) and c.strip()]
    if not values:
        value = proposal.get("value")
        if isinstance(value, str) and value.strip():
            values = [value.strip()]
    quote = _plain(str(proposal.get("quote") or ""))
    if not quote:
        return []
    kept = []
    for value in values:
        token = _plain(value)
        if not token:
            continue
        probe = token[:4] if len(token) >= 4 else token
        if probe in quote:
            kept.append(value)
    return kept[:5]


def _same_word(left: Any, right: Any) -> bool:
    """比较字典取值与资料词：允许俄语词形变化，但要求 5 个字符以上的共同前缀。"""
    a, b = _plain(str(left or "")), _plain(str(right or ""))
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 5 and long.startswith(short[:5]) and long.startswith(short)


def _match_option_text(values: list[str], options: list[dict[str, Any]]) -> list[int]:
    """把模型给出的自然语言取值匹配到官方字典项，只接受唯一命中，避免猜错。"""
    hits: list[int] = []
    for raw in values:
        text = _plain(raw)
        if len(text) < 2:
            continue
        exact = [v["id"] for v in options if _plain(str(v.get("value") or "")) == text]
        if len(exact) == 1:
            hits.append(exact[0])
            continue
        near = [v["id"] for v in options
                if text in _plain(str(v.get("value") or "")) or _plain(str(v.get("value") or "")) in text]
        if len(near) == 1:
            hits.append(near[0])
            continue
        shade = nearest_option(text, options)
        if len(shade) == 1:
            hits.append(shade[0])
    return list(dict.fromkeys(hits))


def read_snapshot(product_id: str, offer: str, source: tuple[int, str, int, int],
                  credentials: dict[str, str]) -> dict[str, Any]:
    if not all(source):
        raise ValueError("缺少商品标识或类目，属性未写入或未确认")
    rows = ozon_client.get_product_attributes(product_id, **credentials)
    if len(rows) == 1 and isinstance(rows[0], dict) and identity(rows[0]) == source == (
        positive_id(product_id), offer, source[2], source[3]
    ) and isinstance(rows[0].get("attributes"), list):
        return rows[0]
    raise ValueError("商品标识或类目已变更，属性未写入或未确认")


def only_empty(snapshot: dict[str, Any], fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [field for field in fields if flat_values(snapshot, field["id"]) == (True, [])]


def verified_ids(snapshot: dict[str, Any], fields: list[dict[str, Any]]) -> list[int]:
    return [field["id"] for field in fields
            if (current := flat_values(snapshot, field["id"]))[0]
            and values_key(current[1], field["kind"]) == values_key(field["values"], field["kind"])]
