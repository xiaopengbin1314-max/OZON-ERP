"""发布域服务：任务状态机、记录仓储、Ozon adapter 和后台编排。

payload 组装在 ``payload.py``（自旧 services/publish_service.py 平移），
图片预处理在 ``image_prep.py``；本模块只负责编排与状态流转。
"""
from __future__ import annotations
import uuid
from datetime import datetime
from typing import Any
from sqlalchemy import func, select
from ...core.database import session_scope
from ...core.jobs import jobs
from ...shared import ozon_client
from ...shared.ozon_error_translator import translate_error_items, translate_ozon_error
from ..catalog import service as catalog_service
from ..store import service as store_service
from . import payload as payload_assembly
from .adapter import get_adapter
from .image_prep import preprocess_images_for_publish
from .models import PublishRecord, PublishTask

TERMINAL={'published','failed','cancelled','published_with_errors'}

def now(): return datetime.now()
def task_dict(row):
    ids = row.ozon_product_ids or []
    err = translate_ozon_error(row.error)
    errors = translate_error_items(row.errors)
    # 老采集页靠 message 里的 "Ozon ID: xxx" 回填商品 ID（collect.js:5028），保留该格式
    if row.status == 'published':
        message = f'发布成功 (Ozon ID: {ids[0]})' if ids else '发布成功'
    elif row.status == 'published_with_errors':
        message = f'已创建但需修正 (Ozon ID: {ids[0]})' if ids else '已创建但需修正'
    elif row.status == 'skipped':
        message = err or 'Ozon 已跳过该商品'
    elif row.status == 'failed':
        message = err or '发布失败'
    elif row.status == 'processing':
        message = 'Ozon 处理中'
    else:
        message = '等待提交'
    return {
        'id': row.id,
        'productId': row.product_id,
        'platform': row.platform,
        'storeId': row.store_id,
        'status': row.status,
        'publishMode': row.publish_mode,
        'priceOffset': row.price_offset,
        'ozonTaskId': row.ozon_task_id,
        'ozonProductIds': ids,
        'progress': row.progress or {},
        'error': err,
        'errors': errors,
        'message': message,
        'createdAt': row.created_at,
        'updatedAt': row.updated_at,
        'stock': getattr(row, 'stock', None),
        'stockStatus': getattr(row, 'stock_status', None),
        'warehouseId': getattr(row, 'warehouse_id', None),
    }

def record_dict(row, task=None):
    err = translate_ozon_error(row.error)
    errors = translate_error_items(row.errors)
    data = {
        'id': row.id,
        'productId': row.product_id,
        'title': row.title,
        'price': row.price,
        'images': row.images or [],
        'status': row.status,
        'platform': row.platform,
        'storeId': row.store_id,
        'storeName': row.store_name,
        'sourceUrl': row.source_url,
        'sourceName': row.source_name,
        'sourceId': row.source_id,
        'publisher': row.publisher,
        'publishTaskId': row.publish_task_id,
        'ozonProductId': row.ozon_product_id,
        'ozonTaskId': row.ozon_task_id,
        'error': err,
        'errors': errors,
        'note': row.note,
        'createdAt': row.created_at,
        'updatedAt': row.updated_at,
        'stock': getattr(task, 'stock', None) if task else None,
        'stockStatus': getattr(task, 'stock_status', None) if task else None,
        'warehouseId': getattr(task, 'warehouse_id', None) if task else None,
    }
    return data

def build_items(product: dict[str,Any], price_offset: float=0, store_id=None, publish_mode=None, session=None):
    """组装 Ozon /v3/product/import items（完整字段，见 payload.build_ozon_product_item）。

    - publish_mode 支持 split（每个 SKU 一张卡）/ merge（一张卡多 sources）；
    - 价格偏移在这里统一应用一次；
    - 传入 session 时优先使用本地类目库的属性/字典值（发布 payload 与商品池一致）。
    """
    return payload_assembly.build_items(
        product,
        price_offset=price_offset,
        store_id=store_id,
        publish_mode=publish_mode,
        session=session,
    )

