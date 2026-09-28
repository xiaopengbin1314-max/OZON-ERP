from fastapi import APIRouter

from ..contracts import ModuleDefinition
from .router import legacy_router, router

# 旧路径兼容别名与主路由合并为一个 APIRouter 暴露给 registry，
# 这样 /api/modules 的接口清单与实际可访问路径保持一致。
combined = APIRouter()
combined.include_router(router)
combined.include_router(legacy_router)

module = ModuleDefinition(
    key="pricing",
    label="定价",
    description="利润计算引擎、定价配置、类目佣金与定价历史。",
    router=combined,
    worker_count=1,
)
