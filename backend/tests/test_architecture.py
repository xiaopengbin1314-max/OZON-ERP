"""架构边界测试：防止业务模块之间形成硬耦合。

规则（比 8766 务实版，贴合本仓库既有约定）：
- 业务模块之间**禁止** import 对方的 `router` / `manifest`（会形成路由与启动期循环依赖）；
- 业务模块之间**允许** `from ..其它模块 import service`（本仓库既有跨模块调用约定）；
- 业务模块之间 import 对方的 `models` 视为**软告警**（ORM 实体共享，用于聚合统计等只读场景），
  仅统计不阻断，避免为既有合理用法制造无谓改动；
- 应用入口 `erp/main.py` 只通过 registry 装配模块，不得直接绑定具体业务模块；
- 模块必须经 registry 被发现，且各自声明至少一个 API 操作。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
ERP_DIR = BACKEND_DIR / "erp"
MODULES_DIR = ERP_DIR / "modules"
MAIN_PY = ERP_DIR / "main.py"

# 业务模块 = modules/ 下带 manifest.py 的包（排除 __pycache__ 等）
BUSINESS_MODULES = sorted(
    child.name
    for child in MODULES_DIR.iterdir()
    if child.is_dir() and not child.name.startswith("_") and (child / "manifest.py").is_file()
)


def _module_sources(owner: str):
    return [p for p in (MODULES_DIR / owner).rglob("*.py") if "__pycache__" not in p.parts]


def test_business_modules_exist():
    assert BUSINESS_MODULES, "未发现任何业务模块"
    assert "selection" in BUSINESS_MODULES and "publish" in BUSINESS_MODULES


def test_modules_do_not_import_other_modules_router_or_manifest():
    """业务模块不得 import 其它模块的 router / manifest（硬耦合与循环依赖来源）。"""
    violations: list[str] = []
    for owner in BUSINESS_MODULES:
        for path in _module_sources(owner):
            source = path.read_text(encoding="utf-8")
            for target in BUSINESS_MODULES:
                if target == owner:
                    continue
                patterns = (
                    rf"\bfrom\s+\.\.{target}\.router\b",
                    rf"\bfrom\s+\.\.{target}\s+import\s+router\b",
                    rf"\bfrom\s+\.\.{target}\.manifest\b",
                    rf"\bimport\s+\.\.{target}\.router\b",
                    rf"\bimport\s+\.\.{target}\.manifest\b",
                )
                if any(re.search(pattern, source) for pattern in patterns):
                    violations.append(f"{path.relative_to(BACKEND_DIR)} -> {target}.router/manifest")
    assert violations == [], "业务模块禁止引用其它模块的 router/manifest：" + "; ".join(violations)


def test_application_entry_only_uses_module_registry():
    """入口只允许经 registry 装配模块的 router；不得直接 import 具体模块的 router/manifest。

    注：入口在后台任务里调用某模块的 service（如发布轮询）是允许的，属既有约定。
    """
    source = MAIN_PY.read_text(encoding="utf-8")
    forbidden = [
        m for m in BUSINESS_MODULES
        if re.search(rf"\bfrom\s+\.modules\.{m}\.(router|manifest)\b", source)
        or re.search(rf"\bfrom\s+\.modules\.{m}\s+import\s+(router|manifest)\b", source)
    ]
    assert forbidden == [], "应用入口禁止直接绑定具体业务模块的 router/manifest：" + ", ".join(forbidden)


def test_models_cross_import_is_tracked_softly():
    """跨模块 import models 属软告警：只统计，不阻断（保证可读性且不制造无谓改动）。"""
    cross_model_imports: list[str] = []
    for owner in BUSINESS_MODULES:
        for path in _module_sources(owner):
            source = path.read_text(encoding="utf-8")
            for target in BUSINESS_MODULES:
                if target == owner:
                    continue
                if re.search(rf"\bfrom\s+\.\.{target}\.models\b", source):
                    cross_model_imports.append(f"{path.relative_to(BACKEND_DIR)} -> {target}.models")
    if cross_model_imports:
        print("\n[软告警] 跨模块引用 models（建议改为经 service 读取）：")
        for item in cross_model_imports:
            print("  - " + item)
    assert isinstance(cross_model_imports, list)


def test_all_modules_discovered_with_api_operations():
    """模块必须经 registry 被发现，且各自声明至少一个 API 操作。"""
    import sys

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from erp.modules.registry import get_modules

    modules = get_modules()
    keys = [m.key for m in modules]
    assert keys == sorted(keys), "registry 按目录名注册，需确定性"
    assert set(BUSINESS_MODULES) <= set(keys)
    for module in modules:
        info = module.api_info()
        assert info["operations"], f"{module.key} 模块必须声明至少一个 API 操作"
        for op in info["operations"]:
            assert op["path"].startswith("/api/"), f"{module.key} 的接口 {op['path']} 必须以 /api/ 开头"
            assert op["methods"], f"{module.key} 的接口 {op['path']} 缺少 HTTP 方法"


def test_capabilities_endpoint_contract():
    """`/api/v1/capabilities` 必须从 registry 自动发现模块与操作。"""
    import sys

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from erp.main import app, list_api_capabilities

    payload = list_api_capabilities()
    assert payload["api_version"] == "v1"
    assert payload["scope"] == "local"
    assert payload["authentication"] == "not_configured"
    assert {m["key"] for m in payload["modules"]} == set(BUSINESS_MODULES)
    for module in payload["modules"]:
        assert module["operations"], f"{module['key']} 未声明 API 操作"
        for op in module["operations"]:
            assert op["path"].startswith("/api/")
            assert op["methods"]
    assert "/api/v1/capabilities" in {getattr(route, "path", None) for route in app.routes}


def test_no_platform_string_comparison_in_module_services():
    """业务模块的 service 层不应出现 `if platform == ...` 式的平台分支（应走适配器）。"""
    violations: list[str] = []
    for owner in BUSINESS_MODULES:
        for path in _module_sources(owner):
            if path.name not in {"service.py", "payload.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.If):
                    continue
                for expression in ast.walk(node.test):
                    if not isinstance(expression, ast.Compare):
                        continue
                    names = {n.id for n in ast.walk(expression) if isinstance(n, ast.Name)}
                    if "platform" in names:
                        violations.append(f"{path.relative_to(BACKEND_DIR)}:{node.lineno}")
    assert violations == [], "平台选择应走适配器，禁止平台字符串分支：" + "; ".join(violations)


def test_every_module_session_scope_is_isolated_in_tests():
    """任何在模块顶层 import 了 session_scope 的模块都必须登记进测试隔离名单。

    `session_scope` 是「模块内自己开库会话」的入口，不走 FastAPI 的
    get_session 依赖覆盖。若某个模块没被 conftest 的 _modules_with_session_scope()
    登记，测试调用它就会直连真实 PostgreSQL 并写入假数据。

    这条边界曾经真实失守过：一次 CK 回写测试把 fixture 里的
    sc_company_id 写进了生产库的 ozon_seller_shops。此测试确保不重演。
    """
    import sys

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from tests.conftest import _modules_with_session_scope

    registered = {module.__name__ for module in _modules_with_session_scope()}

    # 扫描 erp/ 下所有顶层 import session_scope 的模块
    offenders: list[str] = []
    for path in sorted((BACKEND_DIR / "erp").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imports_session_scope = False
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module and "database" in node.module:
                if any(alias.name == "session_scope" for alias in node.names):
                    imports_session_scope = True
                    break
        if not imports_session_scope:
            continue
        # 换成模块名，用于与登记名单比对
        relative = path.relative_to(BACKEND_DIR).with_suffix("")
        parts = list(relative.parts)
        if parts[-1] == "__init__":
            parts.pop()
        module_name = ".".join(parts)
        if module_name not in registered:
            offenders.append(module_name)

    assert offenders == [], (
        "以下模块在顶层 import 了 session_scope 但未登记到 "
        "conftest._modules_with_session_scope()，测试会直连真实数据库："
        + ", ".join(offenders)
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
