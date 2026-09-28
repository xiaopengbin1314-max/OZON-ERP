"""GeekOzon ERP 新 API 启动入口（方案A 新底盘，默认 127.0.0.1:5001）。

旧 Flask 仍通过 backend/app.py / run_standalone.py 启动（5000），互不影响。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import uvicorn  # noqa: E402

from erp.core.config import API_HOST, API_PORT  # noqa: E402

if __name__ == "__main__":
    uvicorn.run("erp.main:app", host=API_HOST, port=API_PORT)
