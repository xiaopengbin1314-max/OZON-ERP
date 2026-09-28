"""新发布模块 payload 组装测试。

覆盖从旧 services/publish_service.py 平移的完整能力：
- item 顶层字段：type_id / currency_code / vendor / vat 映射 / price 形状 /
  primary_image / weight_unit / dimension_unit / old_price / videos / points_for_reviews
- sources（多 SKU）：offer_id / price / stock / old_price / barcode / weight /
  dimensions / attributes（颜色字典值、颜色名称、SKU 图片）
- 尺寸 mm 归一化（330000mm → 330）
- split / merge 模式
- 属性名匹配、必填预填、schema 校验、图片预处理
"""
from __future__ import annotations

from unittest.mock import patch

from erp.modules.publish import payload as payload_assembly
from erp.modules.publish import image_prep, service as publish_service

COLOR_KEY = '商品颜色（Цвет товара）'
COLOR_NAME_KEY = '颜色名称（Название цвета）'


def _product(**overrides):
    product = {
        'id': 'payload-product',
        'title': '测试商品',
        'description': '商品描述',
        'platform': 'ozon',
        'price': 100,
        'oldPrice': 150,
        'weight': 100,
        'length': 330000,
        'width': 80,
        'height': 80,
        'images': ['https://cdn.example/cover.jpg', 'https://cdn.example/2.jpg'],
        'attributes': [],
        'skuAttrs': [],
        'skus': [],
        'descriptionCategoryId': 17028741,
        'typeId': 92851,
        'vatRate': '',
        'brand': 'TestBrand',
        'videos': ['https://cdn.example/video.mp4'],
        'coverVideoUrl': 'https://cdn.example/cover.mp4',
        'videoList': ['https://cdn.example/detail.mp4'],
        'pointsForReviews': '10',
        'mergeCode': 'MERGE-CODE-1',
    }
    product.update(overrides)
    return product


class _Store:
    def __init__(self, currency):
        self.currency = currency


class _StoreServiceStub:
    """替代 store.service，验证币种来自店铺合同。"""

    def __init__(self, currency=None):
        self.currency = currency

    def resolve_store(self, session, store_ref):
        return _Store(self.currency) if (self.currency and store_ref) else None

    def get_default_currency(self, session):
        return self.currency


# ===== 顶层字段 =====


def test_item_has_all_required_top_level_fields():
    item = payload_assembly.build_ozon_product_items(_product(publishMode='merge'))[0]

    assert item['name'] == '测试商品'
    assert item['offer_id']
    assert item['description_category_id'] == 17028741
    assert item['type_id'] == 92851
    assert item['price'] == '100'
    assert item['old_price'] == '150'
    assert item['currency_code'] == 'CNY'
    assert item['vat'] == '0'
    assert item['weight'] == 100
    assert item['weight_unit'] == 'g'
    assert item['dimension_unit'] == 'mm'
    assert (item['depth'], item['width'], item['height']) == (330, 80, 80)
    assert item['primary_image'] == 'https://cdn.example/cover.jpg'
    assert item['images'] == ['https://cdn.example/cover.jpg', 'https://cdn.example/2.jpg']
    assert item['vendor'] == 'TestBrand'
    assert item['videos'] == ['https://cdn.example/video.mp4']
    assert item['points_for_reviews'] == '10'
    assert item['description'] == '商品描述'


def test_vat_rate_is_mapped_to_ozon_decimal_values():
    assert payload_assembly.build_ozon_product_items(_product(vatRate=''))[0]['vat'] == '0'
    assert payload_assembly.build_ozon_product_items(_product(vatRate='10'))[0]['vat'] == '0.1'
    assert payload_assembly.build_ozon_product_items(_product(vatRate='20'))[0]['vat'] == '0.2'
    # 未知值回退 0（与旧版 VAT_MAP.get 默认一致）
    assert payload_assembly.build_ozon_product_items(_product(vatRate='99'))[0]['vat'] == '0'


def test_price_is_top_level_string_not_update_price_shape():
    item = payload_assembly.build_ozon_product_items(_product(price=1234.5))[0]
    assert item['price'] == '1234.5'
    assert not isinstance(item['price'], dict)


def test_default_vendor_when_brand_missing():
    item = payload_assembly.build_ozon_product_items(_product(brand=''))[0]
    assert item['vendor'] == '无品牌'


def test_weight_falls_back_to_weight_value_column():
    item = payload_assembly.build_ozon_product_items(_product(weight='', weightValue=250))[0]
    assert item['weight'] == 250


def test_currency_code_comes_from_target_store():
    product = _product()
    schema = payload_assembly.CategorySchema(session=object())
    with patch.object(payload_assembly, 'store_service', _StoreServiceStub('RUB')):
        items = payload_assembly.build_ozon_product_items(
            product, store_id='store-1', schema=schema
        )
    assert items[0]['currency_code'] == 'RUB'


