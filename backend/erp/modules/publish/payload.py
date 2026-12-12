"""Ozon 发布 payload 组装。

自旧 services/publish_service.py 整体平移（去掉 Flask/原生 SQL 依赖）：

- 数据访问改走新版模块 service/ORM：类目属性/字典值优先读
  ``modules.category.service`` 的 ORM 方法（本地类目库是发布真相），
  本地缺失时才回退 ``shared.ozon_client`` 的实时类目/字典接口；
- 商品对象是 dict（``catalog_service.find_by_id`` 的驼峰字段），
  与旧 JSON 商品结构保持一致，因此组装逻辑可逐条平移；
- Ozon HTTP 一律经 ``shared.ozon_client``，不直接写 requests。

对应旧版函数（行号）见每个函数 docstring。图片转存在 image_prep.py。
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any

from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from ...shared.platform_sku import ensure_platform_sku_codes
from ..category import service as category_service
from ..store import service as store_service

# ===== 常量表（旧 publish_service.py 118-123 / 391-469 / 1874-1875 / 2208-2209）=====

# VAT 税率映射：前端值 → Ozon API 值
VAT_MAP = {
    '': '0',
    '0': '0',
    '10': '0.1',
    '20': '0.2',
}

# 属性名同义词映射（中 → 俄/英），用于采集属性与 Ozon 类目属性的跨语言匹配
_ATTR_NAME_SYNONYMS = {
    '品牌': ['бренд', 'brand', 'производитель', 'торговая марка'],
    '材质': ['материал', 'material', 'состав'],
    '颜色': ['цвет', 'color'],
    '尺寸': ['размер', 'size'],
    '重量': ['вес', 'weight', 'масса'],
    '产地': ['страна', 'country', 'страна производства', 'происхождение'],
    '生产国': ['страна производства', 'country of origin', 'страна-производитель'],
    '型号': ['модель', 'model', 'артикул производителя'],
    '年份': ['год', 'year', 'год выпуска'],
    '季节': ['сезон', 'season'],
    '风格': ['стиль', 'style'],
    '图案': ['узор', 'pattern', 'рисунок'],
    '性别': ['пол', 'gender'],
    '包装数量': ['количество в упаковке', 'package quantity'],
    '目的年龄': ['возраст', 'age', 'целевой возраст'],
    '目标受众': ['целевая аудитория', 'target audience'],
    '保修期': ['гарантия', 'warranty', 'гарантийный срок'],
    '电池容量': ['емкость батареи', 'battery capacity', 'аккумулятор'],
    '电池续航': ['время работы', 'battery life', 'автономность'],
    '充电接口': ['зарядка', 'charging', 'порт зарядки', 'разъем зарядки'],
    '防水等级': ['водонепроницаемость', 'waterproof', 'защита от воды'],
    '蓝牙版本': ['версия bluetooth', 'bluetooth version', 'bluetooth'],
    '连接方式': ['подключение', 'connection', 'способ подключения'],
    '功率': ['мощность', 'power', 'ватт'],
    '电压': ['напряжение', 'voltage'],
    '容量': ['объем', 'capacity', 'вместимость'],
    '形状': ['форма', 'shape'],
    '用途': ['назначение', 'usage', 'применение'],
    '适用场景': ['случай применения', 'occasion', 'сценарий применения'],
    '功能': ['функция', 'function', 'функции'],
    '配件': ['комплектация', 'accessories', 'в комплекте'],
    '保质期': ['срок годности', 'shelf life', 'срок хранения'],
    '存储条件': ['условия хранения', 'storage conditions'],
    '面料': ['ткань', 'fabric', 'материал верха'],
    '里料': ['подкладка', 'lining'],
    '袖长': ['длина рукава', 'sleeve length'],
    '裤长': ['длина брюк', 'pants length'],
    '领型': ['воротник', 'collar', 'тип воротника'],
    '厚度': ['толщина', 'thickness'],
    '直径': ['диаметр', 'diameter'],
    '长度': ['длина', 'length'],
    '宽度': ['ширина', 'width'],
    '高度': ['высота', 'height'],
    '深度': ['глубина', 'depth'],
    '频率': ['частота', 'frequency'],
    '分辨率': ['разрешение', 'resolution'],
    '屏幕尺寸': ['размер экрана', 'screen size', 'диагональ экрана'],
    '存储容量': ['объем памяти', 'storage', 'память'],
    '运行内存': ['оперативная память', 'ram', 'ram-память'],
    '处理器': ['процессор', 'processor', 'cpu'],
    '核心数': ['количество ядер', 'cores', 'ядра'],
}

# 常见属性值同义词（中 → 俄/英），用于字典值匹配
_ATTR_VALUE_SYNONYMS = [
    ['中国', 'китай', 'china'],
    ['俄罗斯', 'россия', 'russia'],
    ['美国', 'сша', 'usa'],
    ['日本', 'япония', 'japan'],
    ['韩国', 'корея', 'korea'],
    ['德国', 'германия', 'germany'],
    ['法国', 'франция', 'france'],
    ['英国', 'великобритания', 'uk'],
    ['意大利', 'италия', 'italy'],
    ['西班牙', 'испания', 'spain'],
    ['土耳其', 'турция', 'turkey'],
    ['印度', 'индия', 'india'],
    ['男', 'мужской', 'male'],
    ['女', 'женский', 'female'],
    ['中性', 'унисекс', 'unisex'],
    ['春', 'весна', 'spring'],
    ['夏', 'лето', 'summer'],
    ['秋', 'осень', 'autumn'],
    ['冬', 'зима', 'winter'],
    ['是', 'да', 'yes', 'true'],
    ['否', 'нет', 'no', 'false'],
]

COLOR_NAME_KEYWORDS = ('颜色名称', 'Название цвета', 'название цвета', 'color name')

# "型号名称"类目属性的关键词（中/俄/英），用于将 mergeCode 注入对应属性
_MODEL_ATTR_KEYWORDS = ('型号', 'Название модели', 'Артикул производителя', '厂商型号', 'model_name', 'Model Name')

# 品牌属性关键词（用于按 name 查重，防止扫描器提取的品牌被默认"无品牌"覆盖）
BRAND_KEYWORDS = ('品牌', 'бренд', 'brand', 'производитель')

# Ozon 部分属性（典型是「型号名称 / Название модели」）只接受西里尔文，
# 填中文会被判 BR_chinese_hieroglyphs_in_attribute 打回。这类属性名关键词：
CYRILLIC_ONLY_KEYWORDS = (
    'Название модели',
    'для объединения в одну карточку',
    '针对合并为一张商品卡片',
    'Артикул производителя',
)


def _has_cjk(text: str) -> bool:
    """是否含中日韩字符（Ozon 的西里尔文专用属性不接受）。"""
    return any('\u4e00' <= ch <= '\u9fff' or '\u3040' <= ch <= '\u30ff' for ch in text or '')


def _to_latin_slug(text: str, fallback: str = 'GEEK') -> str:
    """把含中文的文本转成 Ozon 可接受的拉丁文标识。

    型号名这类字段的用途是「同一商品卡片下的型号区分」，Ozon 只校验字符集，
    不要求可读俄文。做法：保留原有拉丁字母/数字，把中文段按其 unicode 码位
    编码成稳定短码（同一商品每次生成结果一致，保证重复上架幂等），
    整体为空时回退 fallback。
    """
    text = (text or '').strip()
    if not text:
        return fallback
    if not _has_cjk(text):
        return text

    parts: list[str] = []
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch in '-_'):
            parts.append(ch)
        elif _has_cjk(ch):
            parts.append(f'{ord(ch):x}')  # 稳定、无歧义、纯拉丁数字
    slug = ''.join(parts).strip('-_')
    return slug or fallback


def _latinize_cyrillic_only_attrs(attrs) -> list[dict]:
    """把西里尔文专用属性里的中文值替换成拉丁标识，避免 Ozon 直接打回。

    只动这类属性的值，其它属性（品牌、描述等）保持原样。
    """
    if not isinstance(attrs, list):
        return attrs
    for attr in attrs:
        if not isinstance(attr, dict):
            continue
        name = f"{attr.get('name', '')} {attr.get('name_zh', '')}"
        if not any(marker.lower() in name.lower() for marker in CYRILLIC_ONLY_KEYWORDS):
            continue
        value = str(attr.get('value') or '')
        if not _has_cjk(value):
            continue
        latin = _to_latin_slug(value, fallback=str(attr.get('id') or 'GEEK'))
        attr['value'] = latin
        if isinstance(attr.get('values'), list):
            for entry in attr['values']:
                if isinstance(entry, dict) and _has_cjk(str(entry.get('value') or '')):
                    entry['value'] = latin
    return attrs

# 颜色字典值缓存：{(description_category_id, type_id, attribute_id): {color_name: dictionary_value_id}}
_color_cache: dict[tuple, dict[str, str]] = {}

try:  # 通用层中文→俄语颜色映射（纯数据文件，缺失时降级为不翻译）
    from data.category_mapping_general import translate_color_to_ru as _translate_color_to_ru
except Exception:  # noqa: BLE001 - 数据文件缺失不应阻断 payload 组装
    _translate_color_to_ru = None


def _default_currency() -> str:
    return os.environ.get('OZON_CURRENCY_CODE', 'CNY')


# ============================================================================
# 类目 schema 访问（ORM 优先，Ozon API 兜底）
# ============================================================================


class CategorySchema:
    """类目属性/字典值读取器。

    - 有 session 时优先读本地类目库（``category.service`` 的 ORM 方法）；
    - 本地缺失（未同步/无该字典）时才回退 ``shared.ozon_client`` 实时接口；
    - 结果按 (desc, type[, attr]) 缓存，避免同一次发布重复请求。
    """

    def __init__(self, session=None):
        self.session = session
        self._attr_cache: dict[tuple, list[dict[str, Any]]] = {}
        self._value_cache: dict[tuple, list[dict[str, Any]]] = {}

    def bilingual_attributes(self, description_category_id, type_id) -> list[dict[str, Any]]:
        key = (description_category_id, type_id)
        if key in self._attr_cache:
            return self._attr_cache[key]

        attrs: list[dict[str, Any]] = []
        if self.session is not None:
            try:
                rows = category_service.get_attributes_with_dict(
                    self.session, int(description_category_id), int(type_id)
                )
                attrs = [_normalize_category_attr(row) for row in rows]
            except Exception as exc:  # noqa: BLE001 - 本地读取失败时回退实时接口
                print(f'[类目属性] 本地读取失败，回退 Ozon API: {exc}', flush=True)
                attrs = []

        if not attrs:
            attrs = _fetch_bilingual_attributes_from_api(description_category_id, type_id)

        self._attr_cache[key] = attrs
        return attrs

    def attribute_values(
        self, description_category_id, type_id, attribute_id, local_only: bool = False
    ) -> list[dict[str, Any]]:
        """字典值：本地库优先，缺失时回退 Ozon 接口。

        local_only=True 时只读本地（品牌等数万项的大字典不能全量下载）。
        """
        key = (description_category_id, type_id, attribute_id)
        if not local_only and key in self._value_cache:
            return self._value_cache[key]

        values: list[dict[str, Any]] = []
        if self.session is not None:
            try:
                attr = category_service.find_attribute(
                    self.session, int(description_category_id), int(type_id), int(attribute_id)
                )
                dictionary_id = getattr(attr, 'dictionary_id', 0) if attr else 0
                if dictionary_id:
                    rows = category_service.find_dict_values(
                        self.session, int(dictionary_id), int(type_id), int(description_category_id)
                    )
                    values = [
                        {
                            'id': row.get('value_id'),
                            'value': row.get('value', ''),
                            'value_zh': row.get('value_zh', ''),
                            'value_ru': row.get('value_ru', ''),
                            'info': row.get('info', ''),
                        }
                        for row in rows
                    ]
            except Exception as exc:  # noqa: BLE001
                print(f'[类目字典] 本地读取失败，回退 Ozon API: {exc}', flush=True)
                values = []

        if not values and not local_only:
            result = ozon_client.get_attribute_values_full(
                description_category_id, type_id, attribute_id, language='RU'
            )
            values = list(result.get('result', []) if result else [])

        self._value_cache[key] = values
        return values


def _normalize_category_attr(row: dict[str, Any]) -> dict[str, Any]:
    """把 category.service 的 ORM 行规范成旧版类目属性 dict 形状。"""
    return {
        'id': row.get('id') or row.get('attribute_id'),
        'name': row.get('name', ''),
        'name_zh': row.get('name_zh', ''),
        'name_ru': row.get('name_ru', ''),
        'description': row.get('description', ''),
        'type': row.get('type') or 'text',
        'dictionary_id': row.get('dictionary_id') or 0,
        'is_required': bool(row.get('is_required') or row.get('required')),
        'is_collection': bool(row.get('is_collection')),
        'max_value_count': row.get('max_value_count') or 0,
    }


def _fetch_bilingual_attributes_from_api(description_category_id, type_id) -> list[dict[str, Any]]:
    """旧版 _get_bilingual_category_attributes（608-623）：RU + ZH 合并。"""
    ru_result = ozon_client.get_category_attributes(description_category_id, type_id, language='RU')
    zh_result = ozon_client.get_category_attributes(description_category_id, type_id, language='ZH_HANS')
    ru_attrs = ru_result.get('result', []) if ru_result else []
    zh_attrs = zh_result.get('result', []) if zh_result else []
    ru_by_id = {a.get('id'): a for a in ru_attrs if isinstance(a, dict) and a.get('id')}
    zh_by_id = {a.get('id'): a for a in zh_attrs if isinstance(a, dict) and a.get('id')}
    result = []
    for attr_id in dict.fromkeys(list(ru_by_id) + list(zh_by_id)):
        merged = dict(ru_by_id.get(attr_id) or zh_by_id.get(attr_id) or {})
        merged['name_zh'] = (zh_by_id.get(attr_id) or {}).get('name') or merged.get('name_zh') or ''
        result.append(merged)
    return result


def _get_bilingual_category_attributes(schema: CategorySchema, description_category_id, type_id) -> list[dict[str, Any]]:
    """旧版 608-623 的入口；保留为模块函数以便测试替身。"""
    return schema.bilingual_attributes(description_category_id, type_id)


_DEFAULT_SCHEMA = CategorySchema(None)


def _resolve_schema(schema: CategorySchema | None) -> CategorySchema:
    # 无 session 时每次返回全新实例，避免跨调用缓存（默认 schema 不落库，成本可忽略）
    return schema if schema is not None else CategorySchema(None)


# ============================================================================
# 类目 id 归一化（旧 589-605）
# ============================================================================


def _normalize_product_category_ids(product):
    """Prefer the matched Ozon category ids before assembling publish payloads."""
    if not isinstance(product, dict):
        return product

    match = product.get('categoryMatch') or {}
    if not isinstance(match, dict) or not match.get('matched'):
        return product

    desc_id = match.get('description_category_id') or match.get('descriptionCategoryId')
    type_id = match.get('type_id') or match.get('typeId')
    if desc_id and type_id:
        if product.get('descriptionCategoryId') != desc_id or product.get('typeId') != type_id:
            print(f'[发布] 使用 categoryMatch 类目: descriptionCategoryId={desc_id}, typeId={type_id}', flush=True)
        product['descriptionCategoryId'] = desc_id
        product['typeId'] = type_id
    return product


# ============================================================================
# 属性名 / 字典值匹配（旧 472-556）
# ============================================================================


def _match_attr_name(src_name, ozon_name, ozon_name_zh):
    """属性名跨语言匹配（中/俄/英同义词）。"""
    if not src_name:
        return False
    s = str(src_name).lower().strip()
    o = str(ozon_name or '').lower().strip()
    oz = str(ozon_name_zh or '').lower().strip()

    if s == o or s == oz:
        return True
    if (o and (s in o or o in s)) or (oz and (s in oz or oz in s)):
        return True
    syns = _ATTR_NAME_SYNONYMS.get(s)
    if syns:
        if any(syn in o or syn in oz for syn in syns):
            return True
    for zh_key, zh_syns in _ATTR_NAME_SYNONYMS.items():
        if s in zh_syns:
            if zh_key in o or zh_key in oz:
                return True
            if any(syn in o or syn in oz for syn in zh_syns):
                return True
            break
    return False


def _match_dict_value(src_value, dict_values):
    """字典值跨语言匹配。"""
    if not src_value or not dict_values:
        return None
    src = str(src_value).strip()
    src_lower = src.lower()

    for v in dict_values:
        if not isinstance(v, dict):
            continue
        if (v.get('value_zh') == src or
            (v.get('value') and str(v['value']).lower() == src_lower) or
            (v.get('value_ru') and v['value_ru'].lower() == src_lower) or
            (v.get('value_en') and v['value_en'].lower() == src_lower)):
            return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}

    for v in dict_values:
        if not isinstance(v, dict):
            continue
        vzh = str(v.get('value_zh') or '')
        vru = str(v.get('value') or '')
        if (vzh and (src in vzh or vzh in src)) or \
           (vru and (src_lower in vru.lower() or vru.lower() in src_lower)):
            return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}

    for syns in _ATTR_VALUE_SYNONYMS:
        if src_lower in [s.lower() for s in syns]:
            for v in dict_values:
                if not isinstance(v, dict):
                    continue
                vru = str(v.get('value') or '').lower()
                vzh = str(v.get('value_zh') or '').lower()
                if any(syn.lower() in vru or syn.lower() in vzh for syn in syns):
                    return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}
            break

    return None


def _match_large_dictionary_values(description_category_id, type_id, attribute_id, source_values):
    """Find exact values in large dictionaries without downloading every brand（旧 559-586）。"""
    remaining = {str(value).strip().lower() for value in source_values if str(value).strip()}
    matches = []
    last_value_id = 0
    for _ in range(50):
        result = ozon_client.get_attribute_values(
            description_category_id,
            type_id,
            attribute_id,
            language='RU',
            last_value_id=last_value_id,
            limit=2000,
        )
        values = result.get('result', []) if result else []
        for item in values:
            value = str(item.get('value') or '').strip().lower()
            if value in remaining and (item.get('id') or item.get('value_id')):
                matches.append({'value_id': item.get('id') or item.get('value_id'), 'value': item.get('value', '')})
                remaining.discard(value)
        if not remaining or not values or not result.get('has_next'):
            break
        last_value_id = values[-1].get('id') or 0
        if not last_value_id:
            break
    return matches


def match_attributes_by_name(product, schema=None, resolve_large_dictionaries=True):
    """为无 id 的采集属性按名称匹配 Ozon 类目属性（旧 626-768）。"""
    schema = _resolve_schema(schema)
    normalize_collected_color_skus(product, schema)
    _normalize_product_category_ids(product)
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    attrs = product.get('attributes')

    if not isinstance(attrs, list) or not attrs:
        return {'matched': 0, 'total_no_id': 0, 'skipped': 0}
    if not desc_cat_id or not type_id:
        return {'matched': 0, 'total_no_id': 0, 'skipped': 0}

    no_id_attrs = [a for a in attrs if isinstance(a, dict) and not a.get('id') and a.get('name')]
    try:
        all_attrs = _get_bilingual_category_attributes(schema, desc_cat_id, type_id)
    except Exception as e:
        print(f'[属性匹配] 拉取类目属性失败: {e}')
        return {'matched': 0, 'total_no_id': len(no_id_attrs), 'skipped': len(no_id_attrs)}

    if not all_attrs:
        return {'matched': 0, 'total_no_id': len(no_id_attrs), 'skipped': len(no_id_attrs)}

    print(f'[属性匹配] 开始匹配 {len(no_id_attrs)} 个无 id 属性（类目属性列表 {len(all_attrs)} 条）')

    matched_count = 0
    matched_no_id_count = 0
    attrs_to_normalize = [
        a for a in attrs
        if isinstance(a, dict) and (a.get('id') or a.get('name'))
    ]
    category_by_id = {a.get('id'): a for a in all_attrs if a.get('id')}
    for attr in attrs_to_normalize:
        had_id = bool(attr.get('id'))
        src_name = attr.get('name', '')
        src_value = attr.get('value', '')

        matched_attr = category_by_id.get(attr.get('id'))
        if not matched_attr:
            src_normalized = str(src_name).lower().strip()
            matched_attr = next((cat_attr for cat_attr in all_attrs if
                src_normalized in {
                    str(cat_attr.get('name') or '').lower().strip(),
                    str(cat_attr.get('name_zh') or '').lower().strip(),
                }
            ), None)
        if not matched_attr:
            for cat_attr in all_attrs:
                if _match_attr_name(src_name, cat_attr.get('name', ''), cat_attr.get('name_zh', '')):
                    matched_attr = cat_attr
                    break

        if not matched_attr:
            print(f'[属性匹配] 未匹配到类目属性: name="{src_name}", value="{str(src_value)[:50]}"')
            continue

        attr_id = matched_attr.get('id')
        attr_dict_id = matched_attr.get('dictionary_id')
        attr_name = matched_attr.get('name_zh') or matched_attr.get('name', src_name)

        attr['id'] = attr_id
        if not attr.get('name') or attr['name'] != attr_name:
            attr['name'] = attr_name

        if attr_dict_id and src_value and not (attr.get('dictionary_value_id') or attr.get('dictionary_value_ids')):
            try:
                if attr_id == 85 and not resolve_large_dictionaries:
                    matched_count += 1
                    if not had_id:
                        matched_no_id_count += 1
                    continue
                source_values = [v.strip() for v in str(src_value).replace(';', ',').replace('，', ',').split(',') if v.strip()]
                if attr_id == 85:
                    # 品牌字典有数万项：先在本字典库精确匹配，未命中再分页在线检索
                    # （旧版只做分页检索；本地库命中时省掉整轮网络请求）。
                    local_values = schema.attribute_values(
                        desc_cat_id, type_id, attr_id, local_only=True
                    )
                    matched_values = [_match_dict_value(value, local_values) for value in source_values]
                    if not any(value and value.get('value_id') for value in matched_values):
                        matched_values = _match_large_dictionary_values(
                            desc_cat_id, type_id, attr_id, source_values
                        )
                else:
                    dict_values = schema.attribute_values(desc_cat_id, type_id, attr_id)
                    matched_values = [_match_dict_value(value, dict_values) for value in source_values]
                matched_values = [value for value in matched_values if value and value.get('value_id')]
                matched_ids = list(dict.fromkeys(value['value_id'] for value in matched_values))
                if matched_ids:
                    attr['sourceValue'] = src_value
                    if matched_attr.get('is_collection') or len(matched_ids) > 1:
                        attr['dictionary_value_ids'] = matched_ids
                        attr['values'] = [{'dictionary_value_id': vid} for vid in matched_ids]
                    else:
                        attr['dictionary_value_id'] = matched_ids[0]
                        attr['values'] = [{'dictionary_value_id': matched_ids[0]}]
                    attr.pop('value', None)
                    print(f'[属性匹配] 匹配成功: "{src_name}" → id={attr_id}, dict_ids={matched_ids}')
                    matched_count += 1
                    if not had_id:
                        matched_no_id_count += 1
                else:
                    attr['_invalid_dictionary_value'] = True
                    print(f'[属性匹配] 属性匹配但字典值未匹配: "{src_name}" → id={attr_id}, value="{str(src_value)[:50]}" (dict_id={attr_dict_id})')
            except Exception as e:
                print(f'[属性匹配] 拉取字典值失败 attr_id={attr_id}: {e}')
                matched_count += 1
        else:
            print(f'[属性匹配] 匹配成功: "{src_name}" → id={attr_id}, value="{str(src_value)[:50]}"')
            matched_count += 1
            if not had_id:
                matched_no_id_count += 1

    product['attributes'] = [
        attr for attr in attrs
        if not (isinstance(attr, dict) and attr.pop('_invalid_dictionary_value', False))
    ]
    promote_product_color_to_skus(product, resolve_dictionary=resolve_large_dictionaries, schema=schema)
    print(f'[属性匹配] 完成: {matched_no_id_count}/{len(no_id_attrs)} 个无ID属性已匹配')

    return {
        'matched': matched_no_id_count,
        'total_no_id': len(no_id_attrs),
        'skipped': max(0, len(no_id_attrs) - matched_no_id_count),
    }


# ============================================================================
# 属性数组构造（旧 771-831）
# ============================================================================


def build_ozon_attributes(product_attrs):
    """将本地属性格式转换为 Ozon API 要求的 attributes 格式（旧 771-831）。"""
    if not isinstance(product_attrs, list):
        return []

    by_id = {}
    for attr in product_attrs:
        if not isinstance(attr, dict) or not attr.get('id'):
            continue
        item = {'id': attr['id'], 'values': []}

        nested_values = attr.get('values')
        dict_value_ids = attr.get('dictionary_value_ids')
        if not dict_value_ids and attr.get('dictionary_value_id'):
            dict_value_ids = [attr['dictionary_value_id']]

        if dict_value_ids:
            for vid in dict_value_ids:
                if vid:
                    item['values'].append({'dictionary_value_id': vid})
        elif isinstance(nested_values, list) and nested_values:
            for v in nested_values:
                if not isinstance(v, dict):
                    continue
                if v.get('dictionary_value_id'):
                    item['values'].append({'dictionary_value_id': v['dictionary_value_id']})
                elif v.get('value'):
                    item['values'].append({'value': str(v['value'])})
        elif attr.get('value'):
            item['values'].append({'value': str(attr['value'])})

        if item['values']:
            target = by_id.setdefault(item['id'], {'id': item['id'], 'values': []})
            seen = {
                (value.get('dictionary_value_id'), str(value.get('value') or ''))
                for value in target['values']
            }
            for value in item['values']:
                signature = (value.get('dictionary_value_id'), str(value.get('value') or ''))
                if signature not in seen:
                    target['values'].append(value)
                    seen.add(signature)
    return list(by_id.values())


# ============================================================================
# 提交前校验（旧 834-946）
# ============================================================================


def validate_ozon_product_items(product, items, schema=None):
    """Validate assembled items against the target category's live schema.

    新版以本地类目库（category.service ORM）为准，缺失时回退 Ozon 类目接口；
    两者都拿不到 schema 时跳过校验并给出 warning，不阻断发布
    （发布 worker 不应因可选的 schema 读取失败而失败，Ozon 自身仍会校验；
    这是与旧版「读取失败即判 invalid」的有意差异，见模块 docstring）。
    """
    schema = _resolve_schema(schema)
    errors = []
    warnings = []
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return {'valid': False, 'errors': ['缺少 descriptionCategoryId 或 typeId'], 'warnings': []}

    if schema.session is not None:
        try:
            if category_service.category_count(schema.session) > 0:
                pair_result = category_service.validate_category_pair_db(schema.session, desc_cat_id, type_id)
                if not pair_result.get('valid'):
                    return {
                        'valid': False,
                        'errors': [f'类目 ID 对无效: {pair_result.get("reason", "未知原因")}'],
                        'warnings': [],
                        'category': pair_result,
                    }
        except Exception as exc:  # noqa: BLE001 - 本地校验异常不应阻断
            warnings.append(f'本地类目校验异常: {exc}')

    try:
        category_attrs = schema.bilingual_attributes(desc_cat_id, type_id)
    except Exception as exc:
        return {
            'valid': True,
            'errors': [],
            'warnings': warnings + [f'无法加载 Ozon 类目属性定义，已跳过校验: {exc}'],
            'skipped': True,
        }

    if not category_attrs:
        warnings.append('本地类目库与 Ozon 接口都没有该类目属性定义，已跳过 schema 校验')
        return {'valid': True, 'errors': [], 'warnings': warnings, 'skipped': True}

    schema_by_id = {
        attr.get('id'): attr
        for attr in category_attrs
        if isinstance(attr, dict) and attr.get('id')
    }
    required_ids = {
        attr_id for attr_id, attr in schema_by_id.items()
        if attr.get('is_required') or attr.get('required')
    }

    for index, item in enumerate(items or [], start=1):
        prefix = f'item[{index}]'
        for field in ('name', 'offer_id', 'description_category_id', 'type_id', 'price'):
            if item.get(field) in (None, '', []):
                errors.append(f'{prefix} 缺少 {field}')
        if not item.get('images'):
            errors.append(f'{prefix} 缺少商品图片')
        elif len(item.get('images') or []) > 30:
            errors.append(f'{prefix} 图片数量超过 30 张上限（当前 {len(item.get("images"))} 张）')
        if re.search(r'(?i)\bozon\b', str(item.get('name') or '')):
            errors.append(f'{prefix} 标题不能包含 "OZON" 品牌词（合规校验限制）')
        for field in ('weight', 'width', 'height', 'depth'):
            try:
                if float(item.get(field) or 0) <= 0:
                    errors.append(f'{prefix} {field} 必须大于 0')
            except (TypeError, ValueError):
                errors.append(f'{prefix} {field} 格式无效')

        attrs = item.get('attributes') if isinstance(item.get('attributes'), list) else []
        attr_ids = []
        for attr in attrs:
            if not isinstance(attr, dict) or not attr.get('id'):
                continue
            attr_id = attr['id']
            attr_ids.append(attr_id)
            attr_schema = schema_by_id.get(attr_id)
            if not attr_schema:
                warnings.append(f'{prefix} 属性 {attr_id} 不属于当前类目，已忽略风险')
                continue
            values = attr.get('values') if isinstance(attr.get('values'), list) else []
            if attr_schema.get('dictionary_id'):
                invalid = [value for value in values if not value.get('dictionary_value_id')]
                if invalid:
                    errors.append(f'{prefix} 字典属性 {attr_schema.get("name") or attr_id} 缺少 dictionary_value_id')
            max_count = int(attr_schema.get('max_value_count') or 0)
            if max_count and len(values) > max_count:
                errors.append(f'{prefix} 属性 {attr_schema.get("name") or attr_id} 最多允许 {max_count} 个值')

        duplicate_ids = sorted({attr_id for attr_id in attr_ids if attr_ids.count(attr_id) > 1})
        if duplicate_ids:
            errors.append(f'{prefix} 存在重复属性 ID: {duplicate_ids}')
        missing_required = sorted(required_ids - set(attr_ids))
        for attr_id in missing_required:
            errors.append(f'{prefix} 缺少必填属性: {schema_by_id[attr_id].get("name") or attr_id} ({attr_id})')

        for source_index, source in enumerate(item.get('sources') or [], start=1):
            source_prefix = f'{prefix}.sources[{source_index}]'
            if not source.get('offer_id'):
                errors.append(f'{source_prefix} 缺少 offer_id')
            if source.get('price') in (None, ''):
                errors.append(f'{source_prefix} 缺少 price')
            source_attr_ids = []
            for attr in source.get('attributes') or []:
                if not isinstance(attr, dict) or not attr.get('id'):
                    continue
                attr_id = attr['id']
                source_attr_ids.append(attr_id)
                attr_schema = schema_by_id.get(attr_id)
                if not attr_schema:
                    warnings.append(f'{source_prefix} 属性 {attr_id} 不属于当前类目')
                    continue
                values = attr.get('values') if isinstance(attr.get('values'), list) else []
                if attr_schema.get('dictionary_id') and any(
                    not value.get('dictionary_value_id') for value in values
                ):
                    errors.append(
                        f'{source_prefix} 字典属性 {attr_schema.get("name") or attr_id} 缺少 dictionary_value_id'
                    )
            duplicate_source_ids = sorted({
                attr_id for attr_id in source_attr_ids if source_attr_ids.count(attr_id) > 1
            })
            if duplicate_source_ids:
                errors.append(f'{source_prefix} 存在重复属性 ID: {duplicate_source_ids}')

    return {'valid': not errors, 'errors': errors, 'warnings': warnings}


# ============================================================================
# 颜色规范化（旧 952-1370）
# ============================================================================


def _normalize_color_name_for_ozon(value):
    """Strip translated UI labels from Ozon 10097 text values（旧 952-974）。"""
    text = str(value or '').strip()
    if not text:
        return ''
    text = text.replace('（', '(').replace('）', ')')
    has_cjk = bool(re.search(r'[\u3400-\u9fff]', text))
    if has_cjk:
        translated = [
            part.strip()
            for part in re.findall(r'\(([^()]*)\)', text)
            if part.strip()
            and not re.search(r'[\u3400-\u9fff]', part)
            and re.search(r'[A-Za-z\u0400-\u04ff]', part)
        ]
        if translated:
            text = ', '.join(translated)
        else:
            text = re.sub(r'[\u3400-\u9fff]+', ' ', text)
            text = re.sub(r'[()]', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'^\s*[,;/]+|[,;/]+\s*$', '', text)
    return text.strip()


def _normalize_dictionary_color_label(value):
    """Normalize scanner punctuation without changing the human color name（旧 977-980）。"""
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    return re.sub(r'[.;。；]+$', '', text).strip()


def _split_dictionary_color_values(value):
    """Return individual values for Ozon multi-select color attribute 10096（旧 983-994）。"""
    if isinstance(value, (list, tuple, set)):
        raw_values = value
    else:
        raw_values = re.split(r'[,，;；]+', str(value or ''))
    values = []
    for raw_value in raw_values:
        normalized = _normalize_dictionary_color_label(raw_value)
        if normalized and normalized not in values:
            values.append(normalized)
    return values


def promote_collected_sku_combos(product):
    """Build missing skuAttrs from scanner combo/attributes without inventing colors（旧 997-1126）。"""
    skus = product.get('skus') or []
    sku_attrs = product.get('skuAttrs') or []
    if not isinstance(skus, list) or not skus:
        return product
    if not isinstance(sku_attrs, list):
        sku_attrs = []

    values_by_key = {}
    repaired_explicit_color = False
    repaired_generic_names = set()
    explicit_color_keys = set()
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        combo_source = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        raw_attributes = sku.get('attributes') if isinstance(sku.get('attributes'), dict) else {}
        raw_color_key = next((key for key in raw_attributes if str(key).strip().lower() in {
            'цвет', 'color', 'colour', '颜色', '商品颜色',
        }), None)
        combo_items = list(combo_source.items())
        raw_color_value = raw_attributes.get(raw_color_key) if raw_color_key else None
        if (
            len(combo_items) == 1 and raw_color_key
            and str(combo_items[0][1] or '').strip() == str(raw_color_value or '').strip()
        ):
            source = {raw_color_key: raw_attributes.get(raw_color_key)}
            repaired_explicit_color = True
            repaired_generic_names.add(str(combo_items[0][0]))
            explicit_color_keys.add(str(raw_color_key).strip().lower())
        else:
            source = combo_source or raw_attributes
        source = source if isinstance(source, dict) else {}
        combo = dict(source)
        sku['combo'] = combo
        for key, value in combo.items():
            text = str(value or '').strip()
            if text and text not in values_by_key.setdefault(str(key), []):
                values_by_key[str(key)].append(text)

    color_pattern = re.compile(
        r'(?:^|\s)(черн|бел|сер|беж|красн|син|голуб|зелен|зелён|желт|жёлт|розов|фиолет|корич|оранж|black|white|grey|gray|beige|red|blue|green|yellow|pink|purple|brown|orange)',
        re.I,
    )
    promoted = []
    for key, values in values_by_key.items():
        lower = key.lower()
        known_definition = None
        if 'российский размер' in lower or '俄罗斯尺码' in lower or 'russian size' in lower:
            known_definition = {'name': '俄罗斯尺码（Российский размер）', 'attrId': 4295, 'dictionaryId': 835, 'skuType': 'select', 'attrCategory': 'sales'}
        elif 'количество пар в упаковке' in lower or '每个包装的对数' in lower or 'pairs' in lower and 'pack' in lower:
            known_definition = {'name': '每个包装的对数（Количество пар в упаковке）', 'attrId': 9662, 'dictionaryId': 124411713, 'skuType': 'select', 'attrCategory': 'sales'}
        elif 'размер производителя' in lower or ('制造商' in lower and '尺码' in lower) or 'manufacturer size' in lower:
            known_definition = {'name': '由制造商规定尺码（Размер производителя）', 'attrId': 9533, 'skuType': 'info', 'attrCategory': 'info'}
        elif any(token in lower for token in ('название цвета', '颜色名称', 'color name')):
            known_definition = {'name': '颜色名称（Название цвета）', 'attrId': 10097, 'skuType': 'text', 'attrCategory': 'info'}
        elif any(token in lower for token in ('цвет товара', '商品颜色', 'product color')):
            known_definition = {'name': '商品颜色（Цвет товара）', 'attrId': 10096, 'dictionaryId': 1494, 'skuType': 'color', 'attrCategory': 'sales'}

        if known_definition:
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo and key != known_definition['name']:
                    combo[known_definition['name']] = combo.pop(key)
            known_definition.update({'values': values, 'required': False})
            promoted.append(known_definition)
            continue

        is_generic_color = lower in {'color', 'colour', 'цвет'}
        is_explicit_color = lower in explicit_color_keys
        color_ratio = sum(bool(color_pattern.search(value)) for value in values) / max(1, len(values))
        if is_generic_color and not is_explicit_color and color_ratio < 0.6:
            new_name = '变体'
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo:
                    combo[new_name] = combo.pop(key)
            promoted.append({
                'name': new_name, 'values': values, 'skuType': 'text',
                'attrCategory': 'sales', 'required': False,
            })
        elif is_generic_color or is_explicit_color:
            color_key = '商品颜色（Цвет товара）'
            color_name_key = '颜色名称（Название цвета）'
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo:
                    value = combo.pop(key)
                    combo[color_key] = value
                    combo[color_name_key] = value
            promoted.extend([{
                'name': color_key, 'attrId': 10096, 'dictionaryId': 1494,
                'values': values, 'skuType': 'color', 'attrCategory': 'sales', 'required': False,
            }, {
                'name': color_name_key, 'attrId': 10097, 'values': values,
                'skuType': 'text', 'attrCategory': 'info', 'required': False,
            }])
        else:
            promoted.append({
                'name': key, 'values': values, 'skuType': 'text',
                'attrCategory': 'sales', 'required': False,
            })

    if repaired_explicit_color:
        sku_attrs = [
            attr for attr in sku_attrs
            if not (
                isinstance(attr, dict) and not attr.get('attrId')
                and str(attr.get('name') or '') in repaired_generic_names
            )
        ]

    for definition in promoted:
        definition_id = str(definition.get('attrId') or '')
        existing = next((attr for attr in sku_attrs if isinstance(attr, dict) and (
            (definition_id and str(attr.get('attrId') or attr.get('id') or '') == definition_id)
            or attr.get('name') == definition.get('name')
        )), None)
        if existing:
            existing.update({key: value for key, value in definition.items() if key != 'values' or not existing.get('values')})
        else:
            sku_attrs.append(definition)
    if sku_attrs:
        product['skuAttrs'] = sku_attrs
    return product


def clean_legacy_flattened_sku_aspects(product):
    """Remove guessed aspect fields from legacy rows that only had generic color（旧 1129-1161）。"""
    skus = product.get('skus') or []
    if not isinstance(skus, list) or not skus:
        return product

    has_generic_variant = any(
        isinstance(attr, dict) and attr.get('name') == '变体'
        for attr in (product.get('skuAttrs') or [])
    )
    legacy_sources = [sku.get('attributes') for sku in skus if isinstance(sku, dict)]
    is_flattened = has_generic_variant and legacy_sources and all(
        isinstance(source, dict) and set(source.keys()).issubset({'color', 'colour', 'цвет'})
        for source in legacy_sources
    )
    if not is_flattened:
        return product

    guessed_ids = {'4295', '10096', '9662', '9533', '10097'}
    guessed_names = {
        '俄罗斯尺码（Российский размер）', '商品颜色（Цвет товара）',
        '每个包装的对数（Количество пар в упаковке）',
        '由制造商规定尺码（Размер производителя）', '颜色名称（Название цвета）',
    }
    product['skuAttrs'] = [
        attr for attr in (product.get('skuAttrs') or [])
        if str(attr.get('attrId') or attr.get('id') or '') not in guessed_ids
    ]
    for sku in skus:
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        for name in guessed_names:
            combo.pop(name, None)
    return product


def promote_product_color_to_skus(product, resolve_dictionary=True, schema=None):
    """Move collected item-level Ozon color into canonical per-SKU fields（旧 1164-1257）。"""
    schema = _resolve_schema(schema)
    skus = product.get('skus') or []
    attrs = product.get('attributes') or []
    sku_attrs = product.get('skuAttrs') or []
    if not isinstance(skus, list) or not skus or not isinstance(attrs, list):
        return product

    existing_color = next((
        item for item in sku_attrs
        if isinstance(item, dict)
        and str(item.get('attrId') or item.get('id') or '') == '10096'
        and any(str(value or '').strip() for value in (item.get('values') or []))
    ), None)
    if existing_color and all(isinstance(sku.get('combo'), dict) and sku.get('combo') for sku in skus if isinstance(sku, dict)):
        return normalize_collected_color_skus(product, schema)

    def attr_id(attr):
        return str(attr.get('id') or attr.get('attrId') or attr.get('attribute_id') or '')

    def is_product_color(attr):
        name = str(attr.get('name') or '').lower()
        return attr_id(attr) == '10096' or any(key in name for key in ('商品颜色', 'цвет товара', 'product color'))

    def is_color_name(attr):
        name = str(attr.get('name') or '').lower()
        return attr_id(attr) == '10097' or any(key.lower() in name for key in COLOR_NAME_KEYWORDS)

    color_attr = next((attr for attr in attrs if isinstance(attr, dict) and is_product_color(attr)), None)
    if not color_attr:
        return product
    color_name_attr = next((attr for attr in attrs if isinstance(attr, dict) and is_color_name(attr)), None)

    raw_value = color_attr.get('sourceValue') or color_attr.get('value') or ''
    color_values = [part.strip() for part in re.split(r'[,，;]+', str(raw_value)) if part.strip()]
    raw_ids = color_attr.get('dictionary_value_ids') or color_attr.get('dictionary_value_id') or []
    color_ids = raw_ids if isinstance(raw_ids, list) else [raw_ids]
    color_ids = [value for value in color_ids if value]

    if not color_values and color_ids and resolve_dictionary:
        try:
            values = schema.attribute_values(
                product.get('descriptionCategoryId'), product.get('typeId'), 10096
            )
            by_id = {
                str(item.get('id') or item.get('value_id')): str(item.get('value') or '').strip()
                for item in values
            }
            color_values = [by_id.get(str(value_id), '') for value_id in color_ids]
            color_values = [value for value in color_values if value]
        except Exception as error:
            print(f'[颜色回填] 字典值反查失败: {error}')

    if not color_values:
        return product

    raw_name = (color_name_attr or {}).get('sourceValue') or (color_name_attr or {}).get('value') or ''
    color_names = [part.strip() for part in re.split(r'[,，;]+', str(raw_name)) if part.strip()] or list(color_values)
    color_key = '商品颜色（Цвет товара）'
    color_name_key = '颜色名称（Название цвета）'

    def upsert(definition):
        existing = next((item for item in sku_attrs if isinstance(item, dict) and str(item.get('attrId') or item.get('id') or '') == str(definition['attrId'])), None)
        if existing:
            for key, value in definition.items():
                if key == 'values' or not existing.get(key):
                    existing[key] = value
            return existing
        sku_attrs.append(definition)
        return definition

    color_definition = upsert({
        'name': color_key, 'attrId': 10096, 'dictionaryId': 1494,
        'skuType': 'color', 'attrCategory': 'sales', 'values': color_values,
        'valueIds': color_ids[:len(color_values)], 'required': False,
    })
    name_definition = upsert({
        'name': color_name_key, 'attrId': 10097, 'skuType': 'text',
        'attrCategory': 'info', 'values': color_names, 'required': False,
    })

    for index, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        sku['combo'] = combo
        color = color_values[index] if index < len(color_values) else color_values[0]
        color_name = color_names[index] if index < len(color_names) else color_names[0]
        combo.setdefault(color_definition['name'], color)
        combo.setdefault(name_definition['name'], color_name)

    product['skuAttrs'] = sku_attrs
    return normalize_collected_color_skus(product, schema)


def normalize_collected_color_skus(product, schema=None):
    """Flatten Ozon collection colors into one valid value per SKU（旧 1260-1370）。"""
    schema = _resolve_schema(schema)
    sku_attrs = product.get('skuAttrs') or []
    skus = product.get('skus') or []
    color_attr = next((a for a in sku_attrs if str(_sku_attr_id(a) or '') == '10096'), None)
    color_name_attr = next((a for a in sku_attrs if str(_sku_attr_id(a) or '') == '10097'), None)
    if not color_attr or not isinstance(skus, list):
        return product

    color_key = color_attr.get('name') or '商品颜色（Цвет товара）'
    color_name_key = color_name_attr.get('name') if color_name_attr else ''
    source_values = color_attr.get('values') if isinstance(color_attr.get('values'), list) else []
    source_ids = color_attr.get('valueIds') if isinstance(color_attr.get('valueIds'), list) else []
    normalized_values = []
    normalized_ids = []
    normalized_names = []
    can_align_source_values = len(source_values) == len(skus)
    color_pattern = re.compile(
        r'(黑|白|灰|米|红|蓝|绿|黄|粉|紫|棕|橙|черн|бел|сер|беж|красн|син|голуб|зелен|зелён|желт|жёлт|розов|фиолет|сирен|корич|оранж|black|white|grey|gray|beige|red|blue|green|yellow|pink|purple|brown|orange)',
        re.I,
    )

    def dictionary_colors(value):
        parts = _split_dictionary_color_values(value)
        color_parts = [part for part in parts if color_pattern.search(part)]
        has_non_color_spec = any(not color_pattern.search(part) for part in parts)
        if has_non_color_spec and color_parts:
            return color_parts
        return color_parts or parts[:1]

    def clean_color_name(value):
        value = re.sub(r'^\s*\d+\s*(?:спиц(?:ы)?|骨)?\s*[-–—:]\s*', '', str(value or ''), flags=re.I)
        value = re.sub(r'\s*\([^)]*[A-ZА-Я]-?\d{3,}[^)]*\)\s*$', '', value, flags=re.I)
        return _normalize_color_name_for_ozon(value)

    source_id_by_color = {}
    for source_index, source_value in enumerate(source_values):
        source_colors = dictionary_colors(source_value)
        raw_source_ids = source_ids[source_index] if source_index < len(source_ids) else None
        source_id_list = raw_source_ids if isinstance(raw_source_ids, list) else [raw_source_ids]
        source_id_list = [item for item in source_id_list if item]
        for color_index, source_color in enumerate(source_colors):
            if color_index < len(source_id_list):
                source_id_by_color.setdefault(source_color.casefold(), source_id_list[color_index])
    colors_by_source_id = {}
    for source_color, source_id in source_id_by_color.items():
        colors_by_source_id.setdefault(str(source_id), set()).add(source_color)
    suspicious_source_ids = {
        source_id for source_id, colors in colors_by_source_id.items() if len(colors) > 1
    }

    for index, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        sku['combo'] = combo
        source_attributes = sku.get('attributes') if isinstance(sku.get('attributes'), dict) else {}
        source_keys = [str(key or '').strip().lower() for key in source_attributes]
        has_source_size = any(key in {'размер', 'size', '尺码', '尺寸'} for key in source_keys)
        has_source_color = any(key in {'цвет', 'color', 'colour', '颜色', '商品颜色'} for key in source_keys)
        if has_source_size and not has_source_color:
            combo.pop(color_key, None)
            if color_name_key:
                combo.pop(color_name_key, None)
        raw_color = combo.get(color_key)
        if not raw_color and (can_align_source_values or len(skus) == 1):
            raw_color = source_values[index] if index < len(source_values) else (source_values[0] if source_values else '')
        names = color_name_attr.get('values') if color_name_attr and isinstance(color_name_attr.get('values'), list) else []
        raw_name = combo.get(color_name_key) if color_name_key else ''
        if not raw_name and (len(names) == len(skus) or len(skus) == 1):
            raw_name = names[index] if index < len(names) else (names[0] if names else '')
        if raw_color and not color_pattern.search(str(raw_color)) and raw_name:
            raw_color = raw_name
        colors = dictionary_colors(raw_color)
        color_ids = []
        for color in colors:
            color_id = source_id_by_color.get(color.casefold())
            if not color_id or str(color_id) in suspicious_source_ids:
                resolved_color_id = _find_color_id(
                    color,
                    schema,
                    description_category_id=product.get('descriptionCategoryId'),
                    type_id=product.get('typeId'),
                    attribute_id=_sku_attr_id(color_attr),
                    dictionary_id=_sku_attr_dictionary_id(color_attr),
                )
                color_id = resolved_color_id or color_id
            if color_id:
                color_ids.append(color_id)
        color_value = ', '.join(colors)
        if color_value:
            combo[color_key] = color_value
            if color_value not in normalized_values:
                normalized_values.append(color_value)
                normalized_ids.append(color_ids if len(color_ids) > 1 else (color_ids[0] if color_ids else None))
        if color_name_key:
            raw_name = raw_name or color_value
            color_name = clean_color_name(raw_name) or color_value
            if color_name and color_name not in normalized_names:
                combo[color_name_key] = color_name
                normalized_names.append(color_name)
        if product.get('title'):
            sku['title'] = product['title']

    if normalized_values:
        color_attr['values'] = normalized_values
        color_attr['valueIds'] = normalized_ids
    if color_name_attr is not None and normalized_names:
        color_name_attr['values'] = normalized_names
    return product


def _is_color_name_attr(attr):
    if not isinstance(attr, dict):
        return False
    if str(_sku_attr_id(attr) or '') == '10097':
        return True
    name = str(attr.get('name') or '').lower()
    return any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS)


def _sku_attr_id(attr):
    if not isinstance(attr, dict):
        return None
    return attr.get('attrId') or attr.get('id') or attr.get('attribute_id') or attr.get('attributeId')


def _sku_attr_dictionary_id(attr):
    if not isinstance(attr, dict):
        return None
    return attr.get('dictionaryId') or attr.get('dictionary_id') or attr.get('dictionary')


def _match_sku_category_attr(attr, category_attrs):
    """旧 1394-1429。"""
    src_name = str(attr.get('name') or '')
    src_lower = src_name.lower()
    wants_color_name = _is_color_name_attr(attr)
    wants_color = (
        attr.get('skuType') == 'color'
        or src_lower in ('color', 'colour', 'цвет')
        or '颜色' in src_lower
        or 'цвет товара' in src_lower
    ) and not wants_color_name

    if wants_color_name:
        for cat_attr in category_attrs:
            if not isinstance(cat_attr, dict):
                continue
            name = (str(cat_attr.get('name') or '') + ' ' + str(cat_attr.get('name_zh') or '')).lower()
            if any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS):
                return cat_attr

    if wants_color:
        for cat_attr in category_attrs:
            if not isinstance(cat_attr, dict):
                continue
            name = (str(cat_attr.get('name') or '') + ' ' + str(cat_attr.get('name_zh') or '')).lower()
            if (
                'цвет товара' in name
                or '商品颜色' in name
                or ('color' in name and not any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS))
            ):
                return cat_attr

    for cat_attr in category_attrs:
        if isinstance(cat_attr, dict) and _match_attr_name(src_name, cat_attr.get('name', ''), cat_attr.get('name_zh', '')):
            return cat_attr

    return None


def _resolve_sku_attr_defs(sku_attrs, product=None, schema=None):
    """旧 1432-1465。"""
    if not isinstance(sku_attrs, list):
        return []

    resolved = [dict(attr) for attr in sku_attrs if isinstance(attr, dict)]
    missing_id_attrs = [a for a in resolved if a.get('name') and not _sku_attr_id(a)]
    if not missing_id_attrs or not product:
        return resolved

    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return resolved

    schema = _resolve_schema(schema)
    try:
        category_attrs = _get_bilingual_category_attributes(schema, desc_cat_id, type_id)
    except Exception as e:
        print(f'[build_ozon_skus] SKU属性ID匹配失败: {e}', flush=True)
        return resolved

    for attr in missing_id_attrs:
        matched_attr = _match_sku_category_attr(attr, category_attrs)
        if not matched_attr:
            continue

        attr['attrId'] = matched_attr.get('id')
        if matched_attr.get('dictionary_id'):
            attr['dictionaryId'] = matched_attr.get('dictionary_id')
        if _is_color_name_attr(attr):
            attr['skuType'] = attr.get('skuType') or 'text'
        elif attr.get('skuType') == 'color' or _sku_attr_dictionary_id(attr):
            attr['skuType'] = attr.get('skuType') or 'select'

    return resolved


def _ensure_color_name_in_sku_combos(skus, sku_attrs):
    """Backfill per-SKU color name values before publishing（旧 1468-1521）。"""
    if not isinstance(skus, list) or not isinstance(sku_attrs, list):
        return

    color_attr = next((a for a in sku_attrs if isinstance(a, dict) and a.get('skuType') == 'color'), None)
    color_name_attr = next((a for a in sku_attrs if _is_color_name_attr(a)), None)
    if not color_name_attr:
        return

    color_name = color_attr.get('name') if color_attr else ''
    color_name_attr_name = color_name_attr.get('name')
    color_values = color_attr.get('values') if color_attr and isinstance(color_attr.get('values'), list) else []
    color_name_values = color_name_attr.get('values') if isinstance(color_name_attr.get('values'), list) else []
    if not color_name_attr_name or not color_name_values:
        return

    color_to_name = {}
    for idx, color_value in enumerate(color_values):
        if color_value and idx < len(color_name_values) and color_name_values[idx]:
            color_to_name[str(color_value)] = color_name_values[idx]

    for idx, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.setdefault('combo', {})
        if not isinstance(combo, dict):
            combo = {}
            sku['combo'] = combo
        if combo.get(color_name_attr_name):
            continue

        direct_value = (
            sku.get('colorName')
            or sku.get('color_name')
            or sku.get('Название цвета')
            or sku.get('颜色名称')
        )
        if direct_value:
            combo[color_name_attr_name] = direct_value
            continue

        color_value = combo.get(color_name) if color_name else None
        mapped_value = color_to_name.get(str(color_value)) if color_value is not None else None
        if not mapped_value and idx < len(color_name_values):
            mapped_value = color_name_values[idx]
        if mapped_value:
            combo[color_name_attr_name] = mapped_value


# ============================================================================
# 尺寸归一化（旧 1813-1871）
# ============================================================================


def _first_positive_number(*values):
    for value in values:
        if value in (None, '', []):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return 0


def _normalize_dimension_mm(value, sku_hint=0):
    number = _first_positive_number(value)
    hint = _first_positive_number(sku_hint)
    if not number:
        return 0

    if hint:
        for factor in (10, 100, 1000):
            if abs(number - hint * factor) < 0.01:
                return hint

    while number > 3000:
        number = number / 10
    return number


def _resolve_item_dimensions(product):
    dimensions = product.get('dimensions') if isinstance(product.get('dimensions'), dict) else {}
    skus = product.get('skus') or []
    first_sku = next((sku for sku in skus if isinstance(sku, dict)), None)
    sku_length = _first_positive_number(first_sku.get('length'), first_sku.get('depth')) if first_sku else 0
    sku_width = _first_positive_number(first_sku.get('width')) if first_sku else 0
    sku_height = _first_positive_number(first_sku.get('height')) if first_sku else 0

    length = _normalize_dimension_mm(
        _first_positive_number(product.get('length'), dimensions.get('length'), dimensions.get('depth')),
        sku_length,
    )
    width = _normalize_dimension_mm(
        _first_positive_number(product.get('width'), dimensions.get('width')),
        sku_width,
    )
    height = _normalize_dimension_mm(
        _first_positive_number(product.get('height'), dimensions.get('height')),
        sku_height,
    )

    if first_sku and (not length or not width or not height) and sku_length and sku_width and sku_height:
        return sku_length, sku_width, sku_height

    return length, width, height


# ============================================================================
# 属性注入（旧 1878-1961）
# ============================================================================


def _inject_merge_code_to_model_attr(attrs, merge_code):
    """将"合并编号"(mergeCode) 注入到"型号名称"类目属性中（旧 1878-1928）。"""
    if not merge_code or not isinstance(attrs, list):
        return attrs

    exact_indexes = []
    fallback_indexes = []
    for index, attr in enumerate(attrs):
        if not isinstance(attr, dict):
            continue
        attr_name = (str(attr.get('name', '')) + ' ' + str(attr.get('name_zh', ''))).lower()
        if any(marker in attr_name for marker in ('для объединения в одну карточку', '针对合并为一张商品卡片')):
            exact_indexes.append(index)
        elif any(keyword.lower() in attr_name for keyword in _MODEL_ATTR_KEYWORDS):
            fallback_indexes.append(index)

    candidates = exact_indexes or fallback_indexes[:1]
    if not candidates:
        return attrs

    target_index = candidates[0]
    target_attr = attrs[target_index]
    target_id = target_attr.get('id')
    result = []
    for index, attr in enumerate(attrs):
        if index == target_index:
            normalized = dict(attr)
            normalized['value'] = str(merge_code)
            normalized['values'] = [{'value': str(merge_code)}]
            normalized.pop('dictionary_value_id', None)
            normalized.pop('dictionary_value_ids', None)
            result.append(normalized)
            continue
        if index in candidates or (target_id and isinstance(attr, dict) and attr.get('id') == target_id):
            continue
        result.append(attr)
    return result


def _format_ozon_hashtags(tags):
    if not tags:
        return ""
    if isinstance(tags, (list, tuple, set)):
        items = list(tags)
    elif isinstance(tags, str):
        items = tags.replace('\n', ' ').replace('，', ',').split(',') if ',' in tags else tags.split()
    else:
        items = [str(tags)]

    formatted = []
    for item in items:
        raw = str(item or '').strip()
        if not raw:
            continue
        for token in raw.split():
            clean = token.strip().lstrip('#').replace(' ', '_').replace('-', '_').strip('_')
            if clean:
                formatted.append('#' + clean)

    return ' '.join(list(dict.fromkeys(formatted))[:30])


def _inject_product_video_attributes(attrs, product, schema=None):
    """Rebuild Ozon video attributes from ERP's canonical video fields（旧 1931-1961）。"""
    attrs = [dict(attr) for attr in attrs if isinstance(attr, dict)] if isinstance(attrs, list) else []
    video_attr_ids = {'21845', '21841', '21837', '22273'}
    attrs = [attr for attr in attrs if str(attr.get('id') or '') not in video_attr_ids]

    def video_url(value):
        if isinstance(value, dict):
            value = value.get('url') or value.get('src') or value.get('video_url') or value.get('videoUrl')
        value = str(value or '').strip()
        return value if value.startswith(('http://', 'https://', '/api/')) else ''

    flat_videos = list(dict.fromkeys(
        value for value in (video_url(item) for item in (product.get('videos') or [])) if value
    ))
    cover = video_url(product.get('coverVideoUrl')) or (flat_videos[0] if flat_videos else '')
    description_videos = [video_url(item) for item in (product.get('videoList') or [])]
    if not description_videos:
        description_videos = [value for value in flat_videos if value != cover]
    description_videos = list(dict.fromkeys(
        value for value in description_videos if value and value != cover
    ))[:5]

    is_col_21841 = None
    if schema:
        try:
            desc_cat = product.get('descriptionCategoryId')
            t_id = product.get('typeId')
            cat_attrs = _get_bilingual_category_attributes(schema, desc_cat, t_id)
            target = next((a for a in cat_attrs if str(a.get('id')) == '21841'), None)
            if target:
                is_col_21841 = bool(target.get('is_collection'))
        except Exception:
            pass

    if is_col_21841 is False and len(description_videos) > 1:
        description_videos = description_videos[:1]

    if cover:
        attrs.append({'id': 21845, 'values': [{'value': cover}]})
    if description_videos:
        attrs.append({
            'id': 21841,
            'values': [{'value': value} for value in description_videos],
        })
    return attrs


