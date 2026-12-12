from ..contracts import ModuleDefinition
from .router import router
module=ModuleDefinition(key='dashboard',label='工作台',description='采集、发布、在线商品与服务状态总览。',router=router,worker_count=1)
