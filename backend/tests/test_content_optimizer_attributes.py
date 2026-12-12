"""Attribute completion uses product evidence, not Ozon recommendations as assertions."""
from __future__ import annotations

import json

import pytest

from erp.modules.content_optimizer import attributes, service
from erp.shared import ozon_client

TITLE = "Набор светодиодных свечей с мерцающим пламенем, 6 шт., реалистичные"
SCHEMA = [
    {"id": 4384, "name": "Комплектация", "type": "String"},
    {"id": 10019, "name": "Особенности свечи", "dictionary_id": 100, "is_collection": True},
    {"id": 9944, "name": "Аромат", "dictionary_id": 200},
    {"id": 21738, "name": "Состав свечи", "dictionary_id": 300},
    {"id": 600, "name": "Материал", "dictionary_id": 400},
    {"id": 601, "name": "Количество предметов в наборе", "type": "Integer", "is_required": True},
    {"id": 602, "name": "Объем, мл", "type": "Decimal"},
]


def data(title=TITLE, desc="", current=None):
    info = {"id": 10, "offer_id": "A-10", "name": title}
    return {"info": info, "attr_info": {**info, "description_category_id": 44, "type_id": 55,
                                       "attributes": current or []}, "description": {"description": desc}}


def score(*ids):
    return {"groups": [{"key": "other_attributes", "improve_at_least": 7,
                        "improve_attributes": [{"id": i} for i in ids]}]}


@pytest.fixture(autouse=True)
def schema(monkeypatch):
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": SCHEMA})
    opts = {(10019, "Светодиодная"): 970676340, (9944, "Без отдушки"): 970636510, (600, "Сталь"): 71}

    def search(category, kind, field, value, **kw):
        assert (category, kind) == (44, 55)
        option = opts.get((field, value))
        return {"result": [{"id": option, "value": value}] if option else []}

    monkeypatch.setattr(ozon_client, "search_attribute_values", search)
    monkeypatch.setattr(ozon_client, "get_attribute_values", lambda c, t, field, **kw: {
        "result": [{"value": name, "id": option} for (fid, name), option in opts.items() if fid == field],
    })


def test_led_and_package_grounded_in_title_no_model_needed():
    edits, report = attributes.build_plan(data(), score(4384, 10019, 9944, 21738, 602), {})
    by_id = {entry["id"]: entry for entry in edits}
    assert by_id[4384]["values"] == [{"value": "Светодиодные свечи — 6 шт."}]
    assert by_id[10019]["values"] == [{"dictionary_value_id": 970676340}]
    assert by_id[601]["values"] == [{"value": "6"}]
    assert set(by_id) == {4384, 10019, 601}
    assert (report["recommendedCount"], report["readyRecommendedCount"], report["improveAtLeast"]) == (5, 2, 7)
    assert all(row["status"] == "no_evidence" for row in report["fields"] if row["id"] in {9944, 21738, 602})


@pytest.mark.parametrize("title", ["LED лампа E6", "Аксессуар для светодиодных свечей, 6 шт.",
                                    "Набор ламп: 6 шт. или 4 шт.", "Набор ламп, до 6 шт.",
                                    "Набор ламп по 6 шт.", "Набор ламп 4 × 6 шт."])
def test_title_does_not_infer_model_number_accessories_or_ranges(title):
    edits, _ = attributes.build_plan(data(title), score(4384, 10019), {})
    assert edits == []


def test_source_conflict_and_existing_value_are_preserved():
    src = {"attributes": [{"name": "Материал", "value": "Пластик"}]}
    edits, report = attributes.build_plan(data("Товар", "Материал: Сталь", [
        {"id": 9944, "values": [{"dictionary_value_id": 7}]},
    ]), score(600, 9944), {}, source=src)
    assert not edits
    rows = {row["id"]: row for row in report["fields"]}
    assert rows[600]["status"] == "conflict" and rows[9944]["status"] == "preserved"


