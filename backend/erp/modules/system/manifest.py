from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="system",
    label="系统",
    description="运行状态、健康检查与模块清单。",
    router=router,
    worker_count=1,
)