# ============================================================================
# sources 多 SKU（旧 1524-1694 + 1697-1789）
# ============================================================================


def _find_color_id(color_name, schema=None, description_category_id=None, type_id=None,
                   attribute_id=None, dictionary_id=None):
    """查找颜色/字典值名称对应的 Ozon dictionary_value_id（旧 1697-1789）。"""
    if not color_name or not description_category_id or not type_id or not attribute_id:
        return None

    schema = _resolve_schema(schema)
    clean_name = color_name.split('（')[0].split('(')[0].strip().lower()
    cache_key = (description_category_id, type_id, attribute_id)

    cached_values = _color_cache.get(cache_key)
    if cached_values:
        for name, did in cached_values.items():
            if name.lower() == clean_name:
                return did
        for name, did in cached_values.items():
            if clean_name in name.lower() or name.lower() in clean_name:
                return did

    try:
        values = schema.attribute_values(description_category_id, type_id, attribute_id)
        if not values:
            return None

        cached_values = {}
        for v in values:
            vid = v.get('id') or v.get('value_id')
            vname = v.get('value', '')
            vinfo = v.get('info', '')
            vzh = v.get('value_zh', '')
            vru = v.get('value_ru', '')
            if vid and vname:
                cached_values[vname] = str(vid)
                if vzh:
                    cached_values[vzh] = str(vid)
                if vru:
                    cached_values[vru] = str(vid)
                if vinfo:
                    cached_values[vinfo] = str(vid)
                for part in vinfo.split():
                    if part and part not in cached_values:
                        cached_values[part] = str(vid)
        _color_cache[cache_key] = cached_values

        for name, did in cached_values.items():
            if name.lower() == clean_name:
                return did

        ru_name = _translate_color_to_ru(color_name) if _translate_color_to_ru else None
        if ru_name and ru_name != clean_name:
            for name, did in cached_values.items():
                if ru_name.lower() in name.lower() or name.lower() in ru_name.lower():
                    return did

        for name, did in cached_values.items():
            if clean_name in name.lower() or name.lower() in clean_name:
                return did

    except OzonAPIError as e:
        print(f'[颜色字典] 拉取失败: {e.message}')
    except Exception as e:
        print(f'[颜色字典] 查找异常: {e}')

    return None


