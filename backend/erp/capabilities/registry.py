"""能力注册表：静态白名单注册 + 列举 + 健康探测。

刻意**不做动态插件系统**（架构约定明确禁止万能 doAnything / 动态执行代码）：
能力实现在 `capabilities/bootstrap.py` 里显式注册，注册顺序与内容可审计。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .contracts import (
    CapabilityDescriptor,
    CapabilityHealth,
    CapabilityNotFound,
    CapabilityPort,
    describe,
)

_REGISTRY: dict[str, CapabilityPort] = {}


def register_capability(port: CapabilityPort) -> CapabilityPort:
    """注册一个能力实现；key 重复即报错（避免静默覆盖）。"""
    descriptor = getattr(port, "descriptor", None)
    if not isinstance(descriptor, CapabilityDescriptor):
        raise ValueError("能力实现必须提供 CapabilityDescriptor")
    if not descriptor.key:
        raise ValueError("能力 key 不能为空")
    if descriptor.key in _REGISTRY:
        raise ValueError(f"能力 {descriptor.key!r} 重复注册")
    _REGISTRY[descriptor.key] = port
    return port


def get_capability(key: str) -> CapabilityPort:
    try:
        return _REGISTRY[key]
    except KeyError as exc:
        raise CapabilityNotFound(f"未注册的能力: {key}") from exc


def get_capabilities() -> tuple[CapabilityPort, ...]:
    return tuple(_REGISTRY[key] for key in sorted(_REGISTRY))


def reset_registry() -> None:
    """仅供测试使用：清空注册表后重新 bootstrap。"""
    _REGISTRY.clear()


def _now() -> str:
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def probe_capability(port: CapabilityPort) -> CapabilityHealth:
    """执行一次健康探测，异常一律降级为 unavailable（不抛出，保证看板可用）。"""
    try:
        result = port.probe()
    except Exception as exc:  # noqa: BLE001 - 看板不应因单个能力崩溃
        return CapabilityHealth(state="unavailable", detail=f"探测异常: {exc}", checked_at=_now())
    if not isinstance(result, CapabilityHealth):
        return CapabilityHealth(state="unavailable", detail="探测返回值类型非法", checked_at=_now())
    return CapabilityHealth(
        state=result.state,
        detail=result.detail,
        latency_ms=result.latency_ms,
        checked_at=result.checked_at or _now(),
    )


def capability_catalog(*, probe: bool = True) -> list[dict[str, Any]]:
    """返回所有能力的元数据 + 真实健康状态。"""
    items: list[dict[str, Any]] = []
    for port in get_capabilities():
        item = describe(port)
        if probe:
            health = probe_capability(port)
            item["health"] = {
                "state": health.state,
                "detail": health.detail,
                "latency_ms": health.latency_ms,
                "checked_at": health.checked_at,
            }
        items.append(item)
    return items


def capability_summary(items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """健康状态汇总，供系统状态页顶部展示。"""
    rows = items if items is not None else capability_catalog()
    counts: dict[str, int] = {}
    for row in rows:
        state = (row.get("health") or {}).get("state", "unavailable")
        counts[state] = counts.get(state, 0) + 1
    return {
        "total": len(rows),
        "counts": counts,
        "unconfigured": counts.get("unconfigured", 0),
        "ready": counts.get("ready", 0),
        "degraded": counts.get("degraded", 0),
        "unavailable": counts.get("unavailable", 0),
        "checked_at": _now(),
    }