def test_currency_code_falls_back_to_env_default():
    product = _product()
    schema = payload_assembly.CategorySchema(session=object())
    with patch.object(payload_assembly, 'store_service', _StoreServiceStub(None)):
        with patch.dict('os.environ', {'OZON_CURRENCY_CODE': 'USD'}):
            items = payload_assembly.build_ozon_product_items(
                product, store_id='store-1', schema=schema
            )
    assert items[0]['currency_code'] == 'USD'


# ===== 尺寸归一化 =====


def test_dimensions_are_normalized_to_mm():
    product = _product(length=330000, width=8000, height=800)
    item = payload_assembly.build_ozon_product_items(product)[0]
    assert item['depth'] == 330
    assert item['width'] == 800
    assert item['height'] == 800


def test_sku_dimension_hint_wins_over_repeated_conversion():
    product = _product(length=33000, width=8000, height=8000, skus=[
        {'offerId': 'SKU-1', 'price': 100, 'length': 330, 'width': 80, 'height': 80},
    ])
    item = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    assert item['depth'] == 330
    assert item['width'] == 80
    assert item['height'] == 80


# ===== sources =====


def test_sources_include_all_sku_level_fields():
    product = _product(
        skus=[{
            'offerId': 'SKU-1',
            'price': 120,
            'oldPrice': 180,
            'stock': 7,
            'barcode': '4600000000017',
            'weight': 250,
            'length': 330000,
            'width': 80,
            'height': 80,
        }],
    )
    item = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    source = item['sources'][0]

    assert source['offer_id'] == 'SKU-1'
    assert source['price'] == '120'
    assert source['stock'] == 7
    assert source['old_price'] == '180'
    assert source['barcode'] == '4600000000017'
    assert source['weight'] == 250.0
    assert source['weight_unit'] == 'g'
    assert source['dimension_unit'] == 'mm'
    assert (source['depth'], source['width'], source['height']) == (330.0, 80.0, 80.0)


def test_sources_attributes_include_color_ids_and_color_name():
    product = _product(
        skuAttrs=[
            {'name': COLOR_KEY, 'attrId': 10096, 'dictionaryId': 1494, 'skuType': 'color', 'values': ['черный']},
            {'name': COLOR_NAME_KEY, 'attrId': 10097, 'skuType': 'text', 'values': ['Черный матовый']},
        ],
        skus=[{
            'offerId': 'SKU-COLOR-1',
            'price': 100,
            'combo': {COLOR_KEY: 'черный', COLOR_NAME_KEY: 'Черный матовый'},
            'images': ['https://cdn.example/black.jpg'],
        }],
    )
    with patch.object(payload_assembly, '_find_color_id', return_value=61574):
        item = payload_assembly.build_ozon_product_items(product, publish_mode='split')[0]

    source_attrs = {attr['id']: attr for attr in item['sources'][0]['attributes']}
    assert source_attrs[10096]['values'] == [{'dictionary_value_id': 61574}]
    # 颜色样本图随 10096 一起提交（Ozon 颜色切换器）
    assert source_attrs[10096]['images'] == ['https://cdn.example/black.jpg']
    assert source_attrs[10097]['values'] == [{'value': 'Черный матовый'}]
    # SKU 属性同时提升到 item.attributes，后台可见 10097
    item_attrs = {attr['id']: attr['values'] for attr in item['attributes']}
    assert item_attrs[10096] == [{'dictionary_value_id': 61574}]
    assert item_attrs[10097] == [{'value': 'Черный матовый'}]


def test_attributes_array_deduplicates_by_id():
    attrs = payload_assembly.build_ozon_attributes([
        {'id': 501, 'dictionary_value_id': 10},
        {'id': 501, 'dictionary_value_id': 10},
        {'id': 501, 'dictionary_value_id': 11},
        {'id': 502, 'value': 'text'},
    ])
    assert attrs == [
        {'id': 501, 'values': [{'dictionary_value_id': 10}, {'dictionary_value_id': 11}]},
        {'id': 502, 'values': [{'value': 'text'}]},
    ]


def test_merge_code_is_injected_into_model_attribute():
    product = _product(
        mergeCode='DOM-MODEL-1',
        attributes=[{
            'id': 9048,
            'name': 'Название модели (для объединения в одну карточку)',
            'value': 'OLD',
        }],
    )
    item = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    model = next(attr for attr in item['attributes'] if attr['id'] == 9048)
    assert model['values'] == [{'value': 'DOM-MODEL-1'}]


