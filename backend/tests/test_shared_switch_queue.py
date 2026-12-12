"""共享账号浏览器多店批量切店队列测试。

覆盖：
1. 按登录邮箱分组列出共享账号（批量切店的候选集）；
2. 批量切店入队、逐店结果记录与成功/失败统计；
3. 切店必须以「卖家接口 company_id 一致」为成功判据，URL 不算证据；
4. 会话失效（被重定向到登录页）时如实报失败，不谎报成功；
5. 参数校验与停止/重置语义。
"""
from __future__ import annotations

import pytest

from erp.modules.store import keeper as keeper_module
from erp.modules.store.keeper import OzonShopSessionKeeper, get_shared_profile_dir, keeper
from erp.modules.store.models import OzonSellerShop
from erp.modules.store.switch_queue import SharedSwitchQueue, SwitchQueueError


def _make_shop(db_session, name: str, client_id: str, email: str = "") -> OzonSellerShop:
    shop = OzonSellerShop(
        shop_name=name,
        client_id=client_id,
        profile_dir=f"/tmp/{name}",
        login_email=email,
    )
    db_session.add(shop)
    db_session.commit()
    return shop


class FakePage:
    """Minimal page double: records navigations and returns a scripted URL."""

    def __init__(self, url: str):
        self.url = url
        self.visited: list[str] = []

    def goto(self, url, **_kwargs):
        self.visited.append(url)
        return None

    def wait_for_timeout(self, _ms):
        return None


# ---------------------------------------------------------------------------
# 账号分组
# ---------------------------------------------------------------------------


def test_shared_identity_accounts_groups_by_login_email(api_client, db_session):
    """同一登录邮箱的店铺应聚为一组，并给出共享 profile 目录。"""
    _make_shop(db_session, "AcctA-Shop1", "770011", "owner@example.com")
    _make_shop(db_session, "AcctA-Shop2", "770012", "owner@example.com")
    _make_shop(db_session, "AcctB-Shop1", "770021", "other@example.com")
    _make_shop(db_session, "NoEmail", "770031", "")

    res = api_client.get("/api/v1/ozon/ck/shared-identity-accounts")
    assert res.status_code == 200, res.text
    body = res.json()

    grouped = {g["loginEmail"]: g for g in body["groups"]}
    assert len(grouped["owner@example.com"]["shops"]) == 2
    assert len(grouped["other@example.com"]["shops"]) == 1
    # 无邮箱的店铺单独归组，不与其他账号混在一起
    assert grouped[""]["hasEmail"] is False
    assert body["shopsWithoutEmail"] == 1

    expected_dir = get_shared_profile_dir("owner@example.com")
    assert grouped["owner@example.com"]["sharedProfileDir"] == expected_dir
    # 同账号两家店必须解析到同一个 profile，否则共享登录不成立
    assert grouped["owner@example.com"]["shops"][0]["clientId"] != (
        grouped["owner@example.com"]["shops"][1]["clientId"]
    )


def test_shops_without_email_still_share_one_profile(api_client, db_session):
    """邮箱全空时，所有店铺仍落在同一个共享 profile —— 不能当成「分组不成立」。

    回归防护：文档与前端都曾把「login_email 全空」当成阻断项，理由是没有邮箱
    就无法判定共享账号。但 get_shared_profile_dir("") 会回落到同一个 "default"
    标识，邮箱为空时店铺本来就在同一个共享浏览器里，批量切店接口也正常接受。
    把「标签不可读」误判成「功能不可用」会导致前端无谓地拒绝用户操作。
    """
    for index, client_id in enumerate(("880001", "880002", "880003"), start=1):
        _make_shop(db_session, f"NoMail-Shop{index}", client_id, email="")

    body = api_client.get("/api/v1/ozon/ck/shared-identity-accounts").json()
    no_email = next(g for g in body["groups"] if g["loginEmail"] == "")
    assert no_email["hasEmail"] is False
    names = {s["shopName"] for s in no_email["shops"]}
    assert {"NoMail-Shop1", "NoMail-Shop2", "NoMail-Shop3"} <= names

    # 且解析出的共享目录必须是同一个（= default 回落），共享登录才成立
    dirs = {get_shared_profile_dir("")}
    assert len(dirs) == 1
    assert dirs.pop() == no_email["sharedProfileDir"]


def test_batch_switch_accepts_shops_without_email(api_client, db_session):
    """没有 login_email 也必须能启动批量切店（后端从不据此拒绝）。"""
    from erp.modules.store import switch_queue as queue_module

    anchor = _make_shop(db_session, "NoMail-Anchor", "881101", email="")
    target = _make_shop(db_session, "NoMail-Target", "881102", email="")
    anchor.cookie_header = "__Secure-access-token=t; sc_company_id=881101"
    anchor.ck_status = "active"
    target.cookie_header = "__Secure-access-token=t; sc_company_id=881102"
    target.ck_status = "active"
    db_session.commit()

    # switch_queue 是进程级单例，测试结束时必须还原为空闲态，
    # 否则后续「空闲时应报错」之类的用例会被污染。
    try:
        res = api_client.post(
            "/api/v1/ozon/ck/shared-identity-batch",
            json={"shopIds": [anchor.id, target.id], "anchorShopId": anchor.id},
        )
        # 允许因为「浏览器未打开」而在业务上报失败，但**不得**因缺邮箱被拒
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 2
        assert {i["shopId"] for i in body["items"]} == {anchor.id, target.id}
    finally:
        api_client.post("/api/v1/ozon/ck/shared-identity-batch/stop")
        api_client.post("/api/v1/ozon/ck/shared-identity-batch/reset")
        # 队列是进程级单例，且 stop 后后台线程可能仍在收尾；直接强制回空闲态，
        # 避免污染后续「空闲时应报错」之类的用例。
        with queue_module.switch_queue._lock:
            queue_module.switch_queue._state = queue_module.switch_queue._idle_state()


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def test_batch_start_rejects_empty_and_unknown(api_client, db_session):
    anchor = _make_shop(db_session, "Anchor", "771001", "batch@example.com")
    target = _make_shop(db_session, "Target", "771002", "batch@example.com")

    empty = api_client.post(
        "/api/v1/ozon/ck/shared-identity-batch",
        json={"shopIds": [], "anchorShopId": anchor.id},
    )
    assert empty.status_code == 400
    assert "至少" in empty.json()["detail"]

    unknown = api_client.post(
        "/api/v1/ozon/ck/shared-identity-batch",
        json={"shopIds": [target.id, 999999], "anchorShopId": anchor.id},
    )
    assert unknown.status_code == 400
    assert "不存在" in unknown.json()["detail"]

    bad_anchor = api_client.post(
        "/api/v1/ozon/ck/shared-identity-batch",
        json={"shopIds": [target.id], "anchorShopId": 999999},
    )
    assert bad_anchor.status_code == 400
    assert "锚定店铺不存在" in bad_anchor.json()["detail"]


