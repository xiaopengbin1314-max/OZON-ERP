"""Ozon 卖家后台 Cookie 自动保活引擎 (OzonShopSessionKeeper)

基于微软开源 Playwright Chromium 原生独立目录隔离机制：
1. 彻底拒绝收费指纹浏览器（HubStudio/AdsPower 等），单店专属沙箱目录物理级隔离；
2. 严格在会话“存活”期间（第 70-80 分钟）主动刷新置换 Token，杜绝 120 分钟硬过期；
3. 保活时异步唤醒独立沙箱 ~8 秒，获取 5 域全量 Cookie 与 StorageState 后立刻关闭释放内存，平时内存占用为 0；
4. 提供 Token 租借中心 (lease) 与故障熔断上报 (report_fail)。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import DATA_DIR
from ...core.database import session_scope
from . import browser_engine
from .models import OzonSellerShop, Store

logger = logging.getLogger("erp.store.keeper")

OZON_PROFILES_DIR = Path(os.getenv("OZON_PROFILES_DIR", DATA_DIR / "ozon_profiles"))
OZON_PROFILES_DIR.mkdir(parents=True, exist_ok=True)

_LEASE_LOCK = threading.Lock()
_LAST_LEASE_INDEX = 0


def get_default_profile_dir(client_id: str) -> str:
    """获取店铺专属持久化沙箱目录绝对路径。"""
    clean_id = str(client_id).strip()
    shop_dir = OZON_PROFILES_DIR / f"shop_{clean_id}"
    shop_dir.mkdir(parents=True, exist_ok=True)
    return str(shop_dir.resolve())


# Ozon access token 的保活节律：超过该时长未保活即视为硬过期。
# 与 next_renew_at（保活后 +75 分钟）区分开：75 分钟是「该续约了」，
# 120 分钟是「已经失效了，别再用」。
_TOKEN_HARD_TTL_SEC = 7200


def token_age_seconds(shop: Any, now: datetime | None = None) -> float:
    """距离上次成功保活过去了多少秒；从未保活时返回 ``inf``。

    返回 ``inf`` 而不是 0：从未保活的 CK 没有任何证据表明可用，
    在健康池里必须按「已过期」对待，否则会被当成年新鲜出炉的 token 租出去。
    """
    last = getattr(shop, "last_keepalive_at", None)
    if not last:
        return float("inf")
    reference = now or datetime.now()
    return max(0.0, (reference - last).total_seconds())


def _token_age_seconds(shop: Any) -> float:
    """兼容旧名字（内部使用）。"""
    return token_age_seconds(shop)


# 保活失败后的重试节奏：连续失败越多，冷却越久，直至进入长冷却。
# 依据：绝大多数连续失败源于「该店铺需要人工重新登录」，而不是瞬时网络抖动；
# 对这种店铺每分钟重试一次毫无意义（实测已有店铺累计失败约 2000 次）。
_RENEWAL_BACKOFF_STEPS_SEC = (60, 300, 900, 3600)
_RENEWAL_BACKOFF_MAX_SEC = 6 * 3600


def _renewal_backoff_seconds(consecutive_fails: int) -> int:
    """按连续失败次数给出下次重试的冷却秒数（指数式递增，封顶 6 小时）。"""
    try:
        fails = int(consecutive_fails or 0)
    except (TypeError, ValueError):
        fails = 0
    if fails <= 0:
        return _RENEWAL_BACKOFF_STEPS_SEC[0]
    index = min(fails - 1, len(_RENEWAL_BACKOFF_STEPS_SEC) - 1)
    seconds = _RENEWAL_BACKOFF_STEPS_SEC[index]
    if fails > len(_RENEWAL_BACKOFF_STEPS_SEC):
        seconds = _RENEWAL_BACKOFF_MAX_SEC
    return seconds


def renewal_backoff_seconds(consecutive_fails: int) -> int:
    """公开别名（供测试与外部调用）。"""
    return _renewal_backoff_seconds(consecutive_fails)


def get_shared_profile_dir(login_email: str = "") -> str:
    """Return one stable browser profile for an Ozon login account.

    Ozon companies under one login must share the browser's cookies and SSO
    state.  The email is only used as a local, non-reversible directory key;
    the actual login state remains in the browser profile.
    """
    identity = str(login_email or "default").strip().lower() or "default"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    profile = OZON_PROFILES_DIR / f"shared_{digest}"
    profile.mkdir(parents=True, exist_ok=True)
    return str(profile.resolve())


def _cookie_matches_shop(cookie_header: str, client_id: Any) -> bool:
    """判断 Cookie 是否确实属于该 Client ID 的店铺。

    共享账号下所有店铺共用一个浏览器，切店未生效时写回的 CK 会带着上一家
    公司的 ``sc_company_id``。租借/保活前用它把这类脏记录挡在健康池之外。

    关于「取不到 ``sc_company_id`` 怎么办」：这里与写入侧
    ``_sync_identity_cookies`` 保持一致，**按不可信处理**（返回 False）。
    写入侧早就规定「缺少任一侧标识时无法证明归属，不覆盖已有 CK」，读取侧
    原先却按放行处理 —— 同一份数据，写的时候不信、读的时候信，这个不对称
    本身就是缺陷：只要有一条无归属的 CK 进到库里，它就能进入健康池被租借，
    而共享账号下这正是「串号」的入口。

    历史数据里确实存在缺该字段的 CK（早期抓取路径未落该 Cookie）。这类记录
    在修复后会被判为不可用，这是**有意的**：无法证明归属就不该被租出去。
    它们会显示为需保活，由保活流程重新抓取一份带归属的 CK 后自动恢复。
    """
    expected = str(client_id or "").strip()
    if not expected or not cookie_header:
        return False
    company_id = ""
    for part in cookie_header.split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name.strip() == "sc_company_id":
            company_id = value.strip()
            break
    if not company_id:
        return False
    return company_id == expected


def cookie_header_to_playwright_cookies(cookie_header: str, client_id: str) -> list[dict[str, Any]]:
    """Convert a pasted seller Cookie header to Playwright cookie records."""
    cookies: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        name, separator, value = part.strip().partition("=")
        if not separator or not name:
            continue
        cookies.append({
            "name": name,
            "value": value,
            "domain": ".ozon.ru",
            "path": "/",
            "secure": True,
            "httpOnly": name.startswith("__Secure-") or name.startswith("__Host-"),
            "sameSite": "Lax",
        })
    if not any(cookie["name"] == "__Secure-access-token" for cookie in cookies):
        raise ValueError(f"店铺 {client_id} 的 Cookie 缺少 __Secure-access-token，无法初始化卖家登录态")
    company_id = next((c["value"] for c in cookies if c["name"] == "sc_company_id"), None)
    if company_id and company_id != str(client_id):
        raise ValueError(f"Cookie 的 sc_company_id ({company_id}) 与店铺 Client ID ({client_id}) 不一致")
    return cookies


class OzonShopSessionKeeper:
    """Ozon 卖家后台会话集中保活与 Token 分发总控。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._sync_lock = threading.RLock()
        self._identity_lock = threading.RLock()
        self._identity_sessions: dict[int, dict[str, Any]] = {}
        # 身份浏览器命令队列：API 线程写入，浏览器线程轮询执行（点击登录/填邮箱/填码）
        self._identity_commands: dict[int, list[dict[str, Any]]] = {}
        self._last_finalize_ok = False

    def identity_browser_status(self, shop_id: int) -> dict[str, Any]:
        with self._identity_lock:
            state = self._identity_sessions.get(shop_id, {})
            return {
                "running": bool(state.get("running")),
                "verified": bool(state.get("verified")),
                "sellerApiStatus": state.get("seller_api_status"),
                "sellerVariants": state.get("seller_variants"),
                "sellerTotal": state.get("seller_total"),
                "message": state.get("message") or "",
                "startedAt": state.get("started_at") or "",
                "lastCheckedAt": state.get("last_checked_at") or "",
                "needLogin": bool(state.get("need_login")),
                "loginEmail": state.get("login_email") or "",
                "currentUrl": state.get("current_url") or "",
                "pageText": state.get("page_text") or "",
                "pageButtons": state.get("page_buttons") or [],
                "lastAction": state.get("last_action") or "",
                "shared": bool(state.get("shared")),
                "anchorShopId": state.get("anchor_shop_id") or shop_id,
                "currentShopId": state.get("active_shop_id") or shop_id,
                "currentClientId": state.get("active_client_id") or "",
                # Company ID Ozon actually served for the live page.  This is the
                # only trustworthy proof that a switch took effect: the URL query
                # string is caller-supplied and proves nothing on its own.
                "verifiedClientId": state.get("verified_client_id") or "",
                "switchError": state.get("switch_error") or "",
                # CK 写回结果：卖家接口 200 只代表会话在线，不代表 CK 落库成功。
                # 「skipped」时 cookieWriteReason 会说明被守卫拒绝的具体原因。
                "cookieWrite": state.get("cookie_write") or "",
                "cookieWriteReason": state.get("cookie_write_reason") or "",
            }

    def _screenshot_path(self, shop_id: int) -> str:
        from ...core.config import DATA_DIR

        shot_dir = Path(DATA_DIR) / "identity_shots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        return str(shot_dir / f"shop_{shop_id}.png")

    def _queue_identity_command(self, shop_id: int, command: dict[str, Any]) -> dict[str, Any]:
        with self._identity_lock:
            state = self._identity_sessions.get(shop_id)
            if not state or not state.get("running"):
                raise ValueError("身份浏览器未打开，请先点击「打开固定身份浏览器」")
            self._identity_commands.setdefault(shop_id, []).append(command)
        return {"ok": True, **command}

    def open_identity_browser(self, shop_id: int) -> dict[str, Any]:
        """Open this shop's persistent profile visibly and verify seller API in that context."""
        with session_scope() as session:
            row = session.get(OzonSellerShop, shop_id)
            if row is None:
                raise ValueError(f"保活店铺不存在: ID {shop_id}")
            shop = {
                "id": row.id,
                "shop_name": row.shop_name,
                "client_id": row.client_id,
                "profile_dir": row.profile_dir or get_default_profile_dir(row.client_id),
                "proxy_url": row.proxy_url,
                "cookie_header": row.cookie_header or "",
                "login_email": row.login_email or "",
            }
        with self._identity_lock:
            current = self._identity_sessions.get(shop_id)
            if current and current.get("running"):
                return {"ok": True, "alreadyRunning": True, **self.identity_browser_status(shop_id)}
            self._identity_sessions[shop_id] = {
                "running": True,
                "verified": False,
                "seller_api_status": None,
                "need_login": False,
                "login_email": shop.get("login_email") or "",
                "message": "正在启动店铺专属身份浏览器",
                "started_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._identity_commands.pop(shop_id, None)
        thread = threading.Thread(
            target=self._run_identity_browser,
            args=(shop,),
            name=f"ozon-identity-{shop_id}",
            daemon=True,
        )
        with self._identity_lock:
            self._identity_sessions[shop_id]["thread"] = thread
        thread.start()
        return {"ok": True, "clientId": shop["client_id"], "profileDir": shop["profile_dir"],
                "message": "已打开该店固定身份浏览器；直接进商品页，掉线才需登录。"}

    def request_identity_login(self, shop_id: int, email: str = "") -> dict[str, Any]:
        """点「点击登录」：在已打开的身份浏览器里点击登录入口。

        email 可为空：为空时只点登录入口并读取页面上已记住的邮箱；有邮箱时
        自动填入并提交（触发发码）。email 由 router 从已解析的店铺行传入，
        避免 keeper 再开一个独立会话去读库。
        """
        value = str(email or "").strip()
        with self._identity_lock:
            if shop_id in self._identity_sessions and value:
                self._identity_sessions[shop_id]["login_email"] = value
        return self._queue_identity_command(shop_id, {"action": "click_login", "email": value})

    def open_shared_identity_browser(
        self, anchor_shop_id: int, session: Session | None = None
    ) -> dict[str, Any]:
        """Open one persistent browser session shared by an Ozon login account.

        The anchor shop supplies the initial URL and optional saved login state.
        Subsequent shops are selected through ``switch_shared_identity_shop``;
        no second browser/profile is created.
        """
        with session_scope() if session is None else _NullContext(session) as db:
            row = db.get(OzonSellerShop, anchor_shop_id)
            if row is None:
                raise ValueError(f"保活店铺不存在: ID {anchor_shop_id}")
            shop = {
                "id": row.id,
                "shop_name": row.shop_name,
                "client_id": row.client_id,
                "profile_dir": get_shared_profile_dir(row.login_email or ""),
                "proxy_url": row.proxy_url,
                "cookie_header": row.cookie_header or "",
                "login_email": row.login_email or "",
            }
        with self._identity_lock:
            for active_id, active in self._identity_sessions.items():
                if (
                    active.get("running")
                    and active.get("shared")
                    and active.get("shared_profile_dir") == shop["profile_dir"]
                ):
                    return {
                        "ok": True,
                        "alreadyRunning": True,
                        "shared": True,
                        "anchorShopId": active_id,
                        "profileDir": shop["profile_dir"],
                        **self.identity_browser_status(active_id),
                    }
            current = self._identity_sessions.get(anchor_shop_id)
            if current and current.get("running"):
                return {"ok": True, "alreadyRunning": True, **self.identity_browser_status(anchor_shop_id)}
            self._identity_sessions[anchor_shop_id] = {
                "running": True,
                "verified": False,
                "seller_api_status": None,
                "need_login": False,
                "login_email": shop["login_email"],
                "message": "正在启动共享账号浏览器",
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "shared": True,
                "anchor_shop_id": anchor_shop_id,
                "shared_profile_dir": shop["profile_dir"],
                "active_shop_id": anchor_shop_id,
                "active_client_id": str(shop["client_id"]),
            }
            self._identity_commands.pop(anchor_shop_id, None)
        thread = threading.Thread(
            target=self._run_identity_browser,
            args=(shop,),
            name=f"ozon-shared-identity-{anchor_shop_id}",
            daemon=True,
        )
        with self._identity_lock:
            self._identity_sessions[anchor_shop_id]["thread"] = thread
        thread.start()
        return {
            "ok": True,
            "shared": True,
            "anchorShopId": anchor_shop_id,
            "clientId": shop["client_id"],
            "profileDir": shop["profile_dir"],
            "message": "已打开共享账号浏览器；登录一次后可逐店切换。",
        }

    def switch_shared_identity_shop(
        self,
        anchor_shop_id: int,
        target_shop_id: int,
        session: Session | None = None,
    ) -> dict[str, Any]:
        """Queue a company switch in an already-running shared browser."""
        with session_scope() if session is None else _NullContext(session) as db:
            anchor = db.get(OzonSellerShop, anchor_shop_id)
            target = db.get(OzonSellerShop, target_shop_id)
            if anchor is None or target is None:
                raise ValueError("共享浏览器的锚定店铺或目标店铺不存在")
            if not str(target.client_id).strip():
                raise ValueError("目标店铺缺少 Client ID")
        session_id = anchor_shop_id
        with self._identity_lock:
            current = self._identity_sessions.get(anchor_shop_id)
            if not (current and current.get("running") and current.get("shared")):
                account_profile = get_shared_profile_dir(anchor.login_email or "")
                for active_id, active in self._identity_sessions.items():
                    if (
                        active.get("running")
                        and active.get("shared")
                        and active.get("shared_profile_dir") == account_profile
                    ):
                        session_id = active_id
                        break
        return self._queue_identity_command(session_id, {
            "action": "switch_shop",
            "targetShopId": int(target_shop_id),
            "clientId": str(target.client_id),
            "shopName": target.shop_name,
            "anchorShopId": session_id,
        })

    def submit_identity_code(self, shop_id: int, code: str) -> dict[str, Any]:
        """把验证码填进已打开的身份浏览器登录页。

        提交后进入自动收尾：登录成功 → 刷新会话 → 抓取最新 CK 回传 → 关闭浏览器。
        """
        value = str(code or "").strip()
        if not value:
            raise ValueError("验证码不能为空")
        # 注意：这里不能预设 auto_close，否则主循环会在执行 submit_code 之前就关闭浏览器。
        # 关闭动作由 _finalize_login 在“填码 + 刷新会话 + 抓 CK”全部完成后触发。
        return self._queue_identity_command(shop_id, {"action": "submit_code", "code": value})

    def screenshot_identity_browser(self, shop_id: int) -> dict[str, Any]:
        """给当前身份浏览器页面截图（排查登录步骤用）。"""
        self._queue_identity_command(shop_id, {"action": "screenshot"})
        # 交由浏览器线程执行；路径可预测，调用方稍后读取
        return {"ok": True, "path": self._screenshot_path(shop_id)}

    def reopen_products_page(self, shop_id: int, client_id: str) -> dict[str, Any]:
        """让身份浏览器重新导航到商品页，验证登录后会话是否已生效。"""
        return self._queue_identity_command(shop_id, {"action": "goto_products", "clientId": client_id})

    # -- 登录页交互（在浏览器线程内执行）--------------------------------

    def _identity_target_url(self, client_id: str) -> str:
        """直接打开商品页：在会话在线时不触发登录跳转，掉线才会跳 signin。"""
        return f"https://seller.ozon.ru/app/products?company_id={client_id}"

    def _dump_switch_mechanism(self, page: Any) -> dict[str, Any]:
        """Capture evidence about how Ozon exposes company switching.

        The handoff doc lists "real switch DOM/API not confirmed" as an open item
        and there is no authoritative spec available offline.  Rather than guess
        at selectors, this probes the live page for the two things that matter:

        1. which companies the account actually has (so we can validate the
           target Client ID is reachable at all), and
        2. how the UI performs the switch (candidate endpoints + switcher DOM),

        and stores the raw result for a human to read after a live run.
        """
        evidence: dict[str, Any] = {}
        try:
            evidence["url"] = str(getattr(page, "url", "") or "")
        except Exception:
            evidence["url"] = ""

        # 1) Company list: the authoritative set of companies behind this login.
        for endpoint in ("/api/v1/companies", "/api/v1/company/list", "/api/v1/companies/list"):
            try:
                result = page.evaluate(
                    """async (path) => {
                      try {
                        const r = await fetch(path, {credentials:'include',
                          headers:{'x-o3-language':'zh-Hans'}});
                        let body = null;
                        try { body = await r.json(); } catch(e) { body = null; }
                        return {status:r.status, body:body};
                      } catch(e) { return {status:0, error:String(e)}; }
                    }""",
                    endpoint,
                )
                evidence.setdefault("companyEndpoints", {})[endpoint] = result
            except Exception as exc:  # noqa: BLE001
                evidence.setdefault("companyEndpoints", {})[endpoint] = {
                    "status": 0, "error": f"{type(exc).__name__}"
                }

        # 2) Switcher DOM + in-page company state.
        try:
            evidence["dom"] = page.evaluate("""() => {
              const pick = (el) => ({
                tag: el.tagName,
                text: (el.innerText || el.textContent || '').trim().slice(0, 60),
                cls: (el.className || '').toString().slice(0, 80),
                testid: el.getAttribute('data-testid') || '',
                aria: el.getAttribute('aria-label') || '',
              });
              const switchers = Array.from(document.querySelectorAll(
                '[data-testid*="compan" i],[data-testid*="switch" i],' +
                '[class*="compan" i],[class*="switch" i],[aria-label*="compan" i]'
              )).slice(0, 15).map(pick);
              const buttons = Array.from(document.querySelectorAll('button'))
                .slice(0, 40).map(pick);
              // 公司切换器的可点击元素：真实切店需要点它，光有 API 校验不够。
              // 这里额外记录候选的可点击节点与其稳定定位特征，供后续编写
              // 「按真实控件切换」的逻辑使用。
              const clickables = Array.from(document.querySelectorAll(
                '[data-testid],[role="button"],button,a[href*="compan" i]'
              )).filter(el => {
                const t = ((el.innerText || el.textContent || '') + ' ' +
                           (el.getAttribute('aria-label') || '') + ' ' +
                           (el.getAttribute('data-testid') || '')).toLowerCase();
                return /compan|公司|магазин|shop|сменить|switch|切换/.test(t);
              }).slice(0, 20).map(el => ({
                ...pick(el),
                clickable: typeof el.click === 'function',
                href: el.getAttribute && (el.getAttribute('href') || ''),
              }));
              return {
                title: document.title,
                switchers: switchers,
                clickableSwitchCandidates: clickables,
                buttonSample: buttons,
                cookieCompanyId: (document.cookie.match(/sc_company_id=([^;]+)/) || [])[1] || '',
                localStorageCompany: Object.keys(localStorage)
                  .filter(k => /compan/i.test(k)).slice(0, 10)
                  .map(k => [k, String(localStorage.getItem(k)).slice(0, 120)]),
              };
            }""")
        except Exception as exc:  # noqa: BLE001
            evidence["dom"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}

        # 3) 记录「切店时页面到底发了哪些请求」。
        #
        # 这是本轮最需要补齐的证据：现有实现靠「切完再调 /api/v1/search 比对
        # company_id」来判定成功，但没人知道 Ozon 官方 UI 切店究竟调了哪个
        # 接口。与其猜，不如在样本页面上挂一个短时监听器，把切换期间真正发生
        # 的 XHR/fetch 记录下来，交给开发据此把切店从「改 URL」升级为
        # 「复刻官方切换动作」。
        try:
            evidence["networkDuringSwitch"] = page.evaluate("""async () => {
              const hits = [];
              const ofetch = window.fetch;
              const oopen = window.XMLHttpRequest && window.XMLHttpRequest.prototype.open;
              window.fetch = function(...args) {
                try {
                  const url = String(args[0] && args[0].url ? args[0].url : args[0]);
                  if (/compan|switch|context|tenant/i.test(url)) {
                    hits.push({kind:'fetch', url: url.slice(0, 200)});
                  }
                } catch(e) {}
                return ofetch.apply(this, args);
              };
              if (oopen) {
                window.XMLHttpRequest.prototype.open = function(method, url, ...rest) {
                  try {
                    const u = String(url);
                    if (/compan|switch|context|tenant/i.test(u)) {
                      hits.push({kind:'xhr', method: String(method), url: u.slice(0, 200)});
                    }
                  } catch(e) {}
                  return oopen.call(this, method, url, ...rest);
                };
              }
              // 观察 5 秒，给用户/自动化留出触发切换的时间
              await new Promise(resolve => setTimeout(resolve, 5000));
              window.fetch = ofetch;
              if (oopen) { window.XMLHttpRequest.prototype.open = oopen; }
              return {observedMs: 5000, hits: hits.slice(0, 40)};
            }""")
        except Exception as exc:  # noqa: BLE001
            evidence["networkDuringSwitch"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}

        return evidence

    def _probe_seller_api(self, page: Any, client_id: str) -> dict[str, Any]:
        """Call the seller search API in-page and report what Ozon actually served.

        Returns ``status`` (HTTP code), ``variants``/``total`` (payload shape) and
        ``companyId`` (the company Ozon bound the response to).  A 200 whose
        ``companyId`` differs from the requested Client ID means the switch did
        not take effect, so callers must compare it instead of trusting the URL.
        """
        try:
            result = page.evaluate("""async (cid) => {
              try {
                const r = await fetch('/api/v1/search', {
                  method:'POST', credentials:'include',
                  headers:{'Content-Type':'application/json',
                           'x-o3-language':'zh-Hans',
                           'x-o3-company-id':cid},
                  body:JSON.stringify({company_id:cid,need_total:true,
                    filter:{children_nodes:{children_nodes:[
                      {input_leaf:{sku:{values:['161330324']}}}]}},
                    pagination:{limit:'1'},is_copy_allowed:false})
                });
                let payload = null;
                try { payload = await r.clone().json(); } catch(e) {}
                // Prefer the echoed company_id; fall back to the response header.
                const echoed = payload?.company_id ?? payload?.companyId ?? null;
                const header = r.headers?.get ? (r.headers.get('x-o3-company-id') || '') : '';
                return {status:r.status,
                        variants:Array.isArray(payload?.variants) ? payload.variants.length : 0,
                        total:payload?.total ?? payload?.total_count ?? null,
                        companyId: echoed !== null ? String(echoed) : String(header || '')};
              } catch(e) { return {status:0,error:String(e)}; }
            }""", str(client_id))
        except Exception as exc:  # noqa: BLE001
            return {"status": 0, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        return result if isinstance(result, dict) else {"status": 0, "error": "invalid probe result"}

    def _perform_shop_switch(
        self, page: Any, session_id: int, target_shop_id: int, target_client_id: str
    ) -> str:
        """Navigate to the target company and verify Ozon actually served it.

        The previous implementation only issued ``page.goto(...?company_id=X)``
        and immediately recorded the switch as done.  A screenshot from the real
        run (``backend/data/identity_shots/shop_23.png``) showed the browser
        sitting on the OzonID login page instead, i.e. the URL was accepted as
        proof while the session was not actually on that company.  A switch is
        now only reported as successful when the seller API answers 200 *and*
        confirms the same company.

        ``session_id`` is the anchor session owning the browser; a switch can be
        requested from a shop that is not the anchor, so the target shop ID is
        not a reliable session key.

        Returns a human-readable note; the authoritative outcome is written to
        the session state (``verified`` / ``verified_client_id`` / ``switch_error``).
        """
        def _mark(**changes: Any) -> None:
            with self._identity_lock:
                state = self._identity_sessions.get(session_id)
                if state is not None:
                    state.update(changes)

        try:
            page.goto(
                self._identity_target_url(target_client_id),
                wait_until="commit", timeout=45000,
            )
        except Exception as exc:  # noqa: BLE001
            _mark(
                active_shop_id=int(target_shop_id),
                active_client_id=str(target_client_id),
                verified=False,
                verified_client_id="",
                switch_error=f"导航失败：{type(exc).__name__}: {str(exc)[:140]}",
            )
            return f"切店导航失败：{type(exc).__name__}"

        # Ozon hydrates the company context client-side; poll instead of guessing.
        deadline = time.monotonic() + 30
        last: dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                url = (page.url or "").lower()
            except Exception:
                break
            if any(token in url for token in ("signin", "login", "ozonid")):
                _mark(
                    active_shop_id=int(target_shop_id),
                    active_client_id=str(target_client_id),
                    verified=False,
                    verified_client_id="",
                    switch_error="被重定向到登录页，共享会话已失效",
                    need_login=True,
                )
                return f"切店失败：会话失效（{target_client_id} 需要重新登录）"

            last = self._probe_seller_api(page, target_client_id)
            status = int(last.get("status") or 0)
            served = str(last.get("companyId") or "").strip()
            if status == 200 and served and served == str(target_client_id).strip():
                _mark(
                    active_shop_id=int(target_shop_id),
                    active_client_id=str(target_client_id),
                    verified=True,
                    verified_client_id=str(target_client_id),
                    need_login=False,
                    switch_error="",
                    seller_api_status=200,
                    last_checked_at=datetime.now().isoformat(timespec="seconds"),
                )
                return f"已切换并校验店铺：{target_client_id}（卖家接口 200）"
            if status in (401, 403):
                _mark(
                    active_shop_id=int(target_shop_id),
                    active_client_id=str(target_client_id),
                    verified=False,
                    verified_client_id="",
                    switch_error=f"卖家接口返回 HTTP {status}，会话或店铺身份不匹配",
                    need_login=True,
                )
                return f"切店失败：卖家接口 HTTP {status}"
            page.wait_for_timeout(1000)

        status = int(last.get("status") or 0)
        served = str(last.get("companyId") or "").strip()
        if status == 200 and served and served != str(target_client_id).strip():
            detail = f"卖家接口返回的 company_id 是 {served}，与目标 {target_client_id} 不一致"
        elif status == 200 and not served:
            # HTTP 200 但响应里既没有回显 company_id 也没有 x-o3-company-id 头，
            # 说明 Ozon 没有确认这次身份绑定。这种情况**不能**当作切换成功——
            # 之前正是把「200 但无 companyId」判为成功，才出现「URL 变更即
            # 视为切店完成」的谎报。宁可报未确认，也不给假阳性。
            detail = (
                f"卖家接口返回 200，但响应未包含 company_id，无法确认已绑定到 "
                f"{target_client_id}（可能仍在原公司上下文）"
            )
        elif status == 0:
            detail = f"未能在 30 秒内完成校验：{str(last.get('error') or '接口无响应')[:120]}"
        else:
            detail = f"未能在 30 秒内完成校验（最后 HTTP {status}，company_id={served or '未知'}）"
        _mark(
            active_shop_id=int(target_shop_id),
            active_client_id=str(target_client_id),
            verified=False,
            verified_client_id="",
            switch_error=detail,
        )
        return f"切店未确认：{detail}"

    def _read_login_email(self, page: Any) -> str:
        """读取登录页上已记住/预填的邮箱（Ozon 登录页常带上次登录邮箱）。"""
        selectors = [
            'input[type="email"]',
            'input[name="email"]',
            'input[name="login"]',
            'input[autocomplete="email"]',
        ]
        for selector in selectors:
            try:
                locator = page.locator(selector)
                if locator.count() > 0:
                    value = locator.first.input_value(timeout=2000)
                    if value and "@" in value:
                        return value.strip()
            except Exception:
                continue
        return ""

    def _click_login_entry(self, page: Any) -> str:
        """点击登录入口；精确匹配，避免把「使用邮箱登录/无法登录」当成「登录」。"""
        # 精确按钮名；顺序即优先级
        exact_labels = ["Войти", "登录", "Log in", "Sign in", "Вход", "Continue", "Продолжить"]
        for label in exact_labels:
            try:
                locator = page.get_by_role("button", name=label, exact=True)
                if locator.count() > 0:
                    locator.first.click(timeout=4000)
                    return f"clicked-button-exact:{label}"
            except Exception:
                continue
        for label in exact_labels:
            try:
                locator = page.get_by_text(label, exact=True)
                if locator.count() > 0:
                    locator.first.click(timeout=4000)
                    return f"clicked-text-exact:{label}"
            except Exception:
                continue
        return "login-entry-not-found"

    def _click_text_exact(self, page: Any, texts: list[str]) -> str:
        """在页面里按“精确文本”点击按钮/链接，返回点中的文本或空串。

        用 DOM 精确匹配，避免 `get_by_role(name=..., exact=False)` 把
        「使用邮箱登录」「无法登录」一并命中「登录」。
        """
        try:
            return page.evaluate(
                """(wanted) => {
                  const els = Array.from(document.querySelectorAll(
                    'button, a, [role=button], [role=link], div[role=button], span[role=button]'
                  ));
                  for (const w of wanted) {
                    const hit = els.find(e => ((e.innerText || e.textContent || '').trim()) === w);
                    if (hit) { hit.click(); return w; }
                  }
                  return '';
                }""",
                texts,
            ) or ""
        except Exception:
            return ""

    def _drive_login_to_email(self, page: Any, email: str = "") -> str:
        """按当前页面状态分步推进登录：进登录 → 切邮箱 → 填邮箱 → 提交（触发发码）。

        用 DOM 级精确点击 + 短轮询，尽量快。
        """
        steps: list[str] = []
        resolved_email = email

        for _ in range(12):
            try:
                url = (page.url or "").lower()
            except Exception:
                break
            if url.startswith("about:") or url == "":
                page.wait_for_timeout(400)
                continue

            # 已回到后台页 => 登录完成
            if "seller.ozon.ru" in url and "signin" not in url and "ozonid" not in url and "login" not in url:
                steps.append("已进入后台")
                break

            # 邮箱输入框出现 => 填邮箱 + 提交（触发发码）
            email_input = self._find_email_input(page)
            if email_input is not None:
                if not resolved_email:
                    try:
                        value = email_input.input_value(timeout=1200)
                        if value and "@" in value:
                            resolved_email = value.strip()
                    except Exception:
                        pass
                if not resolved_email:
                    steps.append("到邮箱步骤但无邮箱")
                    break
                try:
                    email_input.click(timeout=2500)
                    try:
                        email_input.fill(resolved_email, timeout=2500)
                    except Exception:
                        email_input.type(resolved_email, timeout=2500)
                    steps.append(f"填邮箱:{resolved_email}")
                except Exception as exc:
                    steps.append(f"填邮箱失败:{type(exc).__name__}")
                    break
                steps.append("提交:" + self._submit_login_email(page))
                break

            # 1) 优先点「使用邮箱登录」（OzonID 电话页的中间按钮），DOM 精确点击
            switched = self._click_text_exact(
                page, ["使用邮箱登录", "邮箱登录", "使用邮箱", "通过邮箱登录",
                       "Войти по почте", "Почта", "Log in with email"]
            )
            if switched:
                steps.append(f"点使用邮箱登录:{switched}")
                page.wait_for_timeout(600)
                continue

            # 2) 点「登录 / Войти」（seller signin 落地页 / OzonID 电话登录按钮）
            clicked = self._click_text_exact(page, ["Войти", "登录", "Log in", "Sign in", "Вход"])
            if clicked:
                steps.append(f"点登录:{clicked}")
                page.wait_for_timeout(800)
                continue

            # 页面可能还在渲染，短等一下重试
            page.wait_for_timeout(400)

        return " → ".join(steps) if steps else "未能推进登录流程"

    def _has_email_login_link(self, page: Any) -> bool:
        """页面上是否存在「使用邮箱登录」入口。"""
        labels = ["使用邮箱登录", "邮箱登录", "使用邮箱", "通过邮箱登录",
                  "Log in with email", "Sign in with email", "Войти по почте", "Почта"]
        for label in labels:
            try:
                if page.get_by_text(label, exact=False).count() > 0:
                    return True
            except Exception:
                continue
        return False

    def _find_email_input(self, page: Any) -> Any:
        for selector in (
            'input[type="email"]',
            'input[name="email"]',
            'input[name="login"]',
            'input[autocomplete="email"]',
        ):
            try:
                locator = page.locator(selector)
                if locator.count() > 0:
                    return locator.first
            except Exception:
                continue
        return None

    def _has_phone_input(self, page: Any) -> bool:
        try:
            return page.locator('input[type="tel"], input[inputmode="tel"]').count() > 0
        except Exception:
            return False

    def _switch_to_email_login(self, page: Any) -> str:
        """在电话登录页点「使用邮箱登录」切换到邮箱方式。"""
        labels = [
            "使用邮箱登录", "邮箱登录", "使用邮箱", "通过邮箱登录",
            "Log in with email", "Login with email", "Sign in with email",
            "Войти по почте", "Вход по email", "По электронной почте", "Почта",
        ]
        for label in labels:
            try:
                locator = page.get_by_text(label, exact=False)
                if locator.count() > 0:
                    locator.first.click(timeout=4000)
                    return f"email-login-switched:{label}"
            except Exception:
                continue
        for label in labels:
            try:
                locator = page.get_by_role("button", name=label, exact=False)
                if locator.count() > 0:
                    locator.first.click(timeout=4000)
                    return f"email-login-switched:{label}"
            except Exception:
                continue
        return "email-login-link-not-found"

    def _fill_login_email(self, page: Any, email: str) -> str:
        """用 DOM 直接写值并触发 input 事件，绕过自定义组件 click 卡顿。"""
        try:
            filled = page.evaluate(
                """(email) => {
                  const sels = ['input[type=email]','input[name=email]','input[name=login]',
                                'input[autocomplete=email]','input[type=text]'];
                  for (const s of sels) {
                    const el = document.querySelector(s);
                    if (!el) continue;
                    el.focus();
                    el.value = email;
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new Event('change', {bubbles:true}));
                    return s;
                  }
                  return '';
                }""",
                email,
            )
            if filled:
                return f"filled:{filled}"
        except Exception:
            pass
        # 回退 Playwright fill（不先 click）
        for selector in ('input[type="email"]', 'input[name="email"]', 'input[name="login"]'):
            try:
                locator = page.locator(selector)
                if locator.count() > 0:
                    locator.first.fill(email, timeout=3000)
                    return f"filled-pw:{selector}"
            except Exception:
                continue
        return "email-input-not-found"

    def _submit_login_email(self, page: Any) -> str:
        """提交登录。必须精确匹配，绝不能点到「无法登录 / 返回主页」这类干扰按钮。"""
        deny = ("无法登录", "返回主页", "取消", "上一步", "Назад", "Отмена")
        # 1) 优先按 type=submit / 表单主按钮
        try:
            submit = page.locator('button[type="submit"], input[type="submit"]')
            if submit.count() > 0:
                submit.first.click(timeout=4000)
                return "submitted:type=submit"
        except Exception:
            pass
        # 2) 精确文本匹配
        for label in ["Войти", "登录", "Continue", "Продолжить", "Получить код", "Next", "Далее"]:
            try:
                locator = page.get_by_text(label, exact=True)
                for i in range(locator.count()):
                    node = locator.nth(i)
                    try:
                        text = (node.inner_text(timeout=1000) or "").strip()
                    except Exception:
                        text = ""
                    if text in deny:
                        continue
                    node.click(timeout=4000)
                    return f"submitted:{label}"
            except Exception:
                continue
        return "submit-button-not-found"

    def _fill_login_code(self, page: Any, code: str) -> str:
        """把验证码逐位“键盘输入”到 OTP 框。

        Ozon 的 OTP 组件在输入满位数**会自动提交**，因此不要点任何按钮，
        只需模拟真实键盘逐位敲入（触发 keydown/input），再等待自动跳转。
        """
        selectors = [
            'input[autocomplete="one-time-code"]',
            'input[name="code"]',
            'input[inputmode="numeric"]',
            'input[type="tel"]',
            'input[type="text"]',
        ]
        digit = str(code or "").strip()
        for selector in selectors:
            try:
                locator = page.locator(selector)
                count = locator.count()
                if count == 0:
                    continue
                # 多框（每位一个）时逐框输入
                if count >= len(digit) and count > 1:
                    for i, ch in enumerate(digit):
                        try:
                            locator.nth(i).click(timeout=1500)
                            page.keyboard.type(ch, delay=80)
                        except Exception:
                            continue
                    return f"code-typed-multi:{count}"
                # 单框：聚焦后逐位敲入
                field = locator.first
                field.click(timeout=2500)
                for ch in digit:
                    page.keyboard.type(ch, delay=90)
                return f"code-typed:{selector}"
            except Exception:
                continue
        return "code-input-not-found"

    def _run_identity_browser(self, shop: dict[str, Any]) -> None:
        shop_id = int(shop["id"])
        client_id = str(shop["client_id"])
        context = None
        closer = None
        try:
            profile = Path(shop["profile_dir"])
            profile.mkdir(parents=True, exist_ok=True)

            # Prefer the CaMoufox anti-detection kernel; Ozon's `__rr=1` IP/fingerprint
            # challenge blocks plain Playwright Chromium on seller.ozon.ru.
            camoufox_kwargs = browser_engine.camoufox_launch_kwargs(
                headless=False, proxy_url=shop.get("proxy_url")
            )
            if camoufox_kwargs:
                from camoufox.sync_api import Camoufox

                camoufox_kwargs["user_data_dir"] = browser_engine.camoufox_profile_dir(str(profile))
                camoufox_kwargs["persistent_context"] = True
                manager = Camoufox(**camoufox_kwargs)
                context = manager.__enter__()
                closer = lambda: manager.__exit__(None, None, None)
            else:
                from playwright.sync_api import sync_playwright

                pw = sync_playwright().start()
                kwargs: dict[str, Any] = {
                    "user_data_dir": str(profile),
                    "headless": False,
                    "locale": "zh-CN",
                    "viewport": {"width": 1365, "height": 900},
                    "args": [
                        "--disable-blink-features=AutomationControlled",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--no-sandbox",
                        "--disable-gpu",
                    ],
                    "ignore_default_args": ["--enable-automation"],
                    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
                }
                if shop.get("proxy_url"):
                    kwargs["proxy"] = {"server": shop["proxy_url"]}
                context = pw.chromium.launch_persistent_context(**kwargs)
                closer = lambda: pw.stop()

            ck = str(shop.get("cookie_header") or "").strip()
            if ck:
                with session_scope() as session:
                    row = session.get(OzonSellerShop, shop_id)
                    state_json = row.storage_state_json if row else None
                state = json.loads(state_json) if state_json else {}
                state_cookies = state.get("cookies", []) if isinstance(state, dict) else []
                if state_cookies:
                    try:
                        context.add_cookies(state_cookies)
                    except Exception:
                        pass
                else:
                    try:
                        context.add_cookies(cookie_header_to_playwright_cookies(ck, client_id))
                    except Exception:
                        pass

            pages = getattr(context, "pages", None)
            page = pages[0] if pages else context.new_page()
            target_url = self._identity_target_url(client_id)
            try:
                # 直接进商品页：在线则不跳登录；掉线才会被重定向到 signin
                page.goto(target_url, wait_until="commit", timeout=45000)
            except Exception as nav_err:
                logger.warning("[OzonKeeper] 身份浏览器首跳未完成 (窗口仍保持开启): %s", nav_err)

            with self._identity_lock:
                if shop_id in self._identity_sessions:
                    self._identity_sessions[shop_id]["message"] = (
                        "浏览器已打开并直达商品页；若掉线会自动提示登录。"
                    )

            # 保持窗口开启，直到用户手动关闭窗口
            verified = False
            while True:
                try:
                    live_pages = []
                    for candidate in list(context.pages):
                        try:
                            if not candidate.is_closed():
                                live_pages.append(candidate)
                        except Exception:
                            continue
                    if not live_pages:
                        # 用户关闭了浏览器窗口
                        break

                    with self._identity_lock:
                        auto_close = bool(
                            self._identity_sessions.get(shop_id, {}).get("auto_close")
                        )
                        active_client_id = str(
                            self._identity_sessions.get(shop_id, {}).get("active_client_id")
                            or client_id
                        )
                        active_shop_id = int(
                            self._identity_sessions.get(shop_id, {}).get("active_shop_id")
                            or shop_id
                        )
                    if auto_close:
                        # 登录收尾完成，关闭浏览器（CK 已落库）
                        break

                    active_page = live_pages[0]

                    # 1. 先执行 API 线程排队的登录命令（点击登录 / 填邮箱 / 填码）
                    self._process_identity_commands(shop_id, active_page)

                    curr_url = (active_page.url or "").lower()
                    on_login = "signin" in curr_url or "login" in curr_url or "ozonid" in curr_url

                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state is not None:
                            state["current_url"] = curr_url
                            state["need_login"] = bool(on_login)
                    # 登录页才抓页面文本/按钮，避免每轮都读 DOM 拖慢
                    if on_login:
                        try:
                            page_text = active_page.inner_text("body", timeout=2000)
                        except Exception:
                            page_text = ""
                        try:
                            buttons = active_page.eval_on_selector_all(
                                "button, a[role=button], [role=button], input[type=submit]",
                                "els => els.map(e => (e.innerText || e.value || '').trim()).filter(Boolean).slice(0, 20)",
                            )
                        except Exception:
                            buttons = []
                        with self._identity_lock:
                            state = self._identity_sessions.get(shop_id)
                            if state is not None:
                                state["page_text"] = (page_text or "")[:800]
                                state["page_buttons"] = buttons

                    if "seller.ozon.ru" in curr_url and not on_login:
                        probe = active_page.evaluate("""async (cid) => {
                          try {
                            const r = await fetch('/api/v1/search', {
                              method:'POST', credentials:'include',
                              headers:{'Content-Type':'application/json',
                                       'x-o3-language':'zh-Hans',
                                       'x-o3-company-id':cid},
                              body:JSON.stringify({company_id:cid,need_total:true,
                                filter:{children_nodes:{children_nodes:[
                                  {input_leaf:{sku:{values:['161330324']}}}]}},
                                pagination:{limit:'1'},is_copy_allowed:false})
                            });
                            let payload = null;
                            try { payload = await r.clone().json(); } catch(e) {}
                            return {status:r.status,
                                    variants:Array.isArray(payload?.variants) ? payload.variants.length : 0,
                                    total:payload?.total ?? payload?.total_count ?? null};
                          } catch(e) { return {status:0,error:String(e)}; }
                        }""", active_client_id)
                        status = int((probe or {}).get("status") or 0)
                        checked_at = datetime.now().isoformat(timespec="seconds")
                        with self._identity_lock:
                            state = self._identity_sessions.get(shop_id)
                            if state:
                                state["seller_api_status"] = status
                                state["seller_variants"] = int((probe or {}).get("variants") or 0)
                                state["seller_total"] = (probe or {}).get("total")
                                state["last_checked_at"] = checked_at
                                state["message"] = (
                                    "会话在线，已实时同步健康登录态。" if status == 200 else
                                    f"卖家接口响应 HTTP {status}；保持窗口等待就绪。"
                                )
                        if status == 200:
                            # 在线：实时抓取并写回 CK（不必等 75 分钟保活）
                            sync = self._sync_identity_cookies(active_shop_id, context)
                            with self._identity_lock:
                                state = self._identity_sessions.get(shop_id)
                                if state:
                                    state["verified"] = True
                                    # 写回被守卫拒绝时必须如实记录：接口 200 只说明
                                    # 会话在线，不代表 CK 真的落库了。
                                    state["cookie_write"] = (
                                        "written" if sync.get("written") else "skipped"
                                    )
                                    state["cookie_write_reason"] = sync.get("reason") or ""
                            verified = True
                        elif status in (401, 403) and not on_login:
                            # 暴露的接口判定掉线，提示走登录
                            with self._identity_lock:
                                state = self._identity_sessions.get(shop_id)
                                if state:
                                    state["need_login"] = True
                                    state["message"] = f"检测到会话失效 (HTTP {status})，请点击「点击登录」重新登录。"
                    elif on_login:
                        with self._identity_lock:
                            state = self._identity_sessions.get(shop_id)
                            if state and not state.get("need_login"):
                                state["need_login"] = True
                            if state and not state.get("message"):
                                state["message"] = "当前处于登录页，请点击「点击登录」自动填入邮箱并接码。"
                    elif "__rr=" in curr_url or "challenge" in curr_url:
                        with self._identity_lock:
                            state = self._identity_sessions.get(shop_id)
                            if state:
                                state["message"] = "当前处于安全验证/挑战页面，请在窗口中完成滑块验证。"

                    active_page.wait_for_timeout(1500)
                except Exception as exc:
                    if "target closed" in str(exc).lower() or "context closed" in str(exc).lower():
                        break
                    time.sleep(1)
        except Exception as exc:
            with self._identity_lock:
                state = self._identity_sessions.get(shop_id)
                if state:
                    state["message"] = f"身份浏览器异常：{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            if closer:
                try:
                    closer()
                except Exception:
                    pass
            elif context:
                try:
                    context.close()
                except Exception:
                    pass
            with self._identity_lock:
                state = self._identity_sessions.get(shop_id)
                if state:
                    state["running"] = False
            with self._identity_lock:
                self._identity_commands.pop(shop_id, None)

    def _process_identity_commands(self, shop_id: int, page: Any) -> None:
        """执行 API 线程排队的登录命令（点击登录 / 填邮箱 / 填码）。"""
        with self._identity_lock:
            pending = self._identity_commands.get(shop_id)
            if pending:
                self._identity_commands[shop_id] = []
        for command in pending or []:
            action = command.get("action")
            try:
                if action == "click_login":
                    email = str(command.get("email") or "").strip()
                    note = self._drive_login_to_email(page, email)
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state:
                            state["last_action"] = note
                            if email:
                                state["login_email"] = email
                elif action == "submit_code":
                    filled = self._fill_login_code(page, str(command.get("code") or ""))
                    if filled.startswith("code-typed"):
                        # OTP 组件满位自动提交，不做任何点击，直接进入收尾
                        note = f"已逐位输入验证码（自动提交）：{filled}。"
                        self._finalize_login(shop_id, page)
                        note += " 已刷新会话并回传最新 CK。" if self._last_finalize_ok else " 登录收尾未确认。"
                    else:
                        note = f"填入验证码失败：{filled}。"
                elif action == "switch_shop":
                    target_client_id = str(command.get("clientId") or "").strip()
                    target_shop_id = int(command.get("targetShopId") or 0)
                    if not target_client_id or not target_shop_id:
                        note = "切店参数不完整"
                    else:
                        note = self._perform_shop_switch(
                            page, shop_id, target_shop_id, target_client_id
                        )
                elif action == "sync_cookies":
                    seq = int(command.get("seq") or 0)
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        active_shop_id = int(state.get("active_shop_id") or shop_id) if state else shop_id
                    ok = False
                    try:
                        before = ""
                        with session_scope() as session:
                            row = session.get(OzonSellerShop, active_shop_id)
                            before = (row.cookie_header or "") if row else ""
                        sync_result = self._sync_identity_cookies(active_shop_id, page.context)
                        with session_scope() as session:
                            row = session.get(OzonSellerShop, active_shop_id)
                            after = (row.cookie_header or "") if row else ""
                        # 只有「确实写入了含 access token 的新内容」才算成功。
                        # 不能只看 after 里有没有 token：店铺本来就有旧 CK 时，
                        # 被归属校验拒绝的写入也会让 after 非空，从而谎报成功。
                        changed = bool(after) and after != before
                        ok = changed and "__Secure-access-token" in after
                        if ok:
                            note = f"已回写店铺 {active_shop_id} 的 Cookie（内容已更新）"
                        elif after and "__Secure-access-token" in after:
                            # 内容没变：多半是归属校验拒绝了这批 Cookie。
                            # 优先使用守卫给出的权威原因，而不是靠前后对比猜测。
                            reason = str(sync_result.get("reason") or "").strip()
                            note = (
                                f"店铺 {active_shop_id} 的 Cookie 未被更新"
                                + (f"：{reason}" if reason
                                   else "（可能当前浏览器不在该公司下，已拒绝写回以免串号）")
                            )
                        else:
                            reason = str(sync_result.get("reason") or "").strip()
                            note = (
                                f"店铺 {active_shop_id} 的 Cookie 回写未取得有效 access token"
                                + (f"：{reason}" if reason else "")
                            )
                    except Exception as exc:  # noqa: BLE001
                        note = f"Cookie 回写异常：{type(exc).__name__}: {str(exc)[:140]}"
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state is not None and int(state.get("cookie_sync_seq") or 0) == seq:
                            state["cookie_sync_ok"] = ok
                elif action == "dump_switch_mechanism":
                    evidence = self._dump_switch_mechanism(page)
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state is not None:
                            state["switch_mechanism"] = evidence
                    note = "已采样店铺切换机制（公司列表接口 / 切换器 DOM / Cookie 公司标识）"
                elif action == "close_browser":
                    # Setting auto_close makes the main loop exit on its next
                    # tick and run the teardown path in _run_identity_browser.
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state is not None:
                            state["auto_close"] = True
                    note = "已收到关闭指令，共享浏览器即将退出"
                elif action == "screenshot":
                    shot = self._screenshot_path(shop_id)
                    page.screenshot(path=shot, full_page=False)
                    note = f"已截图：{shot}"
                elif action == "dump_dom":
                    try:
                        html = page.evaluate("""() => {
                          const inputs = Array.from(document.querySelectorAll('input')).map(e =>
                            ({tag:'input', type:e.type, name:e.name, ac:e.autocomplete,
                              ph:e.placeholder, maxlength:e.maxLength}));
                          const btns = Array.from(document.querySelectorAll('button')).map(e =>
                            ({t:(e.innerText||'').trim(), type:e.type}));
                          return JSON.stringify({inputs, btns, title:document.title});
                        }""")
                    except Exception as exc:  # noqa: BLE001
                        html = f"dump-error:{exc}"
                    with self._identity_lock:
                        state = self._identity_sessions.get(shop_id)
                        if state:
                            state["dom_dump"] = html
                    note = "已导出 DOM 结构"
                elif action == "goto_products":
                    client_id = str(command.get("clientId") or "")
                    try:
                        page.goto(
                            f"https://seller.ozon.ru/app/products?company_id={client_id}",
                            wait_until="commit", timeout=45000,
                        )
                        note = "已重新导航到商品页验证会话"
                    except Exception as exc:  # noqa: BLE001
                        note = f"导航商品页异常：{type(exc).__name__}: {str(exc)[:120]}"
                else:
                    note = f"未知命令：{action}"
            except Exception as exc:  # noqa: BLE001
                note = f"登录命令执行失败：{type(exc).__name__}: {str(exc)[:160]}"
            with self._identity_lock:
                state = self._identity_sessions.get(shop_id)
                if state:
                    state["message"] = note

    def _finalize_login(self, shop_id: int, page: Any) -> None:
        """登录成功后收尾：等待登录跳转完成 → 刷新会话 → 抓最新 CK 回传 → 关闭浏览器。"""
        self._last_finalize_ok = False
        client_id = ""
        try:
            with session_scope() as session:
                row = session.get(OzonSellerShop, shop_id)
                client_id = str(row.client_id) if row else ""
        except Exception:
            pass

        # 0) 等登录跳转完成：提交验证码后 Ozon 会异步跳转，期间不能打断。
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                url = (page.url or "").lower()
            except Exception:
                break
            if ("seller.ozon.ru" in url and "signin" not in url
                    and "otp" not in url and "2fa" not in url and "ozonid" not in url):
                break
            page.wait_for_timeout(1200)

        # 1) 刷新会话：直接导航商品页，触发服务端下发最新令牌
        try:
            page.goto(
                f"https://seller.ozon.ru/app/products?company_id={client_id}",
                wait_until="commit", timeout=45000,
            )
            page.wait_for_timeout(6000)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[OzonKeeper] 登录收尾刷新会话异常: %s", exc)

        # 2) 校验并抓取最新 CK 回传
        try:
            probe = page.evaluate("""async (cid) => {
              try {
                const r = await fetch('/api/v1/search', {
                  method:'POST', credentials:'include',
                  headers:{'Content-Type':'application/json','x-o3-language':'zh-Hans','x-o3-company-id':cid},
                  body:JSON.stringify({company_id:cid,need_total:true,
                    filter:{children_nodes:{children_nodes:[{input_leaf:{sku:{values:['161330324']}}}]}},
                    pagination:{limit:'1'},is_copy_allowed:false})
                });
                return {status:r.status};
              } catch(e) { return {status:0,error:String(e)}; }
            }""", client_id)
            status = int((probe or {}).get("status") or 0)
            with self._identity_lock:
                state = self._identity_sessions.get(shop_id)
                if state:
                    state["seller_api_status"] = status
                    state["last_checked_at"] = datetime.now().isoformat(timespec="seconds")
            if status == 200:
                sync = self._sync_identity_cookies(shop_id, page.context)
                with self._identity_lock:
                    state = self._identity_sessions.get(shop_id)
                    if state:
                        state["verified"] = True
                        state["need_login"] = False
                        state["cookie_write"] = "written" if sync.get("written") else "skipped"
                        state["cookie_write_reason"] = sync.get("reason") or ""
                        # 登陆成功 ≠ CK 已落库：写回可能被归属守卫拒绝，
                        # 必须如实区分，否则用户以为已经保存好了。
                        if sync.get("written"):
                            state["message"] = "登录成功：已刷新会话并把最新 CK 回传数据库。"
                        else:
                            state["message"] = (
                                "登录成功，但 CK 未写回数据库："
                                f"{sync.get('reason') or '归属校验未通过'}"
                            )
                self._last_finalize_ok = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[OzonKeeper] 登录收尾抓取 CK 异常: %s", exc)

        # 3) 单店登录完成后关闭浏览器；共享账号会话继续保持，供后续切店。
        with self._identity_lock:
            state = self._identity_sessions.get(shop_id)
            if state is not None:
                if state.get("shared"):
                    state["auto_close"] = False
                    state["message"] = "共享账号登录成功：浏览器保持开启，可继续切换店铺。"
                else:
                    state["auto_close"] = True
        if not state or not state.get("shared"):
            try:
                page.context.close()
            except Exception:
                pass

    def dump_shared_switch_mechanism(self, shop_id: int) -> dict[str, Any]:
        """Ask the browser thread to sample how Ozon performs company switching."""
        try:
            self._queue_identity_command(shop_id, {"action": "dump_switch_mechanism"})
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}
        # 采样本身包含「观察 5 秒网络请求」以及若干次可能较慢的探针请求，
        # 15 秒的等待窗口会让采样在正常耗时下被误判为超时。
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            with self._identity_lock:
                state = self._identity_sessions.get(shop_id) or {}
                if state.get("switch_mechanism"):
                    return {"ok": True, "mechanism": state["switch_mechanism"]}
            time.sleep(0.3)
        return {"ok": False, "reason": "采样超时：浏览器线程可能在忙或页面未就绪"}

    def close_shared_identity_browser(self, session_id: int) -> dict[str, Any]:
        """Request the browser loop to close and release the shared profile.

        Used when a batch run finishes: the browser is kept open across switches
        (that is the whole point of a shared session), but leaving a visible
        window behind after the batch ends surprises users and holds the profile
        lock, which blocks the next open.  Closing is requested through the same
        command queue the switches use, so it happens on the browser thread.
        """
        with self._identity_lock:
            state = self._identity_sessions.get(session_id)
            if not (state and state.get("running")):
                return {"ok": False, "reason": "共享浏览器未在运行"}
            state["auto_close"] = True
            state["message"] = "批量任务已结束，正在关闭共享浏览器…"
        self._queue_identity_command(session_id, {"action": "close_browser"})
        return {"ok": True}

    def sync_shared_identity_cookies(self, session_id: int) -> bool:
        """Ask the browser thread to write the live cookies back to the active shop.

        The API thread has no access to the Playwright context, so the actual
        scrape has to run inside the browser loop.  This queues a ``sync_cookies``
        command and waits briefly for the result, which keeps the batch queue's
        success claim tied to a real DB write instead of an assumption.
        """
        with self._identity_lock:
            state = self._identity_sessions.get(session_id)
            if not (state and state.get("running")):
                return False
            state["cookie_sync_ok"] = None
            state["cookie_sync_seq"] = int(state.get("cookie_sync_seq") or 0) + 1
            seq = state["cookie_sync_seq"]
        self._queue_identity_command(session_id, {"action": "sync_cookies", "seq": seq})
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with self._identity_lock:
                state = self._identity_sessions.get(session_id)
                if state and state.get("cookie_sync_seq") == seq and state.get("cookie_sync_ok") is not None:
                    return bool(state.get("cookie_sync_ok"))
            time.sleep(0.2)
        return False

    def _sync_identity_cookies(self, shop_id: int, context: Any) -> dict[str, Any]:
        """在线时实时抓取 5 域全量 Cookie 并写回数据库。

        写回前必须确认这批 Cookie 确实属于 ``shop_id``：共享账号下所有店铺共用
        一个浏览器，若切店未真正生效（或被重定向回登录页），上下文里仍是上一家
        公司的 Cookie。无条件写回会把 B 店令牌存进 A 店，而错误直到很久以后的
        保活环节（``cookie_header_to_playwright_cookies`` 校验 ``sc_company_id``）
        才暴露，根因极难定位。这里提前拦截。

        返回 ``{"written": bool, "reason": str, ...}``：**跳过写回也是一种结果**，
        必须让调用方能区分「已写入」与「被守卫拒绝」。此前该函数返回 None、
        只写一行日志，于是一家 CK 永远写不回去的店铺（例如缺 ``sc_company_id``）
        在界面上和正常店铺没有区别，问题要等到很久以后才暴露。
        """
        def _skip(reason: str, **extra: Any) -> dict[str, Any]:
            logger.warning("[OzonKeeper] 店铺 %s 跳过 CK 写回：%s", shop_id, reason)
            return {"written": False, "reason": reason, **extra}

        try:
            cookies = context.cookies([
                "https://ozon.ru/", "https://ozone.ru/",
                "https://seller.ozon.ru/", "https://sso.ozon.ru/",
            ])
        except Exception as exc:  # noqa: BLE001
            return _skip(f"读取浏览器 Cookie 失败：{type(exc).__name__}: {str(exc)[:120]}")

        cookie_header = "; ".join(
            f"{item['name']}={item['value']}" for item in cookies
            if item.get("name") and "ozon" in str(item.get("domain") or "").lower()
        )
        if "__Secure-access-token" not in cookie_header:
            return _skip("上下文里没有 __Secure-access-token，登录态不成立")

        # 归属校验：Cookie 的公司标识必须与目标店铺一致，否则宁可丢弃
        with session_scope() as session:
            row = session.get(OzonSellerShop, shop_id)
            if row is None:
                return _skip(f"店铺 {shop_id} 不存在")
            expected_client_id = str(row.client_id or "").strip()
        served_company = next(
            (
                str(item.get("value") or "").strip()
                for item in cookies
                if item.get("name") == "sc_company_id"
            ),
            "",
        )
        if not served_company or not expected_client_id:
            # 缺少任一侧标识时无法证明归属，保守起见不覆盖已有 CK
            return _skip(
                "无法确认归属"
                f"（sc_company_id={served_company or '缺失'}, client_id={expected_client_id or '缺失'}）",
                served_company=served_company,
                expected_client_id=expected_client_id,
            )
        if served_company != expected_client_id:
            return _skip(
                f"Cookie 属于公司 {served_company}，与目标 {expected_client_id} 不一致，拒绝串号",
                served_company=served_company,
                expected_client_id=expected_client_id,
            )

        now = datetime.now()
        try:
            storage_state = json.dumps(context.storage_state(), ensure_ascii=False)
        except Exception:
            storage_state = None
        with session_scope() as session:
            row = session.get(OzonSellerShop, shop_id)
            if row is None:
                return _skip(f"写回时店铺 {shop_id} 已不存在")
            row.cookie_header = cookie_header
            if storage_state:
                row.storage_state_json = storage_state
            row.ck_status = "active"
            row.consecutive_fails = 0
            row.last_keepalive_at = now
            row.next_renew_at = now + timedelta(minutes=75)
            row.last_error_msg = None
        return {
            "written": True,
            "reason": "",
            "served_company": served_company,
            "cookie_len": len(cookie_header),
        }

    async def keepalive_shop_async(
        self,
        shop_id_or_instance: int | OzonSellerShop | dict[str, Any],
        session: Session | None = None,
        headless: bool = True,
        timeout_sec: int = 35,
    ) -> dict[str, Any]:
        """单店铺静默保活：在独立持久化沙箱内刷新 Ozon 卖家会话 (耗时约 8 秒)。"""
        from playwright.async_api import async_playwright

        shop_data: dict[str, Any] = {}
        shop_db_id: int | None = None

        if isinstance(shop_id_or_instance, int):
            shop_db_id = shop_id_or_instance
            with session_scope() if session is None else _NullContext(session) as s:
                row = s.get(OzonSellerShop, shop_db_id)
                if not row:
                    raise ValueError(f"保活店铺不存在: ID {shop_db_id}")
                shop_data = {
                    "id": row.id,
                    "shop_name": row.shop_name,
                    "client_id": row.client_id,
                    "profile_dir": row.profile_dir or get_default_profile_dir(row.client_id),
                    "proxy_url": row.proxy_url,
                    "consecutive_fails": row.consecutive_fails,
                    "cookie_header": row.cookie_header or "",
                    "storage_state_json": row.storage_state_json,
                }
        elif isinstance(shop_id_or_instance, OzonSellerShop):
            shop_db_id = shop_id_or_instance.id
            shop_data = {
                "id": shop_id_or_instance.id,
                "shop_name": shop_id_or_instance.shop_name,
                "client_id": shop_id_or_instance.client_id,
                "profile_dir": shop_id_or_instance.profile_dir or get_default_profile_dir(shop_id_or_instance.client_id),
                "proxy_url": shop_id_or_instance.proxy_url,
                "consecutive_fails": shop_id_or_instance.consecutive_fails,
                "cookie_header": shop_id_or_instance.cookie_header or "",
                "storage_state_json": shop_id_or_instance.storage_state_json,
            }
        elif isinstance(shop_id_or_instance, dict):
            shop_db_id = shop_id_or_instance.get("id")
            cid = str(shop_id_or_instance.get("client_id") or shop_id_or_instance.get("clientId") or "")
            shop_data = {
                "id": shop_db_id,
                "shop_name": shop_id_or_instance.get("shop_name") or shop_id_or_instance.get("shopName") or f"Shop-{cid}",
                "client_id": cid,
                "profile_dir": shop_id_or_instance.get("profile_dir") or get_default_profile_dir(cid),
                "proxy_url": shop_id_or_instance.get("proxy_url") or shop_id_or_instance.get("proxyUrl"),
                "consecutive_fails": shop_id_or_instance.get("consecutive_fails") or 0,
                "cookie_header": shop_id_or_instance.get("cookie_header") or shop_id_or_instance.get("cookieHeader") or "",
                "storage_state_json": shop_id_or_instance.get("storage_state_json") or shop_id_or_instance.get("storageStateJson"),
            }

        client_id = str(shop_data.get("client_id", "")).strip()
        if not client_id:
            raise ValueError("店铺缺少有效的 client_id (Company ID)")

        profile_path = Path(shop_data["profile_dir"])
        profile_path.mkdir(parents=True, exist_ok=True)
        proxy_url = shop_data.get("proxy_url")

        logger.info(
            "[OzonKeeper] 启动店铺 [%s] (%s) 静默保活 (profile=%s)...",
            shop_data["shop_name"], client_id, profile_path
        )

        context = None
        engine = "chromium"
        teardown = None

        camoufox_kwargs = browser_engine.camoufox_launch_kwargs(
            headless=headless, proxy_url=proxy_url
        )
        if camoufox_kwargs:
            # Prefer the CaMoufox anti-detection kernel: plain Chromium hits Ozon's
            # `__rr=1` IP/fingerprint challenge on seller.ozon.ru even with valid CK.
            from camoufox.async_api import AsyncCamoufox

            camoufox_kwargs["user_data_dir"] = browser_engine.camoufox_profile_dir(str(profile_path))
            camoufox_kwargs["persistent_context"] = True
            manager = AsyncCamoufox(**camoufox_kwargs)
            context = await manager.__aenter__()
            teardown = manager.__aexit__
            engine = "camoufox"
        else:
            p = await async_playwright().start()
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(profile_path),
                "headless": headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-gpu",
                ],
                "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
                "locale": "ru-RU",
                "timezone_id": "Europe/Moscow",
            }
            if proxy_url:
                launch_kwargs["proxy"] = {"server": proxy_url}
            context = await p.chromium.launch_persistent_context(**launch_kwargs)
            teardown = p.stop

        try:
            # The profile may be brand new when a Cookie was pasted through the ERP UI.
            # Seed that exact shop identity before visiting seller.ozon.ru.
            cookie_header = str(shop_data.get("cookie_header") or "").strip()
            if cookie_header:
                db_cookies = cookie_header_to_playwright_cookies(cookie_header, client_id)
                # Always apply the DB's latest full CK so updates made in the ERP
                # are reflected even when the persistent profile has older tokens.
                await context.add_cookies(db_cookies)
            elif shop_data.get("storage_state_json"):
                try:
                    stored_state = json.loads(shop_data["storage_state_json"])
                    stored_cookies = stored_state.get("cookies", []) if isinstance(stored_state, dict) else []
                    if stored_cookies:
                        await context.add_cookies(stored_cookies)
                except (TypeError, json.JSONDecodeError) as exc:
                    logger.warning("[OzonKeeper] 店铺 [%s] storage_state 无法解析: %s", client_id, exc)

            pages = getattr(context, "pages", None)
            page = pages[0] if pages else await context.new_page()

            # 1. 访问卖家管理中心，触发 Ozon 前台向 sso.ozon.ru 置换新 Token
            target_url = f"https://seller.ozon.ru/app/dashboard/main?company_id={client_id}"
            await page.goto(target_url, wait_until="commit", timeout=timeout_sec * 1000)

            # 2. 等待页面前台执行完鉴权流程
            await page.wait_for_timeout(5000)

            final_url = page.url
            # 若被强制踢到登录页，说明该会话已被服务端注销
            if "signin" in final_url or "login" in final_url:
                raise RuntimeError("会话已失效，页面被重定向至登录页 (signin/login)")

            # A token present in the browser is not proof that the seller
            # session is accepted. Verify using the same authenticated
            # seller search endpoint used by the console before reporting
            # keepalive success or refreshing the stored state.
            seller_probe = await page.evaluate("""async (cid) => {
              try {
                const response = await fetch('/api/v1/search', {
                  method: 'POST', credentials: 'include',
                  headers: {'Content-Type':'application/json',
                            'x-o3-language':'zh-Hans',
                            'x-o3-company-id':cid},
                  body: JSON.stringify({company_id:cid,need_total:true,
                    filter:{children_nodes:{children_nodes:[
                      {input_leaf:{sku:{values:['161330324']}}}]}},
                    pagination:{limit:'1'},is_copy_allowed:false})
                });
                return {status:response.status};
              } catch (error) {
                return {status:0,error:String(error)};
              }
            }""", client_id)
            seller_status = int((seller_probe or {}).get("status") or 0)
            if seller_status != 200:
                if seller_status in (401, 403, 429):
                    detail = "（可能是会话/店铺身份不匹配或出口 IP 挑战）" if seller_status != 403 else "（可能是 Ozon 出口 IP 挑战）"
                    raise RuntimeError(f"卖家 search 接口验证失败，HTTP {seller_status}{detail}")
                raise RuntimeError(
                    f"卖家 search 接口未验证成功，HTTP {seller_status}: "
                    f"{str((seller_probe or {}).get('error') or '')[:160]}"
                )

            # 3. 提取最新的 5 域全量 Cookie
            cookies = await context.cookies([
                "https://ozon.ru/",
                "https://seller.ozon.ru/",
                "https://sso.ozon.ru/",
            ])

            # 校验核心令牌是否存在
            cookie_map = {c["name"]: c["value"] for c in cookies}
            if "__Secure-access-token" not in cookie_map:
                raise RuntimeError("刷新后未能获取到 __Secure-access-token 核心身份凭证")

            cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
            storage_state = await context.storage_state()

            # 4. 成功更新回 ERP 数据库
            now = datetime.now()
            # 设定在 75 分钟后再次续期 (在 120 分钟硬过期前提前置换)
            next_renew = now + timedelta(minutes=75)

            if shop_db_id:
                with session_scope() if session is None else _NullContext(session) as s:
                    row = s.get(OzonSellerShop, shop_db_id)
                    if row:
                        row.cookie_header = cookie_header
                        row.storage_state_json = json.dumps(storage_state)
                        row.ck_status = "active"
                        row.consecutive_fails = 0
                        row.last_keepalive_at = now
                        row.next_renew_at = next_renew
                        row.last_error_msg = None
                        s.flush()

            logger.info(
                "[OzonKeeper] 店铺 [%s] (%s) 保活成功 (engine=%s)！获取 %d 条 Cookie，下次续约时间: %s",
                shop_data["shop_name"], client_id, engine, len(cookies), next_renew
            )
            return {
                "success": True,
                "shopName": shop_data["shop_name"],
                "clientId": client_id,
                "cookiesCount": len(cookies),
                "sellerApiStatus": seller_status,
                "browserEngine": engine,
                "lastKeepaliveAt": now.isoformat(),
                "nextRenewAt": next_renew.isoformat(),
                "ckStatus": "active",
            }

        except Exception as e:
            err_msg = str(e)
            logger.warning(
                "[OzonKeeper] 店铺 [%s] (%s) 保活失败 (engine=%s): %s",
                shop_data["shop_name"], client_id, engine, err_msg
            )
            if shop_db_id:
                with session_scope() if session is None else _NullContext(session) as s:
                    row = s.get(OzonSellerShop, shop_db_id)
                    if row:
                        row.consecutive_fails = (row.consecutive_fails or 0) + 1
                        row.ck_status = "expired" if row.consecutive_fails >= 2 else "renewing"
                        row.last_error_msg = err_msg[:500]
                        # 失败后必须把 next_renew_at 往后推，否则该店铺永远处于
                        # 「已到期」状态，守护线程每轮都会重试，失败次数无上限增长
                        # （实测有三家店已达 ~2000 次）。这里用指数退避并在达到
                        # 上限后进入长冷却：持续失败通常意味着需要人工重新登录，
                        # 高频重试只是白白消耗服务器资源与 Ozon 请求配额。
                        row.next_renew_at = datetime.now() + timedelta(
                            seconds=_renewal_backoff_seconds(row.consecutive_fails)
                        )
                        s.flush()
            return {
                "success": False,
                "shopName": shop_data["shop_name"],
                "clientId": client_id,
                "error": err_msg,
                "browserEngine": engine,
                "ckStatus": "expired" if (shop_data.get("consecutive_fails", 0) + 1) >= 2 else "renewing",
            }

        finally:
            # 5. 立即关闭浏览器释放服务器全部内存
            if engine == "chromium" and context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            if teardown is not None:
                try:
                    result = teardown(None, None, None)
                    if hasattr(result, "__await__"):
                        await result
                except Exception:
                    pass

    def keepalive_shop_sync(
        self,
        shop_id_or_instance: int | OzonSellerShop | dict[str, Any],
        session: Session | None = None,
        headless: bool = True,
        timeout_sec: int = 35,
    ) -> dict[str, Any]:
        """同步包装：支持在同步工作线程中调用异步保活。"""
        with self._sync_lock:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # 在已有运行 loop 的线程中创建独立线程运行
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(
                            asyncio.run,
                            self.keepalive_shop_async(
                                shop_id_or_instance, session=None, headless=headless, timeout_sec=timeout_sec
                            )
                        )
                        return future.result()
                else:
                    return loop.run_until_complete(
                        self.keepalive_shop_async(
                            shop_id_or_instance, session=session, headless=headless, timeout_sec=timeout_sec
                        )
                    )
            except RuntimeError:
                return asyncio.run(
                    self.keepalive_shop_async(
                        shop_id_or_instance, session=session, headless=headless, timeout_sec=timeout_sec
                    )
                )

    def lease_token(self, session: Session, mode: str = "rotate") -> dict[str, Any]:
        """从健康店铺池中租借可用 Cookie Token（供选品阶段二/爬虫秒级调用）。"""
        global _LAST_LEASE_INDEX

        stmt = select(OzonSellerShop).where(
            OzonSellerShop.ck_status == "active",
            OzonSellerShop.cookie_header.is_not(None),
        ).order_by(OzonSellerShop.id.asc())
        shops = session.scalars(stmt).all()

        # 过滤出实质包含有效 access token、且归属与本站一致的记录。
        # 共享账号下若某次切店没真正生效，写回的 CK 可能带着别家公司的
        # sc_company_id；只校验「有没有 token」会把这类脏记录租出去，采集器
        # 随后就会拿着 A 店标识配 B 店令牌请求，表现为难解释的 401/串号。
        healthy = [
            s for s in shops
            if s.cookie_header
            and "__Secure-access-token=" in s.cookie_header
            and _cookie_matches_shop(s.cookie_header, s.client_id)
        ]
        stale = [s for s in healthy if _token_age_seconds(s) >= _TOKEN_HARD_TTL_SEC]
        # 硬过期（超过 120 分钟没保活）的店铺不该被当成「健康」租出去：它的
        # access token 早已失效，租给采集器只会换来一串 401。
        fresh = [s for s in healthy if s not in stale]
        if fresh:
            healthy = fresh
        elif stale:
            raise ValueError(
                "健康池内所有店铺的 CK 均已超过 120 分钟未保活（实际已失效），"
                "请先到「卖家CK保活池」重新登录或触发保活，再重试租借"
            )
        if not healthy:
            # 检查是否有正在续约中的店铺
            renewing = session.scalars(
                select(OzonSellerShop).where(OzonSellerShop.ck_status == "renewing")
            ).all()
            if renewing:
                raise ValueError("无可用的健康店铺 Cookie（店铺保活续约中，请稍候 10 秒重试）")
            raise ValueError("无可用的健康店铺 Cookie，请在「店铺管理 -> 卖家CK保活池」录入或唤醒登录")

        selected_shop: OzonSellerShop
        with _LEASE_LOCK:
            if mode == "random":
                selected_shop = random.choice(healthy)
            elif mode == "first":
                selected_shop = healthy[0]
            else:  # rotate (轮询调度)
                _LAST_LEASE_INDEX = (_LAST_LEASE_INDEX + 1) % len(healthy)
                selected_shop = healthy[_LAST_LEASE_INDEX]

        now = datetime.now()
        # 剩余可用时间 = 硬过期窗口 - 距上次保活时长。
        #
        # 旧实现写作 max(60, min(7200, int(7200 - elapsed)))，把负数夹成了 60 ——
        # 一家 4 天没保活的店铺（真实剩余 -94 小时）会对外报告 60 秒，
        # 调用方读到的语义是「还能用，但要快」，而事实是「早就失效了」。
        # 这里不再夹下限：剩余时间如实可能是 0，由 selected 的筛选保证
        # 租出去的店铺都在硬过期窗口内。
        if selected_shop.last_keepalive_at:
            elapsed = token_age_seconds(selected_shop, now)
            expires_in_sec = int(max(0, _TOKEN_HARD_TTL_SEC - elapsed))
        else:
            # 从未保活：没有任何可用性证据，如实报告 0 而不是编一个乐观值
            expires_in_sec = 0

        return {
            "shopName": selected_shop.shop_name,
            "clientId": str(selected_shop.client_id),
            "cookie": selected_shop.cookie_header,
            "proxy": selected_shop.proxy_url or "",
            "expiresInSec": expires_in_sec,
            "warehouseId": selected_shop.warehouse_id or "",
        }

    def report_fail(self, session: Session, client_id: str, reason: str = "") -> dict[str, Any]:
        """客户端/采集器上报取数 401 失败，立即触发状态流转与熔断。"""
        clean_id = str(client_id).strip()
        shop = session.scalar(select(OzonSellerShop).where(OzonSellerShop.client_id == clean_id))
        if not shop:
            raise ValueError(f"未找到 client_id 为 {clean_id} 的店铺")

        shop.consecutive_fails = (shop.consecutive_fails or 0) + 1
        shop.ck_status = "expired" if shop.consecutive_fails >= 2 else "renewing"
        shop.last_error_msg = reason or "客户端上报取数 401 会话失效"
        # 与保活失败路径保持一致：上报失败后也要退避，避免守护线程立刻重试。
        shop.next_renew_at = datetime.now() + timedelta(
            seconds=_renewal_backoff_seconds(shop.consecutive_fails)
        )
        session.flush()

        logger.warning(
            "[OzonKeeper] 收到客户端失败上报，店铺 %s (%s) 状态置为 %s (连续失败: %d)",
            shop.shop_name, clean_id, shop.ck_status, shop.consecutive_fails
        )
        return {
            "shopName": shop.shop_name,
            "clientId": clean_id,
            "ckStatus": shop.ck_status,
            "consecutiveFails": shop.consecutive_fails,
        }

    def check_due_shops_sync(self, limit: int = 5, session: Session | None = None) -> list[dict[str, Any]]:
        """检查并执行到达续约周期的店铺（供后台周期定时调度）。"""
        now = datetime.now()
        due_shops = []
        with session_scope() if session is None else _NullContext(session) as db:
            # Expired sessions must be retried as well.  Keeping them out of the
            # due query made a transient Ozon logout permanent until a manual CK
            # paste or a direct keepalive call.
            stmt = select(OzonSellerShop).where(
                (OzonSellerShop.next_renew_at.is_(None)) | (OzonSellerShop.next_renew_at <= now),
            ).order_by(OzonSellerShop.next_renew_at.asc().nullsfirst()).limit(limit)
            rows = db.scalars(stmt).all()
            for r in rows:
                due_shops.append({
                    "id": r.id,
                    "shop_name": r.shop_name,
                    "client_id": r.client_id,
                    "profile_dir": r.profile_dir,
                    "proxy_url": r.proxy_url,
                    "consecutive_fails": r.consecutive_fails,
                    # Pass the latest DB cookie/state into the worker.  Without
                    # these fields an expired row opened a brand-new profile and
                    # could never recover until a manual browser login.
                    "cookie_header": r.cookie_header or "",
                    "storage_state_json": r.storage_state_json,
                })

        results = []
        for shop_dict in due_shops:
            res = self.keepalive_shop_sync(shop_dict, headless=True)
            results.append(res)
        return results

    def sync_from_stores(self, session: Session) -> dict[str, Any]:
        """一键从 stores 表中同步有 client_id 的店铺到 ozon_seller_shops 保活池。"""
        existing_shops = {s.client_id: s for s in session.scalars(select(OzonSellerShop)).all()}
        all_stores = session.scalars(select(Store).where(Store.client_id.is_not(None))).all()

        added_count = 0
        updated_count = 0
        for st in all_stores:
            cid = str(st.client_id or "").strip()
            if not cid:
                continue
            name = st.alias or f"Shop-{cid}"
            profile_dir = get_default_profile_dir(cid)

            if cid not in existing_shops:
                new_shop = OzonSellerShop(
                    shop_name=name,
                    client_id=cid,
                    api_key=st.api_key or "",
                    profile_dir=profile_dir,
                    # 与 lease_token 的健康判据保持一致：有 token 还须归属本站，
                    # 否则标记为 active 却永远租不出去，成为静默死店。
                    ck_status=(
                        "active"
                        if st.seller_cookies
                        and "__Secure-access-token" in st.seller_cookies
                        and _cookie_matches_shop(st.seller_cookies, cid)
                        else "renewing"
                    ),
                    cookie_header=st.seller_cookies or "",
                )
                session.add(new_shop)
                existing_shops[cid] = new_shop
                added_count += 1
            else:
                s = existing_shops[cid]
                if not s.cookie_header and st.seller_cookies:
                    s.cookie_header = st.seller_cookies
                    # 补进来的 CK 若同时满足「有 token + 归属本站」就同步转 active，
                    # 否则会出现「有可用 CK 却停在 renewing」而租不出去的情况。
                    if (
                        "__Secure-access-token" in st.seller_cookies
                        and _cookie_matches_shop(st.seller_cookies, cid)
                    ):
                        s.ck_status = "active"
                    updated_count += 1
                if not s.profile_dir:
                    s.profile_dir = profile_dir
                    updated_count += 1

        session.flush()
        return {
            "totalInPool": len(existing_shops),
            "added": added_count,
            "updated": updated_count,
        }


class _NullContext:
    def __init__(self, resource: Any) -> None:
        self.resource = resource

    def __enter__(self) -> Any:
        return self.resource

    def __exit__(self, *args: Any) -> None:
        pass


keeper = OzonShopSessionKeeper()
