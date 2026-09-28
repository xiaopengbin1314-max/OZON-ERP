from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="catalog",
    label="商品池",
    description="采集商品、去重合并、选品规则与收藏管理。",
    router=router,
    worker_count=1,
)