def test_structured_source_facts_use_official_dictionary_and_types():
    source = {"attributes": [{"name": "Материал", "value": "Сталь", "dictionaryValueId": 666},
                             {"name": "Объем, мл", "value": "12,5"}]}
    edits, report = attributes.build_plan(data("Товар"), score(600, 602), {}, source=source)
    assert [row["values"] for row in edits] == [[{"dictionary_value_id": 71}], [{"value": "12.5"}]]
    assert {row["id"]: row for row in report["fields"]}[600]["source"] == "sourceSpecs"


@pytest.mark.parametrize("desc", ["Материал изделия — не Сталь.", "Ручка изделия — Сталь.",
                                   "Материал изделия — Сталь. Материал изделия — Пластик."])
def test_model_cannot_strip_negation_or_assign_wrong_product_part(desc):
    def propose(payload):
        assert [row["id"] for row in payload["pending_attributes"]] == [600, 601]
        return {"600": {"source": "description", "quote": "Сталь", "value": "Сталь"}}

    edits, report = attributes.build_plan(data("Товар", desc), score(600), {}, propose=propose)
    assert not edits and {row["id"]: row for row in report["fields"]}[600]["status"] == "unverified"


def test_model_failure_does_not_drop_verified_titles():
    def propose(payload):
        raise RuntimeError("fixture timeout")

    edits, report = attributes.build_plan(data(), score(10019, 9944), {}, propose=propose)
    assert {row["id"] for row in edits} == {10019, 601}
    assert report["modelStatus"] == "unavailable"


def test_linked_source_must_be_single_published_exact_offer(db_session):
    from erp.modules.catalog.models import Product
    from erp.modules.publish.models import PublishRecord, PublishTask

    prod = Product(id="test-source", offer_id="A-10", title="采集商品", attributes=[{"name": "Материал", "value": "Сталь"}])
    task = PublishTask(id="task-source", product_id=prod.id, store_id=1, status="published", ozon_product_ids=[10])
    rec = PublishRecord(product_id=prod.id, publish_task_id=task.id, store_id=1, status="published", ozon_product_id="10")
    db_session.add_all([prod, task, rec]); db_session.flush()
    item = {"ozonProductId": "10", "ozonOfferId": "A-10", "storeId": 1}
    assert service._same_product_source(db_session, item)["title"] == "采集商品"
    assert service._same_product_source(db_session, {**item, "ozonOfferId": "A-11"}) == {}
    assert service._same_product_source(db_session, {**item, "storeId": 2}) == {}
    task.ozon_product_ids = [10, 11]
    db_session.flush()
    assert service._same_product_source(db_session, item) == {}


def test_cage_cover_uses_pet_theme_not_package_dimensions_or_count(monkeypatch):
    descriptions = [
        {"id": 4382, "name": "Размеры, мм", "type": "String", "is_aspect": True},
        {"id": 4384, "name": "Комплектация", "type": "String",
         "description": "Если вы поставляете товар без дополнительной комплектации, не заполняйте эту характеристику."},
        {"id": 23171, "name": "#Хештеги", "type": "String"},
        {"id": 4958, "name": "Предназначено для", "dictionary_id": 749},
    ]
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **kw: {"result": descriptions})
    current = [{"id": 4958, "values": [{"dictionary_value_id": 71, "value": "Для хорьков"}]}]
    product = data("Набор чехлов, 1 шт.", "Комплектация: 1 шт.", current)
    product["attr_info"].update(depth=265, width=200, height=20, dimension_unit="mm")
    edits, report = attributes.build_plan(product, score(4382, 4384, 23171), {})
    assert edits == [{"id": 23171, "complex_id": 0, "values": [{"value": "#уход_за_питомцами"}], "kind": "string"}]
    assert [f["status"] for f in report["fields"]] == ["unsupported", "no_evidence", "ready"]
    assert report["fields"][2]["source"] == "onlineAttribute"
    assert report["fields"][2]["evidence"] == "Предназначено для: Для хорьков"

    current[0]["values"][0].pop("dictionary_value_id")
    product["description"]["description"] = "Комплектация: инструкция и чехол для хранения"
    edits, _ = attributes.build_plan(product, score(4382, 4384, 23171), {})
    assert [edit["id"] for edit in edits] == [4384]