def build_ozon_skus(skus, sku_attrs, product=None, schema=None):
    """将本地SKU数据转换为 Ozon API 要求的 sources 格式（旧 1524-1694）。"""
    if not skus or not isinstance(skus, list):
        return []

    schema = _resolve_schema(schema)
    sku_attrs = _resolve_sku_attr_defs(sku_attrs, product, schema)
    _ensure_color_name_in_sku_combos(skus, sku_attrs)

    ozon_skus = []
    for sku in skus:
        if not sku or not isinstance(sku, dict):
            continue

        offer_id = sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or sku.get('title') or ''
        source = {
            'offer_id': offer_id,
            'price': str(sku.get('price', 0) or 0),
            'stock': int(sku.get('stock', 0) or 0),
        }

        old_price = sku.get('oldPrice')
        if old_price:
            source['old_price'] = str(old_price)

        barcode = sku.get('barcode', '')
        if barcode:
            source['barcode'] = barcode

        weight = sku.get('weight')
        if weight and float(weight) > 0:
            source['weight'] = float(weight)
            source['weight_unit'] = 'g'

        length = _normalize_dimension_mm(sku.get('length') or sku.get('depth') or 0)
        width = _normalize_dimension_mm(sku.get('width') or 0)
        height = _normalize_dimension_mm(sku.get('height') or 0)
        if length or width or height:
            source['dimension_unit'] = 'mm'
            if length:
                source['depth'] = float(length)
            if width:
                source['width'] = float(width)
            if height:
                source['height'] = float(height)

        combo = sku.get('combo') or {}
        if combo and sku_attrs:
            sku_attr_list = []
            sku_images = sku.get('images') or []
            for attr_name, attr_value in combo.items():
                if not attr_value:
                    continue
                attr_def = None
                for a in (sku_attrs if isinstance(sku_attrs, list) else []):
                    if a and a.get('name') == attr_name:
                        attr_def = a
                        break
                attr_id = _sku_attr_id(attr_def)
                dictionary_id = _sku_attr_dictionary_id(attr_def)
                if not attr_def or not attr_id:
                    continue

                is_product_color = str(attr_id) == '10096' or attr_def.get('skuType') == 'color'
                if is_product_color and (dictionary_id or str(attr_id) == '10096'):
                    color_values = _split_dictionary_color_values(attr_value)
                    stored_ids = []
                    definition_values = attr_def.get('values') if isinstance(attr_def.get('values'), list) else []
                    definition_ids = attr_def.get('valueIds') if isinstance(attr_def.get('valueIds'), list) else []
                    try:
                        value_index = definition_values.index(attr_value)
                    except ValueError:
                        value_index = -1
                    if value_index >= 0 and value_index < len(definition_ids):
                        raw_stored_ids = definition_ids[value_index]
                        stored_ids = raw_stored_ids if isinstance(raw_stored_ids, list) else [raw_stored_ids]

                    assembled_values = []
                    for color_index, color_value in enumerate(color_values):
                        color_id = stored_ids[color_index] if color_index < len(stored_ids) else None
                        if not color_id:
                            color_id = _find_color_id(
                                color_value,
                                schema,
                                description_category_id=(product or {}).get('descriptionCategoryId'),
                                type_id=(product or {}).get('typeId'),
                                attribute_id=attr_id,
                                dictionary_id=dictionary_id or 1494,
                            )
                        assembled_values.append(
                            {'dictionary_value_id': color_id} if color_id else {'value': str(color_value)}
                        )
                    color_attr_item = {
                        'id': attr_id,
                        'values': assembled_values,
                    }
                    if sku_images:
                        color_attr_item['images'] = sku_images[:8]
                    sku_attr_list.append(color_attr_item)
                elif attr_def.get('skuType') == 'select' and dictionary_id:
                    dict_value_id = _find_color_id(
                        attr_value,
                        schema,
                        description_category_id=(product or {}).get('descriptionCategoryId'),
                        type_id=(product or {}).get('typeId'),
                        attribute_id=attr_id,
                        dictionary_id=dictionary_id,
                    )
                    sku_attr_list.append({
                        'id': attr_id,
                        'values': [{'dictionary_value_id': dict_value_id}] if dict_value_id
                                   else [{'value': str(attr_value)}],
                    })
                else:
                    text_value = _normalize_color_name_for_ozon(attr_value) if str(attr_id) == '10097' else str(attr_value)
                    if not text_value:
                        continue
                    sku_attr_list.append({
                        'id': attr_id,
                        'values': [{'value': text_value}]
                    })

            if sku_attr_list:
                source_attrs = {}
                for attr in sku_attr_list:
                    target = source_attrs.setdefault(attr['id'], {'id': attr['id'], 'values': []})
                    existing = {
                        (value.get('dictionary_value_id'), str(value.get('value') or ''))
                        for value in target['values']
                    }
                    for value in attr.get('values', []):
                        signature = (value.get('dictionary_value_id'), str(value.get('value') or ''))
                        if signature not in existing:
                            target['values'].append(value)
                            existing.add(signature)
                    if attr.get('images'):
                        target['images'] = list(dict.fromkeys(
                            (target.get('images') or []) + attr['images']
                        ))[:8]
                source['attributes'] = list(source_attrs.values())

        ozon_skus.append(source)

    return ozon_skus


