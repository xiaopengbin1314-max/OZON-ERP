"""共享账号浏览器的多店批量切店队列。

一个 Ozon 登录账号下的多家店铺共用一次登录（一个共享 profile / 一个浏览器
会话）。本模块负责把「逐店切换 → 校验 → 回写 CK」这条链路做成可查询、可重试、
可停止的后台队列，而不是把 24 家店铺的循环塞进 HTTP 请求线程。

设计要点（对齐 AGENTS.md）：

- 长任务走 ``core.jobs`` 的后台线程池，HTTP 接口只负责入队与查询；
- 切店成功必须由**卖家接口 200 且 company_id 一致**确认，不接受 URL 作为证据
  （历史实现只 ``page.goto`` 就记账，实机截图证明会停在登录页）；
- 每个店铺的结果独立记录（成功/失败/原因），失败不影响后续店铺；
- 队列状态保存在进程内（与 ``keeper`` 的会话状态同生命周期），可用
  ``reset()`` 在 ERP 重启后重新开始。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from sqlalchemy import select

from ...core.database import session_scope
from ...core.jobs import jobs as job_store
from . import keeper as keeper_module
from .models import OzonSellerShop

# 单店切店 + 校验的最长等待（秒）。与 keeper._perform_shop_switch 的 30 秒轮询对齐。
SHOP_SWITCH_TIMEOUT_SEC = 60

JOB_MODULE = "store"


class SwitchQueueError(ValueError):
    """业务错误，router 层转为 HTTP 4xx。"""


class SharedSwitchQueue:
    """串行执行共享会话的逐店切换，并记录每店结果。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state: dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> dict[str, Any]:
        return {
            "running": False,
            "stopped": False,
            "jobId": "",
            "anchorShopId": None,
            "total": 0,
            "completed": 0,
            "succeeded": 0,
            "failed": 0,
            "currentShopId": None,
            "currentShopName": "",
            "startedAt": "",
            "finishedAt": "",
            "message": "尚未启动批量切店",
            "closeWhenDone": False,
            "browserClosed": False,
            "items": [],
        }

    # -- 查询 ---------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._state,
                "items": [dict(item) for item in self._state.get("items", [])],
            }

    def reset(self) -> dict[str, Any]:
        """清空队列状态（ERP 重启或用户主动重置）。"""
        with self._lock:
            if self._state.get("running"):
                raise SwitchQueueError("批量切店正在运行，请先停止再重置")
            self._state = self._idle_state()
            return self.status()

    def reconcile_after_restart(self) -> dict[str, Any]:
        """Reconcile queue state left behind by a previous ERP process.

        The queue lives in process memory, so a restart silently discards it
        while ``jobs.json`` marks the run ``interrupted``.  Rather than leaving a
        stale "running" view, mark the abandoned run honestly so the UI does not
        offer stop/reset against a queue that no longer exists.
        """
        with self._lock:
            if not self._state.get("total") and not self._state.get("running"):
                return {"changed": False, "reason": "无遗留队列状态"}
            if self._state.get("running"):
                abandoned = [
                    item for item in self._state.get("items", [])
                    if item.get("status") in {"pending", "switching"}
                ]
                for item in abandoned:
                    item["status"] = "interrupted"
                    item["message"] = "ERP 进程重启，该店铺未处理完成"
                self._state["running"] = False
                self._state["message"] = (
                    f"ERP 已重启：上次批量切店中断，{len(abandoned)} 家店铺未处理完成"
                )
                self._state["finishedAt"] = datetime.now().isoformat(timespec="seconds")
                return {"changed": True, "interrupted": len(abandoned)}
            return {"changed": False, "reason": "队列已结束，无需处理"}

    def _update(self, **changes: Any) -> None:
        with self._lock:
            self._state.update(changes)

    def _update_item(self, shop_id: int, **changes: Any) -> None:
        with self._lock:
            for item in self._state.get("items", []):
                if item["shopId"] == shop_id:
                    item.update(changes)
                    return

    def request_stop(self) -> dict[str, Any]:
        with self._lock:
            if not self._state.get("running"):
                raise SwitchQueueError("当前没有正在运行的批量切店任务")
            self._state["stopped"] = True
            self._state["message"] = "已请求停止，正在结束当前店铺…"
        return self.status()

    # -- 入队 ---------------------------------------------------------------

    def start(
        self,
        shop_ids: list[int],
        anchor_shop_id: int,
        sync_cookies: bool = True,
        close_when_done: bool = False,
    ) -> dict[str, Any]:
        """把一批店铺加入共享会话的切换队列并后台执行。

        ``shop_ids`` 是本地 ``OzonSellerShop.id``；``anchor_shop_id`` 是当前持有
        共享浏览器会话的锚定店铺。``close_when_done`` 为真时，队列跑完
        （含被用户停止）自动关闭共享浏览器并释放 profile 锁。
        返回排队结果（job id + 队列快照）。
        """
        if not shop_ids:
            raise SwitchQueueError("请至少选择一家需要切换的店铺")
        with self._lock:
            if self._state.get("running"):
                raise SwitchQueueError("批量切店已在运行，请等待完成或先停止")

        # 解析店铺，保留用户给定的顺序，跳过不存在的行
        with session_scope() as session:
            anchor = session.get(OzonSellerShop, anchor_shop_id)
            if anchor is None:
                raise SwitchQueueError(f"锚定店铺不存在: ID {anchor_shop_id}")
            rows = {
                row.id: row
                for row in session.scalars(
                    select(OzonSellerShop).where(OzonSellerShop.id.in_(shop_ids))
                ).all()
            }
            missing = [sid for sid in shop_ids if sid not in rows]
            if missing:
                raise SwitchQueueError(
                    "以下店铺不存在：" + ", ".join(str(item) for item in missing)
                )
            items = [
                {
                    "shopId": rows[sid].id,
                    "shopName": rows[sid].shop_name,
                    "clientId": str(rows[sid].client_id or ""),
                    "status": "pending",
                    "message": "等待切换",
                    "sellerApiStatus": None,
                    "cookieSynced": False,
                    "finishedAt": "",
                }
                for sid in shop_ids
            ]

        with self._lock:
            self._state = {
                **self._idle_state(),
                "running": True,
                "anchorShopId": anchor_shop_id,
                "total": len(items),
                "currentShopId": items[0]["shopId"] if items else None,
                "startedAt": datetime.now().isoformat(timespec="seconds"),
                "message": f"已开始批量切店，共 {len(items)} 家店铺",
                "closeWhenDone": bool(close_when_done),
                "items": items,
            }

        job = job_store.submit(
            JOB_MODULE,
            f"共享账号批量切店（{len(shop_ids)} 家店铺）",
            lambda reporter: self._run(anchor_shop_id, sync_cookies, close_when_done, reporter),
        )
        self._update(jobId=job["id"])
        return {"ok": True, "jobId": job["id"], **self.status()}

    # -- 执行 ---------------------------------------------------------------

    def _run(
        self,
        anchor_shop_id: int,
        sync_cookies: bool,
        close_when_done: bool = False,
        reporter: Any = None,
    ) -> dict[str, Any]:
        """后台线程主循环：逐店切店 → 等待校验 → 回写 CK。"""
        with self._lock:
            items = [dict(item) for item in self._state.get("items", [])]
        total = len(items)
        succeeded = 0
        failed = 0

        for index, item in enumerate(items, start=1):
            with self._lock:
                should_stop = bool(self._state.get("stopped"))
            if should_stop:
                self._update_item(item["shopId"], status="skipped", message="用户已停止队列")
                continue

            shop_id = item["shopId"]
            shop_name = item["shopName"]
            client_id = item["clientId"]
            self._update(
                currentShopId=shop_id,
                currentShopName=shop_name,
                message=f"正在切换第 {index}/{total} 家：{shop_name}",
            )
            self._update_item(shop_id, status="switching", message="正在切换并校验")

            if not client_id:
                self._update_item(
                    shop_id, status="failed", message="店铺缺少 Client ID，无法切店",
                    finishedAt=datetime.now().isoformat(timespec="seconds"),
                )
                failed += 1
                self._update(failed=failed, completed=index)
                continue

            if reporter is not None:
                reporter(index - 1, total)

            outcome = self._switch_one(anchor_shop_id, shop_id, client_id, sync_cookies)
            self._update_item(
                shop_id,
                status="success" if outcome["ok"] else "failed",
                message=outcome["message"],
                sellerApiStatus=outcome.get("sellerApiStatus"),
                cookieSynced=bool(outcome.get("cookieSynced")),
                finishedAt=datetime.now().isoformat(timespec="seconds"),
            )
            if outcome["ok"]:
                succeeded += 1
            else:
                failed += 1
            self._update(completed=index, succeeded=succeeded, failed=failed)

        with self._lock:
            was_stopped = bool(self._state.get("stopped"))
        summary = (
            f"批量切店已停止：成功 {succeeded} 家，失败 {failed} 家，共 {total} 家"
            if was_stopped
            else f"批量切店完成：成功 {succeeded} 家，失败 {failed} 家，共 {total} 家"
        )
        closed = False
        if close_when_done:
            # 关闭失败不影响队列结果，但要把原因写进 message 供用户判断
            try:
                outcome = keeper_module.keeper.close_shared_identity_browser(anchor_shop_id)
                closed = bool(outcome.get("ok"))
                if not closed:
                    summary += f"（自动关闭失败：{outcome.get('reason') or '未知原因'}）"
            except Exception as exc:  # noqa: BLE001
                summary += f"（自动关闭异常：{type(exc).__name__}）"
        self._update(
            running=False,
            currentShopId=None,
            currentShopName="",
            message=summary,
            finishedAt=datetime.now().isoformat(timespec="seconds"),
            browserClosed=closed,
        )
        if reporter is not None:
            reporter(total, total)
        return {
            "total": total,
            "succeeded": succeeded,
            "failed": failed,
            "stopped": was_stopped,
            "browserClosed": closed,
        }

    def _resolve_live_session(self, anchor_shop_id: int) -> int:
        """Find the session that actually owns a running shared browser.

        The queue is anchored on the shop the user opened the browser from, but
        ``switch_shared_identity_shop`` routes commands to whichever session owns
        the matching shared profile — which can be a *different* shop id when the
        account was opened from another row.  Polling the anchor id directly then
        reads an empty state and wrongly reports "browser closed", failing the
        whole batch while the browser is fine.

        Selection mirrors the keeper's own routing rule: match the anchor shop's
        shared profile first, so two different accounts with browsers open at the
        same time never get cross-wired.
        """
        keeper = keeper_module.keeper
        direct = keeper.identity_browser_status(anchor_shop_id)
        if direct.get("running"):
            return anchor_shop_id

        # 用锚定店铺的登录邮箱算出目标 profile，与 keeper 的路由判据保持一致
        try:
            from .keeper import get_shared_profile_dir

            with session_scope() as session:
                anchor = session.get(OzonSellerShop, int(anchor_shop_id))
                wanted = (
                    get_shared_profile_dir(anchor.login_email or "") if anchor else ""
                )
        except Exception:  # noqa: BLE001 - 查库失败时退化为「任意运行中的共享会话」
            wanted = ""

        try:
            candidates = [
                (int(shop_id), state)
                for shop_id, state in list(keeper._identity_sessions.items())
                if state.get("running") and state.get("shared")
            ]
        except Exception:  # noqa: BLE001
            return anchor_shop_id

        if wanted:
            for shop_id, state in candidates:
                if str(state.get("shared_profile_dir") or "") == wanted:
                    return shop_id
        # 没有 profile 线索时只能取任意一个运行中的共享会话
        return candidates[0][0] if candidates else anchor_shop_id

    def _switch_one(
        self, anchor_shop_id: int, shop_id: int, client_id: str, sync_cookies: bool
    ) -> dict[str, Any]:
        """对单家店铺执行切店并等待校验结果。"""
        keeper = keeper_module.keeper
        try:
            keeper.switch_shared_identity_shop(anchor_shop_id, shop_id)
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}

        session_id = self._resolve_live_session(anchor_shop_id)
        deadline = time.monotonic() + SHOP_SWITCH_TIMEOUT_SEC
        while time.monotonic() < deadline:
            with self._lock:
                stopped = bool(self._state.get("stopped"))
            if stopped:
                return {"ok": False, "message": "用户已停止队列"}
            status = keeper.identity_browser_status(session_id)
            verified = str(status.get("verifiedClientId") or "")
            if verified == str(client_id):
                synced = False
                if sync_cookies:
                    synced = keeper.sync_shared_identity_cookies(session_id)
                return {
                    "ok": True,
                    "message": (
                        f"已切换并校验通过（卖家接口 {status.get('sellerApiStatus')}）"
                        + ("，Cookie 已回写" if synced else "")
                    ),
                    "sellerApiStatus": status.get("sellerApiStatus"),
                    "cookieSynced": synced,
                }
            error = str(status.get("switchError") or "")
            if error and str(status.get("currentClientId") or "") == str(client_id):
                return {"ok": False, "message": error}
            if not status.get("running"):
                # 会话可能在本店处理期间被换掉，重新解析一次再判定
                session_id = self._resolve_live_session(anchor_shop_id)
                if not keeper.identity_browser_status(session_id).get("running"):
                    return {"ok": False, "message": "共享浏览器已关闭，无法继续切店"}
            time.sleep(1.0)
        return {"ok": False, "message": f"等待店铺 {client_id} 校验超时"}


switch_queue = SharedSwitchQueue()