def test_card_done_with_no_confirmable_attributes_is_partial():
    from erp.modules.content_optimizer.models import ContentOptimizeRecord

    platform = {"version": 1, "card": {"status": "done"}, "attributeCompletion": {
        "readyCount": 0, "fields": [{"id": 4384, "status": "no_evidence"}],
    }}
    assert service._job_outcome(platform, False) == "partial"
    assert service.history_row(ContentOptimizeRecord(status="done", report_after=json.dumps(platform)))["status"] == "partial"
    assert service._job_outcome({"attributeCompletion": platform["attributeCompletion"]}, False) == "skipped"
    platform["attributeCompletion"]["fields"][0]["status"] = "preserved"
    assert service._job_outcome(platform, False) == "done"


@pytest.mark.parametrize(("selected", "expect"), [(71, "ready"), (72, "unverified"), (999, "no_dictionary_match")])
def test_model_selects_only_scoped_options_supported_by_literal_product_fact(monkeypatch, selected, expect):
    options = [{"id": 71, "value": "Сталь"}, {"id": 72, "value": "Пластик"}]
    monkeypatch.setattr(attributes, "dictionary_candidates", lambda *a, **k: options)
    clause = "Материал изделия — сталь"

    def propose(payload):
        assert payload["sources"]["description"] == clause
        assert next(f for f in payload["pending_attributes"] if f["id"] == 600)["official_options"] == options
        return {"600": {"option_ids": [selected], "observed_values": ["сталь"], "source": "description", "quote": clause}}

    edits, report = attributes.build_plan(data("Товар", clause), score(600), {}, propose=propose)
    rows = {r["id"]: r for r in report["fields"]}
    assert rows[600]["status"] == expect and rows[600]["optionCount"] == 2
    assert rows[601]["status"] == "model_omitted"
    assert [r["values"] for r in edits] == ([[{"dictionary_value_id": 71}]] if expect == "ready" else [])


@pytest.mark.parametrize("matches_category", [True, False])
def test_required_type_reports_existing_platform_classification_without_submitting(monkeypatch, matches_category):
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": [
        {"id": 8229, "name": "Тип", "is_required": True, "dictionary_id": 1960},
    ]})
    monkeypatch.setattr(attributes, "dictionary_candidates", lambda *a, **k: [{"id": 55 if matches_category else 56, "value": "Гамак для животных"}])
    edits, report = attributes.build_plan(data("Товар"), score(), {})
    if matches_category:
        assert not edits and report["fields"][0]["status"] == "platform_classified"
        assert report["fields"][0]["source"] == "ozonType"
        assert report["readyCount"] == report["readyRecommendedCount"] == 0
    else:
        assert not edits and report["fields"][0]["status"] == "no_dictionary_match"


@pytest.mark.parametrize(("clause", "expected"), [
    ("Высота изделия составляет 130 мм", "ready"), ("Высота упаковки составляет 130 мм", "unverified"),
    ("Высота изделия составляет 130 мм. Товар высотой 140 мм", "unverified"),
])
def test_unit_conversion_never_borrows_packaging_or_conflicting_dimension(monkeypatch, clause, expected):
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": [
        {"id": 8414, "name": "Высота, см", "type": "Decimal"},
    ]})
    edits, report = attributes.build_plan(data("Товар", clause), score(8414), {}, propose=lambda payload: {
        "8414": {"source": "description", "quote": "130 мм", "value": "13"},
    })
    assert report["fields"][0]["status"] == expected
    assert [row["values"] for row in edits] == ([[{"value": "13"}]] if expected == "ready" else [])


def test_actual_image_evidence_is_review_only_and_unattached_image_is_invalid():
    from erp.modules.content_optimizer.product_context import vision_images
    url = "https://ir-20.ozonstatic.cn/s3/example.jpg"
    assert vision_images([url, url + "?secret=reject", "https://ozonstatic.cn.invalid.example/p.jpg"]) == [url]
    propose = lambda payload: {"600": {"source": "image", "image_index": 1, "quote": "Только размер модели A"}}
    for count, expected in [(1, "needs_review"), (0, "unverified")]:
        edits, report = attributes.build_plan(data("Товар"), score(600), {}, propose=propose, image_count=count)
        assert not edits and report["imageCount"] == count
        assert {row["id"]: row for row in report["fields"]}[600]["status"] == expected


