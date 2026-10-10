"""Ozon 官方 API 错误码与俄文提示智能汉化器 (Ozon Error Translator)

将 Ozon 异步审核与接口调用中的俄文校验错误、英文错误码，实时转译为可读、可指引的中文诊断。
"""
from __future__ import annotations

import re
from typing import Any

# 模式匹配规则表：(正则表达式, 中文诊断或格式化模板)
_ERROR_TRANSLATION_RULES: list[tuple[re.Pattern, str]] = [
    # 1. 标签相关
    (re.compile(r"Каждый х[еэ]штег должен быть отделен пробелом.*|BR_hashtag_validation", re.I),
     "标签格式错误：每个标签必须以 # 开头且词内不能有空格，多个标签之间用空格隔开"),
    (re.compile(r"Х[еэ]штег:.*укажите только буквы, цифры.*", re.I),
     "标签字符无效：仅允许字母、数字、下划线和 #，标签之间用空格隔开"),
    (re.compile(r"Превышено максимальное количество х[еэ]штегов.*", re.I),
     "标签数量超限：单商品最多允许 30 个主题标签"),

    # 2. 视频与媒体文件相关
    (re.compile(r"В поле можно выбрать только одно значение.*|ERROR_ATTRIBUTE_IS_NOT_COLLECTION", re.I),
     "单值属性超限：该字段（如产品描述视频）在 Ozon 仅允许填写 1 个值，不能填写多个"),
    (re.compile(r"Количество медиафайлов превышает допустимое.*|MEDIA_LIMIT_EXCEEDED", re.I),
     "媒体文件超限：单商品图片加视频总数不得超过 30 个"),
    (re.compile(r"Не удалось загрузить видео.*|VIDEO_DOWNLOAD_ERROR", re.I),
     "视频解析失败：Ozon 无法下载该视频直链，请检查视频链接是否公开可访问"),
    (re.compile(r"Не удалось загрузить изображение.*|IMAGE_DOWNLOAD_ERROR", re.I),
     "图片解析失败：Ozon 无法下载该图片直链，请检查图片网络或转存"),

    # 3. 属性与数值格式相关
    (re.compile(r"Заполните атрибут целым числом.*|VALUE_MUST_BE_INTEGER", re.I),
     "数值格式错误：该类目属性必须填写整数，不能填文本或小数"),
    (re.compile(r"Значение атрибута .* должно быть числом.*", re.I),
     "数值格式错误：该属性必须为纯数字"),
    (re.compile(r"Укажите значение из справочника.*", re.I),
     "字典值无效：必须在 Ozon 官方下拉字典中选择标准选项"),
    (re.compile(r"item\[\d+\] 字典属性 (.*?) 缺少 dictionary_value_id"),
     r"类目字典属性【\1】缺少标准字典 ID，请在编辑页选择有效选项"),

    # 4. 原产国与品牌相关
    (re.compile(r"Укажите корректную страну производства.*|BR_country_validation", re.I),
     "原产国格式错误：必须使用标准字典值（中国 = Китай / 字典 ID 90296）"),
    (re.compile(r"BR_brand_in_stop_list", re.I),
     "品牌受限：该品牌在 Ozon 强制认证黑名单中，建议改用“无品牌（Нет бренда）”发布"),
    (re.compile(r"BR_wrong_name", re.I),
     "品牌名称不合规：品牌名拼写错误或不存在，建议改用“无品牌”"),
    (re.compile(r"Укажите бренд.*|BRAND_IS_REQUIRED", re.I),
     "缺少品牌：请填写品牌，无品牌请选择“无品牌（Нет бренда）”"),

    # 5. 违禁词与字符集
    (re.compile(r"FB_Merch_Ozon|.*запрещено упоминание OZON.*", re.I),
     "敏感词拦截：标题或描述中不得包含“OZON/Ozon”字样"),
    (re.compile(r"BR_chinese_hieroglyphs_in_attribute", re.I),
     "字符集错误：型号名称等类目属性中含有中文字符，Ozon 仅允许俄文或英文"),

    # 6. 库存与仓库相关
    (re.compile(r"Product is not created|PRODUCT_IS_NOT_CREATED", re.I),
     "商品尚未在 Ozon 审核建卡激活，暂无法同步库存（待审核通过后可点击同步库存）"),
    (re.compile(r"Stock is updated too frequently.*", re.I),
     "库存更新过于频繁，Ozon 正在处理上一轮更新请求，请稍候 1-2 分钟后再试"),
    (re.compile(r"cant find warehouses for companyID.*", re.I),
     "仓库不存在或未绑定该店铺，请检查店铺仓库设置"),
    (re.compile(r"Warehouse is not active.*", re.I),
     "仓库未启用或暂停营业，无法分配库存"),

    # 7. 货号与价格
    (re.compile(r"invalid Request\.OfferId: value length must be at most 50 characters", re.I),
     "货号超长：Offer ID（平台SKU/货号）长度不能超过 50 个字符"),
    (re.compile(r"Товар с таким артикулом уже существует.*|DUPLICATE_OFFER_ID", re.I),
     "货号重复：该货号（Offer ID）在该店铺中已存在，不可重复建卡"),
    (re.compile(r"Цена должна быть больше нуля.*", re.I),
     "售价必须大于 0"),
    (re.compile(r"Цена до скидки должна быть больше цены со скидкой.*", re.I),
     "划线原价必须大于实际售价"),

    # 8. 审核与系统状态
    (re.compile(r"DESCRIPTION_DECLINE|.*не соответствует его типу.*", re.I),
     "审核被拒：商品实物/图片与所选类型（Тип）不符，请在采集箱编辑页修改类目/商品类型为正确类别（如改选正确的牙胶/摇铃类目）"),
    (re.compile(r"MODERATION_DECLINE|.*Товар отклонен модерацией.*", re.I),
     "审核被拒：未通过 Ozon 官方合规审核，请检查标题描述与类目属性"),
    (re.compile(r"Товар заблокирован|ITEM_IS_BLOCKED", re.I),
     "商品已被 Ozon 官方封禁或下架"),
    (re.compile(r"REQUIRED_ATTRIBUTE_IS_MISSING", re.I),
     "类目必填属性缺失，请完善必填属性后再提交"),
]


def translate_ozon_error(error_text: str | None) -> str:
    """将单条或组合错误文本翻译为规范中文。"""
    if not error_text:
        return ""
    raw = str(error_text).strip()
    if not raw:
        return ""

    # 支持多条错误以分号分隔的场景
    parts = [p.strip() for p in raw.split(";") if p.strip()]
    translated_parts: list[str] = []

    for part in parts:
        matched = False
        for pattern, replacement in _ERROR_TRANSLATION_RULES:
            if pattern.search(part):
                if "\\" in replacement:
                    translated_parts.append(pattern.sub(replacement, part))
                else:
                    translated_parts.append(replacement)
                matched = True
                break
        if not matched:
            translated_parts.append(part)

    return "；".join(list(dict.fromkeys(translated_parts)))


def translate_error_items(errors: list[Any] | None) -> list[str]:
    """批量处理来自 Ozon 或内部的错误列表，返回中文错误提示列表。"""
    if not errors:
        return []
    result: list[str] = []
    for item in errors:
        if isinstance(item, dict):
            # Ozon 标准格式: {"code": "...", "message": "...", "description": "..."}
            desc = item.get("description") or item.get("message") or item.get("code") or ""
            translated = translate_ozon_error(str(desc))
            if translated:
                result.append(translated)
        elif isinstance(item, str):
            translated = translate_ozon_error(item)
            if translated:
                result.append(translated)
    return list(dict.fromkeys(result))
