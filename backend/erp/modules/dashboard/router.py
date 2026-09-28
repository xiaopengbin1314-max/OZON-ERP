from __future__ import annotations
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ...core.database import get_session, ping
from ...shared.ai_config import get_ai_config
from ..catalog.models import Product
from ..online_products.models import OnlineProduct
from ..publish.models import PublishRecord
router=APIRouter(tags=['dashboard'])

def _relative(value):
    if not value:return '未知时间'
    if isinstance(value,datetime):
        seconds=max(0,int((datetime.now()-value).total_seconds()))
        if seconds<60:return '刚刚'
        if seconds<3600:return f'{seconds//60} 分钟前'
        if seconds<86400:return f'{seconds//3600} 小时前'
        return f'{seconds//86400} 天前'
    return str(value)

@router.get('/api/dashboard/stats')
def dashboard_stats(session:Session=Depends(get_session)):
    today=datetime.now(timezone.utc).date()
    today_count=int(session.scalar(select(func.count()).select_from(Product).where(func.date(Product.created_at)==today)) or 0)
    pending=int(session.scalar(select(func.count()).select_from(Product).where(Product.status=='unpublished')) or 0)
    online=int(session.scalar(select(func.count()).select_from(OnlineProduct).where(OnlineProduct.status=='onsale')) or 0)
    failed=int(session.scalar(select(func.count()).select_from(Product).where(Product.publish_status.in_(['failed','published_with_errors']))) or 0)
    metrics=[{'key':'todayCollected','label':'今日采集','value':today_count,'icon':'package-plus','trend':'flat','trendValue':'—'},{'key':'pendingPublish','label':'待上架','value':pending,'icon':'clock-3','trend':'flat','trendValue':'—'},{'key':'published','label':'在线商品','value':online,'icon':'badge-check','trend':'flat','trendValue':'—'},{'key':'failedPublish','label':'发布异常','value':failed,'icon':'circle-alert','trend':'flat','trendValue':'—'}]
    activities=[]
    for row in session.scalars(select(Product).order_by(Product.created_at.desc()).limit(6)).all():
        activities.append({'name':row.title or '未命名商品','type':'collect','status':'success' if row.publish_status=='published' else 'pending','statusText':'已上架' if row.publish_status=='published' else '待上架','time':_relative(row.created_at),'icon':'package'})
    for row in session.scalars(select(PublishRecord).order_by(PublishRecord.created_at.desc()).limit(6)).all():
        status='success' if row.status in ('published','published_with_errors') else ('failed' if row.status in ('failed','cancelled') else 'pending')
        activities.append({'name':row.title or '未命名商品','type':'publish','status':status,'statusText':{'published':'已上架','failed':'失败','processing':'上架中'}.get(row.status,'待处理'),'time':_relative(row.created_at),'icon':'upload-cloud'})
    activities=activities[:6]
    cfg=get_ai_config();ai_ok=bool(cfg.get('api_key'))
    try:db_ok=ping()
    except Exception:db_ok=False
    return {'metrics':metrics,'activities':activities,'systemStatus':[{'key':'backend','label':'后端 API','status':'ok','text':'正常'},{'key':'ai','label':'AI 引擎','status':'ok' if ai_ok else 'warn','text':cfg.get('name') if ai_ok else '未配置'},{'key':'database','label':'数据库','status':'ok' if db_ok else 'error','text':'正常' if db_ok else '异常'},{'key':'collector','label':'采集服务','status':'ok','text':'正常'}]}