def _resolve_image_template(session):
    """取默认改图模板配置；没有则返回 (None, '')。

    ⚠️ 只有配置了公网图片托管时才自动套模板：改图会把图片重新生成为本地文件，
    Ozon 必须能公网拉取（IMAGE_BASE_URL / 对象存储），否则上架会因
    "图片为 localhost URL" 失败。未配置托管时返回 None → 直接用原 CDN 图。
    """
    try:
        from ..media import images as media_images
        if not media_images.has_public_hosting():
            return None, ''
    except Exception:
        return None, ''
    try:
        from ..media import service as media_service
        rows = media_service.list_templates(session, kind="retouch")
        if not rows:
            # 没有专用改图模板时，退回到水印模板（同样带 enableWatermark + watermarkOptions）
            rows = media_service.list_templates(session, kind="watermark")
    except Exception:
        return None, ''
    for row in rows or []:
        is_default = bool(getattr(row, 'is_default', None))
        name = getattr(row, 'name', '') or ''
        config = getattr(row, 'config', None) or {}
        if is_default:
            return dict(config), str(name)
    return None, ''


def _store_creds(session, store_id):
    """取店铺凭据。

    store_id 可能是本地主键（Vue 前端）或 Ozon 店铺 ID 字符串（老采集页
    collect.js:4697 回传 s.store_id），resolve_store 两种标识都认。
    """
    if not store_id:
        return None, None, ''
    store = store_service.resolve_store(session, store_id)
    if not store:
        return None, None, ''
    cid, key = store_service.get_store_credentials(session, store.store_id)
    return cid, key, store.alias or store.store_id or ''

def create_record(session, product_id=None, store_id=None, publisher='', platform='ozon', overrides=None):
    """创建发布记录；允许无 product_id 的人工草稿（与旧接口一致）。"""
    overrides = overrides or {}
    product = catalog_service.find_by_id(session, product_id) if product_id else None
    if product_id and not product:
        raise ValueError('商品不存在')
    store_name = ''
    if store_id:
        st = store_service.resolve_store(session, store_id)
        store_name = st.alias if st else ''
    def pick(key, default):
        # 路由 DTO 的空默认值不应覆盖关联商品的已有数据；手工草稿无 product 时仍允许为空。
        value = overrides.get(key)
        return default if product and value in (None, '', []) else (value if value is not None else default)

    row = PublishRecord(
        product_id=product_id,
        title=pick('title', product.get('title', '') if product else ''),
        price=float(pick('price', product.get('price', 0) if product else 0) or 0),
        images=pick('images', product.get('images', []) if product else []) or [],
        platform=pick('platform', platform),
        store_id=store_id,
        store_name=pick('storeName', store_name) or store_name,
        source_url=pick('sourceUrl', product.get('originalUrl', '') if product else ''),
        source_name=pick('sourceName', product.get('sourceName', '') if product else ''),
        source_id=pick('sourceId', product.get('sourceId', '') if product else ''),
        publisher=pick('publisher', publisher),
        note=pick('note', ''),
        status=pick('status', 'pending'),
    )
    session.add(row); session.flush(); return row

def create_task(session, product_id, store_id, publish_mode='split', price_offset=0, publisher='', record=None,
                warehouse_id=None, stock=None):
    if not store_id: raise ValueError('请先选择目标店铺')
    product=catalog_service.find_by_id(session,product_id)
    if not product: raise ValueError('商品不存在')
    # 统一落库为本地主键：老前端传 Ozon 店铺 ID 字符串，Vue 传主键
    store = store_service.resolve_store(session, store_id)
    if not store: raise ValueError('目标店铺不存在')
    task=PublishTask(id=uuid.uuid4().hex,product_id=product_id,store_id=store.id,publish_mode=publish_mode,price_offset=float(price_offset or 0),status='pending',progress={'step':'queued'},
                     warehouse_id=int(warehouse_id) if warehouse_id not in (None,'',0,'0') else None,
                     stock=int(stock) if stock not in (None,'') else None)
    session.add(task)
    # 商品池状态与任务状态同步，采集箱/上架记录使用同一业务真相。
    catalog_service.update_product(session, product_id, {'status': 'scheduled', 'publishStatus': 'pending', 'publishTaskId': task.id})
    record = record or create_record(session,product_id,store.id,publisher)
    record.publish_task_id = task.id
    # 先提交任务/记录，再交给后台 worker，避免 worker 读到未提交事务
    session.flush()
    session.commit()
    jobs.submit('publish',f'发布商品 {product.get("title","")[:40]}',lambda: _execute_task(task.id))
    return task,record