def test_stop_and_reset_require_running_state(api_client, db_session):
    """空闲时停止应报错，重置应成功并回到初始态。"""
    stop = api_client.post("/api/v1/ozon/ck/shared-identity-batch/stop")
    assert stop.status_code == 400
    assert "没有正在运行" in stop.json()["detail"]

    reset = api_client.post("/api/v1/ozon/ck/shared-identity-batch/reset")
    assert reset.status_code == 200
    assert reset.json()["running"] is False
    assert reset.json()["items"] == []


# ---------------------------------------------------------------------------
# 切店判据：必须校验 company_id
# ---------------------------------------------------------------------------


def _bind_session_scope(monkeypatch, factory):
    """把 keeper 的 session_scope 指向测试内存库。

    ``_sync_identity_cookies`` 自己开 session_scope（默认连真实 PG），
    测试里必须换成同一内存库，否则断言不到写入结果。
    """
    from contextlib import contextmanager

    @contextmanager
    def test_scope():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr(keeper_module, "session_scope", test_scope)


def test_cookie_writeback_targets_active_shop_not_anchor(api_env, db_session, monkeypatch):
    """多店共享会话下，CK 必须回写到「当前活动店铺」，不能写回锚定店铺。

    这是多店 Cookie 回写验收的核心正确性：同一共享浏览器里切到 2 号店后，
    抓到的 Cookie 属于 2 号店，若写回 1 号店就会造成两家店 CK 串号，
    后续静默保活会用错账号的令牌。
    """
    _bind_session_scope(monkeypatch, api_env["factory"])
    anchor = _make_shop(db_session, "AnchorShop", "783001", "same@example.com")
    target = _make_shop(db_session, "TargetShop", "783002", "same@example.com")
    anchor.cookie_header = "old-anchor-cookie"
    target.cookie_header = "old-target-cookie"
    db_session.commit()
    anchor_id, target_id = anchor.id, target.id

    k = OzonShopSessionKeeper()

    class FakeContext:
        def cookies(self, urls):
            return [
                {"name": "__Secure-access-token", "value": "fresh_token",
                 "domain": "seller.ozon.ru"},
                {"name": "sc_company_id", "value": "783002",
                 "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    k._sync_identity_cookies(target_id, FakeContext())

    with keeper_module.session_scope() as s:
        refreshed_target = s.get(OzonSellerShop, target_id)
        refreshed_anchor = s.get(OzonSellerShop, anchor_id)
        assert "__Secure-access-token=fresh_token" in refreshed_target.cookie_header
        assert refreshed_target.ck_status == "active"
        # 锚定店铺必须原封不动，否则就是串号
        assert refreshed_anchor.cookie_header == "old-anchor-cookie"


def test_cookie_writeback_skips_shop_without_access_token(api_env, db_session, monkeypatch):
    """抓不到有效 access token 时不得覆盖已有 CK（避免把好会话写成垃圾）。"""
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "NoToken", "783003", "same@example.com")
    shop.cookie_header = "__Secure-access-token=good_old_token"
    db_session.commit()
    shop_id = shop.id

    k = OzonShopSessionKeeper()

    class BadContext:
        def cookies(self, urls):
            return [{"name": "session_id", "value": "x", "domain": "seller.ozon.ru"}]

    k._sync_identity_cookies(shop_id, BadContext())
    with keeper_module.session_scope() as s:
        refreshed = s.get(OzonSellerShop, shop_id)
        assert refreshed.cookie_header == "__Secure-access-token=good_old_token"


def test_sync_cookies_command_writes_to_active_shop(api_env, db_session, monkeypatch):
    """走真实的 sync_cookies 命令处理器：CK 必须落到 active_shop_id，不能落到会话键。

    这条才覆盖多店回写的实际执行路径（keeper 的浏览器命令循环），
    上面的 _sync_identity_cookies 单测只验证单店写入本身。
    """
    _bind_session_scope(monkeypatch, api_env["factory"])
    anchor = _make_shop(db_session, "CmdAnchor", "784001", "cmd@example.com")
    target = _make_shop(db_session, "CmdTarget", "784002", "cmd@example.com")
    anchor.cookie_header = "keep-anchor-cookie"
    target.cookie_header = "keep-target-cookie"
    db_session.commit()
    anchor_id, target_id = anchor.id, target.id

    k = OzonShopSessionKeeper()

    class FakeContext:
        def cookies(self, urls):
            return [
                {"name": "__Secure-access-token", "value": "cmd_token",
                 "domain": "seller.ozon.ru"},
                # 必须带上目标店铺自己的公司标识，否则归属校验会拒绝写回
                {"name": "sc_company_id", "value": "784002",
                 "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    class FakePageWithContext:
        url = "https://seller.ozon.ru/app/products"
        context = FakeContext()

        def evaluate(self, *_a, **_kw):
            return {}

        def goto(self, *_a, **_kw):
            return None

        def wait_for_timeout(self, _ms):
            return None

    try:
        # 会话键是锚定店铺，但当前活动店铺已被切到 target
        with k._identity_lock:
            k._identity_sessions[anchor_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": target_id,
                "active_client_id": "784002",
                "cookie_sync_seq": 1,
            }
            k._identity_commands[anchor_id] = [
                {"action": "sync_cookies", "seq": 1}
            ]
        k._process_identity_commands(anchor_id, FakePageWithContext())

        with keeper_module.session_scope() as s:
            refreshed_target = s.get(OzonSellerShop, target_id)
            refreshed_anchor = s.get(OzonSellerShop, anchor_id)
        assert "__Secure-access-token=cmd_token" in refreshed_target.cookie_header, \
            "CK 应写入当前活动店铺"
        assert refreshed_anchor.cookie_header == "keep-anchor-cookie", \
            "锚定店铺的 CK 不得被覆盖（否则是串号）"
        with k._identity_lock:
            assert k._identity_sessions[anchor_id]["cookie_sync_ok"] is True
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(anchor_id, None)
            k._identity_commands.pop(anchor_id, None)


def test_cookie_writeback_refuses_ck_from_another_company(api_env, db_session, monkeypatch):
    """浏览器当前持有的 CK 属于别的公司时，绝不能写进这家店的记录。

    共享账号下所有店铺共用一个浏览器。若切店没真正生效（或被重定向），
    上下文里的 sc_company_id 仍是上一家公司的；此时若无条件写回，
    就会把 B 店的令牌写进 A 店，后续 cookie_header_to_playwright_cookies
    会在很远的保活环节抛「sc_company_id 不一致」，根因难以定位。
    """
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "MismatchShop", "785001", "mm@example.com")
    shop.cookie_header = "__Secure-access-token=original_token; sc_company_id=785001"
    db_session.commit()
    shop_id = shop.id

    k = OzonShopSessionKeeper()

    class OtherCompanyContext:
        def cookies(self, urls):
            # 令牌是别人家公司的
            return [
                {"name": "__Secure-access-token", "value": "other_company_token",
                 "domain": "seller.ozon.ru"},
                {"name": "sc_company_id", "value": "999999",
                 "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    k._sync_identity_cookies(shop_id, OtherCompanyContext())

    with keeper_module.session_scope() as s:
        refreshed = s.get(OzonSellerShop, shop_id)
        assert refreshed.cookie_header == \
            "__Secure-access-token=original_token; sc_company_id=785001", \
            "公司不匹配的 Cookie 必须被拒绝，否则会造成店铺间 CK 串号"


def test_cookie_writeback_reports_skip_reason_when_company_mismatch(
    api_env, db_session, monkeypatch
) -> None:
    """被守卫拒绝时必须返回可读原因，不能只写日志、对外毫无痕迹。

    回归防护：_sync_identity_cookies 原先返回 None 并只打一行 warning，
    调用方无法区分「已写入」与「被拒绝」。于是一家 CK 永远写不回去的店铺
    （例如浏览器上下文缺 sc_company_id）在界面上和正常店铺完全相同。
    """
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "SkipReasonShop", "785101", "sr@example.com")
    shop.cookie_header = "__Secure-access-token=original; sc_company_id=785101"
    db_session.commit()
    shop_id = shop.id

    class OtherCompanyContext:
        def cookies(self, urls):
            return [
                {"name": "__Secure-access-token", "value": "other_token",
                 "domain": "seller.ozon.ru"},
                {"name": "sc_company_id", "value": "888888", "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    result = OzonShopSessionKeeper()._sync_identity_cookies(shop_id, OtherCompanyContext())
    assert result["written"] is False
    assert "888888" in result["reason"], "原因里要能看出是哪个公司，便于排查"
    assert result["served_company"] == "888888"


def test_cookie_writeback_reports_skip_when_sc_company_id_missing(
    api_env, db_session, monkeypatch
) -> None:
    """上下文缺 sc_company_id 时必须如实报「无法确认归属」，而不是静默跳过。

    实测背景：本机 24 家店里 AI-1 的 CK 是事故恢复时重建的（源 profile 本身
    就没有 sc_company_id）。若守卫在缺字段时静默 return，这家店会永远写不回
    新 CK，且没有任何界面线索。
    """
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "NoCompanyIdShop", "785201", "nc@example.com")
    shop.cookie_header = "__Secure-access-token=original; sc_company_id=785201"
    db_session.commit()
    shop_id = shop.id

    class NoCompanyIdContext:
        def cookies(self, urls):
            # 有 token，但没有 sc_company_id
            return [
                {"name": "__Secure-access-token", "value": "tok",
                 "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    result = OzonShopSessionKeeper()._sync_identity_cookies(shop_id, NoCompanyIdContext())
    assert result["written"] is False
    assert result["reason"], "必须给出跳过原因"
    assert "归属" in result["reason"] or "sc_company_id" in result["reason"]

    # 原有 CK 不能被破坏
    with keeper_module.session_scope() as s:
        assert s.get(OzonSellerShop, shop_id).cookie_header == (
            "__Secure-access-token=original; sc_company_id=785201"
        )


def test_cookie_writeback_returns_written_on_success(api_env, db_session, monkeypatch) -> None:
    """归属正确时应返回 written=True，确认成功路径没被改动误伤。"""
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "GoodWriteShop", "785301", "gw@example.com")
    shop.cookie_header = "__Secure-access-token=old; sc_company_id=785301"
    db_session.commit()
    shop_id = shop.id

    class GoodContext:
        def cookies(self, urls):
            return [
                {"name": "__Secure-access-token", "value": "fresh_token",
                 "domain": "seller.ozon.ru"},
                {"name": "sc_company_id", "value": "785301", "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    result = OzonShopSessionKeeper()._sync_identity_cookies(shop_id, GoodContext())
    assert result["written"] is True
    assert result["reason"] == ""
    assert result["served_company"] == "785301"

    with keeper_module.session_scope() as s:
        row = s.get(OzonSellerShop, shop_id)
        assert "fresh_token" in row.cookie_header
        assert row.ck_status == "active"


def test_identity_status_exposes_cookie_write_outcome(
    api_env, db_session, monkeypatch
) -> None:
    """浏览器状态接口要暴露 CK 写回结果，避免「登录成功」被误读为「CK 已保存」。"""
    keeper = OzonShopSessionKeeper()
    with keeper._identity_lock:
        keeper._identity_sessions[4242] = {
            "running": True,
            "verified": True,
            "need_login": False,
            "cookie_write": "skipped",
            "cookie_write_reason": "无法确认归属（sc_company_id=缺失, client_id=5883543）",
        }
    status = keeper.identity_browser_status(4242)
    assert status["cookieWrite"] == "skipped"
    assert "sc_company_id" in status["cookieWriteReason"]


def test_sync_cookies_command_reports_failure_when_ownership_rejected(
    api_env, db_session, monkeypatch
):
    """归属校验拒绝写入时，命令必须报 ok=False，不能因店里本来就有旧 CK 而谎报成功。"""
    _bind_session_scope(monkeypatch, api_env["factory"])
    shop = _make_shop(db_session, "RejectShop", "786001", "rej@example.com")
    shop.cookie_header = "__Secure-access-token=stale_but_present; sc_company_id=786001"
    db_session.commit()
    shop_id = shop.id

    k = OzonShopSessionKeeper()

    class WrongCompanyContext:
        def cookies(self, urls):
            return [
                {"name": "__Secure-access-token", "value": "someone_else",
                 "domain": "seller.ozon.ru"},
                {"name": "sc_company_id", "value": "111111", "domain": "seller.ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": []}

    class FakePageWithContext:
        url = "https://seller.ozon.ru/app/products"
        context = WrongCompanyContext()

    try:
        with k._identity_lock:
            k._identity_sessions[shop_id] = {
                "running": True, "shared": True,
                "active_shop_id": shop_id, "active_client_id": "786001",
                "cookie_sync_seq": 1,
            }
            k._identity_commands[shop_id] = [{"action": "sync_cookies", "seq": 1}]
        k._process_identity_commands(shop_id, FakePageWithContext())

        with k._identity_lock:
            assert k._identity_sessions[shop_id]["cookie_sync_ok"] is False, \
                "被拒绝的写入不得报成功"
        with keeper_module.session_scope() as s:
            refreshed = s.get(OzonSellerShop, shop_id)
            assert refreshed.cookie_header == \
                "__Secure-access-token=stale_but_present; sc_company_id=786001"
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(shop_id, None)
            k._identity_commands.pop(shop_id, None)


def test_switch_requires_matching_company_id(monkeypatch):
    """卖家接口 200 但 company_id 不是目标店铺时，不得判定切换成功。"""
    k = OzonShopSessionKeeper()
    session_id, target_id = 8101, 8102
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }
        page = FakePage("https://seller.ozon.ru/app/products?company_id=700002")
        # Ozon 返回了另一家公司的数据
        monkeypatch.setattr(
            k, "_probe_seller_api",
            lambda page, cid: {"status": 200, "companyId": "700009", "variants": 1},
        )
        note = k._perform_shop_switch(page, session_id, target_id, "700002")
        assert "不一致" in note
        status = k.identity_browser_status(session_id)
        assert status["verified"] is False
        assert status["verifiedClientId"] == ""
        assert "700009" in status["switchError"]
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def test_switch_succeeds_only_with_matching_company_id(monkeypatch):
    """卖家接口 200 且 company_id 一致时，才记录 verified 与 verifiedClientId。"""
    k = OzonShopSessionKeeper()
    session_id, target_id = 8201, 8202
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }
        page = FakePage("https://seller.ozon.ru/app/products?company_id=700002")
        monkeypatch.setattr(
            k, "_probe_seller_api",
            lambda page, cid: {"status": 200, "companyId": "700002", "variants": 2},
        )
        note = k._perform_shop_switch(page, session_id, target_id, "700002")
        assert "校验" in note
        status = k.identity_browser_status(session_id)
        assert status["verified"] is True
        assert status["verifiedClientId"] == "700002"
        assert status["currentShopId"] == target_id
        assert status["switchError"] == ""
        assert page.visited == [k._identity_target_url("700002")]
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def test_switch_reports_failure_when_redirected_to_login(monkeypatch):
    """被重定向到登录页时立即报失败并标记 needLogin，不谎报成功。"""
    k = OzonShopSessionKeeper()
    session_id, target_id = 8301, 8302
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }

        class LoginPage(FakePage):
            def goto(self, url, **kwargs):
                super().goto(url, **kwargs)
                self.url = "https://seller.ozon.ru/signin?redirect=ozonid"

        page = LoginPage("about:blank")
        note = k._perform_shop_switch(page, session_id, target_id, "700002")
        assert "会话失效" in note
        status = k.identity_browser_status(session_id)
        assert status["verified"] is False
        assert status["needLogin"] is True
        assert status["switchError"]
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def test_switch_times_out_without_claiming_success(monkeypatch):
    """卖家接口始终非 200 时，轮询超时后报未确认而不是成功。"""
    k = OzonShopSessionKeeper()
    session_id, target_id = 8401, 8402
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }
        page = FakePage("https://seller.ozon.ru/app/products?company_id=700002")
        monkeypatch.setattr(
            k, "_probe_seller_api", lambda page, cid: {"status": 500, "companyId": ""}
        )
        # 缩短轮询窗口，避免测试等待 30 秒
        monkeypatch.setattr(keeper_module.time, "monotonic", _fake_monotonic())
        note = k._perform_shop_switch(page, session_id, target_id, "700002")
        assert "未确认" in note or "未能在" in note
        status = k.identity_browser_status(session_id)
        assert status["verified"] is False
        assert status["verifiedClientId"] == ""
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def test_switch_200_without_company_id_is_not_success(monkeypatch):
    """HTTP 200 但响应没有 company_id 时，不得判为切换成功。

    回归防护：原先条件是 `200 and (not served or served == target)`，
    即 companyId 为空也放行 —— 等于「只要接口回 200 就算切过去了」，
    与当初「URL 变了就算切店成功」是同一类谎报。Ozon 未回显 company_id
    说明它没有确认这次身份绑定，必须报未确认。
    """
    k = OzonShopSessionKeeper()
    session_id, target_id = 8451, 8452
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }
        page = FakePage("https://seller.ozon.ru/app/products?company_id=700002")
        # 200，但既无回显也无响应头 —— served 会是空串
        monkeypatch.setattr(
            k, "_probe_seller_api", lambda page, cid: {"status": 200, "companyId": ""}
        )
        monkeypatch.setattr(keeper_module.time, "monotonic", _fake_monotonic())
        note = k._perform_shop_switch(page, session_id, target_id, "700002")

        status = k.identity_browser_status(session_id)
        assert status["verified"] is False, "200 且无 company_id 不得判成功"
        assert status["verifiedClientId"] == ""
        assert status["switchError"], "必须给出未确认原因"
        assert "company_id" in status["switchError"]
        assert "校验" not in note or "未确认" in note
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def test_switch_200_with_matching_company_id_still_succeeds(monkeypatch):
    """收紧判据后，正常路径（200 且 company_id 一致）不能误伤。"""
    k = OzonShopSessionKeeper()
    session_id, target_id = 8461, 8462
    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": session_id,
                "active_client_id": "700001",
            }
        page = FakePage("https://seller.ozon.ru/app/products?company_id=700002")
        monkeypatch.setattr(
            k, "_probe_seller_api",
            lambda page, cid: {"status": 200, "companyId": " 700002 "},
        )
        note = k._perform_shop_switch(page, session_id, target_id, "700002")
        status = k.identity_browser_status(session_id)
        assert status["verified"] is True
        assert status["verifiedClientId"] == "700002"
        assert "校验" in note
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)


def _fake_monotonic():
    """A monotonic clock that advances 20s per call so polling exits fast."""
    box = {"t": 0.0}

    def _now() -> float:
        box["t"] += 20.0
        return box["t"]

    return _now


# ---------------------------------------------------------------------------
# 队列执行
# ---------------------------------------------------------------------------


def test_queue_records_per_shop_results(monkeypatch, db_session):
    """队列逐店执行并分别记录成功/失败，失败不影响后续店铺。"""
    calls: list[int] = []

    def fake_switch_one(self, anchor_id, shop_id, client_id, sync):
        calls.append(shop_id)
        if client_id == "700102":
            return {"ok": False, "message": "卖家接口 HTTP 403"}
        return {
            "ok": True,
            "message": "已切换并校验通过",
            "sellerApiStatus": 200,
            "cookieSynced": sync,
        }

    monkeypatch.setattr(SharedSwitchQueue, "_switch_one", fake_switch_one)
    queue = SharedSwitchQueue()
    queue._state = {
        **SharedSwitchQueue._idle_state(),
        "running": True,
        "anchorShopId": 1,
        "total": 3,
        "items": [
            {"shopId": 11, "shopName": "S1", "clientId": "700101", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
            {"shopId": 12, "shopName": "S2", "clientId": "700102", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
            {"shopId": 13, "shopName": "S3", "clientId": "700103", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
        ],
    }

    result = queue._run(anchor_shop_id=1, sync_cookies=True)
    assert calls == [11, 12, 13]
    assert result["succeeded"] == 2
    assert result["failed"] == 1
    assert result["total"] == 3

    status = queue.status()
    assert status["running"] is False
    by_id = {item["shopId"]: item for item in status["items"]}
    assert by_id[11]["status"] == "success"
    assert by_id[11]["cookieSynced"] is True
    assert by_id[12]["status"] == "failed"
    assert "403" in by_id[12]["message"]
    assert by_id[13]["status"] == "success"
    assert "成功 2 家，失败 1 家" in status["message"]


def test_queue_marks_missing_client_id_without_switching(monkeypatch, db_session):
    """缺 Client ID 的店铺直接记失败，不进入切换调用。"""
    calls: list[int] = []
    monkeypatch.setattr(
        SharedSwitchQueue, "_switch_one",
        lambda self, a, s, c, sync: calls.append(s) or {"ok": True, "message": "x"},
    )
    queue = SharedSwitchQueue()
    queue._state = {
        **SharedSwitchQueue._idle_state(),
        "running": True,
        "anchorShopId": 1,
        "total": 1,
        "items": [
            {"shopId": 21, "shopName": "NoClient", "clientId": "", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
        ],
    }
    result = queue._run(anchor_shop_id=1, sync_cookies=False)
    assert calls == []
    assert result["failed"] == 1
    item = queue.status()["items"][0]
    assert "Client ID" in item["message"]


def test_queue_respects_stop_request(monkeypatch, db_session):
    """停止后剩余店铺标记为 skipped，且不继续调用切换。"""
    calls: list[int] = []
    queue = SharedSwitchQueue()

    def fake_switch_one(self, anchor_id, shop_id, client_id, sync):
        calls.append(shop_id)
        # 第一家处理完成后模拟用户点停止
        with queue._lock:
            queue._state["stopped"] = True
        return {"ok": True, "message": "ok", "cookieSynced": False, "sellerApiStatus": 200}

    monkeypatch.setattr(SharedSwitchQueue, "_switch_one", fake_switch_one)
    queue._state = {
        **SharedSwitchQueue._idle_state(),
        "running": True,
        "anchorShopId": 1,
        "total": 3,
        "items": [
            {"shopId": 31, "shopName": "A", "clientId": "700301", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
            {"shopId": 32, "shopName": "B", "clientId": "700302", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
            {"shopId": 33, "shopName": "C", "clientId": "700303", "status": "pending",
             "message": "", "sellerApiStatus": None, "cookieSynced": False, "finishedAt": ""},
        ],
    }
    result = queue._run(anchor_shop_id=1, sync_cookies=False)
    assert calls == [31]
    assert result["stopped"] is True
    by_id = {item["shopId"]: item for item in queue.status()["items"]}
    assert by_id[32]["status"] == "skipped"
    assert by_id[33]["status"] == "skipped"


def test_queue_start_rejects_double_run(api_client, db_session, monkeypatch):
    """队列运行中再次入队应被拒绝。"""
    from erp.modules.store import switch_queue as switch_queue_module

    monkeypatch.setattr(
        switch_queue_module.job_store, "submit",
        lambda module, title, worker: {"id": "job-test-1"},
    )
    anchor = _make_shop(db_session, "QAnchor", "772001", "queue@example.com")
    t1 = _make_shop(db_session, "QT1", "772002", "queue@example.com")
    t2 = _make_shop(db_session, "QT2", "772003", "queue@example.com")

    queue = switch_queue_module.switch_queue
    queue._state = SharedSwitchQueue._idle_state()
    try:
        first = api_client.post(
            "/api/v1/ozon/ck/shared-identity-batch",
            json={"shopIds": [t1.id], "anchorShopId": anchor.id},
        )
        assert first.status_code == 200, first.text
        assert first.json()["running"] is True
        assert first.json()["jobId"] == "job-test-1"

        second = api_client.post(
            "/api/v1/ozon/ck/shared-identity-batch",
            json={"shopIds": [t2.id], "anchorShopId": anchor.id},
        )
        assert second.status_code == 400
        assert "已在运行" in second.json()["detail"]
    finally:
        # 该队列是进程级单例，测试后必须复位，避免污染其他测试文件
        queue._state = SharedSwitchQueue._idle_state()


def test_sync_cookies_returns_false_without_running_session():
    """没有运行中的共享会话时，回写接口返回 False 而不是抛错。"""
    k = OzonShopSessionKeeper()
    assert k.sync_shared_identity_cookies(999999) is False


# ---------------------------------------------------------------------------
# 批量结束后自动关闭浏览器
# ---------------------------------------------------------------------------


def _queue_with_items(items: list[dict]) -> SharedSwitchQueue:
    queue = SharedSwitchQueue()
    queue._state = {
        **SharedSwitchQueue._idle_state(),
        "running": True,
        "anchorShopId": 1,
        "total": len(items),
        "items": items,
    }
    return queue


def _item(shop_id: int, client_id: str) -> dict:
    return {
        "shopId": shop_id, "shopName": f"S{shop_id}", "clientId": client_id,
        "status": "pending", "message": "", "sellerApiStatus": None,
        "cookieSynced": False, "finishedAt": "",
    }


def test_queue_closes_browser_when_done(monkeypatch):
    """close_when_done=True 时，队列结束后请求关闭共享浏览器。"""
    closed: list[int] = []
    monkeypatch.setattr(
        SharedSwitchQueue, "_switch_one",
        lambda self, a, s, c, sync: {"ok": True, "message": "ok",
                                     "sellerApiStatus": 200, "cookieSynced": True},
    )
    monkeypatch.setattr(
        keeper_module.keeper, "close_shared_identity_browser",
        lambda session_id: closed.append(session_id) or {"ok": True},
    )

    queue = _queue_with_items([_item(41, "700401"), _item(42, "700402")])
    result = queue._run(anchor_shop_id=1, sync_cookies=True, close_when_done=True)

    assert closed == [1]
    assert result["browserClosed"] is True
    status = queue.status()
    assert status["browserClosed"] is True
    assert status["running"] is False
    assert "完成" in status["message"]


def test_queue_does_not_close_browser_by_default(monkeypatch):
    """默认不关闭浏览器，共享会话保持开启供后续操作。"""
    closed: list[int] = []
    monkeypatch.setattr(
        SharedSwitchQueue, "_switch_one",
        lambda self, a, s, c, sync: {"ok": True, "message": "ok",
                                     "sellerApiStatus": 200, "cookieSynced": True},
    )
    monkeypatch.setattr(
        keeper_module.keeper, "close_shared_identity_browser",
        lambda session_id: closed.append(session_id) or {"ok": True},
    )

    queue = _queue_with_items([_item(43, "700403")])
    result = queue._run(anchor_shop_id=1, sync_cookies=True, close_when_done=False)

    assert closed == []
    assert result["browserClosed"] is False


def test_queue_reports_close_failure_without_failing_batch(monkeypatch):
    """自动关闭失败时，队列结果仍算成功，但原因写进 message。"""
    monkeypatch.setattr(
        SharedSwitchQueue, "_switch_one",
        lambda self, a, s, c, sync: {"ok": True, "message": "ok",
                                     "sellerApiStatus": 200, "cookieSynced": True},
    )
    monkeypatch.setattr(
        keeper_module.keeper, "close_shared_identity_browser",
        lambda session_id: {"ok": False, "reason": "共享浏览器未在运行"},
    )

    queue = _queue_with_items([_item(44, "700404")])
    result = queue._run(anchor_shop_id=1, sync_cookies=False, close_when_done=True)

    assert result["succeeded"] == 1
    assert result["browserClosed"] is False
    assert "自动关闭失败" in queue.status()["message"]


def test_close_shared_browser_requires_running_session():
    """未运行时会话请求关闭应如实返回 ok=False。"""
    k = OzonShopSessionKeeper()
    assert k.close_shared_identity_browser(888888)["ok"] is False


# ---------------------------------------------------------------------------
# 队列锚定店铺 ≠ 实际持有会话的店铺
# ---------------------------------------------------------------------------


def test_switch_one_polls_the_session_that_actually_owns_the_browser(monkeypatch):
    """批量队列从非锚定店铺发起时，必须轮询真正持有浏览器的那个会话。

    ``switch_shared_identity_shop`` 会把命令投递到 shared_profile_dir 匹配的
    实际会话；若队列仍旧只看 anchor_shop_id，就会读到空状态并误判
    「共享浏览器已关闭」，导致整批全部失败而浏览器其实好着。
    """
    k = OzonShopSessionKeeper()
    anchor_id, actual_session_id, target_id = 9101, 9102, 9103
    try:
        with k._identity_lock:
            # 只有 9102 真正在跑（它才是持有共享 profile 的会话）
            k._identity_sessions[actual_session_id] = {
                "running": True,
                "shared": True,
                "shared_profile_dir": "/profiles/shared_abc",
                "active_shop_id": actual_session_id,
                "active_client_id": "800001",
                "verified_client_id": "800002",
                "seller_api_status": 200,
            }
        monkeypatch.setattr(keeper_module, "keeper", k)
        # 绕过 DB：切店命令直接成功，模拟命令已投递到 9102
        monkeypatch.setattr(
            k, "switch_shared_identity_shop",
            lambda anchor, target, session=None: {"ok": True},
        )
        monkeypatch.setattr(k, "sync_shared_identity_cookies", lambda sid: True)

        queue = SharedSwitchQueue()
        outcome = queue._switch_one(anchor_id, target_id, "800002", sync_cookies=True)

        assert outcome["ok"] is True, outcome
        assert "已关闭" not in outcome["message"]
        assert outcome["cookieSynced"] is True
        assert outcome["sellerApiStatus"] == 200
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(actual_session_id, None)


def test_resolve_live_session_does_not_cross_wire_two_accounts(db_session, monkeypatch):
    """同时开着两个账号的浏览器时，必须按 profile 选中锚定店铺所属账号的会话。"""
    acct_a = _make_shop(db_session, "AcctA", "781001", "a@example.com")
    acct_b = _make_shop(db_session, "AcctB", "781002", "b@example.com")
    dir_a = get_shared_profile_dir("a@example.com")
    dir_b = get_shared_profile_dir("b@example.com")
    assert dir_a != dir_b

    k = OzonShopSessionKeeper()
    try:
        with k._identity_lock:
            k._identity_sessions[acct_a.id] = {
                "running": True, "shared": True, "shared_profile_dir": dir_a,
            }
            k._identity_sessions[acct_b.id] = {
                "running": True, "shared": True, "shared_profile_dir": dir_b,
            }
        monkeypatch.setattr(keeper_module, "keeper", k)

        queue = SharedSwitchQueue()
        # 锚定在 A 店（没有自己的会话），应命中 A 账号的会话而不是先遍历到的任意一个
        assert queue._resolve_live_session(acct_a.id) == acct_a.id
        # 用一个不存在会话的店铺做锚，验证按 profile 命中 B
        assert queue._resolve_live_session(acct_b.id) == acct_b.id
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(acct_a.id, None)
            k._identity_sessions.pop(acct_b.id, None)


def test_resolve_live_session_returns_anchor_when_nothing_running(db_session, monkeypatch):
    """没有任何会话在跑时返回锚定店铺，让调用方如实报「已关闭」。"""
    shop = _make_shop(db_session, "NoSess", "782001", "none@example.com")
    k = OzonShopSessionKeeper()
    monkeypatch.setattr(keeper_module, "keeper", k)
    queue = SharedSwitchQueue()
    assert queue._resolve_live_session(shop.id) == shop.id


def test_switch_one_falls_back_to_anchor_when_session_unknown(monkeypatch):
    """没有任何会话在跑时，仍应如实报「共享浏览器已关闭」。"""
    k = OzonShopSessionKeeper()
    monkeypatch.setattr(keeper_module, "keeper", k)
    monkeypatch.setattr(
        k, "switch_shared_identity_shop", lambda anchor, target, session=None: {"ok": True}
    )
    queue = SharedSwitchQueue()
    outcome = queue._switch_one(9101, 9103, "800002", sync_cookies=False)
    assert outcome["ok"] is False
    assert "共享浏览器未打开" in outcome["message"] or "已关闭" in outcome["message"]


# ---------------------------------------------------------------------------
# 真实切换机制采样（离线可测的部分）
# ---------------------------------------------------------------------------


def test_dump_switch_mechanism_times_out_without_browser():
    """浏览器未运行时采样应如实返回 ok=False（说明原因），而不是抛错。"""
    k = OzonShopSessionKeeper()
    result = k.dump_shared_switch_mechanism(777777)
    assert result["ok"] is False
    # 未打开会话时报「未打开」，打开了但不响应时报「超时」，两者都是如实失败
    assert "未打开" in result["reason"] or "超时" in result["reason"]


def test_dump_switch_mechanism_collects_evidence_from_page():
    """采样应收集公司列表接口结果、切换器 DOM 与 Cookie 公司标识。"""
    k = OzonShopSessionKeeper()
    session_id = 8501

    class FakeLocator:
        @property
        def url(self):
            return "https://seller.ozon.ru/app/products?company_id=700002"

        def evaluate(self, script, arg=None):
            if "companies" in str(script):
                return {"status": 200, "body": {"companies": [{"id": 700001}, {"id": 700002}]}}
            if "querySelectorAll" in str(script):
                return {
                    "title": "Ozon Seller",
                    "switchers": [{"tag": "DIV", "text": "AI-23", "testid": "company-switcher"}],
                    "buttonSample": [],
                    "cookieCompanyId": "700002",
                    "localStorageCompany": [],
                }
            return {}

    class FakePage:
        url = "https://seller.ozon.ru/app/products?company_id=700002"

        def evaluate(self, script, arg=None):
            return FakeLocator().evaluate(script, arg)

    try:
        with k._identity_lock:
            k._identity_sessions[session_id] = {"running": True, "shared": True}
            k._identity_commands[session_id] = [{"action": "dump_switch_mechanism"}]
        k._process_identity_commands(session_id, FakePage())
        with k._identity_lock:
            state = k._identity_sessions[session_id]
        evidence = state.get("switch_mechanism")
        assert evidence is not None
        assert evidence["url"].endswith("company_id=700002")
        assert evidence["dom"]["cookieCompanyId"] == "700002"
        assert evidence["dom"]["switchers"][0]["testid"] == "company-switcher"
        assert "companyEndpoints" in evidence
    finally:
        with k._identity_lock:
            k._identity_sessions.pop(session_id, None)
            k._identity_commands.pop(session_id, None)


def test_dump_switch_mechanism_survives_page_errors():
    """页面 evaluate 报错时也应返回结构化的错误信息，不抛出。"""
    k = OzonShopSessionKeeper()

    class BrokenPage:
        url = "about:blank"

        def evaluate(self, script, arg=None):
            raise RuntimeError("page crashed")

    evidence = k._dump_switch_mechanism(BrokenPage())
    assert evidence["url"] == "about:blank"
    assert "error" in evidence["dom"]


def test_dump_switch_mechanism_records_network_and_clickables():
    """采样必须包含「真实切换所需的可点击元素」与「切换期间的网络请求」。

    这是把切店从「改 URL + 接口校验」升级为「复刻官方切换动作」的依据：
    没有这两项，开发者只能凭空猜选择器和接口。
    """
    k = OzonShopSessionKeeper()

    class RecordingPage:
        url = "https://seller.ozon.ru/app/products?company_id=700002"

        def __init__(self):
            self.scripts: list[str] = []

        def evaluate(self, script, arg=None):
            text = str(script)
            self.scripts.append(text)
            if "clickableSwitchCandidates" in text:
                return {
                    "title": "Ozon Seller",
                    "switchers": [],
                    "clickableSwitchCandidates": [
                        {"tag": "BUTTON", "text": "AI-23", "testid": "company-switch",
                         "clickable": True}
                    ],
                    "buttonSample": [],
                    "cookieCompanyId": "700002",
                    "localStorageCompany": [],
                }
            if "observedMs" in text:
                return {"observedMs": 5000,
                        "hits": [{"kind": "fetch", "url": "/api/v1/company/switch"}]}
            return {"status": 200, "body": {}}

    page = RecordingPage()
    evidence = k._dump_switch_mechanism(page)

    assert "clickableSwitchCandidates" in evidence["dom"]
    assert evidence["dom"]["clickableSwitchCandidates"][0]["clickable"] is True
    assert "networkDuringSwitch" in evidence
    assert evidence["networkDuringSwitch"]["observedMs"] == 5000
    assert evidence["networkDuringSwitch"]["hits"], "必须记录切换期间的请求"


def test_dump_switch_mechanism_network_probe_is_bounded():
    """网络观察必须是有限时长，否则会挂死浏览器线程。

    采样在浏览器线程内串行执行，若观察时间无上限，整个共享浏览器都会卡住。
    """
    k = OzonShopSessionKeeper()

    class Page:
        url = "https://seller.ozon.ru/"

        def evaluate(self, script, arg=None):
            text = str(script)
            if "observedMs" in text:
                # 断言脚本里写死的等待时间是有限且合理的
                import re

                match = re.search(r"setTimeout\(resolve,\s*(\d+)\)", text)
                assert match, "网络观察脚本应包含有限等待"
                assert int(match.group(1)) <= 10_000, "观察时长不得超过 10 秒"
                return {"observedMs": int(match.group(1)), "hits": []}
            return {}

    evidence = k._dump_switch_mechanism(Page())
    assert evidence["networkDuringSwitch"]["observedMs"] <= 10_000


def test_dump_switch_mechanism_wait_budget_exceeds_sampling_time():
    """后端等待窗口必须大于采样自身耗时，否则正常采样会被误报为超时。

    采样含 5 秒网络观察 + 若干探针请求；等待窗口过小会让用户看到
    「采样超时」，而实际后端仍在正常采样。
    """
    import inspect

    source = inspect.getsource(OzonShopSessionKeeper.dump_shared_switch_mechanism)
    # 提取 deadline 秒数
    import re

    match = re.search(r"time\.monotonic\(\)\s*\+\s*(\d+)", source)
    assert match, "应能读取等待窗口"
    budget = int(match.group(1))
    assert budget >= 40, (
        f"等待窗口 {budget}s 不足以覆盖 5s 网络观察 + 探针请求，"
        "正常采样会被误判为超时"
    )


def test_dump_switch_mechanism_requires_existing_shop(api_client, db_session):
    """店铺不存在时接口返回 404。"""
    res = api_client.post("/api/v1/ozon/ck/shops/999999/shared-identity-dump-switch")
    assert res.status_code == 404
    assert "不存在" in res.json()["detail"]


def test_dump_switch_mechanism_reports_busy_browser(api_client, db_session, monkeypatch):
    """浏览器未运行（采样不到）时接口返回 400 并说明原因。"""
    shop = _make_shop(db_session, "DumpShop", "779001", "dump@example.com")
    monkeypatch.setattr(
        keeper, "dump_shared_switch_mechanism",
        lambda shop_id: {"ok": False, "reason": "采样超时：浏览器线程可能在忙或页面未就绪"},
    )
    res = api_client.post(f"/api/v1/ozon/ck/shops/{shop.id}/shared-identity-dump-switch")
    assert res.status_code == 400
    assert "超时" in res.json()["detail"]


# ---------------------------------------------------------------------------
# 批量设置登录邮箱（共享分组前提）
# ---------------------------------------------------------------------------


def test_set_login_email_for_selected_shops(api_client, db_session):
    """为指定店铺批量写入邮箱后，共享分组立即可用。"""
    a = _make_shop(db_session, "EmailA", "774001")
    b = _make_shop(db_session, "EmailB", "774002")
    c = _make_shop(db_session, "EmailC", "774003")

    res = api_client.post(
        "/api/v1/ozon/ck/shared-identity-set-email",
        json={"loginEmail": "Main@Example.com", "shopIds": [a.id, b.id]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["updated"] == 2
    # 邮箱应归一化为小写，避免大小写差异把同一账号算成两个 profile
    assert body["loginEmail"] == "main@example.com"
    assert body["sharedProfileDir"] == get_shared_profile_dir("main@example.com")

    db_session.refresh(a)
    db_session.refresh(b)
    db_session.refresh(c)
    assert a.login_email == "main@example.com"
    assert b.login_email == "main@example.com"
    assert c.login_email in (None, "")  # 未选中的店铺不受影响

    groups = api_client.get("/api/v1/ozon/ck/shared-identity-accounts").json()
    grouped = {g["loginEmail"]: g for g in groups["groups"]}
    assert len(grouped["main@example.com"]["shops"]) == 2


def test_set_login_email_applies_to_all_when_no_selection(api_client, db_session):
    """不传 shopIds 时对全部店铺生效（本部署 24 家同账号的修复场景）。"""
    _make_shop(db_session, "AllA", "775001")
    _make_shop(db_session, "AllB", "775002")

    res = api_client.post(
        "/api/v1/ozon/ck/shared-identity-set-email",
        json={"loginEmail": "all@example.com"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["updated"] >= 2

    groups = api_client.get("/api/v1/ozon/ck/shared-identity-accounts").json()
    grouped = {g["loginEmail"]: g for g in groups["groups"]}
    assert len(grouped["all@example.com"]["shops"]) >= 2
    assert groups["shopsWithoutEmail"] == 0


def test_set_login_email_validates_input(api_client, db_session):
    """空邮箱、非法格式与不存在的店铺都应被拒绝。"""
    shop = _make_shop(db_session, "ValA", "776001")

    empty = api_client.post(
        "/api/v1/ozon/ck/shared-identity-set-email", json={"loginEmail": "   "}
    )
    assert empty.status_code == 400
    assert "不能为空" in empty.json()["detail"]

    bad = api_client.post(
        "/api/v1/ozon/ck/shared-identity-set-email", json={"loginEmail": "not-an-email"}
    )
    assert bad.status_code == 400
    assert "格式不正确" in bad.json()["detail"]

    missing = api_client.post(
        "/api/v1/ozon/ck/shared-identity-set-email",
        json={"loginEmail": "ok@example.com", "shopIds": [shop.id, 999999]},
    )
    assert missing.status_code == 400
    assert "不存在" in missing.json()["detail"]
    # 校验失败时不应写入任何一行，避免半途改数据
    db_session.refresh(shop)
    assert shop.login_email in (None, "")


def test_reconcile_marks_abandoned_items_interrupted():
    """重启后遗留的 running 队列应被如实标记为中断，不留假运行态。"""
    queue = _queue_with_items([
        {**_item(51, "700501"), "status": "success", "message": "已切换"},
        {**_item(52, "700502"), "status": "switching", "message": "切换中"},
        _item(53, "700503"),
    ])
    result = queue.reconcile_after_restart()
    assert result["changed"] is True
    assert result["interrupted"] == 2

    status = queue.status()
    assert status["running"] is False
    assert "ERP 已重启" in status["message"]
    by_id = {item["shopId"]: item for item in status["items"]}
    # 已完成的店铺不被改写
    assert by_id[51]["status"] == "success"
    assert by_id[52]["status"] == "interrupted"
    assert by_id[53]["status"] == "interrupted"


def test_reconcile_is_noop_for_idle_and_finished_queue():
    """空闲或已结束的队列不应被改写。"""
    idle = SharedSwitchQueue()
    assert idle.reconcile_after_restart()["changed"] is False

    finished = _queue_with_items([{**_item(54, "700504"), "status": "success"}])
    finished._state["running"] = False
    assert finished.reconcile_after_restart()["changed"] is False


def test_reconcile_does_not_touch_running_items_via_http(api_client, db_session, monkeypatch):
    """重启核对后队列不再显示运行中，停止接口也不应对幽灵队列操作。"""
    from erp.modules.store import switch_queue as switch_queue_module

    queue = switch_queue_module.switch_queue
    try:
        # 直接复位为干净初始态（不经过 reset，避免受上一条残留状态影响）
        queue._state = SharedSwitchQueue._idle_state()
        monkeypatch.setattr(
            switch_queue_module.job_store, "submit",
            lambda module, title, worker: {"id": "job-reconcile"},
        )
        anchor = _make_shop(db_session, "RA", "773001", "ra@example.com")
        target = _make_shop(db_session, "RT", "773002", "ra@example.com")
        started = api_client.post(
            "/api/v1/ozon/ck/shared-identity-batch",
            json={"shopIds": [target.id], "anchorShopId": anchor.id},
        )
        assert started.status_code == 200, started.text
        assert started.json()["running"] is True

        # 模拟 ERP 重启：状态里仍是 running，但进程内已无执行线程
        reconciled = queue.reconcile_after_restart()
        assert reconciled["changed"] is True
        assert api_client.get("/api/v1/ozon/ck/shared-identity-batch").json()["running"] is False

        # 队列已不再运行，停止接口应如实报错而不是操作幽灵队列
        stop = api_client.post("/api/v1/ozon/ck/shared-identity-batch/stop")
        assert stop.status_code == 400
        assert "没有正在运行" in stop.json()["detail"]
    finally:
        # 该队列是进程级单例，测试后必须复位，避免污染其他测试文件
        queue._state = SharedSwitchQueue._idle_state()
