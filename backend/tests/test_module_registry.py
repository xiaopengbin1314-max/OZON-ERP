"""模块契约与自动发现测试。"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from erp.modules.registry import get_modules  # noqa: E402


def test_modules_auto_discovered():
    modules = get_modules()
    keys = [module.key for module in modules]
    assert keys == sorted(keys), "registry 按目录名字典序注册，保证确定性"
    assert {"media", "system"} <= set(keys)


def test_module_contract_complete():
    for module in get_modules():
        assert module.key and module.label and module.description
        assert module.router is not None
        assert module.worker_count >= 1
        assert module.api_info()["key"] == module.key