def _submit_with_retry(adapter, items, client_id, api_key, attempts=3):
    """带退避重试的提交：429 限流与 5xx 服务端错误可重试，其余直接抛出。"""
    import time as _time

    from ...shared.ozon_client import OzonAPIError

    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return adapter.submit(items, client_id=client_id, api_key=api_key)
        except OzonAPIError as exc:
            status = exc.status_code or 0
            retryable = status == 429 or 500 <= status < 600
            last_error = exc
            if not retryable or attempt >= attempts:
                raise
            # 429/5xx 退避后重试，避免限流直接判失败
            _time.sleep(min(2 ** attempt, 8))
    if last_error:
        raise last_error
    raise ValueError('提交失败')


def _prepare_product_for_publish(session, product, publish_mode, price_offset, store_id=None):
    """发布前的数据准备（对应旧 _publish_product_async 的步骤 2-3）。

    顺序与原版一致：买家多模态详情按需自动补全 → 类目 id 归一化 → 价格偏移 → 图片转存 → 属性名匹配 →
    必填预填 →（预填后再匹配一次字典值）→ 组装 → 校验。
    """
    # 自动信息补全：如果商品仅有单张主图或缺少描述/标签，自动拉取买家前台全量多模态数据
    cur_images = product.get('images') or []
    cur_desc = product.get('description') or product.get('ai_description') or ''
    sku = str(product.get('sku') or '').strip()
    if sku and (len(cur_images) <= 1 or not cur_desc):
        try:
            from ...shared.ozon_enricher import fetch_product_full_detail
            enr = fetch_product_full_detail(sku)
            if enr.get('images'):
                product['images'] = [img for img in enr['images'] if img][:30]
            if enr.get('description') and not product.get('description'):
                product['description'] = enr['description']
            if enr.get('tags') and not product.get('hashtags'):
                product['hashtags'] = enr['tags']
            if enr.get('videos') and not product.get('videos'):
                product['videos'] = enr['videos']
            if enr.get('title') and not product.get('title'):
                product['title'] = enr['title']
            if enr.get('characteristics') and not product.get('characteristics'):
                product['characteristics'] = enr['characteristics']
            if enr.get('categoryPath') and not product.get('categoryPath'):
                product['categoryPath'] = enr['categoryPath']
            # 同步写回数据库，让采集箱也留存完整的全量商品详情
            if product.get('id'):
                catalog_service.update_product(session, product['id'], {
                    'images': product.get('images', []),
                    'description': product.get('description', ''),
                    'detailImages': product.get('images', [])[1:],
                    'categoryPath': product.get('categoryPath', ''),
                })
        except Exception as enr_err:  # noqa: BLE001 - 补全异常降级不阻断
            print(f'[发布] 买家前台补全异常（安全降级使用已有底稿）: {enr_err}')

    schema = payload_assembly.CategorySchema(session)
    payload_assembly._normalize_product_category_ids(product)
    payload_assembly._apply_price_offset(product, price_offset)

    # 采集组合提升：旧版在采集入库时执行（routes/product_routes.py），
    # 新版采集链路未调用，这里补上，保证扫描器的 combo/attributes 能进入 skuAttrs。
    try:
        payload_assembly.promote_collected_sku_combos(product)
    except Exception as promote_err:  # noqa: BLE001 - 提升失败不阻断发布
        print(f'[发布] SKU 组合提升失败（非致命）: {promote_err}')

    tpl_config, tpl_name = _resolve_image_template(session)
    if tpl_config:
        print(f'[发布] 套用改图模板「{tpl_name or "默认"}」')
    img_ok, img_errors = preprocess_images_for_publish(product, template_config=tpl_config, template_name=tpl_name)
    if not img_ok:
        raise ValueError('图片预处理失败: ' + '; '.join(img_errors[:5]))

    try:
        match_result = payload_assembly.match_attributes_by_name(product, schema)
        if match_result.get('total_no_id', 0) > 0:
            print(f'[发布] 属性名称匹配: {match_result["matched"]}/{match_result["total_no_id"]} 成功, {match_result["skipped"]} 未匹配')
    except Exception as match_err:  # noqa: BLE001 - 匹配失败不阻断发布
        print(f'[发布] 属性名称匹配失败（非致命）: {match_err}')

    try:
        prefill_result = payload_assembly.prefill_required_attributes(product, schema)
        if prefill_result.get('prefilled', 0) > 0:
            print(f'[发布] 预填 {prefill_result["prefilled"]} 个必填属性')
            # 预填的品牌/型号等也可能是字典属性，需再次转换 dictionary_value_id
            payload_assembly.match_attributes_by_name(product, schema)
    except Exception as prefill_err:  # noqa: BLE001
        print(f'[发布] 属性预填失败（非致命）: {prefill_err}')

    items = payload_assembly.build_ozon_product_items(
        product, store_id=store_id, publish_mode=publish_mode, schema=schema
    )
    normalized_mode = payload_assembly._normalize_publish_mode(publish_mode)
    valid_sku_count = len(payload_assembly._valid_skus(product))
    if normalized_mode == 'split' and valid_sku_count and len(items) != valid_sku_count:
        raise ValueError(f'SKU组装数量不一致: ERP={valid_sku_count}, Ozon items={len(items)}')

    diagnostics = payload_assembly.validate_ozon_product_items(product, items, schema)
    diagnostics['summary'] = {
        'itemCount': len(items),
        'erpSkuCount': valid_sku_count,
        'offerIds': [item.get('offer_id') for item in items],
        'attributeIds': sorted({
            attr.get('id')
            for item in items
            for attr in (item.get('attributes') or [])
            if isinstance(attr, dict) and attr.get('id')
        }),
        'hasProductColor10096': any(
            attr.get('id') == 10096
            for item in items
            for attr in (item.get('attributes') or [])
            if isinstance(attr, dict)
        ),
        'hasColorName10097': any(
            attr.get('id') == 10097
            for item in items
            for attr in (item.get('attributes') or [])
            if isinstance(attr, dict)
        ),
    }
    if diagnostics.get('warnings'):
        print(f'[发布] payload 警告: {diagnostics["warnings"][:10]}')
    if not diagnostics['valid']:
        raise ValueError('Payload校验失败: ' + '; '.join(diagnostics['errors'][:12]))
    return items, diagnostics


