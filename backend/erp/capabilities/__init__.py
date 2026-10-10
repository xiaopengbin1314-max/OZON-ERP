"""能力层（Capabilities）：可插拔的外部/领域技能统一契约。

与 `modules/` 的区别：
- `modules/` 是业务模块（持有自己的表、状态机、API），面向"业务流程"；
- `capabilities/` 是能力实现（外部 API、模型调用、MCP 通道），面向"能做什么"。

业务模块通过 Capability Port 调用能力，不直接依赖具体 provider，
这样卖家精灵 / 生图 / 文案可以独立替换、独立升级、独立健康探测。
"""
from .contracts import (
    CapabilityDescriptor,
    CapabilityError,
    CapabilityHealth,
    CapabilityNotFound,
    CapabilityPort,
)
from .registry import get_capabilities, get_capability, register_capability, reset_registry

__all__ = [
    "CapabilityDescriptor",
    "CapabilityError",
    "CapabilityHealth",
    "CapabilityNotFound",
    "CapabilityPort",
    "get_capabilities",
    "get_capability",
    "register_capability",
    "reset_registry",
]
