from __future__ import annotations
from typing import Any
from fastapi import APIRouter, HTTPException
from ...shared import ai_config, ai_service
router=APIRouter(tags=['ai'])
@router.get('/api/ai/models')
def models(): return ai_config.get_all_config()
@router.put('/api/ai/models/{provider_key}')
def update_model(provider_key:str,body:dict[str,Any]): ai_config.update_provider(provider_key,body);return {'message':'配置已保存'}
@router.put('/api/ai/models/active')
def active(body:dict[str,Any]):
    try: ai_config.set_active_provider(str(body.get('provider') or '').strip())
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    return {'message':f"已切换至 {body.get('provider')}"}
@router.delete('/api/ai/models/{provider_key}')
def delete_model(provider_key:str):
    try: ai_config.delete_provider(provider_key)
    except ValueError as exc: raise HTTPException(400,str(exc)) from exc
    return {'message':f'已删除提供商 {provider_key}'}
@router.post('/api/ai/models/test')
def test_model(body:dict[str,Any]):
    provider=str(body.get('provider') or '').strip()
    result=ai_config.test_provider_connection(provider,body.get('api_key',''),body.get('base_url',''),body.get('model',''))
    if not result['success']: raise HTTPException(400,result)
    return result
@router.get('/api/ai/models/status')
def model_status():
    cfg=ai_config.get_ai_config();return {'provider':cfg.get('provider',''),'name':cfg.get('name',''),'model':cfg.get('model',''),'has_key':bool(cfg.get('api_key')),'base_url':cfg.get('base_url','')}
@router.post('/api/ai/generate')
def generate(body:dict[str,Any]):
    text=str(body.get('content') or body.get('text') or '').strip()
    if not text: raise HTTPException(400,'输入内容不能为空')
    try: result=ai_service.generate(str(body.get('type') or 'description'),text,body.get('params') or {})
    except RuntimeError as exc: raise HTTPException(400,str(exc)) from exc
    return {'result':result}
@router.post('/api/ai/generate-description')
def description(body:dict[str,Any]):
    title=str(body.get('title') or '').strip()
    if not title: raise HTTPException(400,'商品标题不能为空')
    source=str(body.get('sourceDescription') or '').strip();text=title+(f'\n\n[源商品描述参考]\n{source[:1500]}' if source else '')
    try: content=ai_service.generate('description',text,{'platform':body.get('platform') or 'ozon','language':body.get('language') or 'ru'})
    except RuntimeError as exc: raise HTTPException(400,str(exc)) from exc
    cfg=ai_config.get_ai_config();return {'content':content,'provider':cfg.get('provider',''),'model':cfg.get('model',''),'language':body.get('language') or 'ru'}