def _execute_task(task_id):
    with session_scope() as session:
        task=session.get(PublishTask,task_id)
        if not task:return
        record=session.scalar(select(PublishRecord).where(PublishRecord.publish_task_id==task.id).order_by(PublishRecord.id.desc()))
        if record is None:
            record=session.scalar(select(PublishRecord).where(PublishRecord.product_id==task.product_id,PublishRecord.status=='pending').order_by(PublishRecord.id.desc()))
        try:
            task.status='processing';task.progress={'step':'building_payload'};task.updated_at=now()
            product=catalog_service.find_by_id(session,task.product_id)
            if not product:
                raise ValueError(f'关联的采集箱商品不存在（可能已被删除）：{task.product_id}')
            cid,key,_=_store_creds(session,task.store_id)
            if not cid or not key: raise ValueError('目标店铺未配置有效 Ozon API 凭证')
            items, diagnostics = _prepare_product_for_publish(
                session, product, task.publish_mode, task.price_offset, store_id=task.store_id
            )
            task.progress={'step':'submitting','item_count':len(items),'diagnostics':diagnostics};session.flush()
            adapter = get_adapter(task.platform)
            result = _submit_with_retry(adapter, items, cid, key)
            payload=result.get('result') or result
            task.ozon_task_id=str(payload.get('task_id') or '') or None
            task.error = None
            task.errors = []
            task.progress={'step':'submitted','item_count':len(items),'diagnostics':diagnostics}
            if record:
                record.status='processing'
                record.ozon_task_id=task.ozon_task_id
                record.error = None
                record.errors = []
            catalog_service.update_product(session, task.product_id, {'status': 'scheduled', 'publishStatus': 'processing', 'publishTaskId': task.id})
            if not task.ozon_task_id:
                # Ozon 未返回 task_id 说明提交未成功（旧版同样视为失败并允许重试），
                # 不能当成功，否则"没提交上"会被显示为已发布。
                raise ValueError('Ozon API 未返回 task_id，提交未成功，请重试')
        except Exception as exc:
            import traceback
            traceback.print_exc()
            task.status='failed';task.error=str(exc);task.errors=[str(exc)];task.progress={'step':'failed'}
            catalog_service.update_product(session, task.product_id, {'status': 'unpublished', 'publishStatus': 'failed', 'publishTaskId': task.id})
            if record: record.status='failed';record.error=str(exc);record.errors=[str(exc)]
        session.flush()

