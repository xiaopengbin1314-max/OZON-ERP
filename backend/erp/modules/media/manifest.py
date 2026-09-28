from fastapi import APIRouter

from ..contracts import ModuleDefinition
from .router import legacy_router, router

# 旧路径别名（/api/image_proxy）与主路由合并暴露，保证 /api/modules 清单与实际一致。
combined = APIRouter()
combined.include_router(router)
combined.include_router(legacy_router)

module = ModuleDefinition(
    key="media",
    label="素材库",
    description="图库素材管理与水印模板。",
    router=combined,
    worker_count=1,
)
