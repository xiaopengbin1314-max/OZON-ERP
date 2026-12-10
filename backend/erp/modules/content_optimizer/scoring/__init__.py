"""内容评分内核（Ozon 官方 rating-by-sku 口径）。

对外入口按用途分四层，调用方只依赖这里导出的名字：

* ``spec``     —— 权重、档位表、等级、动作类型（唯一真源）；
* ``adapter``  —— ERP 行 + Ozon 数据 → 证据快照；
* ``engine``   —— 纯公式与评分卡、补分计划、复测；
* ``service``  —— 带 IO 的批量评分（服务层）；``router`` 是 HTTP 面。
"""
from __future__ import annotations

from .spec import RULE_VERSION

__all__ = [
    "RULE_VERSION",
    "adapter",
    "engine",
    "gaps",
    "normalize",
    "router",
    "service",
    "spec",
]
