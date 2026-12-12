from fastapi import APIRouter

from ..contracts import ModuleDefinition
from . import router

module = ModuleDefinition(
    key="content_optimizer",
    label="内容优化",
    description="Ozon 内容评分体检与 AI 批量优化（标题/描述/属性/富内容/视频）。",
    router=router.router,
    worker_count=1,
)
