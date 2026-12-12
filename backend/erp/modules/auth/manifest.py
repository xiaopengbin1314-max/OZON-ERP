from ..contracts import ModuleDefinition
from .router import router
module=ModuleDefinition(key='auth',label='认证',description='本地账户登录与当前用户信息。',router=router,worker_count=1)
