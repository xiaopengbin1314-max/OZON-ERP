"""模块自动发现：扫描 modules/ 下带 manifest.py 的包，新模块放入即生效。

约定：
- 模块包 = modules/ 下的一个目录，内含 manifest.py；
- manifest.py 必须暴露 `module: ModuleDefinition`；
- 下划线开头或无 manifest.py 的目录（如 __pycache__）自动忽略；
- 按目录名字典序注册，保证路由顺序确定。
"""
from __future__ import annotations

import importlib
from pathlib import Path

from .contracts import ModuleDefinition


def get_modules() -> tuple[ModuleDefinition, ...]:
    discovered: list[ModuleDefinition] = []
    package_dir = Path(__file__).resolve().parent
    for child in sorted(package_dir.iterdir(), key=lambda item: item.name):
        if not child.is_dir() or child.name.startswith("_"):
            continue
        if not (child / "manifest.py").is_file():
            continue
        manifest = importlib.import_module(f".{child.name}.manifest", __package__)
        discovered.append(manifest.module)
    if not discovered:
        raise RuntimeError("未发现任何模块：modules/ 下需要至少一个带 manifest.py 的模块包")
    return tuple(discovered)