def get_task(session,task_id):
    row=session.get(PublishTask,task_id);return task_dict(row) if row else None

def list_tasks(session,limit=100): return [task_dict(x) for x in session.scalars(select(PublishTask).order_by(PublishTask.created_at.desc()).limit(limit)).all()]
def list_records(session,status='',keyword='',store_id=None,page=1,page_size=20):
    stmt=select(PublishRecord)
    if status:stmt=stmt.where(PublishRecord.status==status)
    if store_id:
        # 记录里 store_id 存的是本地主键；若传 Ozon 店铺 ID 先解析
        store = store_service.resolve_store(session, store_id)
        stmt=stmt.where(PublishRecord.store_id==(store.id if store else int(store_id)))
    if keyword:
        like=f'%{keyword}%';stmt=stmt.where((PublishRecord.title.ilike(like))|(PublishRecord.source_name.ilike(like))|(PublishRecord.source_id.ilike(like))|(PublishRecord.publisher.ilike(like))|(PublishRecord.ozon_product_id.ilike(like)))
    total=int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows=session.scalars(stmt.order_by(PublishRecord.created_at.desc()).limit(page_size).offset((page-1)*page_size)).all()

    # 预加载对应的 PublishTask，回填库存及库存状态（供前端「售价 / 库存」对齐显示）
    task_ids = [r.publish_task_id for r in rows if r.publish_task_id]
    tasks_by_id = {}
    if task_ids:
        tasks = session.scalars(select(PublishTask).where(PublishTask.id.in_(task_ids))).all()
        tasks_by_id = {t.id: t for t in tasks}

    return [record_dict(x, tasks_by_id.get(x.publish_task_id)) for x in rows], total

def record_stats(session):
    values={x:0 for x in ['pending','processing','published','failed','cancelled','published_with_errors']}
    for status,cnt in session.execute(select(PublishRecord.status,func.count()).group_by(PublishRecord.status)).all():values[status]=cnt
    return {'stats':values,'total':sum(values.values())}

def list_warehouses(session, store_id):
    """按店铺拉取 Ozon 仓库列表（供批量上架选仓库）。"""
    cid, key, _ = _store_creds(session, store_id)
    if not cid or not key:
        raise ValueError('目标店铺未配置有效的 Ozon API 凭证')
    result = ozon_client.list_warehouses(client_id=cid, api_key=key)
    rows = result.get('warehouses') or []
    return [{'warehouseId': w.get('warehouse_id'), 'name': w.get('name'),
             'status': w.get('status'), 'isRfbs': w.get('is_rfbs')} for w in rows if w.get('warehouse_id')]


