from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="publish",
    label="上架发布",
    description="Ozon 商品发布任务、状态轮询、失败重试与发布记录。",
    router=router,
    worker_count=2,
)