# ============================================================================
# 店铺币种（旧 1792-1810）
# ============================================================================


def _get_store_currency(session, store_id=None):
    """获取店铺合同币种（Ozon 不允许跨币种发布）。

    新版走 store 模块：指定店铺取其 currency，否则取第一个 active 店铺。
    """
    if session is None:
        return None
    try:
        if store_id:
            store = store_service.resolve_store(session, store_id)
            if store and store.currency:
                return store.currency
        return store_service.get_default_currency(session)
    except Exception as e:
        print(f'[币种] 查询店铺币种失败: {e}')
        return None


# ============================================================================
# 核心 item 组装（旧 1964-2054）
# ============================================================================


def _as_weight(product):
    """产品级重量（克）。新版 weight 可能是字符串，weightValue 是数字。"""
    weight = product.get('weight')
    if weight in (None, '', []):
        weight = product.get('weightValue')
    try:
        number = float(weight)
    except (TypeError, ValueError):
        return 0
    return int(number) if number.is_integer() else number


def build_ozon_product_item(product, store_id=None, schema=None, currency_code=None):
    """将本地商品数据组装为 Ozon /v3/product/import 要求的 item 格式（旧 1964-2054）。"""
    schema = _resolve_schema(schema)
    _normalize_product_category_ids(product)
    ensure_platform_sku_codes(product)
    images = product.get('images') or []
    if isinstance(images, list):
        images = [img for img in images if img][:30]
    else:
        images = []
    primary_image = images[0] if images else ''
    depth, width, height = _resolve_item_dimensions(product)

    skus = product.get('skus') or []
    first_sku_code = ''
    if skus and isinstance(skus, list) and skus[0]:
        first_sku_code = skus[0].get('skuCode') or skus[0].get('offerId') or ''

    product_attrs = product.get('attributes', [])
    product_attrs = list(product_attrs) if isinstance(product_attrs, list) else []
    product_attrs = _inject_merge_code_to_model_attr(product_attrs, product.get('mergeCode', ''))
    product_attrs = _inject_product_video_attributes(product_attrs, product, schema=schema)
    # 型号名等西里尔文专用属性不能带中文，否则 Ozon 判
    # BR_chinese_hieroglyphs_in_attribute 直接打回（实测于真实店铺）。
    product_attrs = _latinize_cyrillic_only_attrs(product_attrs)

    # 必填与高频合规属性强化（对齐真实上架成功结构）
    existing_attr_ids = {a.get('id') for a in product_attrs if isinstance(a, dict) and a.get('id')}

    # 1. 属性 8229: 类型 (Тип) - Ozon 核心类目类型属性，字典值等于 type_id
    t_id = product.get('typeId') or product.get('type_id')
    if t_id and 8229 not in existing_attr_ids:
        try:
            product_attrs.append({'id': 8229, 'name': 'Тип', 'dictionary_value_id': int(t_id)})
            existing_attr_ids.add(8229)
        except (ValueError, TypeError):
            pass

    # 2. 属性 85: 品牌 (Бренд) - 无品牌统一填 126745801 (Нет бренда)
    brand_val = str(product.get('brand') or '').strip()
    if 85 not in existing_attr_ids:
        if _is_no_brand_value(brand_val):
            product_attrs.append({'id': 85, 'name': 'Бренд', 'dictionary_value_id': 126745801})
            existing_attr_ids.add(85)

    # 3. 属性 4191: 描述全文
    desc_text = str(product.get('description') or product.get('ai_description') or '').strip()
    if desc_text and 4191 not in existing_attr_ids:
        product_attrs.append({'id': 4191, 'name': 'Описание', 'value': desc_text})
        existing_attr_ids.add(4191)

    # 4. 属性 23171: 标签 / hashtags
    # Ozon 规范：每个标签必须以 # 开头，内部不能有空格（下划线连接），标签间以空格分隔
    for attr in product_attrs:
        if isinstance(attr, dict) and attr.get('id') == 23171:
            raw_v = attr.get('value') or (attr.get('values') and attr['values'][0].get('value')) or ''
            formatted = _format_ozon_hashtags(raw_v)
            attr['value'] = formatted
            attr['values'] = [{'value': formatted}]

    tags_val = product.get('hashtags') or product.get('tags') or product.get('tagList')
    if tags_val and 23171 not in existing_attr_ids:
        tag_text = _format_ozon_hashtags(tags_val)
        if tag_text:
            product_attrs.append({'id': 23171, 'name': 'Хештеги', 'value': tag_text, 'values': [{'value': tag_text}]})
            existing_attr_ids.add(23171)

    # 5. 属性 9048: 型号名（纯西里尔/拉丁字符）
    if 9048 not in existing_attr_ids:
        import hashlib
        sku_seed = str(first_sku_code or product.get('id') or 'model')
        h = hashlib.md5(sku_seed.encode('utf-8')).hexdigest()[:8].upper()
        product_attrs.append({'id': 9048, 'name': 'Название модели', 'value': f'MOD-{h}'})
        existing_attr_ids.add(9048)

    # 6. 属性 4389: 原产国（中国 = 90296 Китай）
    if 4389 not in existing_attr_ids:
        product_attrs.append({'id': 4389, 'name': 'Страна-изготовитель', 'dictionary_value_id': 90296})
        existing_attr_ids.add(4389)

    # 7. 规格参数与特征映射（将采集到的材质、颜色、尺寸等键值对合入属性列表）
    chars = product.get('characteristics') or []
    if isinstance(chars, list):
        for c in chars:
            if not isinstance(c, dict):
                continue
            title_k = str(c.get('title') or '').strip()
            val_v = str(c.get('value') or '').strip()
            if not title_k or not val_v:
                continue
            # 若尚未映射为数字 ID，先保留为命名属性交由后续 match_attributes_by_name 处理
            if not any(a.get('name') == title_k for a in product_attrs if isinstance(a, dict)):
                product_attrs.append({'id': None, 'name': title_k, 'value': val_v})

    if currency_code is None:
        currency_code = _get_store_currency(schema.session, store_id) or _default_currency()

    raw_title = str(product.get('title', '') or '')
    cleaned_title = re.sub(r'(?i)\bozon\b', '', raw_title).strip() or raw_title

    # 价格防御：确保 price 为有效数值字符串，且 old_price 必须严格大于 price
    raw_p = product.get('price')
    try:
        f_price = float(raw_p) if raw_p not in (None, '') else 0.0
    except (ValueError, TypeError):
        f_price = 0.0

    raw_op = product.get('oldPrice')
    try:
        f_old_price = float(raw_op) if raw_op not in (None, '') else 0.0
    except (ValueError, TypeError):
        f_old_price = 0.0

    # 如果划线原价小于等于现价，自动生成 30% 的折扣划线价，确保 Ozon 审核建卡通过
    if f_price > 0:
        if f_old_price <= f_price:
            f_old_price = round(f_price * 1.3, 2)
            old_price_str = f"{f_old_price:.2f}"
        else:
            old_price_str = str(raw_op or '')
        price_str = str(raw_p or '')
    else:
        price_str = str(raw_p or '')
        old_price_str = str(raw_op or '') if f_old_price > f_price else ''

    item = {
        'name': cleaned_title,
        'offer_id': first_sku_code or str(product.get('id', '')),
        'description_category_id': product.get('descriptionCategoryId'),
        'type_id': product.get('typeId'),
        'price': price_str,
        'currency_code': currency_code,
        'vat': VAT_MAP.get(str(product.get('vatRate', '')), '0'),
        'weight': _as_weight(product),
        'weight_unit': 'g',
        'dimension_unit': 'mm',
        'width': width,
        'height': height,
        'depth': depth,
        'primary_image': primary_image,
        'images': images,
        'attributes': build_ozon_attributes(product_attrs),
    }

    if old_price_str:
        item['old_price'] = old_price_str

    description = product.get('description') or ''
    if description:
        item['description'] = description

    barcode = product.get('barcode') or ''
    if barcode:
        item['barcode'] = barcode

    brand = product.get('brand') or '无品牌'
    item['vendor'] = brand

    videos = product.get('videos') or []
    if videos:
        item['videos'] = videos

    points_for_reviews = product.get('pointsForReviews') or ''
    if points_for_reviews:
        item['points_for_reviews'] = points_for_reviews

    skus = product.get('skus') or []
    sku_attrs = product.get('skuAttrs') or []
    if skus:
        item['sources'] = build_ozon_skus(skus, sku_attrs, product, schema)

    return item