def get_limits(session, store_id):
    """按店铺拉取上品额度（/v4/product/info/limit）。"""
    cid, key, _ = _store_creds(session, store_id)
    if not cid or not key:
        raise ValueError('目标店铺未配置有效的 Ozon API 凭证')
    data = ozon_client.get_product_limit(client_id=cid, api_key=key)
    daily = data.get('daily_create') or {}
    total = data.get('total') or {}
    return {'dailyRemain': max(0, int(daily.get('limit') or 0) - int(daily.get('usage') or 0)),
            'dailyLimit': daily.get('limit'), 'dailyUsage': daily.get('usage'),
            'totalRemain': max(0, int(total.get('limit') or 0) - int(total.get('usage') or 0)),
            'totalLimit': total.get('limit'), 'totalUsage': total.get('usage')}


def list_stores_publish_options(session):
    """汇总所有有效店铺的上架配置选项（仓库列表与今日剩余上品额度）。"""
    stores = store_service.find_all(session)
    result = []
    for s in stores:
        if s.auth_status not in ("active", "已授权"):
            continue
        store_id = s.id
        warehouses = []
        wh_err = None
        try:
            warehouses = list_warehouses(session, store_id)
        except Exception as e:
            wh_err = str(e)

        limits = None
        lim_err = None
        try:
            limits = get_limits(session, store_id)
        except Exception as e:
            lim_err = str(e)

        result.append({
            "id": s.id,
            "name": s.alias or s.store_id or f"店铺 {s.id}",
            "storeId": str(s.store_id or ""),
            "currency": s.currency or "RUB",
            "warehouses": warehouses,
            "warehouseError": wh_err,
            "limits": limits,
            "limitError": lim_err,
        })
    return {"stores": result}


def _apply_stock_if_configured(session, task, items, cid, key):
    """发布成功且任务填了库存/仓库时，自动调 /v2/products/stocks 设库存。

    顺序硬约束：先 import → 审核通过 → 才能设库存。
    """
    if task.stock is None:
        return
    if not task.warehouse_id:
        task.stock_status = 'no_warehouse'
        return
    rows = []
    for entry in (items or []):
        pid = entry.get('product_id') or entry.get('productId')
        offer = entry.get('offer_id') or entry.get('offerId')
        if not pid and not offer:
            continue
        rows.append({'offer_id': str(offer or ''), 'product_id': int(pid) if pid else None,
                     'stock': int(task.stock), 'warehouse_id': int(task.warehouse_id)})
    if not rows and task.ozon_product_ids:
        for pid in task.ozon_product_ids:
            rows.append({
                'offer_id': '',
                'product_id': int(pid) if str(pid).isdigit() else None,
                'stock': int(task.stock),
                'warehouse_id': int(task.warehouse_id)
            })
    if not rows:
        task.stock_status = 'no_product'
        return
    try:
        result = ozon_client.update_stocks(rows, client_id=cid, api_key=key)
        result_rows = result.get('result') or []
        ok = all((r.get('updated') and not r.get('errors')) for r in result_rows) and bool(result_rows)
        task.stock_status = 'done' if ok else 'failed'
        if not ok:
            raw_errs = [e.get('message') or e.get('code') for r in result_rows for e in (r.get('errors') or [])]
            translated_errs = translate_error_items(raw_errs)
            stock_msg = '；'.join(translated_errs) if translated_errs else '库存设置未全部成功'
            task.error = (task.error + '；' if task.error else '') + f'库存设置失败: {stock_msg}'
        else:
            # 清理历史库存错误信息
            if task.error and ('库存设置失败' in task.error or '库存同步失败' in task.error):
                cleaned = [p for p in task.error.split('；') if '库存设置失败' not in p and '库存同步失败' not in p]
                task.error = '；'.join(cleaned) if cleaned else None
    except Exception as exc:  # noqa: BLE001 - 库存失败不影响已发布状态
        task.stock_status = 'failed'
        err_msg = translate_ozon_error(str(exc))
        task.error = (task.error + '；' if task.error else '') + f'库存设置异常: {err_msg}'


