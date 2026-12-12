from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="category",
    label="类目",
    description="Ozon 类目库、属性字典、类目映射管理（同步与匹配在 Phase B 接入）。",
    router=router,
    worker_count=1,
)
