"""模块契约：每个业务模块在 manifest.py 中暴露一个 ModuleDefinition。"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter
from fastapi.routing import APIRoute


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    label: str
    description: str
    router: APIRouter
    worker_count: int = 1

    def public_info(self) -> dict[str, str | int]:
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "worker_count": self.worker_count,
        }

    def api_info(self) -> dict[str, object]:
        operations = []
        for route in _iter_routes(self.router):
            methods = sorted(
                method for method in route.methods or set() if method not in {"HEAD", "OPTIONS"}
            )
            operations.append(
                {
                    "name": route.name,
                    "path": route.path,
                    "methods": methods,
                    "summary": route.summary or "",
                }
            )
        return {**self.public_info(), "operations": operations}


def _iter_routes(router: APIRouter):
    """递归展开路由，兼容 include_router 合并后的子路由。

    新版 FastAPI/Starlette 把 include_router 的结果存成 ``_IncludedRouter``
    延迟展开对象（真正的路由挂在 ``original_router`` 上），直接遍历拿不到
    APIRoute；这里依次尝试 routes / original_router / router 下钻。
    """
    for route in getattr(router, "routes", ()) or ():
        if isinstance(route, APIRoute):
            yield route
            continue
        for attr in ("routes", "original_router", "router"):
            inner = getattr(route, attr, None)
            if inner is not None and inner is not route and getattr(inner, "routes", None):
                yield from _iter_routes(inner)
                break