def refresh_task(session, task_id):
    task = session.get(PublishTask, task_id)
    if not task:
        raise ValueError('发布任务不存在')
    if not task.ozon_task_id:
        return task_dict(task)
    cid, key, _ = _store_creds(session, task.store_id)
    if not cid or not key:
        raise ValueError('目标店铺未配置有效 Ozon API 凭证')
    try:
        result = get_adapter(task.platform).status(task.ozon_task_id, client_id=cid, api_key=key)
        items = (result.get('result') or {}).get('items') or []
        statuses = [str(x.get('status', '')).lower() for x in items]
        ozon_ids = [str(x.get('product_id') or x.get('productId') or '') for x in items if x.get('product_id') or x.get('productId')]
        if ozon_ids:
            task.ozon_product_ids = ozon_ids

        # 逐项错误明细（检测是否有 fatal/error 级别错误）
        item_errors = []
        has_fatal_error = False
        for entry in items:
            for err in (entry.get('errors') or []):
                lvl = str(err.get('level') or '').lower()
                if lvl in ('error', 'critical', 'fatal', 'error_level_error'):
                    has_fatal_error = True
                text = err.get('message') or err.get('description') or err.get('code') or str(err)
                if text:
                    item_errors.append(str(text))

        # 若已分配 Ozon Product ID，进一步探测 Ozon 官方审核状态（机审/人工审核结果）
        if ozon_ids:
            try:
                first_pid = int(ozon_ids[0]) if str(ozon_ids[0]).isdigit() else None
                if first_pid:
                    p_info = ozon_client.get_product_info(product_id=first_pid, client_id=cid, api_key=key)
                    p_statuses = p_info.get('statuses') or {}
                    mod_status = str(p_statuses.get('moderate_status') or p_statuses.get('status_failed') or '').lower()
                    if mod_status in ('declined', 'failed', 'rejected'):
                        has_fatal_error = True
                    for p_err in (p_info.get('errors') or []):
                        lvl = str(p_err.get('level') or '').lower()
                        if lvl in ('error', 'critical', 'fatal', 'error_level_error') or mod_status in ('declined', 'failed'):
                            has_fatal_error = True
                        p_texts = p_err.get('texts') or {}
                        desc = p_texts.get('description') or p_texts.get('message') or p_err.get('code') or ''
                        if desc and desc not in item_errors:
                            item_errors.append(str(desc))
            except Exception:
                pass

        translated_errors = translate_error_items(item_errors)
        if translated_errors:
            task.errors = translated_errors

        ok_statuses = {'imported', 'active', 'completed'}
        bad_statuses = {'error', 'failed', 'rejected'}

        # 核心判断：如果包含 fatal 错误，或者状态属于 error/failed/rejected，说明 Ozon 未建卡成功
        if has_fatal_error or any(x in bad_statuses for x in statuses):
            task.status = 'failed'
            task.error = '；'.join(translated_errors[:3]) or 'Ozon 建卡校验失败'
            catalog_service.update_product(session, task.product_id, {'status': 'unpublished', 'publishStatus': 'failed', 'publishTaskId': task.id})
        elif (statuses and all(x in ok_statuses for x in statuses)) or ozon_ids:
            if not translated_errors:
                task.status = 'published'
                task.error = None
                catalog_service.update_product(session, task.product_id, {'status': 'published', 'publishStatus': 'published', 'publishTaskId': task.id, 'ozonProductId': ozon_ids[0] if ozon_ids else None})
            else:
                task.status = 'published_with_errors'
                task.error = '；'.join(translated_errors[:3])
                catalog_service.update_product(session, task.product_id, {'status': 'published', 'publishStatus': 'published', 'publishTaskId': task.id, 'ozonProductId': ozon_ids[0] if ozon_ids else None})

            # 只要商品分配了 Ozon Product ID 且任务配置了库存，就尝试同步库存
            if task.stock is not None and task.stock_status != 'done':
                _apply_stock_if_configured(session, task, items, cid, key)
        elif statuses and all(x in {'skipped'} for x in statuses):
            task.status = 'skipped'
            task.error = '；'.join(translated_errors) or 'Ozon 已跳过该商品（未分配商品ID）'
            catalog_service.update_product(session, task.product_id, {'status': 'unpublished', 'publishStatus': 'failed', 'publishTaskId': task.id})
        else:
            task.status = 'processing'
            catalog_service.update_product(session, task.product_id, {'status': 'scheduled', 'publishStatus': 'processing', 'publishTaskId': task.id})

        task.progress = {'step': 'polled', 'statuses': statuses, 'ozonProductIds': ozon_ids}
        task.updated_at = now()
        rec = session.scalar(select(PublishRecord).where(PublishRecord.publish_task_id == task.id))
        if rec:
            rec.status = task.status
            rec.error = task.error
            rec.errors = task.errors
            if ozon_ids:
                rec.ozon_product_id = ozon_ids[0]
    except ozon_client.OzonAPIError as exc:
        raise ValueError(translate_ozon_error(exc.message)) from exc
    session.flush()
    return task_dict(task)


