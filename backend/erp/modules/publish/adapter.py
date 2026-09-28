"""平台发布适配器契约与 Ozon 实现。

发布域只依赖这个适配器，不直接拼 Ozon HTTP 请求；后续接 Amazon/WB/Temu
只增加新的 adapter，不改任务编排器。
"""
from __future__ import annotations

from typing import Any, Protocol

from ...shared import ozon_client


class PublishAdapter(Protocol):
    def submit(self, items: list[dict[str, Any]], client_id: str, api_key: str) -> dict[str, Any]: ...
    def status(self, task_id: str, client_id: str, api_key: str) -> dict[str, Any]: ...
    def update_prices(self, items: list[dict[str, Any]], client_id: str, api_key: str) -> dict[str, Any]: ...
    def update_stocks(self, items: list[dict[str, Any]], client_id: str, api_key: str) -> dict[str, Any]: ...


class OzonAdapter:
    """Ozon Seller API adapter；底层 HTTP 由 shared.ozon_client 统一管理。"""

    key = "ozon"

    def submit(self, items, client_id, api_key):
        return ozon_client.import_products(items, client_id=client_id, api_key=api_key)

    def status(self, task_id, client_id, api_key):
        return ozon_client.get_import_info(task_id, client_id=client_id, api_key=api_key)

    def update_prices(self, items, client_id, api_key):
        return ozon_client.update_prices(items, client_id=client_id, api_key=api_key)

    def update_stocks(self, items, client_id, api_key):
        return ozon_client.update_stocks(items, client_id=client_id, api_key=api_key)


ADAPTERS: dict[str, PublishAdapter] = {"ozon": OzonAdapter()}


def get_adapter(platform: str = "ozon") -> PublishAdapter:
    try:
        return ADAPTERS[platform.lower()]
    except KeyError:
        raise ValueError(f"暂不支持发布平台: {platform}") from None
