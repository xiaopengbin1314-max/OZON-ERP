from ..contracts import ModuleDefinition
from .router import router
module=ModuleDefinition(key='ai',label='AI工具',description='AI 模型配置与商品文案生成。',router=router,worker_count=1)