# ============================================================================
# split / merge 模式（旧 2057-2205）
# ============================================================================


def _sku_offer_id(sku):
    if not isinstance(sku, dict):
        return ''
    return str(
        sku.get('offerId')
        or sku.get('skuCode')
        or sku.get('offer_id')
        or sku.get('title')
        or ''
    ).strip()


def _valid_skus(product):
    skus = product.get('skus') or product.get('skuList') or product.get('variants') or []
    if not isinstance(skus, list):
        return []
    return [sku for sku in skus if isinstance(sku, dict) and (_sku_offer_id(sku) or sku.get('price'))]


def _normalize_publish_mode(mode):
    mode = str(mode or '').strip().lower()
    if mode in ('split', 'separate', 'single', 'sku', 'sku_items', 'separate_skus'):
        return 'split'
    if mode in ('merge', 'variant', 'variants', 'group', 'grouped'):
        return 'merge'
    return ''


def _has_merge_model_id(product):
    for key in ('model_id', 'modelId', 'mergeModelId', 'merge_model_id'):
        value = product.get(key)
        if value is not None and str(value).strip():
            return True
    return False


def _should_split_sku_items(product, publish_mode=None):
    mode = _normalize_publish_mode(publish_mode or product.get('publishMode') or product.get('publish_mode'))
    if mode == 'split':
        return True
    if mode == 'merge':
        return False
    return len(_valid_skus(product)) > 1 and not _has_merge_model_id(product)


