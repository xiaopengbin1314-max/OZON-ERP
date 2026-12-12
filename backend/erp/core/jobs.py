"""按模块注册的后台任务执行器。

自 seller-platform 的 jobs.py 平移改造：每模块独立线程池，
任务状态 JSON 持久化，程序中断时标记 interrupted。
"""
from __future__ import annotations

import inspect
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class JobStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.jobs: dict[str, dict[str, Any]] = self._load()
        self.executors: dict[str, ThreadPoolExecutor] = {}

    def register_executor(self, module: str, max_workers: int = 1) -> None:
        if not module:
            raise ValueError("任务模块名称不能为空")
        if max_workers < 1:
            raise ValueError("任务并发数量必须大于 0")
        with self.lock:
            if module not in self.executors:
                self.executors[module] = ThreadPoolExecutor(
                    max_workers=max_workers,
                    thread_name_prefix=f"{module}-worker",
                )

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        try:
            jobs = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        for job in jobs.values():
            if job.get("status") in {"queued", "running"}:
                job.update(status="interrupted", message="程序上次退出时任务尚未完成")
        return jobs

    def _save(self) -> None:
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        temporary.write_text(
            json.dumps(self.jobs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.path)

    def submit(self, module: str, title: str, worker: Callable[..., Any]) -> dict[str, Any]:
        with self.lock:
            if module not in self.executors:
                self.register_executor(module, max_workers=2)
        job_id = uuid.uuid4().hex
        job = {
            "id": job_id,
            "module": module,
            "title": title,
            "status": "queued",
            "progress": 0,
            "message": "等待执行",
            "created_at": now_text(),
            "updated_at": now_text(),
            "result": None,
            "error": None,
        }
        with self.lock:
            self.jobs[job_id] = job
            self._save()
        self.executors[module].submit(self._run, job_id, worker)
        return job.copy()

    def _run(self, job_id: str, worker: Callable[..., Any]) -> None:
        self.update(job_id, status="running", progress=5, message="正在执行")
        try:
            parameters = inspect.signature(worker).parameters.values()
            requires_progress = any(
                parameter.default is inspect.Parameter.empty
                and parameter.kind
                in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
                for parameter in parameters
            )
            reporter = lambda completed, total, partial_result=None: self.report_progress(
                job_id, completed, total, partial_result
            )
            result = worker(reporter) if requires_progress else worker()
        except (Exception, SystemExit) as exc:
            self.update(job_id, status="failed", progress=100, message="执行失败", error=str(exc))
            return
        self.update(
            job_id,
            status="completed",
            progress=100,
            message="执行完成",
            result=result,
            partial_result=None,
        )

    def report_progress(
        self, job_id: str, completed: int, total: int, partial_result: Any = None
    ) -> None:
        total = max(1, int(total))
        completed = max(0, min(int(completed), total))
        changes = {
            "progress": min(95, 5 + round(completed / total * 90)),
            "message": f"已处理 {completed}/{total} 条",
        }
        if partial_result is not None:
            changes["partial_result"] = partial_result
        self.update(
            job_id,
            persist=completed == total or completed % 10 == 0,
            **changes,
        )

    def update(self, job_id: str, *, persist: bool = True, **changes: Any) -> None:
        with self.lock:
            job = self.jobs[job_id]
            job.update(changes, updated_at=now_text())
            if persist:
                self._save()

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            job = self.jobs.get(job_id)
            return json.loads(json.dumps(job, ensure_ascii=False)) if job else None

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            items = sorted(self.jobs.values(), key=lambda item: item["created_at"], reverse=True)
            return json.loads(json.dumps(items[:limit], ensure_ascii=False))


jobs = JobStore(DATA_DIR / "jobs.json")
