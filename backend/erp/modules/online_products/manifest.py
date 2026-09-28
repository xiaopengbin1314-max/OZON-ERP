from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="online_products",
    label="在线商品",
    description="Ozon 店铺商品同步、内容评分、价格库存双向更新与本地管理。",
    router=router,
    worker_count=1,
)