def _product_for_single_sku(product, sku):
    split_product = copy.deepcopy(product)
    split_sku = copy.deepcopy(sku)
    offer_id = _sku_offer_id(sku)
    if offer_id:
        split_sku.setdefault('skuCode', offer_id)
        split_sku.setdefault('offerId', offer_id)
    base_title = str(product.get('title') or '').strip()

    split_product['skus'] = [split_sku]
    split_product['skuList'] = [copy.deepcopy(split_sku)]
    split_product['variants'] = [copy.deepcopy(split_sku)]
    split_product['offerId'] = offer_id
    split_product['mergeCode'] = product.get('mergeCode') or offer_id or ''
    split_product['title'] = base_title or str(sku.get('title') or '').strip()

    for sku_key, product_key in (
        ('price', 'price'),
        ('oldPrice', 'oldPrice'),
        ('barcode', 'barcode'),
        ('weight', 'weight'),
        ('length', 'length'),
        ('width', 'width'),
        ('height', 'height'),
    ):
        value = sku.get(sku_key)
        if value not in (None, '', []):
            split_product[product_key] = value

    sku_images = sku.get('images') or []
    if isinstance(sku_images, list) and sku_images:
        product_images = product.get('images') if isinstance(product.get('images'), list) else []
        split_product['images'] = list(dict.fromkeys(
            [image for image in sku_images + product_images if image]
        ))

    return split_product