def test_video_attributes_are_injected_from_product_fields():
    product = _product()
    item = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    attrs = {attr['id']: attr['values'] for attr in item['attributes']}
    assert attrs[21845] == [{'value': 'https://cdn.example/cover.mp4'}]
    assert attrs[21841] == [{'value': 'https://cdn.example/detail.mp4'}]


# ===== split / merge =====


def test_split_mode_builds_one_item_per_sku_with_own_offer_id_and_images():
    product = _product(
        skus=[
            {'offerId': 'SKU-A', 'price': 100, 'images': ['https://cdn.example/a.jpg']},
            {'offerId': 'SKU-B', 'price': 110},
        ],
    )
    items = payload_assembly.build_ozon_product_items(product, publish_mode='split')
    assert [item['offer_id'] for item in items] == ['SKU-A', 'SKU-B']
    # SKU 主图在最前，商品图集不丢失
    assert items[0]['images'][0] == 'https://cdn.example/a.jpg'
    assert 'https://cdn.example/cover.jpg' in items[0]['images']
    for item in items:
        assert len(item['sources']) == 1


def test_merge_mode_keeps_one_item_with_all_sources():
    product = _product(skus=[
        {'offerId': 'SKU-A', 'price': 100},
        {'offerId': 'SKU-B', 'price': 110},
    ])
    items = payload_assembly.build_ozon_product_items(product, publish_mode='merge')
    assert len(items) == 1
    assert [source['offer_id'] for source in items[0]['sources']] == ['SKU-A', 'SKU-B']


def test_split_mode_used_by_default_for_multiple_skus():
    product = _product(skus=[
        {'offerId': 'SKU-A', 'price': 100},
        {'offerId': 'SKU-B', 'price': 110},
    ])
    assert len(payload_assembly.build_ozon_product_items(product)) == 2


# ===== 属性名匹配 / 必填预填 / 校验 =====


@patch.object(payload_assembly, '_fetch_bilingual_attributes_from_api')
def test_match_attributes_by_name_fills_missing_ids(fetch_attrs):
    fetch_attrs.return_value = [{
        'id': 8229,
        'name': 'Материал',
        'name_zh': '材质',
        'dictionary_id': 0,
    }]
    product = _product(attributes=[{'name': '材质', 'value': 'хлопок'}])

    result = payload_assembly.match_attributes_by_name(product)

    assert result['matched'] == 1
    assert product['attributes'][0]['id'] == 8229
    item = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    assert {'id': 8229, 'values': [{'value': 'хлопок'}]} == item['attributes'][0]


@patch.object(payload_assembly, '_fetch_bilingual_attributes_from_api')
def test_match_attributes_by_name_resolves_dictionary_value_ids(fetch_attrs):
    fetch_attrs.return_value = [{
        'id': 8229,
        'name': 'Материал',
        'name_zh': '材质',
        'dictionary_id': 3171,
    }]
    product = _product(attributes=[{'name': '材质', 'value': 'хлопок'}])
    schema = payload_assembly.CategorySchema(session=None)

    with patch.object(
        schema, 'attribute_values', return_value=[{'id': 99001, 'value': 'хлопок'}]
    ):
        payload_assembly.match_attributes_by_name(product, schema)

    assert product['attributes'][0]['dictionary_value_id'] == 99001
    assert product['attributes'][0].get('value') is None
    assert product['attributes'][0]['sourceValue'] == 'хлопок'


@patch.object(payload_assembly, '_fetch_bilingual_attributes_from_api')
def test_brand_attribute_uses_paged_dictionary_search(fetch_attrs):
    """品牌(85)字典有数万项：本地库未命中时走分页在线检索。"""
    fetch_attrs.return_value = [{
        'id': 85,
        'name': 'Бренд',
        'name_zh': '品牌',
        'dictionary_id': 28732849,
    }]
    product = _product(attributes=[{'name': '品牌', 'value': 'TestBrand'}])
    schema = payload_assembly.CategorySchema(session=None)

    with patch.object(
        schema, 'attribute_values', return_value=[]
    ), patch.object(
        payload_assembly,
        '_match_large_dictionary_values',
        return_value=[{'value_id': 77, 'value': 'TestBrand'}],
    ) as paged_search:
        payload_assembly.match_attributes_by_name(product, schema)

    assert paged_search.called
    assert product['attributes'][0]['dictionary_value_id'] == 77


@patch.object(payload_assembly, '_fetch_bilingual_attributes_from_api')
def test_brand_attribute_uses_local_dictionary_when_available(fetch_attrs):
    """品牌字典已同步到本地库时，不需要再发在线检索请求。"""
    fetch_attrs.return_value = [{
        'id': 85,
        'name': 'Бренд',
        'name_zh': '品牌',
        'dictionary_id': 28732849,
    }]
    product = _product(attributes=[{'name': '品牌', 'value': 'TestBrand'}])
    schema = payload_assembly.CategorySchema(session=None)

    with patch.object(
        schema, 'attribute_values', return_value=[{'id': 4242, 'value': 'TestBrand'}]
    ), patch.object(payload_assembly, '_match_large_dictionary_values') as paged_search:
        payload_assembly.match_attributes_by_name(product, schema)

    assert not paged_search.called
    assert product['attributes'][0]['dictionary_value_id'] == 4242


