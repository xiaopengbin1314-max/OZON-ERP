from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from ...shared import ai_config, ai_service
from . import model_catalog
router=APIRouter(tags=['ai'])

_NO_STORE = {'Cache-Control': 'no-store'}


def _model_storage_error(exc: Exception) -> HTTPException:
    message = str(exc) if isinstance(exc, ai_config.ModelConfigReadError) else '模型配置保存失败，请重试。'
    return HTTPException(503, message, headers=_NO_STORE)


@router.get('/api/ai/models')
def models(response: Response):
    response.headers.update(_NO_STORE)
    try:
        return ai_config.get_all_config()
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc


@router.put('/api/ai/models/active')
def active(body: dict[str, Any], response: Response):
    response.headers.update(_NO_STORE)
    provider = str(body.get('provider') or '').strip()
    purpose = str(body.get('purpose') or '').strip() or None
    try:
        config = ai_config.set_active_provider(provider, purpose)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc
    slot = f'{purpose} 用途' if purpose else '全局默认'
    return {'message': f'{slot}已更新', 'config': config}


@router.put('/api/ai/models/{provider_key}')
def update_model(provider_key: str, body: dict[str, Any], response: Response):
    response.headers.update(_NO_STORE)
    try:
        config = ai_config.update_provider(provider_key, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc
    return {'message': '配置已保存', 'config': config}


@router.get('/api/ai/models/purposes')
def purposes(response: Response):
    return models(response)['purposes']


@router.delete('/api/ai/models/{provider_key}')
def delete_model(provider_key: str, response: Response):
    response.headers.update(_NO_STORE)
    try:
        config = ai_config.delete_provider(provider_key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc
    return {'message': f'已删除提供商 {provider_key}', 'config': config}


class CatalogConnection(BaseModel):
    base_url: str = ''
    api_key: SecretStr = SecretStr('')


class CatalogImport(CatalogConnection):
    model_ids: list[str] = Field(default_factory=list)


def _catalog_same_origin(request: Request) -> None:
    origin = request.headers.get('origin')
    if origin is not None and origin != f'{request.url.scheme}://{request.url.netloc}':
        raise HTTPException(403, '请从 ERP 模型管理页面操作。')
    if request.headers.get('sec-fetch-site') not in (None, 'none', 'same-origin'):
        raise HTTPException(403, '请从 ERP 模型管理页面操作。')


@router.post('/api/ai/models/catalog/discover', summary='从 OpenAI 兼容端点读取模型列表', dependencies=[Depends(_catalog_same_origin)])
def discover_models(body: CatalogConnection):
    try:
        base_url, rows = model_catalog.discover(body.base_url, body.api_key.get_secret_value())
    except model_catalog.CatalogError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    existing = ai_config.configured_catalog_model_ids(base_url)
    return {
        'base_url': base_url,
        'models': [dict(row, already_imported=row['id'] in existing) for row in rows],
        'import_limit': ai_config.CATALOG_IMPORT_LIMIT,
    }


@router.post('/api/ai/models/catalog/import', summary='批量添加勾选的模型', dependencies=[Depends(_catalog_same_origin)])
def import_models(body: CatalogImport):
    try:
        return ai_config.import_catalog_models(body.base_url, body.api_key.get_secret_value(), body.model_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc


@router.post('/api/ai/models/test')
def test_model(body:dict[str,Any]):
    provider=str(body.get('provider') or '').strip()
    try:
        result=ai_config.test_provider_connection(provider,body.get('api_key',''),body.get('base_url',''),body.get('model',''),body.get('api_protocol'))
    except (ai_config.ModelConfigReadError, OSError) as exc:
        raise _model_storage_error(exc) from exc
    if not result['success']: raise HTTPException(400,result)
    return result
@router.get('/api/ai/models/status')
def model_status():
    cfg=ai_config.get_ai_config();return {'provider':cfg.get('provider',''),'name':cfg.get('name',''),'model':cfg.get('model',''),'has_key':bool(cfg.get('api_key')),'base_url':cfg.get('base_url',''),'api_protocol':cfg.get('api_protocol','auto')}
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