def _merge_source_attrs_to_item(item):
    sources = item.get('sources') or []
    if not sources or not isinstance(sources[0], dict):
        return item

    source_attrs = sources[0].get('attributes') or []
    if not isinstance(source_attrs, list) or not source_attrs:
        return item

    item_attrs = item.get('attributes') if isinstance(item.get('attributes'), list) else []
    by_id = {attr.get('id'): idx for idx, attr in enumerate(item_attrs) if isinstance(attr, dict) and attr.get('id')}

    for attr in source_attrs:
        if not isinstance(attr, dict) or not attr.get('id') or not attr.get('values'):
            continue
        if attr['id'] in by_id:
            item_attrs[by_id[attr['id']]] = attr
        else:
            by_id[attr['id']] = len(item_attrs)
            item_attrs.append(attr)

    item['attributes'] = item_attrs
    return item


def build_ozon_product_items(product, store_id=None, publish_mode=None, schema=None, currency_code=None):
    """Build one or many Ozon import items from one ERP product（旧 2173-2205）。"""
    schema = _resolve_schema(schema)
    if currency_code is None:
        currency_code = _get_store_currency(schema.session, store_id) or _default_currency()
    normalize_collected_color_skus(product, schema)
    ensure_platform_sku_codes(product)
    skus = _valid_skus(product)
    if not skus or not _should_split_sku_items(product, publish_mode):
        item = build_ozon_product_item(product, store_id=store_id, schema=schema, currency_code=currency_code)
        _merge_source_attrs_to_item(item)
        return [item]

    items = []
    seen_offer_ids = set()
    for index, sku in enumerate(skus, start=1):
        split_product = _product_for_single_sku(product, sku)
        item = build_ozon_product_item(split_product, store_id=store_id, schema=schema, currency_code=currency_code)
        _merge_source_attrs_to_item(item)

        offer_id = str(item.get('offer_id') or '').strip()
        if not offer_id or offer_id in seen_offer_ids:
            offer_id = f'{product.get("id", "sku")}-{index}'
            item['offer_id'] = offer_id
            if item.get('sources'):
                item['sources'][0]['offer_id'] = offer_id
        seen_offer_ids.add(offer_id)
        items.append(item)

    return items or [build_ozon_product_item(product, store_id=store_id, schema=schema, currency_code=currency_code)]