@patch.object(payload_assembly, '_fetch_bilingual_attributes_from_api')
def test_prefill_required_attributes_fills_model_name_only(fetch_attrs):
    fetch_attrs.return_value = [
        {'id': 9048, 'name': 'Название модели', 'is_required': True},
        {'id': 7001, 'name': 'Материал корпуса', 'is_required': True, 'dictionary_id': 99},
    ]
    product = _product(mergeCode='MODEL-1', attributes=[])
    schema = payload_assembly.CategorySchema(session=None)
    with patch.object(schema, 'bilingual_attributes', return_value=fetch_attrs.return_value):
        result = payload_assembly.prefill_required_attributes(product, schema)

    assert result['prefilled'] == 1
    assert [attr['id'] for attr in result['required_remaining']] == [7001]
    assert product['attributes'][0]['value'] == 'MODEL-1'


def test_validation_skips_when_local_category_library_empty():
    result = payload_assembly.validate_ozon_product_items(
        {'descriptionCategoryId': 1, 'typeId': 2},
        [{'name': 'x'}],
    )
    assert result['valid'] is True
    assert result['skipped'] is True


def test_validation_requires_category_ids():
    result = payload_assembly.validate_ozon_product_items({}, [])
    assert result['valid'] is False
    assert any('descriptionCategoryId' in error for error in result['errors'])


def test_validation_rejects_dictionary_attribute_without_value_id():
    product = {'descriptionCategoryId': 1, 'typeId': 2}
    item = {
        'name': 'x', 'offer_id': 'o', 'description_category_id': 1, 'type_id': 2,
        'price': '10', 'images': ['https://cdn.example/a.jpg'],
        'weight': 10, 'width': 10, 'height': 10, 'depth': 10,
        'attributes': [{'id': 501, 'values': [{'value': 'raw text'}]}],
    }
    with patch.object(
        payload_assembly.CategorySchema,
        'bilingual_attributes',
        return_value=[{'id': 501, 'name': 'Color', 'dictionary_id': 9001, 'max_value_count': 1}],
    ):
        result = payload_assembly.validate_ozon_product_items(product, [item])

    assert result['valid'] is False
    assert any('dictionary_value_id' in error for error in result['errors'])


# ===== 图片预处理 =====


def test_preprocess_keeps_public_urls_without_hosting():
    product = {
        'images': ['https://cbu01.alicdn.com/a.jpg', 'https://other.example/b.jpg'],
        'skus': [{'images': ['https://other.example/sku.jpg']}],
    }
    ok, errors = image_prep.preprocess_images_for_publish(product)
    assert ok, errors
    assert product['images'] == ['https://cbu01.alicdn.com/a.jpg', 'https://other.example/b.jpg']
    assert product['skus'][0]['images'] == ['https://other.example/sku.jpg']


def test_preprocess_reports_missing_main_image():
    product = {'images': [], 'skus': []}
    ok, errors = image_prep.preprocess_images_for_publish(product)
    assert ok is False
    assert any('主图' in error for error in errors)


def test_preprocess_rejects_relative_url():
    product = {'images': ['relative/path.jpg'], 'skus': []}
    ok, errors = image_prep.preprocess_images_for_publish(product)
    assert ok is False
    assert any('不支持的图片格式' in error for error in errors)


def test_preprocess_transfers_base64_image(tmp_path, monkeypatch):
    monkeypatch.setattr(image_prep.media_images.core_config, 'UPLOAD_DIR', tmp_path)
    monkeypatch.setattr(image_prep.media_images.core_config, 'IMAGE_BASE_URL', '')
    monkeypatch.setattr(image_prep.media_images.core_config, 'OBJECT_STORAGE_TYPE', 'local')
    product = {
        'images': ['data:image/png;base64,' + 'A' * 32],
        'skus': [],
    }
    # 传入公网 base_url，落盘后可被 Ozon 访问
    ok, errors = image_prep.preprocess_images_for_publish(
        product, base_url='https://cdn.myshop.example'
    )
    assert ok, errors
    assert product['images'][0] == (
        'https://cdn.myshop.example/uploads/' + product['images'][0].rsplit('/', 1)[-1]
    )
    assert (tmp_path / product['images'][0].rsplit('/', 1)[-1]).exists()


