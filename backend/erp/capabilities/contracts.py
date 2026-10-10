"""能力契约：描述一个可插拔技能，并声明它的健康探测方式。

设计目标（对齐 docs/能力中枢与采集上架架构规划.md 第 5 节）：
- 每种能力有显式 `key` / 版本 / 输入输出 schema / 错误分类；
- 健康状态必须来自**真实探测**（probe），不允许写静态 "running"；
- 凭据只从配置中心读取，不进前端、不进日志。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

# 统一的健康状态取值：可用 / 降级 / 未配置 / 不可用
HEALTH_STATES = ("ready", "degraded", "unconfigured", "unavailable")


class CapabilityError(RuntimeError):
    """能力调用失败（统一错误分类，便于上层决定重试策略）。"""

    def __init__(self, message: str, *, kind: str = "upstream_error", retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


class CapabilityNotFound(KeyError):
    """请求的能力未注册。"""


@dataclass(frozen=True)
class CapabilityHealth:
    """一次健康探测的结果。`checked_at` 由注册表统一填充。"""

    state: str = "unavailable"
    detail: str = ""
    latency_ms: int = 0
    checked_at: str = ""

    def __post_init__(self) -> None:
        if self.state not in HEALTH_STATES:
            raise ValueError(f"非法的健康状态: {self.state!r}，允许 {HEALTH_STATES}")


@dataclass(frozen=True)
class CapabilityDescriptor:
    """能力元数据：注册表与系统状态页都读它。"""

    key: str
    name: str
    category: str
    version: str
    description: str
    channels: tuple[str, ...] = ("API",)
    # 能力之间的上下游关系，用于系统状态页画拓扑
    upstream: tuple[str, ...] = ()
    downstream: tuple[str, ...] = ()
    # 输入输出契约说明（人读 + 前端展示）
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    # 扩展点：provider 名称、需要的配置键等
    meta: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class CapabilityPort(Protocol):
    """能力实现必须满足的最小接口。"""

    descriptor: CapabilityDescriptor

    def probe(self) -> CapabilityHealth:
        """真实探测一次能力可用性（轻量调用/配置检查），不得伪造状态。"""
        ...


def describe(port: CapabilityPort) -> dict[str, Any]:
    """把 Port 的元数据序列化成前端可直接消费的字典。"""
    d = port.descriptor
    return {
        "key": d.key,
        "name": d.name,
        "category": d.category,
        "version": d.version,
        "description": d.description,
        "channels": list(d.channels),
        "upstream": list(d.upstream),
        "downstream": list(d.downstream),
        "inputs": list(d.inputs),
        "outputs": list(d.outputs),
        "meta": dict(d.meta),
    }
