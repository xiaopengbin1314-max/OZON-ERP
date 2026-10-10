"""GeekOzon ERP 新 API 启动入口（方案A 新底盘，默认 127.0.0.1:5001）。

单实例启动：
  * 若 5001 已在监听，直接返回（不重复拉起，避免叠加进程耗内存）；
  * 用 uvicorn.run 在同一进程内跑，不再套一层系统 Python 子进程。
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import uvicorn  # noqa: E402

from erp.core.config import API_HOST, API_PORT  # noqa: E402


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) == 0


if __name__ == "__main__":
    if _port_in_use(API_HOST, API_PORT):
        print(f"[启动] {API_HOST}:{API_PORT} 已在运行，跳过重复启动。")
        sys.exit(0)
    uvicorn.run(
        "erp.main:app",
        host=API_HOST,
        port=API_PORT,
        reload=False,
        workers=1,
        log_level="info",
    )