@pytest.fixture
def candle_schema(monkeypatch):
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": [
        {"id": 12641, "name": "Цифра свечи/топпера", "dictionary_id": 86699133, "is_collection": True},
        {"id": 23359, "name": "Тип свечей", "dictionary_id": 124413231},
        {"id": 23171, "name": "#Хештеги", "type": "String"},
    ]})
    monkeypatch.setattr(attributes, "dictionary_candidates", lambda *a, **k: [
        {"id": 191, "value": "цифра 1"}, {"id": 198, "value": "цифра 8"},
    ])


@pytest.mark.parametrize(("title", "historical", "status"), [
    ("Свеча в форме цифры 18", False, "ready"),
    ("Свеча в форме цифры 18", True, "needs_review"),
    ("Свеча для торта AI-18", False, "no_evidence"),
    ("Свеча, цифра 11", False, "no_dictionary_match"),
    ("Свеча, цифра 19", False, "no_dictionary_match"),
    ("Свеча, цифра 18 или 81", False, "no_evidence"),
    ("Свеча, цифра 1 и 8", False, "no_evidence"),
    ("Candle item number 18", False, "no_evidence"),
])
def test_candle_number_maps_multi_value_only_from_original_specs(candle_schema, title, historical, status):
    current = [{"id": 23359, "values": [{"dictionary_value_id": 972863922, "value": "Свечи для торта"}]}]
    edits, report = attributes.build_plan(data(title, current=current), score(12641, 23171), {},
                                          historical_copy=frozenset({"title"} if historical else ()))
    by_id = {row["id"]: row for row in report["fields"]}
    assert by_id[12641]["status"] == status
    if status in {"ready", "needs_review"}:
        assert by_id[12641]["dictionaryIds"] == [191, 198]
    saved = {r["id"]: r["values"] for r in edits}
    assert saved[23171] == [{"value": "#декор_праздника"}]
    assert (12641 in saved) == (status == "ready")


def test_image_digit_suggestion_preserves_choices_for_review_not_write(candle_schema):
    def propose(payload):
        assert payload["pending_attributes"][0]["id"] == 12641
        return {"12641": {"source": "image", "image_index": 1, "quote": "Свеча в форме цифры 18", "option_ids": [191, 198]}}

    edits, report = attributes.build_plan(data("Свеча AI-18"), score(12641), {}, propose=propose, image_count=1)
    assert not edits and report["fields"][0]["status"] == "needs_review"
    assert report["fields"][0]["dictionaryIds"] == [191, 198]


@pytest.mark.parametrize(("field_id", "past_minutes", "result"), [
    (8229, 0, "not_applied"), (321, 0, "pending_readback"), (321, 30, "not_applied"),
])
def test_import_success_does_not_confirm_attribute_without_readback(monkeypatch, field_id, past_minutes, result):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    current = data()["attr_info"]
    monkeypatch.setattr(attributes, "read_snapshot", lambda *a: current)
    monkeypatch.setattr(ozon_client, "get_import_info", lambda *a, **k: {"result": {"items": [
        {"offer_id": "A-10", "product_id": 10, "status": "imported", "errors": []},
    ]}})
    record = SimpleNamespace(offer_id="A-10", ozon_product_id="10", finished_at=datetime.now() - timedelta(minutes=past_minutes))
    state = {"taskId": "3214", "source": [10, "A-10", 44, 55], "expected": [
        {"id": field_id, "kind": "dictionary", "values": [{"dictionary_value_id": 55}]},
    ]}
    service._refresh_scoped_attributes(record, state, {})
    assert state["status"] == result and state["verifiedCount"] == 0
    if result == "not_applied":
        assert service._job_outcome({"card": {"status": "done"}, "attributes": state}, False) == "partial"


