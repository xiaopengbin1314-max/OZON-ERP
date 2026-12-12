from __future__ import annotations
import uuid
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from ...core.config import APP_NAME, APP_VERSION
from ...core.database import get_session, ping
from .models import Notice, OzonSkuData
from .service import get_system_capabilities
from ...capabilities.registry import capability_catalog
from ...capabilities.sellersprite import config as sprite_config

router=APIRouter(tags=['system'])

@router.get('/api/system/capabilities')
def system_capabilities():
    """获取工业级微内核状态与 8 大核心领域技能引擎能力看板数据。"""
    return get_system_capabilities()

@router.get('/api/system/capabilities/detail')
def system_capability_detail():
    """只返回能力层（生图 / 文案 / 卖家精灵）的元数据与真实健康探测结果。"""
    items = capability_catalog(probe=True)
    return {'capabilities': items, 'total': len(items)}


@router.post('/api/system/capabilities/probe')
def system_capability_probe():
    """强制重新探测所有能力（系统状态页的"重新探测"按钮）。"""
    items = capability_catalog(probe=True)
    return {'capabilities': items, 'total': len(items)}


@router.get('/api/system/skills/sellersprite/config')
def get_sellersprite_config():
    """卖家精灵技能配置（API Key 已掩码，不返回明文）。"""
    return sprite_config.load_config()


@router.put('/api/system/skills/sellersprite/config')
def update_sellersprite_config(body: dict[str, Any]):
    """更新卖家精灵配置。api_key 传掩码或空串表示不修改。"""
    try:
        return sprite_config.save_config(body or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@router.post('/api/system/skills/sellersprite/config/clear-key')
def clear_sellersprite_key():
    """清空卖家精灵 API Key。"""
    return sprite_config.clear_api_key()


@router.get('/api/system/info')
def system_info():
    database={'ok':True,'error':None}
    try:ping()
    except Exception as exc:database={'ok':False,'error':str(exc)}
    return {'app':APP_NAME,'version':APP_VERSION,'database':database}

@router.get('/api/notices')
def notices(page:int=Query(1,ge=1),pageSize:int=Query(10,le=100),session:Session=Depends(get_session)):
    stmt=select(Notice);total=int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows=session.scalars(stmt.order_by(Notice.published_at.desc()).limit(pageSize).offset((page-1)*pageSize)).all()
    return {'list':[{'id':x.id,'title':x.title,'content':x.content,'level':x.level,'publishedAt':x.published_at,'createdAt':x.created_at} for x in rows],'total':total,'page':page,'pageSize':pageSize}

@router.post('/api/notices')
def create_notice(body:dict[str,Any],session:Session=Depends(get_session)):
    title=str(body.get('title') or '').strip()
    if not title:raise HTTPException(400,'公告标题不能为空')
    row=Notice(id=uuid.uuid4().hex,title=title,content=str(body.get('content') or ''),level=str(body.get('level') or 'info'))
    session.add(row);session.flush();return {'id':row.id,'title':row.title,'content':row.content,'level':row.level,'publishedAt':row.published_at}

@router.post('/api/ozon/sku_data')
def upsert_sku(body:dict[str,Any],session:Session=Depends(get_session)):
    sku=str(body.get('sku') or '').strip();payload=body.get('data')
    if not sku:raise HTTPException(400,'sku 不能为空')
    if payload is None:raise HTTPException(400,'data 不能为空')
    row=session.get(OzonSkuData,sku)
    if row is None:row=OzonSkuData(sku=sku);session.add(row)
    row.title=str(body.get('title') or '');row.data=payload;row.source=str(body.get('source') or 'seller_bridge');session.flush();return {'sku':sku,'cached':True}

@router.post('/api/ozon/sku_data/batch')
def batch_upsert_sku(body:dict[str,Any],session:Session=Depends(get_session)):
    items=body.get('items')
    if not isinstance(items,list) or not items:raise HTTPException(400,'items 必须是非空数组')
    count=0
    for item in items:
        sku=str(item.get('sku') or '').strip();payload=item.get('data')
        if not sku or payload is None:continue
        row=session.get(OzonSkuData,sku)
        if row is None:row=OzonSkuData(sku=sku);session.add(row)
        row.title=str(item.get('title') or '');row.data=payload;row.source=str(item.get('source') or 'seller_bridge');count+=1
    session.flush();return {'success':count,'total':len(items)}

@router.post('/api/ozon/sku_data/batch_get')
def batch_get_sku(body:dict[str,Any],session:Session=Depends(get_session)):
    skus=[str(x).strip() for x in (body.get('skus') or []) if str(x).strip()]
    if not skus:raise HTTPException(400,'skus 不能为空')
    rows=session.scalars(select(OzonSkuData).where(OzonSkuData.sku.in_(skus))).all()
    items={x.sku:{'sku':x.sku,'title':x.title,'data':x.data,'source':x.source,'updatedAt':x.updated_at} for x in rows}
    return {'items':items,'found':len(items),'requested':len(skus)}

@router.get('/api/ozon/sku_data/{sku}')
def get_sku(sku:str,session:Session=Depends(get_session)):
    row=session.get(OzonSkuData,sku)
    if not row:raise HTTPException(404,'未找到 SKU 缓存')
    return {'sku':row.sku,'title':row.title,'data':row.data,'source':row.source,'createdAt':row.created_at,'updatedAt':row.updated_at}

@router.delete('/api/ozon/sku_data/{sku}')
def delete_sku(sku:str,session:Session=Depends(get_session)):
    row=session.get(OzonSkuData,sku)
    if not row:raise HTTPException(404,'未找到 SKU 缓存')
    session.delete(row);return {'message':f'已删除 SKU {sku} 的缓存'}

@router.get('/api/ozon/sku_data')
def list_sku(keyword:str='',source:str='',page:int=Query(1,ge=1),pageSize:int=Query(20,le=200),session:Session=Depends(get_session)):
    stmt=select(OzonSkuData)
    if keyword:
        like=f'%{keyword}%';stmt=stmt.where((OzonSkuData.sku.ilike(like))|(OzonSkuData.title.ilike(like)))
    if source:stmt=stmt.where(OzonSkuData.source==source)
    total=int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows=session.scalars(stmt.order_by(OzonSkuData.updated_at.desc()).limit(pageSize).offset((page-1)*pageSize)).all()
    return {'list':[{'sku':x.sku,'title':x.title,'source':x.source,'createdAt':x.created_at,'updatedAt':x.updated_at} for x in rows],'total':total,'page':page,'pageSize':pageSize}
