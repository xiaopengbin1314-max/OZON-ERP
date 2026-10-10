"""Ozon 卖家站反检测浏览器引擎（CaMoufox）接入层。

背景（2026-10 实测）：
  * Ozon 卖家站对出口 IP 与浏览器指纹做的风控会让普通 Playwright Chromium
    在 `seller.ozon.ru` 命中 `?__rr=1` 挑战并被强制 302 到登录页
    （`/app/registration/signin`），无论 Cookie 是否有效。
  * 采集器补丁实测可过盾的是 CaMoufox（反检测 Firefox）。
  * 本模块统一封装 CaMoufox 的定位、启动参数和持久化上下文创建，
    供 `keeper.py` 的静默保活与固定身份浏览器复用。

设计约束：
  * CaMoufox 内核可能以“旧版平铺布局”装在 `%LOCALAPPDATA%\\camoufox`，
    新版 Python 包（0.5.x）只认 `browsers/<repo>/<version>` 多版本布局，
    因此这里显式定位 `camoufox.exe` 并通过 `executable_path` + `ff_version`
    启动，绕过 `installed_verstr()` 的版本探测。
  * 找不到内核时返回明确错误，调用方回退到 Playwright Chromium，不静默失败。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

CAMOUFOX_FF_VERSION = 135
_KNOWN_FF_MAJOR: dict[str, int] = {"stable": 135, "beta": 135, "alpha": 136}


def _candidate_exes() -> list[Path]:
    """Return plausible camoufox.exe locations, most specific first."""
    candidates: list[Path] = []
    env = os.environ.get("CAMOUFOX_EXE", "").strip()
    if env:
        candidates.append(Path(env))

    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        base = Path(local) / "camoufox"
        candidates += [
            base / "camoufox" / "Cache" / "camoufox.exe",
            base / "Cache" / "camoufox.exe",
        ]
    home = Path.home()
    candidates += [
        home / ".cache" / "camoufox" / "Cache" / "camoufox.exe",
        home / ".cache" / "camoufox" / "camoufox" / "Cache" / "camoufox.exe",
    ]

    # ERP 自己的 venv / 工作区内可能也放了内核
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / "camoufox" / "Cache" / "camoufox.exe")
        candidates.append(parent / "camoufox" / "camoufox" / "Cache" / "camoufox.exe")

    seen: set[str] = set()
    unique: list[Path] = []
    for item in candidates:
        key = str(item).lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def find_camoufox_exe() -> str:
    """Locate camoufox.exe; empty string when unavailable."""
    for candidate in _candidate_exes():
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return ""


def _ff_version_for_exe(exe: str) -> int:
    """Read the Firefox major version from the kernel's version.json when present."""
    try:
        version_json = Path(exe).parent / "version.json"
        if version_json.is_file():
            import json as _json

            data = _json.loads(version_json.read_text(encoding="utf-8"))
            version = str(data.get("version") or "").strip()
            match = re.match(r"(\d+)", version)
            if match:
                return int(match.group(1))
            release = str(data.get("release") or "").split(".", 1)[0]
            if release in _KNOWN_FF_MAJOR:
                return _KNOWN_FF_MAJOR[release]
    except Exception:  # noqa: BLE001 - 探测失败就用默认版本
        pass
    return CAMOUFOX_FF_VERSION


def camoufox_profile_dir(chromium_profile_dir: str) -> str:
    """Derive a Firefox (CaMoufox) profile dir from the Chromium profile dir.

    CaMoufox is Firefox-based; pointing it at a Chromium `user_data_dir` mixes
    two incompatible profile formats. Keep a dedicated sibling directory.
    """
    base = Path(chromium_profile_dir)
    return str(base.with_name(base.name + "_cf"))


def camoufox_launch_kwargs(*, headless: bool, user_data_dir: str | None = None,
                           proxy_url: str | None = None) -> dict[str, Any] | None:
    """Build CaMoufox launch kwargs, or None when no kernel is available.

    Returns a dict suitable for `Camoufox(**kwargs)` / `AsyncCamoufox(**kwargs)`.
    `user_data_dir` (persistent context) is optional because CaMoufox 0.5 uses a
    non-persistent context; callers that need persistence pass it explicitly.
    """
    exe = find_camoufox_exe()
    if not exe:
        return None

    kwargs: dict[str, Any] = {
        "headless": headless,
        "executable_path": exe,
        "ff_version": _ff_version_for_exe(exe),
        "i_know_what_im_doing": True,
        "locale": "ru-RU",
        "os": "windows",
        "humanize": True,
        "window": (1365, 900),
    }
    try:
        from camoufox import DefaultAddons

        kwargs["exclude_addons"] = [DefaultAddons.UBO]
    except Exception:  # noqa: BLE001 - 版本差异时忽略
        pass
    if user_data_dir:
        kwargs["user_data_dir"] = user_data_dir
        kwargs["persistent_context"] = True
    if proxy_url:
        kwargs["proxy"] = {"server": proxy_url}
    return kwargs