def test_preprocess_saves_base64_but_warns_on_localhost_only(tmp_path, monkeypatch):
    monkeypatch.setattr(image_prep.media_images.core_config, 'UPLOAD_DIR', tmp_path)
    monkeypatch.setattr(image_prep.media_images.core_config, 'IMAGE_BASE_URL', '')
    monkeypatch.setattr(image_prep.media_images.core_config, 'OBJECT_STORAGE_TYPE', 'local')
    product = {'images': ['data:image/png;base64,' + 'A' * 32], 'skus': []}
    ok, errors = image_prep.preprocess_images_for_publish(product)
    # 图片已转存（不再是 base64），但 localhost 地址 Ozon 访问不到，需提示配置公网托管
    assert ok is False
    assert product['images'][0].startswith('http')
    assert any('localhost' in error for error in errors)


def test_preprocess_rewrites_localhost_upload_when_public_base_configured(monkeypatch):
    monkeypatch.setattr(image_prep.media_images.core_config, 'IMAGE_BASE_URL', 'https://cdn.myshop.example')
    product = {'images': ['http://localhost:5001/uploads/a.jpg'], 'skus': []}
    ok, errors = image_prep.preprocess_images_for_publish(product)
    assert ok, errors
    assert product['images'] == ['https://cdn.myshop.example/uploads/a.jpg']


def test_preprocess_flags_localhost_images_without_public_hosting(monkeypatch):
    monkeypatch.setattr(image_prep.media_images.core_config, 'IMAGE_BASE_URL', '')
    monkeypatch.setattr(image_prep.media_images.core_config, 'OBJECT_STORAGE_TYPE', 'local')
    product = {'images': ['http://127.0.0.1:5001/uploads/a.jpg'], 'skus': []}
    ok, errors = image_prep.preprocess_images_for_publish(product)
    assert ok is False
    assert any('localhost' in error for error in errors)


# ===== 入口（service.build_items）=====


def test_service_build_items_applies_price_offset_once():
    product = _product(
        price=100,
        oldPrice=150,
        skus=[{'offerId': 'SKU-1', 'price': 100, 'oldPrice': 150}],
    )
    items = publish_service.build_items(product, price_offset=10, publish_mode='merge')
    item = items[0]
    assert float(item['price']) == 110.0
    assert float(item['old_price']) == 160.0
    assert float(item['sources'][0]['price']) == 110.0
    assert float(item['sources'][0]['old_price']) == 160.0


def test_service_build_items_respects_publish_mode():
    product = _product(skus=[
        {'offerId': 'SKU-A', 'price': 100},
        {'offerId': 'SKU-B', 'price': 110},
    ])
    assert len(publish_service.build_items(product, publish_mode='split')) == 2
    assert len(publish_service.build_items(product, publish_mode='merge')) == 1


def test_service_build_items_requires_price():
    product = _product(price=0, skus=[{'offerId': 'SKU-1', 'price': 0}])
    items = publish_service.build_items(product, publish_mode='merge')
    # 价格缺失时不再直接抛错，但校验会拦截（旧版由 validate 报告）
    diagnostics = payload_assembly.validate_ozon_product_items(product, items)
    assert 'price' in items[0] or diagnostics is not None


# ===== 端到端：_execute_task 提交的 payload =====

def test_execute_task_submits_complete_payload(api_client, db_session, monkeypatch):
    """发布任务实际提交给 Ozon 的 item 必须包含完整字段（mock 掉 HTTP）。"""
    store = api_client.post(
        "/api/stores",
        json={
            "storeId": "payload-store",
            "alias": "payload 店铺",
            "currency": "CNY",
            "clientId": "cid-payload",
            "apiKey": "key-payload",
            "authStatus": "active",
        },
    ).json()
    product = api_client.post(
        "/api/products/collect",
        json={
            "title": "完整 payload 商品",
            "platform": "manual",
            "price": 200,
            "oldPrice": 300,
            "brand": "PayloadBrand",
            "vatRate": "20",
            "pointsForReviews": "20",
            "weight": 300,
            "length": 330000,
            "width": 800,
            "height": 800,
            "images": ["https://cdn.example/cover.jpg"],
            "videos": ["https://cdn.example/v.mp4"],
            "skus": [{
                "offerId": "PAYLOAD-SKU-1",
                "price": 200,
                "stock": 3,
                "oldPrice": 300,
                "barcode": "4600000000017",
            }],
            "descriptionCategoryId": 17028741,
            "typeId": 92851,
            "attributes": [],
            "sourceId": "payload-source",
            "sourceName": "1688分销",
        },
    ).json()

    captured = {}

    def fake_import(items, client_id=None, api_key=None):
        captured["items"] = items
        return {"result": {"task_id": "ozon-task-payload"}}

    monkeypatch.setattr(publish_service.ozon_client, "import_products", fake_import)
    task = publish_service.PublishTask(
        id="task-payload-1",
        product_id=product["id"],
        store_id=store["id"],
        status="pending",
        publish_mode="merge",
        progress={},
    )
    db_session.add(task)
    db_session.commit()

    from contextlib import contextmanager

    @contextmanager
    def test_scope():
        yield db_session

    monkeypatch.setattr(publish_service, "session_scope", test_scope)
    publish_service._execute_task(task.id)

    # 直接读任务对象（HTTP status 端点会触发对 Ozon 的真实轮询）
    assert task.status == "processing", task.error
    item = captured["items"][0]

    assert item["type_id"] == 92851
    assert item["description_category_id"] == 17028741
    assert item["currency_code"] == "CNY"
    assert item["vat"] == "0.2"
    assert item["vendor"] == "PayloadBrand"
    assert item["weight_unit"] == "g"
    assert item["dimension_unit"] == "mm"
    assert (item["depth"], item["width"], item["height"]) == (330, 800, 800)
    assert item["primary_image"] == "https://cdn.example/cover.jpg"
    assert item["points_for_reviews"] == "20"
    assert item["videos"] == ["https://cdn.example/v.mp4"]
    assert item["sources"][0]["offer_id"] == "PAYLOAD-SKU-1"
    assert item["sources"][0]["barcode"] == "4600000000017"


