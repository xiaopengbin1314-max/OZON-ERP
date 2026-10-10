from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="orders",
    label="订单",
    description="Ozon 店铺订单拉取、本地镜像、状态筛选与发货/取消操作。",
    router=router,
    worker_count=1,
)
