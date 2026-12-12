from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="template",
    label="商品模板",
    description="上架时可复用的模板配置（AI 文案/图片、水印、库存、上架模式等）。",
    router=router,
    worker_count=1,
)
