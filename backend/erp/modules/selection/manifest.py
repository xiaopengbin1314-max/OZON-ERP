from ..contracts import ModuleDefinition
from .router import router

module = ModuleDefinition(
    key="selection", label="智选资产", description="竞品资产、候选货源、采集快照和人工核验。",
    router=router, worker_count=1,
)