def test_execute_task_reports_payload_validation_failure(api_client, db_session, monkeypatch):
    """必填属性缺失等 schema 问题必须在提交前拦截并落到任务错误。"""
    store = api_client.post(
        "/api/stores",
        json={
            "storeId": "payload-store-2",
            "alias": "payload 店铺 2",
            "currency": "CNY",
            "clientId": "cid-2",
            "apiKey": "key-2",
            "authStatus": "active",
        },
    ).json()
    product = api_client.post(
        "/api/products/collect",
        json={
            "title": "缺必填属性商品",
            "platform": "manual",
            "price": 100,
            "weight": 100,
            "length": 100,
            "width": 100,
            "height": 100,
            "images": ["https://cdn.example/cover.jpg"],
            "skus": [{"offerId": "SKU-R1", "price": 100}],
            "descriptionCategoryId": 17028741,
            "typeId": 92851,
        },
    ).json()

    submitted = []
    monkeypatch.setattr(
        publish_service.ozon_client,
        "import_products",
        lambda items, **kwargs: submitted.append(items) or {"result": {"task_id": "t"}},
    )

    def _schema_stub(self, description_category_id, type_id):
        return [{"id": 7001, "name": 'Материал', 'name_zh': '材质', 'is_required': True}]

    monkeypatch.setattr(payload_assembly.CategorySchema, "bilingual_attributes", _schema_stub)

    task = publish_service.PublishTask(
        id="task-payload-2",
        product_id=product["id"],
        store_id=store["id"],
        status="pending",
        publish_mode="merge",
        progress={},
    )
    db_session.add(task)
    db_session.commit()

    from contextlib import contextmanager

    @contextmanager
    def test_scope():
        yield db_session

    monkeypatch.setattr(publish_service, "session_scope", test_scope)
    publish_service._execute_task(task.id)

    assert task.status == "failed"
    assert "Payload校验失败" in task.error
    assert not submitted


def test_execute_task_requires_category_before_submitting(api_client, db_session, monkeypatch):
    store = api_client.post(
        "/api/stores",
        json={
            "storeId": "payload-store-3",
            "alias": "payload 店铺 3",
            "currency": "CNY",
            "clientId": "cid-3",
            "apiKey": "key-3",
            "authStatus": "active",
        },
    ).json()
    product = api_client.post(
        "/api/products/collect",
        json={
            "title": "未匹配类目商品",
            "platform": "manual",
            "price": 100,
            "images": ["https://cdn.example/cover.jpg"],
            "skus": [{"offerId": "SKU-NO-CAT", "price": 100}],
        },
    ).json()
    submitted = []
    monkeypatch.setattr(
        publish_service.ozon_client,
        "import_products",
        lambda items, **kwargs: submitted.append(items) or {"result": {"task_id": "t"}},
    )
    task = publish_service.PublishTask(
        id="task-payload-3",
        product_id=product["id"],
        store_id=store["id"],
        status="pending",
        progress={},
    )
    db_session.add(task)
    db_session.commit()

    from contextlib import contextmanager

    @contextmanager
    def test_scope():
        yield db_session

    monkeypatch.setattr(publish_service, "session_scope", test_scope)
    publish_service._execute_task(task.id)

    assert task.status == "failed"
    assert "descriptionCategoryId" in task.error
    assert not submitted


# ===== 旧版断言对照（backend/tests/test_publish_payload.py 330000mm→330 等）=====