def retry_task(session, task_id):
    task = session.get(PublishTask, task_id)
    if not task:
        raise ValueError('发布任务不存在')
    if task.status not in ('failed', 'published_with_errors', 'skipped'):
        raise ValueError('只有失败或未完全成功的任务可以重试')
    task.status = 'pending'
    task.error = None
    task.errors = []
    task.ozon_task_id = None
    task.progress = {'step': 'retry_queued'}
    session.flush()
    catalog_service.update_product(session, task.product_id, {'status': 'scheduled', 'publishStatus': 'pending', 'publishTaskId': task.id})
    jobs.submit('publish', f'重试发布 {task.product_id}', lambda: _execute_task(task.id))
    return task_dict(task)


def sync_task_stock(session, task_id):
    """为指定发布任务独立触发库存同步。"""
    task = session.get(PublishTask, task_id)
    if not task:
        raise ValueError('发布任务不存在')
    if task.stock is None:
        raise ValueError('该任务未配置库存数量')
    if not task.warehouse_id:
        raise ValueError('该任务未配置仓库 ID')
    cid, key, _ = _store_creds(session, task.store_id)
    if not cid or not key:
        raise ValueError('目标店铺未配置有效 Ozon API 凭证')

    items = []
    if task.ozon_task_id:
        try:
            res = get_adapter(task.platform).status(task.ozon_task_id, client_id=cid, api_key=key)
            items = (res.get('result') or {}).get('items') or []
            ozon_ids = [str(x.get('product_id') or x.get('productId') or '') for x in items if x.get('product_id') or x.get('productId')]
            if ozon_ids:
                task.ozon_product_ids = ozon_ids
        except Exception:
            pass

    _apply_stock_if_configured(session, task, items, cid, key)
    rec = session.scalar(select(PublishRecord).where(PublishRecord.publish_task_id == task.id))
    if rec:
        rec.error = task.error
    session.flush()
    return task_dict(task)


def refresh_processing_tasks(session, limit=100):
    """批量轮询仍在处理中且已有 Ozon task ID 的任务。

    旧页面的“刷新所有状态”只是 reload 列表；这里改为真实查询 Ozon，
    每项独立容错，避免一条网络错误阻断其余任务。
    """
    tasks = session.scalars(
        select(PublishTask)
        .where(PublishTask.status == 'processing', PublishTask.ozon_task_id.is_not(None))
        .order_by(PublishTask.updated_at.asc())
        .limit(limit)
    ).all()
    updated = failed = 0
    details = []
    for task in tasks:
        try:
            result = refresh_task(session, task.id)
            details.append({'id': task.id, 'status': result['status']})
            updated += 1
        except ValueError as exc:
            details.append({'id': task.id, 'status': 'error', 'error': str(exc)})
            failed += 1
    return {'total': len(tasks), 'updated': updated, 'failed': failed, 'tasks': details}