# ============================================================================
# 必填属性预填（旧 2212-2336）
# ============================================================================


def _is_no_brand_value(value):
    text = str(value or '').strip().lower()
    return not text or text in ('无品牌', 'нет бренда', 'none', 'copy', 'no brand')


def prefill_required_attributes(product, schema=None):
    """为商品预填 Ozon 类目必填属性的默认值（旧 2217-2336）。"""
    schema = _resolve_schema(schema)
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return {'prefilled': 0, 'required_remaining': [], 'all_required': 0}

    try:
        all_attrs = _get_bilingual_category_attributes(schema, desc_cat_id, type_id)
    except Exception as e:
        print(f'[属性预填] 拉取类目属性失败: {e}')
        return {'prefilled': 0, 'required_remaining': [], 'all_required': 0, 'error': str(e)}

    required_attrs = [a for a in all_attrs if a.get('is_required') or a.get('required')]

    from data.category_mapping_general import resolve_default_value

    existing_attrs = product.get('attributes', [])
    existing_attr_ids = set()
    existing_attr_names = set()
    existing_brand_value = None
    if isinstance(existing_attrs, list):
        for a in existing_attrs:
            if not isinstance(a, dict):
                continue
            if a.get('id'):
                existing_attr_ids.add(a.get('id'))
            name = (a.get('name') or '').strip()
            if name:
                existing_attr_names.add(name.lower())
                name_lower = name.lower()
                if any(kw in name_lower for kw in BRAND_KEYWORDS):
                    val = (a.get('value') or '').strip()
                    if not _is_no_brand_value(val):
                        existing_brand_value = val

    prefilled_attrs = list(existing_attrs) if isinstance(existing_attrs, list) else []
    prefilled_count = 0
    remaining = []

    for attr in required_attrs:
        attr_id = attr.get('id')
        if attr_id in existing_attr_ids:
            continue

        attr_name = attr.get('name', '') or ''
        attr_name_zh = attr.get('name_zh', '') or attr_name
        attr_name_lower = attr_name.lower()
        attr_name_zh_lower = attr_name_zh.lower()

        # 1. 属性 8229: 类型 (Тип)
        if attr_id == 8229 or any(kw in attr_name_lower for kw in ('тип', 'тип товара')):
            t_id = product.get('typeId') or product.get('type_id') or type_id
            if t_id:
                try:
                    prefilled_attrs.append({
                        'id': 8229,
                        'name': attr_name_zh or 'Тип',
                        'dictionary_value_id': int(t_id),
                        '_prefilled': True,
                    })
                    prefilled_count += 1
                    continue
                except (ValueError, TypeError):
                    pass

        # 2. 属性 85: 品牌 (Бренд)
        is_brand_attr = attr_id == 85 or any(kw in attr_name_lower or kw in attr_name_zh_lower for kw in BRAND_KEYWORDS)
        if is_brand_attr:
            if any(any(kw in n for kw in BRAND_KEYWORDS) for n in existing_attr_names):
                continue
            product_brand = (product.get('brand') or '').strip()
            if _is_no_brand_value(product_brand):
                prefilled_attrs.append({
                    'id': 85,
                    'name': attr_name_zh or 'Бренд',
                    'dictionary_value_id': 126745801,
                    '_prefilled': True,
                })
                prefilled_count += 1
                continue
            default_val = resolve_default_value(attr_name, attr_name_zh, product)
        else:
            is_model_attr = any(
                keyword.lower() in (attr_name + ' ' + attr_name_zh).lower()
                for keyword in _MODEL_ATTR_KEYWORDS
            )
            if is_model_attr:
                default_val = resolve_default_value(attr_name, attr_name_zh, product)
            else:
                default_val = None

        if default_val:
            prefilled_attrs.append({
                'id': attr_id,
                'name': attr_name_zh,
                'value': default_val,
                '_prefilled': True,
            })
            prefilled_count += 1
        else:
            remaining.append({
                'id': attr_id,
                'name': attr_name_zh,
                'description': attr.get('description', ''),
                'type': attr.get('type', ''),
                'dictionary_id': attr.get('dictionary_id'),
            })

    if prefilled_count > 0:
        product['attributes'] = prefilled_attrs

    return {
        'prefilled': prefilled_count,
        'required_remaining': remaining,
        'all_required': len(required_attrs),
    }


# ============================================================================
# 价格偏移（旧 2399-2426）
# ============================================================================


def _apply_price_offset(product, price_offset):
    try:
        offset = float(price_offset or 0)
    except (TypeError, ValueError):
        offset = 0
    if not offset:
        return product

    for key in ('price', 'oldPrice'):
        value = product.get(key)
        if value not in (None, ''):
            try:
                product[key] = round(float(value) + offset, 2)
            except (TypeError, ValueError):
                pass

    for sku in (product.get('skus') or []):
        if not isinstance(sku, dict):
            continue
        for key in ('price', 'oldPrice'):
            value = sku.get(key)
            if value not in (None, ''):
                try:
                    sku[key] = round(float(value) + offset, 2)
                except (TypeError, ValueError):
                    pass

    return product


# ============================================================================
# 统一入口
# ============================================================================


def build_items(product, price_offset=0, store_id=None, publish_mode=None, schema=None, session=None):
    """发布 item 组装入口（替代旧 build_ozon_product_items 的调用方式）。

    - 价格偏移在此统一应用一次（与旧 _publish_product_async 一致）；
    - split/merge 由 publish_mode 决定（旧 build_ozon_product_items）。
    """
    if not product:
        raise ValueError('商品不存在')
    if schema is None and session is not None:
        schema = CategorySchema(session)
    _apply_price_offset(product, price_offset)
    return build_ozon_product_items(
        product,
        store_id=store_id,
        publish_mode=publish_mode,
        schema=schema,
    )