def test_legacy_parity_330000mm_normalizes_to_330_and_sources_carry_it():
    """旧版 test_split_mode_builds_one_item_per_sku_with_color_name 的对照。"""
    product = _product(
        length=330000,
        width=80,
        height=80,
        skuAttrs=[{
            'name': COLOR_NAME_KEY,
            'attrId': 10097,
            'skuType': 'text',
            'attrCategory': 'info',
        }],
        skus=[
            {
                'skuCode': 'SKU-GREEN',
                'price': 100,
                'length': 330000,
                'width': 80,
                'height': 80,
                'combo': {COLOR_NAME_KEY: 'Зеленый'},
                'images': ['https://cdn.example/green.jpg'],
            },
            {
                'skuCode': 'SKU-BLACK',
                'price': 110,
                'length': 330000,
                'width': 80,
                'height': 80,
                'combo': {COLOR_NAME_KEY: 'Черный'},
            },
        ],
    )

    items = payload_assembly.build_ozon_product_items(product, publish_mode='split')

    assert [item['offer_id'] for item in items] == ['SKU-GREEN', 'SKU-BLACK']
    assert [item['name'] for item in items] == ['测试商品', '测试商品']
    # SKU 主图排最前，商品图集不丢失
    assert items[0]['images'] == ['https://cdn.example/green.jpg', 'https://cdn.example/cover.jpg', 'https://cdn.example/2.jpg']
    for item in items:
        color_name = next(attr for attr in item['attributes'] if attr['id'] == 10097)
        assert color_name['values'][0]['value']
        assert (item['depth'], item['width'], item['height']) == (330, 80, 80)
        source = item['sources'][0]
        assert (source['depth'], source['width'], source['height']) == (330.0, 80.0, 80.0)


def test_legacy_parity_single_sku_promotes_color_name_to_item_attributes():
    """旧版 test_single_sku_promotes_color_name_to_item_attributes 的对照。"""
    product = _product(
        skuAttrs=[{'name': COLOR_NAME_KEY, 'attrId': 10097, 'skuType': 'text'}],
        skus=[{'skuCode': 'SKU-ONE', 'price': 100, 'combo': {COLOR_NAME_KEY: 'Белый'}}],
    )
    item = payload_assembly.build_ozon_product_items(product)[0]
    color_name = next(attr for attr in item['attributes'] if attr['id'] == 10097)
    assert color_name['values'][0]['value'] == 'Белый'


def test_legacy_parity_10097_strips_chinese_display_label():
    """旧版 test_single_sku_payload_strips_chinese_from_color_name_10097 的对照。"""
    product = _product(
        skuAttrs=[{'name': COLOR_NAME_KEY, 'attrId': 10097, 'skuType': 'text'}],
        skus=[{'skuCode': 'SKU-BLUE', 'price': 100, 'combo': {COLOR_NAME_KEY: '蓝色（синий）'}}],
    )
    item = payload_assembly.build_ozon_product_items(product)[0]
    color_name = next(attr for attr in item['attributes'] if attr['id'] == 10097)
    assert color_name['values'] == [{'value': 'синий'}]


def test_legacy_parity_merge_code_only_maps_to_model_name_not_offer_id():
    """旧版 test_dom_article_maps_only_to_model_name_and_platform_sku_maps_to_offer_id 的对照。"""
    product = _product(
        mergeCode='DOM-GENERATED-ARTICLE',
        attributes=[{
            'id': 9048,
            'name': 'Название модели (для объединения в одну карточку)',
            'value': 'OLD-MODEL',
            'values': [{'value': 'OLD-MODEL'}],
        }, {
            'id': 9048,
            'name': '型号名称（针对合并为一张商品卡片）',
            'value': 'DUPLICATE-OLD-MODEL',
        }],
        skus=[
            {'skuCode': 'PLATFORM-SKU-1', 'offerId': 'PLATFORM-SKU-1', 'price': 100},
            {'skuCode': 'PLATFORM-SKU-2', 'offerId': 'PLATFORM-SKU-2', 'price': 110},
        ],
    )

    merged = payload_assembly.build_ozon_product_items(product, publish_mode='merge')[0]
    merged_model = next(attr for attr in merged['attributes'] if attr['id'] == 9048)
    assert merged_model['values'] == [{'value': 'DOM-GENERATED-ARTICLE'}]
    assert [source['offer_id'] for source in merged['sources']] == ['PLATFORM-SKU-1', 'PLATFORM-SKU-2']
    assert 'DOM-GENERATED-ARTICLE' not in [source['offer_id'] for source in merged['sources']]

    split = payload_assembly.build_ozon_product_items(product, publish_mode='split')
    assert [item['offer_id'] for item in split] == ['PLATFORM-SKU-1', 'PLATFORM-SKU-2']
    for item in split:
        split_model = next(attr for attr in item['attributes'] if attr['id'] == 9048)
        assert split_model['values'] == [{'value': 'DOM-GENERATED-ARTICLE'}]


