from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ...core.database import get_session
from . import service
from .models import PublishRecord, PublishTask

router = APIRouter(tags=['publish'])

class PublishRequest(BaseModel):
    productIds: list[str]
    platform: str = 'ozon'
    # 老采集页面传 Ozon 店铺 ID 字符串，Vue 传本地主键，两者都要兼容
    storeId: int | str | None = None
    publishMode: str = 'split'
    priceOffset: float = 0
    publisher: str = ''
    warehouseId: int | None = None
    stock: int | None = None

class RecordCreate(BaseModel):
    productId: str | None = None
    storeId: int | str | None = None
    publisher: str = ''
    platform: str = 'ozon'
    title: str = ''
    price: float = 0
    images: list[Any] = []
    storeName: str = ''
    sourceUrl: str = ''
    sourceName: str = ''
    sourceId: str = ''
    note: str = ''

class RecordUpdate(BaseModel):
    model_config = {'extra': 'allow'}

class BatchRecords(BaseModel):
    productIds: list[str]
    storeId: int | str | None = None
    storeName: str = ''
    publisher: str = ''


def _error(exc: Exception, code: int = 400):
    raise HTTPException(status_code=code, detail=str(exc)) from exc

@router.post('/api/publish', summary='提交商品发布任务')
def submit_publish(body: PublishRequest, session: Session = Depends(get_session)):
    if not body.productIds:
        _error(ValueError('请选择要发布的商品'))
    tasks, errors = [], []
    for product_id in body.productIds:
        try:
            task, _record = service.create_task(session, product_id, body.storeId, body.publishMode, body.priceOffset,
                                                body.publisher, warehouse_id=body.warehouseId, stock=body.stock)
            tasks.append(service.task_dict(task))
        except (ValueError, TypeError) as exc:
            errors.append({'productId': product_id, 'error': str(exc)})
    if not tasks and errors:
        raise HTTPException(status_code=400, detail={'tasks': [], 'errors': errors})
    return {'taskIds': [x['id'] for x in tasks], 'count': len(tasks), 'tasks': tasks, 'failedCount': len(errors), 'errors': errors}


@router.get('/api/publish/warehouses', summary='按店铺拉取 Ozon 仓库列表')
def publish_warehouses(storeId: int | str = Query(...), session: Session = Depends(get_session)):
    try:
        return {'warehouses': service.list_warehouses(session, storeId)}
    except (ValueError, TypeError) as exc:
        _error(exc, 400)


@router.get('/api/publish/limits', summary='按店铺拉取上品额度')
def publish_limits(storeId: int | str = Query(...), session: Session = Depends(get_session)):
    try:
        return service.get_limits(session, storeId)
    except (ValueError, TypeError) as exc:
        _error(exc, 400)


@router.get('/api/publish/stores-publish-options', summary='全量拉取可上架店铺元数据（含仓库与上品额度）')
def stores_publish_options(session: Session = Depends(get_session)):
    return service.list_stores_publish_options(session)

@router.get('/api/publish/{task_id}/status', summary='刷新发布任务状态')
def publish_status(task_id: str, session: Session = Depends(get_session)):
    task = service.get_task(session, task_id)
    if not task: raise HTTPException(status_code=404, detail='发布任务不存在')
    if task.get('ozonTaskId') and task.get('status') not in {'published','failed'}:
        try: return service.refresh_task(session, task_id)
        except ValueError as exc: _error(exc, 502)
    return task

@router.post('/api/publish/{task_id}/retry', summary='重试失败发布任务')
def retry_publish(task_id: str, session: Session = Depends(get_session)):
    try: return service.retry_task(session, task_id)
    except ValueError as exc: _error(exc)

@router.post('/api/publish/{task_id}/sync-stock', summary='手动同步任务库存到 Ozon')
def sync_publish_stock(task_id: str, session: Session = Depends(get_session)):
    try: return service.sync_task_stock(session, task_id)
    except ValueError as exc: _error(exc)

@router.post('/api/publish-records/{record_id}/sync-stock', summary='手动同步记录库存到 Ozon')
def sync_record_stock(record_id: int, session: Session = Depends(get_session)):
    row = session.get(PublishRecord, record_id)
    if not row: raise HTTPException(status_code=404, detail='发布记录不存在')
    if not row.publish_task_id: raise HTTPException(status_code=400, detail='该记录无关联发布任务')
    try: return service.sync_task_stock(session, row.publish_task_id)
    except ValueError as exc: _error(exc)

@router.get('/api/publish-records', summary='发布记录列表')
def list_records(page: int=Query(1,ge=1), pageSize: int=Query(20,le=200), status: str='', keyword: str='', storeId: int|None=None, session: Session=Depends(get_session)):
    items,total=service.list_records(session,status,keyword,storeId,page,pageSize)
    return {'list':items,'total':total,'page':page,'pageSize':pageSize}

@router.get('/api/publish-records/stats', summary='发布记录统计')
def records_stats(session: Session=Depends(get_session)): return service.record_stats(session)

