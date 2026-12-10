"""能力注册入口：显式白名单，不做动态插件发现。

在 `erp/main.py` 启动时调用一次 `bootstrap_capabilities()`。
重复调用是幂等的（已注册则跳过），便于测试里 `reset_registry()` 后重放。
"""
from __future__ import annotations

from .content_optimizer import content_optimizer_ports
from .copy_generation import copy_generation_port
from .image_generation import image_generation_port
from .image_process import image_process_port
from .ozon_payload_preflight import ozon_payload_preflight_port
from .pricing_calculate import pricing_calculate_port
from .registry import _REGISTRY, register_capability
from .sellersprite import sellersprite_port

BUILTIN_PORTS = (
    sellersprite_port,
    image_generation_port,
    image_process_port,
    copy_generation_port,
    pricing_calculate_port,
    ozon_payload_preflight_port,
    *content_optimizer_ports,
)


def bootstrap_capabilities() -> tuple[str, ...]:
    """注册内置能力，返回已注册的 key 列表。"""
    registered: list[str] = []
    for port in BUILTIN_PORTS:
        key = port.descriptor.key
        if key in _REGISTRY:
            registered.append(key)
            continue
        register_capability(port)
        registered.append(key)
    return tuple(registered)