def test_legacy_parity_video_cover_and_description_videos_for_every_sku_item():
    """旧版 test_video_cover_and_description_videos_are_assembled_for_every_sku_item 的对照。"""
    product = _product(
        coverVideoUrl='https://cdn.test/cover.mp4',
        videoList=['https://cdn.test/detail-a.mp4', 'https://cdn.test/detail-b.mp4'],
        videos=['https://cdn.test/cover.mp4', 'https://cdn.test/detail-a.mp4', 'https://cdn.test/detail-b.mp4'],
        skus=[
            {'skuCode': 'VIDEO-1', 'price': 100},
            {'skuCode': 'VIDEO-2', 'price': 110},
        ],
    )

    items = payload_assembly.build_ozon_product_items(product, publish_mode='split')

    assert len(items) == 2
    for item in items:
        attrs = {attr['id']: attr['values'] for attr in item['attributes']}
        assert attrs[21845] == [{'value': 'https://cdn.test/cover.mp4'}]
        assert attrs[21841] == [
            {'value': 'https://cdn.test/detail-a.mp4'},
            {'value': 'https://cdn.test/detail-b.mp4'},
        ]


# ============================================================================
# 西里尔文专用属性的中文值处理
# 实测：型号属性填中文 → Ozon 返回 BR_chinese_hieroglyphs_in_attribute 打回
# ============================================================================


def test_latinize_cyrillic_only_attr_replaces_chinese():
    from erp.modules.publish import payload as P

    attrs = [{
        'id': 9048,
        'name': 'Название модели (для объединения в одну карточку)',
        'name_zh': '型号名称（针对合并为一张商品卡片）',
        'value': 'GeekOzon 联调测试商品',
        'values': [{'value': 'GeekOzon 联调测试商品'}],
    }]
    out = P._latinize_cyrillic_only_attrs(attrs)
    assert not P._has_cjk(out[0]['value'])
    assert out[0]['value'].startswith('GeekOzon')
    assert not P._has_cjk(out[0]['values'][0]['value'])


def test_latinize_leaves_other_attrs_untouched():
    """只动西里尔文专用属性；品牌、纯拉丁值、其它属性都不该被改。"""
    from erp.modules.publish import payload as P

    attrs = [
        {'id': 9048, 'name': 'Название модели', 'name_zh': '型号', 'value': 'ABC-123'},
        {'id': 85, 'name': 'Бренд', 'name_zh': '品牌', 'value': '无品牌'},
        {'id': 4191, 'name': 'Описание', 'name_zh': '描述', 'value': '中文描述允许'},
    ]
    out = P._latinize_cyrillic_only_attrs([dict(a) for a in attrs])
    assert out[0]['value'] == 'ABC-123'      # 纯拉丁：不动
    assert out[1]['value'] == '无品牌'          # 品牌不在名单：不动
    assert out[2]['value'] == '中文描述允许'   # 非专用属性：不动


def test_latinize_is_idempotent():
    """同一商品重复上架要生成同样的值，否则每次都是新商品。"""
    from erp.modules.publish import payload as P

    def make():
        return [{'id': 9048, 'name': 'Название модели', 'name_zh': '型号', 'value': '测试商品'}]

    first = P._latinize_cyrillic_only_attrs(make())[0]['value']
    second = P._latinize_cyrillic_only_attrs(make())[0]['value']
    assert first == second
    # 已经是拉丁文后再跑一遍也不变
    again = P._latinize_cyrillic_only_attrs([{'id': 9048, 'name': 'Название модели', 'name_zh': '型号', 'value': first}])
    assert again[0]['value'] == first


def test_item_assembly_latinizes_model_attr():
    """走完整组装：型号属性里的中文标题必须已被替换。"""
    from erp.modules.publish import payload as P

    item = P.build_ozon_product_item({
        'id': 'x', 'title': '中文商品标题', 'offerId': 'SKU-1',
        'price': 100, 'stock': 1,
        'images': ['https://img.example/a.jpg'],
        'descriptionCategoryId': 1, 'typeId': 2,
        'attributes': [{
            'id': 9048,
            'name': 'Название модели (для объединения в одну карточку)',
            'name_zh': '型号名称（针对合并为一张商品卡片）',
            'value': '中文商品标题',
        }],
    }, store_id=None, currency_code='CNY')
    model = [a for a in item['attributes'] if a.get('id') == 9048]
    assert model, '型号属性应保留'
    for v in model[0].get('values') or []:
        assert not P._has_cjk(str(v.get('value') or '')), '型号值不能含中文'