@router.post('/api/publish/refresh-processing', summary='批量刷新处理中发布任务')
def refresh_processing(session: Session=Depends(get_session)):
    return service.refresh_processing_tasks(session)

@router.post('/api/publish-records', summary='创建发布记录')
def create_record(body: RecordCreate, session: Session=Depends(get_session)):
    try:
        row=service.create_record(
            session, body.productId, body.storeId, body.publisher, body.platform,
            overrides={
                'title': body.title, 'price': body.price, 'images': body.images,
                'storeName': body.storeName, 'sourceUrl': body.sourceUrl,
                'sourceName': body.sourceName, 'sourceId': body.sourceId, 'note': body.note,
            },
        )
        session.flush(); return service.record_dict(row)
    except ValueError as exc: _error(exc)

@router.post('/api/publish-records/batch', summary='批量创建发布记录')
def batch_create_records(body: BatchRecords, session: Session=Depends(get_session)):
    records=[]
    for product_id in body.productIds:
        try: records.append(service.record_dict(service.create_record(session,product_id,body.storeId,body.publisher)))
        except ValueError: continue
    return {'records':records,'count':len(records)}

@router.get('/api/publish-records/{record_id}', summary='发布记录详情')
def get_record(record_id: int, session: Session=Depends(get_session)):
    row=session.get(PublishRecord,record_id)
    if not row: raise HTTPException(status_code=404, detail='发布记录不存在')
    task = session.get(PublishTask, row.publish_task_id) if row.publish_task_id else None
    return service.record_dict(row, task=task)

@router.put('/api/publish-records/{record_id}', summary='更新发布记录')
def update_record(record_id: int, body: dict[str,Any], session: Session=Depends(get_session)):
    row=session.get(PublishRecord,record_id)
    if not row: raise HTTPException(status_code=404, detail='发布记录不存在')
    field_map={'productId':'product_id','storeId':'store_id','storeName':'store_name','sourceUrl':'source_url','sourceName':'source_name','sourceId':'source_id','publishTaskId':'publish_task_id','ozonProductId':'ozon_product_id','ozonTaskId':'ozon_task_id'}
    for key,value in body.items():
        col=field_map.get(key,key)
        if col in {'id','created_at','updated_at'}: continue
        if hasattr(row,col): setattr(row,col,value)
    row.updated_at=service.now(); session.flush()
    task = session.get(PublishTask, row.publish_task_id) if row.publish_task_id else None
    return service.record_dict(row, task=task)

@router.delete('/api/publish-records/{record_id}', summary='删除发布记录')
def delete_record(record_id:int, session:Session=Depends(get_session)):
    row=session.get(PublishRecord,record_id)
    if not row: raise HTTPException(status_code=404,detail='发布记录不存在')
    session.delete(row);session.flush();return {'message':'删除成功'}

@router.post('/api/publish-records/{record_id}/submit', summary='提交单条发布记录')
def submit_record(record_id:int, session:Session=Depends(get_session)):
    row=session.get(PublishRecord,record_id)
    if not row: raise HTTPException(status_code=404,detail='发布记录不存在')
    if not row.product_id: raise HTTPException(status_code=400,detail='记录没有关联商品')
    try:
        task,_=service.create_task(session,row.product_id,row.store_id,publisher=row.publisher,record=row)
        return service.task_dict(task)
    except ValueError as exc:_error(exc)

@router.post('/api/publish-records/{record_id}/refresh', summary='刷新单条发布记录')
def refresh_record(record_id:int, session:Session=Depends(get_session)):
    row=session.get(PublishRecord,record_id)
    if not row:raise HTTPException(status_code=404,detail='发布记录不存在')
    if not row.ozon_task_id:
        task = session.get(PublishTask, row.publish_task_id) if row.publish_task_id else None
        return service.record_dict(row, task=task)
    try:
        task=service.refresh_task(session,row.publish_task_id or row.ozon_task_id)
        return task
    except ValueError as exc:_error(exc,502)

@router.post('/api/publish-records/batch/delete', summary='批量删除发布记录')
def batch_delete_records(body:dict[str,Any],session:Session=Depends(get_session)):
    ids=body.get('ids') or []
    if not ids:raise HTTPException(status_code=400,detail='ids 必须是非空数组')
    deleted=0
    for record_id in ids:
        row=session.get(service.PublishRecord,int(record_id))
        if row:session.delete(row);deleted+=1
    return {'deleted':deleted}

@router.post('/api/publish-records/batch/submit', summary='批量提交发布记录')
def batch_submit_records(body:dict[str,Any],session:Session=Depends(get_session)):
    ids=body.get('ids') or []
    if not ids:raise HTTPException(status_code=400,detail='ids 必须是非空数组')
    results=[]
    for record_id in ids:
        row=session.get(service.PublishRecord,int(record_id))
        if not row or not row.product_id:continue
        try:
            task,_=service.create_task(session,row.product_id,row.store_id,publisher=row.publisher,record=row)
            results.append({'id':row.id,'status':'pending','taskId':task.id})
        except ValueError as exc:results.append({'id':row.id,'status':'failed','error':str(exc)})
    return {'results':results,'count':len(results)}

