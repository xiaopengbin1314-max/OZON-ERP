from ..contracts import ModuleDefinition
from .router import router

# 导入即注册：把 DB 店铺凭据接到 ozon_client（idempotent）
from . import bootstrap as _bootstrap  # noqa: F401,E402

module = ModuleDefinition(
    key="store",
    label="店铺",
    description="Ozon 店铺授权管理（API/Cookie）、分组与凭据供给。",
    router=router,
    worker_count=1,
)