def test_package_facts_use_units_and_do_not_become_product_net_weight(monkeypatch):
    package = [{"id": 701, "name": "Высота упаковки, см", "type": "Decimal"},
               {"id": 702, "name": "Вес с упаковкой, г", "type": "Integer"},
               {"id": 703, "name": "Вес товара, г", "type": "Integer"}]
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": package})
    payload = data(title="Свеча праздничная")
    payload["attr_info"].update(height=130, dimension_unit="mm", weight=40, weight_unit="g")
    updates, plan = attributes.build_plan(payload, score(701, 702, 703), {})
    rows = {row["id"]: row for row in plan["fields"]}
    assert rows[701]["status"] == rows[702]["status"] == "ready"
    assert rows[703]["status"] != "ready"
    usable = {row["id"]: row["values"][0]["value"] for row in updates}
    assert usable == {701: "13", 702: "40"}
    conflict_updates, conflicted = attributes.build_plan(payload, score(701), {}, source={"attributes": [
        {"name": "Высота упаковки, см", "value": "16"}
    ]})
    assert conflicted["fields"][0]["status"] == "conflict" and not conflict_updates


def test_bcs_dimension_fallback_replays_observed_bird_values_without_ai(monkeypatch):
    schema = [
        {"id": 8414, "name": "Высота, см", "name_zh": "高度，厘米", "type": "Decimal"},
        {"id": 11122, "name": "Длина большей стороны, см", "name_zh": "较大边的长度，厘米", "type": "Decimal"},
        {"id": 11123, "name_zh": "较小边的长度，厘米", "type": "Decimal"},
        {"id": 8415, "name": "Ширина, мм", "type": "Integer"},
    ]
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": schema})
    product = data(title="Подвесное укрытие-гамак")
    product["attr_info"].update(depth=250, width=100, height=60, dimension_unit="mm")
    updates, plan = attributes.build_plan(
        product, score(8414, 11122, 11123, 8415), {},
        propose=lambda _: pytest.fail("package dimension fallback called AI"),
    )
    assert {row["id"]: row["values"][0]["value"] for row in updates} == {
        8414: "6", 11122: "25", 11123: "25", 8415: "100",
    }
    assert plan["readyRecommendedCount"] == 4
    for row in plan["fields"]:
        assert row["status"] == "ready" and row["source"] == "ozonPackage"
        assert not row.get("reviewable")
    assert "depth=250 mm" in plan["fields"][2]["evidence"]
    assert product["attr_info"]["attributes"] == []


@pytest.mark.parametrize("height,unit", [(None, "mm"), (0, "mm"), (-60, "mm"), (60, None), (60, "unknown")])
def test_bcs_dimension_fallback_needs_current_axis_and_unit(monkeypatch, height, unit):
    schema = [{"id": 8414, "name": "Высота, см", "type": "Decimal"}]
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": schema})
    product = data(title="Подвесное укрытие-гамак")
    product["attr_info"].update(depth=250, width=100, height=height, dimension_unit=unit)
    updates, plan = attributes.build_plan(product, score(8414), {})
    assert not updates and plan["fields"][0]["status"] == "no_evidence"


def test_bcs_dimension_fallback_preserves_already_filled_and_variant_values(monkeypatch):
    schema = [
        {"id": 8414, "name": "Высота, см", "type": "Decimal"},
        {"id": 11122, "name": "Длина большей стороны, см", "type": "Decimal", "is_aspect": True},
        {"id": 11123, "name": "Длина меньшей стороны, см", "type": "Decimal", "attribute_complex_id": 10},
        {"id": 12001, "name": "Длина ремешка, см", "type": "Decimal"},
    ]
    monkeypatch.setattr(ozon_client, "get_category_attributes", lambda *a, **k: {"result": schema})
    product = data(title="Подвесное укрытие-гамак", current=[{"id": 8414, "values": [{"value": "12"}]}])
    product["attr_info"].update(depth=250, width=100, height=60, dimension_unit="mm")
    updates, plan = attributes.build_plan(product, score(8414, 11122, 11123, 12001), {})
    assert not updates
    assert [row["status"] for row in plan["fields"]] == ["preserved", "unsupported", "unsupported", "no_evidence"]
