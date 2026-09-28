"""店铺模块启动引导：
1. 把 DB 店铺凭据注册到 ozon_client（凭据接缝）；
2. 把默认店铺币种注册到 pricing（旧 _get_store_currency 的权威来源）。
"""
from ...core.database import session_scope
from ...shared import ozon_client
from . import service


def _credentials_provider(store_id: str | None = None) -> tuple[str | None, str | None]:
    """凭据接缝。

    ozon_client 会在后台 jobs 线程、类目同步等无请求上下文的场景调用本函数，
    因此这里自己开短生命周期 session，而不是依赖调用方传入。
    """
    with session_scope() as session:
        return service.get_store_credentials(session, store_id)


ozon_client.register_credentials_provider(_credentials_provider)


def _pricing_default_currency_provider(session):
    return service.get_default_currency(session)


def _register_pricing_provider() -> None:
    from ..pricing import service as pricing_service

    pricing_service.register_default_currency_provider(_pricing_default_currency_provider)


_register_pricing_provider()
