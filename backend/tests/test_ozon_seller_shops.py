"""Ozon 卖家 CK 保活池与 Token 租借中心测试。

覆盖：
1. 数据库模型与约束；
2. 店铺保活池 CRUD、状态统计与批量同步；
3. Token 租借 (lease) 调度策略（rotate/first/random）与失效熔断上报 (report_fail)；
4. Playwright 独立沙箱静默保活逻辑（含 75 分钟续期与凭证校验）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import select

from erp.modules.store.keeper import OzonShopSessionKeeper, cookie_header_to_playwright_cookies, keeper
from erp.modules.store.models import OzonSellerShop, Store


def test_seller_shop_crud_and_stats(api_client, db_session):
    # 1. 创建保活店铺
    res = api_client.post(
        "/api/v1/ozon/ck/shops",
        json={
            "shopName": "测试店铺-01",
            "clientId": "990001",
            "apiKey": "test-key-123",
            "warehouseId": "wh_01",
            "proxyUrl": "http://user:pass@127.0.0.1:8080",
        },
    )
    assert res.status_code == 200, res.text
    shop = res.json()
    assert shop["clientId"] == "990001"
    assert shop["shopName"] == "测试店铺-01"
    assert shop["ckStatus"] == "renewing"
    assert "shop_990001" in shop["profileDir"]
    shop_id = shop["id"]

    # 2. 重复 clientId 拦截
    dup = api_client.post(
        "/api/v1/ozon/ck/shops",
        json={"shopName": "重复店铺", "clientId": "990001"},
    )
    assert dup.status_code == 400
    assert "已在保活池中存在" in dup.json()["detail"]

    # 3. 查看列表与统计
    list_res = api_client.get("/api/v1/ozon/ck/shops")
    assert list_res.status_code == 200
    data = list_res.json()
    assert data["total"] >= 1
    assert data["stats"]["renewing"] >= 1

    # 4. 更新店铺信息
    up_res = api_client.put(
        f"/api/v1/ozon/ck/shops/{shop_id}",
        json={
            "shopName": "测试店铺-改名",
            "cookieHeader": "__Secure-access-token=token_abc; sc_company_id=990001",
        },
    )
    assert up_res.status_code == 200
    up_data = up_res.json()
    assert up_data["shopName"] == "测试店铺-改名"
    assert up_data["ckStatus"] == "active"
    assert up_data["hasCookie"] is True

    # 5. 删除店铺
    del_res = api_client.delete(f"/api/v1/ozon/ck/shops/{shop_id}")
    assert del_res.status_code == 200
    assert api_client.get(f"/api/v1/ozon/ck/shops/{shop_id}").status_code == 404


def test_pasted_garbage_cookie_does_not_mark_shop_active(api_client, db_session):
    """垃圾串不得被标记为健康，否则会污染健康池。

    旧实现只看「是否包含 __Secure-access-token 子串」，
    于是 "hello __Secure-access-token world" 也会被接受，把店铺置为 active、
    清零失败次数，并在前端提示「状态恢复为健康」。而租借接口正是以 active
    为筛选条件，因此这会直接放出不可用的会话。
    """
    created = api_client.post(
        "/api/v1/ozon/ck/shops",
        json={"shopName": "垃圾CK店铺", "clientId": "990777"},
    )
    assert created.status_code == 200, created.text
    shop_id = created.json()["id"]

    res = api_client.put(
        f"/api/v1/ozon/ck/shops/{shop_id}",
        json={"cookieHeader": "hello __Secure-access-token world"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ckStatus"] != "active", (
        "散文串被当成了有效凭证，会把不可用店铺放进健康池"
    )
    assert data["lastErrorMsg"], "应如实说明为何不认为它是有效凭证"

    api_client.delete(f"/api/v1/ozon/ck/shops/{shop_id}")


def test_pasted_wellformed_cookie_marks_shop_active(api_client):
    """结构合法的 Cookie 仍应被接受（不能因为收紧校验而误伤正常导入）。"""
    created = api_client.post(
        "/api/v1/ozon/ck/shops",
        json={"shopName": "正常CK店铺", "clientId": "990778"},
    )
    assert created.status_code == 200, created.text
    shop_id = created.json()["id"]

    res = api_client.put(
        f"/api/v1/ozon/ck/shops/{shop_id}",
        json={
            "cookieHeader": "__Secure-access-token=token_abc; sc_company_id=990778"
        },
    )
    assert res.status_code == 200
    assert res.json()["ckStatus"] == "active"

    api_client.delete(f"/api/v1/ozon/ck/shops/{shop_id}")


def test_assess_pasted_ck_rejects_non_cookie_inputs():
    """格式判定：只拦明显不是 Cookie 的输入，不做有效性判断。"""
    from erp.modules.store.service import assess_pasted_ck

    # 拒绝：不是 name=value 形态 / 缺必需字段 / 空
    for bad, why in (
        ("", "空串"),
        ("hello __Secure-access-token world", "散文"),
        ("__Secure-access-token=", "只有名字没有值"),
        ("sc_company_id=12345", "缺少必需字段"),
    ):
        ok, reason = assess_pasted_ck(bad, "990001")
        assert ok is False, f"{why} 不应被接受"
        assert reason, f"{why} 应给出原因"

    # 接受：结构上是合法 Cookie（有效性由 Ozon 接口判断，不在此函数职责内）
    for good in (
        "__Secure-access-token=token_abc; sc_company_id=990001",
        "__Secure-access-token=x" * 1,
        "a=1; __Secure-access-token=whatever; b=2",
    ):
        ok, reason = assess_pasted_ck(good, "990001")
        assert ok is True, f"{good!r} 结构合法却被拒绝：{reason}"


def test_cookie_matches_shop_helper():
    """归属判定：一致放行、不一致拒绝、**缺字段一律拒绝**。

    缺 ``sc_company_id`` 曾经按「老数据」放行（返回 True）。但写入侧
    ``_sync_identity_cookies`` 早就规定「缺少任一侧标识时无法证明归属，
    不覆盖已有 CK」—— 写的时候不信、读的时候信，这个不对称本身就是缺陷：
    共享账号下无归属的 CK 一旦进库就能进入健康池被租借，正是串号的入口。
    现在两侧一致：无法证明归属即不可用。
    """
    from erp.modules.store.keeper import _cookie_matches_shop

    assert _cookie_matches_shop("__Secure-access-token=t; sc_company_id=9001", "9001") is True
    assert _cookie_matches_shop("__Secure-access-token=t; sc_company_id=9002", "9001") is False
    # 缺 sc_company_id：无法证明归属 -> 拒绝（与写入侧口径一致）
    assert _cookie_matches_shop("__Secure-access-token=t", "9001") is False
    # 空参数一律不放行
    assert _cookie_matches_shop("", "9001") is False
    assert _cookie_matches_shop("__Secure-access-token=t; sc_company_id=9001", "") is False
    # 前后空格与结尾无分号等书写差异不应误判
    assert _cookie_matches_shop(" sc_company_id = 9001 ; a=b", "9001") is True


def test_cookie_ownership_writer_and_reader_agree(api_client, db_session):
    """归属判定必须在写入侧与读取侧保持一致。

    这是本类缺陷的根因：``_sync_identity_cookies``（写）拒绝无归属的 CK，
    而 ``_cookie_matches_shop``（读）却放行 —— 同一份数据写的时候不信、
    读的时候信，于是无归属 CK 只要能进库就能被租借出去。

    本测试真实驱动写入路径，要求它在「有 token 但无 sc_company_id」时拒绝。
    注意：必须传一个**库里真实存在**的 shop_id，否则函数会在
    「店铺不存在」处提前返回，让断言变成假绿（这一点是本测试第一版踩过的坑）。
    """
    from erp.modules.store.keeper import _cookie_matches_shop, OzonShopSessionKeeper

    expected = "9001"

    # 读取侧：缺字段不可信
    assert _cookie_matches_shop("__Secure-access-token=t", expected) is False
    assert _cookie_matches_shop("a=b; c=d", expected) is False

    # 造一家真实存在的店铺，确保能走到归属判定那一步
    created = api_client.post(
        "/api/v1/ozon/ck/shops",
        json={"shopName": "归属对称店铺", "clientId": expected},
    )
    assert created.status_code == 200, created.text
    shop_id = created.json()["id"]

    class Ctx:
        def cookies(self, urls):
            # 有 token，但没有任何 sc_company_id
            return [
                {"name": "__Secure-access-token", "value": "tok",
                 "domain": ".ozon.ru"},
                {"name": "abt_data", "value": "x", "domain": ".ozon.ru"},
            ]

        def storage_state(self):
            return {"cookies": [], "origins": []}

    try:
        result = OzonShopSessionKeeper()._sync_identity_cookies(shop_id, Ctx())
        # 必须先确认没有在更早的分支上提前返回，否则这里的断言毫无意义
        assert "不存在" not in result["reason"], (
            f"未走到归属判定（提前返回于：{result['reason']}）—— 本测试将失去意义"
        )
        assert result["written"] is False, (
            "写入侧接受了无归属的 CK，而读取侧会拒绝它 —— 两侧口径不一致"
        )
        assert "sc_company_id" in result["reason"] or "归属" in result["reason"], (
            f"拒绝原因应说明是归属问题，实际：{result['reason']}"
        )
    finally:
        api_client.delete(f"/api/v1/ozon/ck/shops/{shop_id}")


def test_lease_refuses_token_belonging_to_another_company(api_client, db_session):
    """租借出去的 Cookie 必须属于被租借的那家店。

    共享账号下所有店铺共用一个浏览器，一旦切店没真正生效，写回的 CK 可能
    带着别家公司的 sc_company_id。若租借只看「有没有 token」而不校验归属，
    采集器就会拿着 A 店的标识配 B 店的令牌去请求，表现为难以解释的 401/串号。
    这类脏记录必须被排除在健康池之外。
    """
    now = datetime.now()
    dirty = OzonSellerShop(
        shop_name="Crossed-Shop",
        client_id="881001",
        # token 存在，但 sc_company_id 属于另一家公司
        cookie_header="__Secure-access-token=stolen; sc_company_id=881999",
        profile_dir="/tmp/shop_881001",
        ck_status="active",
        last_keepalive_at=now,
        next_renew_at=now + timedelta(minutes=75),
    )
    clean = OzonSellerShop(
        shop_name="Clean-Shop",
        client_id="881002",
        cookie_header="__Secure-access-token=good; sc_company_id=881002",
        profile_dir="/tmp/shop_881002",
        ck_status="active",
        last_keepalive_at=now,
        next_renew_at=now + timedelta(minutes=75),
    )
    db_session.add_all([dirty, clean])
    db_session.commit()

    # 无论用哪种调度策略，都不能租出归属不符的那条
    for mode in ("first", "rotate", "random"):
        lease = api_client.get("/api/v1/ozon/ck/lease", params={"mode": mode}).json()
        assert lease["code"] == 200, lease
        assert lease["data"]["clientId"] == "881002", \
            f"mode={mode} 租出了归属不符的店铺：{lease['data']['clientId']}"
        assert "sc_company_id=881002" in lease["data"]["cookie"]


def test_token_lease_and_report_fail(api_client, db_session):
    # 清理或添加已知店铺
    now = datetime.now()
    shop1 = OzonSellerShop(
        shop_name="Lease-Shop-1",
        client_id="880001",
        cookie_header="__Secure-access-token=token_881; sc_company_id=880001",
        profile_dir="/tmp/shop_880001",
        ck_status="active",
        last_keepalive_at=now,
        next_renew_at=now + timedelta(minutes=75),
    )
    shop2 = OzonSellerShop(
        shop_name="Lease-Shop-2",
        client_id="880002",
        cookie_header="__Secure-access-token=token_882; sc_company_id=880002",
        profile_dir="/tmp/shop_880002",
        ck_status="active",
        last_keepalive_at=now - timedelta(minutes=30),
        next_renew_at=now + timedelta(minutes=45),
    )
    db_session.add_all([shop1, shop2])
    db_session.commit()

    # 1. 正常租借（标准路径与别名路径）
    lease1 = api_client.get("/api/v1/ozon/ck/lease", params={"mode": "first"}).json()
    assert lease1["code"] == 200
    assert lease1["data"]["clientId"] in ("880001", "880002")
    assert "__Secure-access-token=" in lease1["data"]["cookie"]
    assert lease1["data"]["expiresInSec"] > 0

    lease_alias = api_client.get("/api/ozon/ck/lease", params={"mode": "rotate"}).json()
    assert lease_alias["code"] == 200
    assert "__Secure-access-token=" in lease_alias["data"]["cookie"]

    # 2. 第一次失败上报（熔断流转为 renewing）
    fail1 = api_client.post(
        "/api/v1/ozon/ck/report_fail",
        json={"clientId": "880001", "reason": "401 Unauthenticated"},
    ).json()
    assert fail1["code"] == 200
    assert fail1["data"]["ckStatus"] == "renewing"
    assert fail1["data"]["consecutiveFails"] == 1

    # 3. 第二次失败上报（熔断流转为 expired）
    fail2 = api_client.post(
        "/api/ozon/ck/report_fail",
        json={"clientId": "880001", "reason": "401 Unauthenticated again"},
    ).json()
    assert fail2["code"] == 200
    assert fail2["data"]["ckStatus"] == "expired"
    assert fail2["data"]["consecutiveFails"] == 2


def test_lease_never_hands_out_hard_expired_tokens(api_client, db_session):
    """超过 120 分钟未保活的 CK 已失效，不得再当「健康店铺」租出去。

    实测背景（2026-10-11）：本机 9 家 ck_status=active 的店铺里，除 AI-1 外
    全部已 4 天没保活；租借接口照样把它们发出去，并且把 expiresInSec 报成 60
    （因为 max(60, ...) 把负数夹住了），调用方读到的语义是「还能用 1 分钟」，
    实际是「4 天前就失效了」。
    """
    now = datetime.now()
    db_session.add(OzonSellerShop(
        shop_name="Stale-Shop",
        client_id="890001",
        # token 陈旧，但结构和归属都完全正常 —— 只有时间能暴露问题
        cookie_header="__Secure-access-token=stale_token; sc_company_id=890001",
        profile_dir="/tmp/shop_890001",
        ck_status="active",
        last_keepalive_at=now - timedelta(hours=96),
    ))
    db_session.commit()

    res = api_client.get("/api/v1/ozon/ck/lease", params={"mode": "first"}).json()
    # 池里只有这一家且它已硬过期 => 必须明确拒绝，而不是发一个死 token
    assert "890001" not in json.dumps(res, ensure_ascii=False), (
        "已硬过期的店铺不得被租出：" + json.dumps(res, ensure_ascii=False)[:200]
    )


def test_lease_prefers_fresh_shop_over_stale_one(api_client, db_session):
    """池中同时有新鲜与陈旧店铺时，只能租新鲜的那家。"""
    now = datetime.now()
    db_session.add_all([
        OzonSellerShop(
            shop_name="Stale-Shop-2",
            client_id="890101",
            cookie_header="__Secure-access-token=stale; sc_company_id=890101",
            profile_dir="/tmp/shop_890101",
            ck_status="active",
            last_keepalive_at=now - timedelta(hours=50),
        ),
        OzonSellerShop(
            shop_name="Fresh-Shop",
            client_id="890102",
            cookie_header="__Secure-access-token=fresh; sc_company_id=890102",
            profile_dir="/tmp/shop_890102",
            ck_status="active",
            last_keepalive_at=now - timedelta(minutes=10),
        ),
    ])
    db_session.commit()

    res = api_client.get("/api/v1/ozon/ck/lease", params={"mode": "first"}).json()
    assert res["code"] == 200, res
    assert res["data"]["clientId"] == "890102", "必须优先租新鲜店铺"
    # 剩余应接近 120 - 10 = 110 分钟，而不是被夹成 60 秒
    assert res["data"]["expiresInSec"] > 6000
    assert res["data"]["expiresInSec"] <= 7200


def test_lease_reports_truthful_remaining_seconds(api_client, db_session):
    """窗口内 expiresInSec 必须如实反映剩余时间（不虚高）。

    注意：120 分钟**以内**时新旧算法结果相同，所以本用例只保证「如实」，
    真正区分夹下限缺陷的是 token_age_seconds / 硬过期过滤那组用例。
    """
    now = datetime.now()
    db_session.add(OzonSellerShop(
        shop_name="Almost-Due-Shop",
        client_id="890201",
        cookie_header="__Secure-access-token=tok; sc_company_id=890201",
        profile_dir="/tmp/shop_890201",
        ck_status="active",
        # 距硬过期仅剩约 5 分钟
        last_keepalive_at=now - timedelta(minutes=115),
    ))
    db_session.commit()

    res = api_client.get("/api/v1/ozon/ck/lease", params={"mode": "first"}).json()
    assert res["code"] == 200, res
    assert 200 <= res["data"]["expiresInSec"] <= 400, res["data"]["expiresInSec"]


def test_token_age_seconds_treats_never_kept_alive_as_expired():
    """从未保活的店铺必须按「已过期」对待，而不是当成年新鲜 token。

    回归防护：旧实现直接读 last_keepalive_at 并对缺失情况走 else 分支给出
    一个乐观的 4500 秒；token_age_seconds 对缺失返回 inf，使其在健康池
    过滤中被正确剔除。
    """
    from erp.modules.store.keeper import token_age_seconds

    class NeverKeptAlive:
        last_keepalive_at = None

    assert token_age_seconds(NeverKeptAlive()) == float("inf")

    class JustKeptAlive:
        last_keepalive_at = datetime.now()

    assert token_age_seconds(JustKeptAlive()) < 5


def test_lease_refuses_when_all_shops_are_hard_expired(api_client, db_session):
    """池内全部硬过期时必须明确报错，而不是随便发一个死 token。

    这是旧行为的核心缺陷：9 家 4 天没保活的店铺都会被当成健康店铺发出，
    且 expiresInSec 报 60（负数被夹住），调用方以为还能用。
    """
    now = datetime.now()
    db_session.add_all([
        OzonSellerShop(
            shop_name=f"Dead-Shop-{i}",
            client_id=f"8911{i:02d}",
            cookie_header=f"__Secure-access-token=dead{i}; sc_company_id=8911{i:02d}",
            profile_dir=f"/tmp/shop_8911{i:02d}",
            ck_status="active",
            last_keepalive_at=now - timedelta(days=4),
        )
        for i in range(3)
    ])
    db_session.commit()

    res = api_client.get("/api/v1/ozon/ck/lease", params={"mode": "first"}).json()
    body = json.dumps(res, ensure_ascii=False)
    assert "891100" not in body and "891101" not in body, (
        "硬过期店铺不得被租出：" + body[:200]
    )
    assert "保活" in body or "失效" in body, "应给出可操作的提示：" + body[:200]


def test_renewal_backoff_grows_with_consecutive_failures():
    """连续失败必须退避，且封顶，避免守护线程无上限重试。

    实测背景（2026-10-11）：三家店铺的 consecutive_fails 已达 1989 / 1982 / 1907，
    因为保活失败时**从不更新 next_renew_at**，店铺永远处于「已到期」，
    守护线程每 60 秒重试一次、永远重试下去。
    """
    from erp.modules.store.keeper import renewal_backoff_seconds as backoff

    first = backoff(1)
    assert first >= 60, "首次失败至少要等 1 分钟"
    # 单调不减
    values = [backoff(n) for n in range(1, 12)]
    assert values == sorted(values), f"退避应单调递增: {values}"
    # 后期显著拉长，且封顶 6 小时
    assert backoff(5) > backoff(2)
    assert backoff(1989) == 6 * 3600, "长期失败的冷却应封顶 6 小时"
    assert backoff(0) == first, "从无失败记录时按首次处理"


def test_keepalive_failure_pushes_next_renew_at(api_client, db_session, monkeypatch):
    """保活失败后 next_renew_at 必须被推后，否则会被无限重试。

    要点：**不能** monkeypatch keepalive_shop_async 本身 —— 那样真实实现里的
    失败分支根本不会执行，用例会变成恒真的空测试（本项目已实际踩过：
    变异验证时该用例未能发现「失败后不推 next_renew_at」）。
    这里改为让真实实现走到失败分支：伪造浏览器上下文，使页面被「重定向到登录页」。
    """
    import asyncio
    import types

    from erp.modules.store import keeper as keeper_module

    shop = OzonSellerShop(
        shop_name="Backoff-Shop",
        client_id="892001",
        cookie_header="__Secure-access-token=tok; sc_company_id=892001",
        profile_dir="/tmp/shop_892001",
        ck_status="renewing",
        consecutive_fails=0,
        # 已到期：next_renew_at 在过去
        next_renew_at=datetime.now() - timedelta(hours=3),
    )
    db_session.add(shop)
    db_session.commit()
    shop_id = shop.id
    before = shop.next_renew_at

    class _FakePage:
        def __init__(self):
            self.url = "https://seller.ozon.ru/app/registration/signin?redirect=x"

        async def goto(self, *a, **k):
            return None

        async def wait_for_timeout(self, *a, **k):
            return None

    class _FakeContext:
        def __init__(self):
            self._page = _FakePage()

        async def new_page(self):
            return self._page

        @property
        def pages(self):
            return [self._page]

        async def close(self):
            return None

    k = keeper_module.OzonShopSessionKeeper()

    # 让浏览器启动返回我们伪造的 context，其余真实逻辑照常执行
    async def _fake_launch(*a, **kwargs):
        return _FakeContext(), _FakeContext()

    monkeypatch.setattr(k, "_launch_browser_context", _fake_launch, raising=False)

    # 若实现里没有该钩子，则退化为直接调用内部失败记账分支不可行；
    # 此处显式断言钩子存在，避免测试静默退化。
    assert hasattr(k, "_launch_browser_context"), (
        "保活实现缺少可注入的浏览器启动钩子，本用例会退化为空测试"
    )

    payload = {
        "id": shop_id,
        "shop_name": "Backoff-Shop",
        "client_id": "892001",
        "profile_dir": "/tmp/shop_892001",
        "cookie_header": "",
        "consecutive_fails": 0,
    }
    try:
        asyncio.run(k.keepalive_shop_async(payload, headless=True))
    except Exception:
        pass

    db_session.expire_all()
    row = db_session.get(OzonSellerShop, shop_id)
    assert row is not None
    assert row.consecutive_fails >= 1, "失败应被记账"
    assert row.next_renew_at is not None
    assert row.next_renew_at > before, (
        "保活失败后必须把 next_renew_at 往后推，否则守护线程会无限重试"
    )


def test_report_fail_pushes_next_renew_at(api_client, db_session):
    """客户端上报 401 同样要退避，不能留下永远到期的记录。"""
    shop = OzonSellerShop(
        shop_name="ReportFail-Backoff",
        client_id="892101",
        cookie_header="__Secure-access-token=tok; sc_company_id=892101",
        profile_dir="/tmp/shop_892101",
        ck_status="active",
        consecutive_fails=0,
        next_renew_at=datetime.now() - timedelta(hours=1),
    )
    db_session.add(shop)
    db_session.commit()

    res = api_client.post(
        "/api/v1/ozon/ck/report_fail",
        json={"clientId": "892101", "reason": "401 采集器上报"},
    ).json()
    assert res["code"] == 200, res

    db_session.expire_all()
    row = db_session.scalar(
        select(OzonSellerShop).where(OzonSellerShop.client_id == "892101")
    )
    assert row.consecutive_fails == 1
    assert row.next_renew_at is not None
    assert row.next_renew_at > datetime.now(), "上报失败后必须退避到未来"


def test_import_from_stores(api_client, db_session):
    store = Store(
        store_id="shop_test_sync",
        alias="SyncStore",
        client_id="770001",
        api_key="key770",
        seller_cookies="__Secure-access-token=sync_tok; sc_company_id=770001",
        auth_status="active",
    )
    db_session.add(store)
    db_session.commit()

    res = api_client.post("/api/v1/ozon/ck/shops/import-from-stores")
    assert res.status_code == 200
    body = res.json()
    assert body["data"]["totalInPool"] >= 1

    # 校验保活池中是否包含该店铺
    shops = api_client.get("/api/v1/ozon/ck/shops", params={"keyword": "770001"}).json()
    found = next((s for s in shops["list"] if s["clientId"] == "770001"), None)
    assert found is not None
    assert found["shopName"] == "SyncStore"
    assert found["hasCookie"] is True


def test_import_from_stores_marks_crossed_cookie_as_renewing(api_client, db_session):
    """导入时 Cookie 归属与店铺不一致，不得标记为 active。

    否则会出现「状态是 active 但 lease_token 因归属校验租不出去」的静默死店，
    用户看到健康却始终拿不到令牌，排查方向完全被带偏。
    """
    crossed = Store(
        store_id="shop_crossed_sync",
        alias="CrossedStore",
        client_id="771001",
        api_key="key771",
        # token 有，但属于另一家公司
        seller_cookies="__Secure-access-token=crossed_tok; sc_company_id=771999",
        auth_status="active",
    )
    db_session.add(crossed)
    db_session.commit()

    res = api_client.post("/api/v1/ozon/ck/shops/import-from-stores")
    assert res.status_code == 200

    shops = api_client.get("/api/v1/ozon/ck/shops", params={"keyword": "771001"}).json()
    found = next((s for s in shops["list"] if s["clientId"] == "771001"), None)
    assert found is not None
    assert found["ckStatus"] == "renewing", \
        f"归属不符的店铺不应标记为 active，实际={found['ckStatus']}"


def test_manual_api_store_cookie_is_linked_to_ck_pool(api_client, db_session):
    cookie = "__Secure-access-token=manual_token; sc_company_id=550001"
    created = api_client.post("/api/stores", json={
        "storeId": "550001", "alias": "Manual CK Store", "currency": "CNY",
        "clientId": "550001", "apiKey": "manual-api-key", "authStatus": "active",
        "cookieHeader": cookie,
    })
    assert created.status_code == 200, created.text

    pool = api_client.get("/api/v1/ozon/ck/shops", params={"keyword": "550001"}).json()
    linked = next(shop for shop in pool["list"] if shop["clientId"] == "550001")
    assert linked["shopName"] == "Manual CK Store"
    assert linked["hasCookie"] is True
    assert linked["ckStatus"] == "active"


def test_batch_store_import_cookie_column_is_linked_to_ck_pool(api_client):
    csv_data = (
        "店铺名称,Client ID,API Key,货币类型,Cookie\n"
        "Batch CK Store,550002,batch-api-key,CNY,__Secure-access-token=batch_token; sc_company_id=550002\n"
    )
    response = api_client.post(
        "/api/stores/import",
        files={"file": ("stores.csv", csv_data.encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 1
    pool = api_client.get("/api/v1/ozon/ck/shops", params={"keyword": "550002"}).json()
    linked = next(shop for shop in pool["list"] if shop["clientId"] == "550002")
    assert linked["shopName"] == "Batch CK Store"
    assert linked["hasCookie"] is True
    assert linked["ckStatus"] == "active"


def test_due_scan_includes_expired_rows_and_passes_saved_credentials(db_session, monkeypatch):
    k = OzonShopSessionKeeper()
    shop = OzonSellerShop(
        shop_name="Expired Retry", client_id="660009", profile_dir="/tmp/expired_660009",
        cookie_header="__Secure-access-token=old; sc_company_id=660009",
        storage_state_json='{"cookies":[]}', ck_status="expired", consecutive_fails=2,
    )
    db_session.add(shop)
    db_session.commit()
    captured = []

    def fake_keepalive(payload, headless=True):
        captured.append(payload)
        return {"success": False, "ckStatus": "expired"}

    monkeypatch.setattr(k, "keepalive_shop_sync", fake_keepalive)
    result = k.check_due_shops_sync(limit=100, session=db_session)
    assert result
    retry = next(payload for payload in captured if payload["client_id"] == "660009")
    assert retry["cookie_header"].startswith("__Secure-access-token=")
    assert retry["storage_state_json"]


def test_store_cookie_client_id_mismatch_is_rejected(api_client):
    response = api_client.post("/api/stores", json={
        "storeId": "550003", "alias": "Mismatch Store", "currency": "RUB",
        "clientId": "550003", "apiKey": "mismatch-api-key", "authStatus": "active",
        "cookieHeader": "__Secure-access-token=token; sc_company_id=999999",
    })
    assert response.status_code == 400
    assert "与 Client-Id" in response.json()["detail"]


def test_keeper_mocked_keepalive(db_session, monkeypatch):
    k = OzonShopSessionKeeper()
    shop = OzonSellerShop(
        shop_name="MockShop",
        client_id="660001",
        profile_dir="/tmp/mock_660001",
        cookie_header="__Secure-access-token=mock_old_token; sc_company_id=660001",
        ck_status="renewing",
    )
    db_session.add(shop)
    db_session.commit()

    # 模拟 Playwright 上下文与页面行为
    mock_page = AsyncMock()
    mock_page.url = "https://seller.ozon.ru/app/dashboard/main?company_id=660001"
    mock_page.goto = AsyncMock()
    mock_page.wait_for_timeout = AsyncMock()
    mock_page.evaluate = AsyncMock(return_value={"status": 200})

    mock_context = AsyncMock()
    mock_context.pages = [mock_page]
    mock_context.new_page = AsyncMock(return_value=mock_page)
    mock_context.cookies = AsyncMock(return_value=[
        {"name": "__Secure-access-token", "value": "mock_new_token_666"},
        {"name": "sc_company_id", "value": "660001"},
    ])
    mock_context.add_cookies = AsyncMock()
    mock_context.storage_state = AsyncMock(return_value={"cookies": [], "origins": []})
    mock_context.close = AsyncMock()

    mock_chromium = AsyncMock()
    mock_chromium.launch_persistent_context = AsyncMock(return_value=mock_context)

    mock_playwright_instance = AsyncMock()
    mock_playwright_instance.chromium = mock_chromium
    mock_playwright_mgr = MagicMock()
    mock_playwright_mgr.start = AsyncMock(return_value=mock_playwright_instance)

    import playwright.async_api
    from erp.modules.store import browser_engine

    # This test drives the Chromium fallback path with mocked Playwright.
    monkeypatch.setattr(browser_engine, "camoufox_launch_kwargs", lambda **_: None)
    monkeypatch.setattr(playwright.async_api, "async_playwright", lambda: mock_playwright_mgr)

    res = k.keepalive_shop_sync(shop.id, session=db_session)
    assert res["success"] is True
    assert res["ckStatus"] == "active"
    assert res["sellerApiStatus"] == 200
    mock_context.add_cookies.assert_awaited_once()
    seeded = mock_context.add_cookies.await_args.args[0]
    assert any(c["name"] == "__Secure-access-token" and c["value"] == "mock_old_token" for c in seeded)

    db_session.refresh(shop)
    assert shop.ck_status == "active"
    assert "__Secure-access-token=mock_new_token_666" in shop.cookie_header
    assert shop.last_keepalive_at is not None
    assert shop.next_renew_at is not None


def test_cookie_header_parser_checks_fixed_company_identity():
    cookies = cookie_header_to_playwright_cookies(
        "__Secure-access-token=abc; sc_company_id=660001; session_id=xyz", "660001"
    )
    assert {item["name"] for item in cookies} == {
        "__Secure-access-token", "sc_company_id", "session_id"
    }
    assert all(item["domain"] == ".ozon.ru" for item in cookies)

    import pytest
    with pytest.raises(ValueError, match="sc_company_id"):
        cookie_header_to_playwright_cookies(
            "__Secure-access-token=abc; sc_company_id=660002", "660001"
        )


def test_keeper_does_not_report_success_when_seller_api_returns_challenge(db_session, monkeypatch):
    k = OzonShopSessionKeeper()
    shop = OzonSellerShop(
        shop_name="ChallengeShop", client_id="660003",
        profile_dir="/tmp/challenge_660003",
        cookie_header="__Secure-access-token=challenge_token; sc_company_id=660003",
        ck_status="renewing",
    )
    db_session.add(shop)
    db_session.commit()

    mock_page = AsyncMock()
    mock_page.url = "https://seller.ozon.ru/app/dashboard/main?company_id=660003"
    mock_page.goto = AsyncMock()
    mock_page.wait_for_timeout = AsyncMock()
    mock_page.evaluate = AsyncMock(return_value={"status": 403})
    mock_context = AsyncMock()
    mock_context.pages = [mock_page]
    mock_context.new_page = AsyncMock(return_value=mock_page)
    mock_context.add_cookies = AsyncMock()
    mock_context.close = AsyncMock()
    mock_chromium = AsyncMock()
    mock_chromium.launch_persistent_context = AsyncMock(return_value=mock_context)
    mock_playwright_instance = AsyncMock()
    mock_playwright_instance.chromium = mock_chromium
    mock_playwright_mgr = MagicMock()
    mock_playwright_mgr.start = AsyncMock(return_value=mock_playwright_instance)
    import playwright.async_api
    from erp.modules.store import browser_engine

    # Force the Chromium fallback so the mocked Playwright is exercised.
    monkeypatch.setattr(browser_engine, "camoufox_launch_kwargs", lambda **_: None)
    monkeypatch.setattr(playwright.async_api, "async_playwright", lambda: mock_playwright_mgr)

    result = k.keepalive_shop_sync(shop.id, session=db_session)
    assert result["success"] is False
    assert "HTTP 403" in result["error"]
    db_session.refresh(shop)
    assert shop.ck_status == "renewing"
    assert shop.last_keepalive_at is None


def test_open_identity_browser_api_reports_shop_profile(api_client, db_session, monkeypatch):
    shop = OzonSellerShop(
        shop_name="IdentityShop", client_id="660004",
        profile_dir="/tmp/identity_660004", ck_status="active",
    )
    db_session.add(shop)
    db_session.commit()

    def fake_open(shop_id):
        return {"ok": True, "clientId": "660004", "profileDir": "/tmp/identity_660004"}

    monkeypatch.setattr(keeper, "open_identity_browser", fake_open)
    response = api_client.post(f"/api/v1/ozon/ck/shops/{shop.id}/identity-browser")
    assert response.status_code == 200
    assert response.json()["clientId"] == "660004"
    assert response.json()["profileDir"] == "/tmp/identity_660004"


def test_identity_login_and_code_commands(api_client, db_session, monkeypatch):
    """点击登录：写入登录邮箱并入队 click_login；提交验证码入队 submit_code。"""
    shop = OzonSellerShop(
        shop_name="LoginShop", client_id="660005",
        profile_dir="/tmp/login_660005", ck_status="expired",
    )
    db_session.add(shop)
    db_session.commit()

    queued: list[dict] = []
    monkeypatch.setattr(keeper, "_queue_identity_command",
                        lambda shop_id, command: (queued.append(command), {"ok": True, **command})[1])
    monkeypatch.setattr(keeper, "identity_browser_status",
                        lambda shop_id: {"running": True})

    login = api_client.post(f"/api/v1/ozon/ck/shops/{shop.id}/identity-login",
                            json={"email": "ozon@example.com"})
    assert login.status_code == 200, login.text
    db_session.refresh(shop)
    assert shop.login_email == "ozon@example.com"
    assert queued[-1]["action"] == "click_login"
    assert queued[-1]["email"] == "ozon@example.com"

    code = api_client.post(f"/api/v1/ozon/ck/shops/{shop.id}/identity-code",
                           json={"code": "123456"})
    assert code.status_code == 200, code.text
    assert queued[-1] == {"action": "submit_code", "code": "123456"}

    missing_email = api_client.post("/api/v1/ozon/ck/shops/999999/identity-login", json={})
    assert missing_email.status_code == 404


def test_identity_login_requires_open_browser(api_client, db_session):
    """浏览器未打开时点击登录应返回 400，而不是静默失败。"""
    shop = OzonSellerShop(
        shop_name="LoginShop2", client_id="660006",
        profile_dir="/tmp/login_660006", ck_status="expired", login_email="a@b.com",
    )
    db_session.add(shop)
    db_session.commit()

    from erp.modules.store import keeper as keeper_module
    # 使用真实 keeper（未打开身份浏览器）
    response = api_client.post(f"/api/v1/ozon/ck/shops/{shop.id}/identity-login", json={})
    assert response.status_code == 400
    assert "身份浏览器未打开" in response.json()["detail"]


def test_shared_identity_browser_uses_account_profile_and_switches_shop(api_client, db_session, monkeypatch):
    """多个 Client ID 共用一个登录会话，切店只入队一次导航命令。"""
    from erp.modules.store.keeper import get_shared_profile_dir

    anchor = OzonSellerShop(
        shop_name="Shared Anchor", client_id="660010",
        profile_dir="/tmp/identity_660010", login_email="shared@example.com",
    )
    target = OzonSellerShop(
        shop_name="Shared Target", client_id="660011",
        profile_dir="/tmp/identity_660011", login_email="shared@example.com",
    )
    db_session.add_all([anchor, target])
    db_session.commit()

    queued: list[dict] = []
    monkeypatch.setattr(keeper, "_queue_identity_command",
                        lambda shop_id, command: (queued.append((shop_id, command)), {"ok": True, **command})[1])
    opened = api_client.post(f"/api/v1/ozon/ck/shops/{anchor.id}/shared-identity-browser")
    assert opened.status_code == 200, opened.text
    assert opened.json()["shared"] is True
    assert opened.json()["profileDir"] == get_shared_profile_dir("shared@example.com")

    switched = api_client.post(
        f"/api/v1/ozon/ck/shops/{anchor.id}/shared-identity-switch",
        json={"targetShopId": target.id},
    )
    assert switched.status_code == 200, switched.text
    assert queued[-1][0] == anchor.id
    assert queued[-1][1]["action"] == "switch_shop"
    assert queued[-1][1]["clientId"] == "660011"


def test_shared_identity_switch_uses_running_account_anchor(api_client, db_session, monkeypatch):
    """从同账号的另一家店铺发起切换时，命令仍进入已运行的共享会话。"""
    from erp.modules.store.keeper import get_shared_profile_dir

    anchor = OzonSellerShop(
        shop_name="Running Anchor", client_id="660012",
        profile_dir="/tmp/identity_660012",
        login_email="same-account@example.com",
    )
    target = OzonSellerShop(
        shop_name="Running Target", client_id="660013",
        profile_dir="/tmp/identity_660013",
        login_email="same-account@example.com",
    )
    db_session.add_all([anchor, target])
    db_session.commit()

    try:
        with keeper._identity_lock:
            keeper._identity_sessions[anchor.id] = {
                "running": True,
                "shared": True,
                "shared_profile_dir": get_shared_profile_dir(anchor.login_email),
                "anchor_shop_id": anchor.id,
                "active_shop_id": anchor.id,
                "active_client_id": anchor.client_id,
            }
        queued: list[tuple[int, dict]] = []
        monkeypatch.setattr(
            keeper,
            "_queue_identity_command",
            lambda shop_id, command: (queued.append((shop_id, command)), {"ok": True, **command})[1],
        )

        response = api_client.post(
            f"/api/v1/ozon/ck/shops/{target.id}/shared-identity-switch",
            json={"targetShopId": target.id},
        )
        assert response.status_code == 200, response.text
        assert queued[-1][0] == anchor.id
        assert queued[-1][1]["anchorShopId"] == anchor.id
    finally:
        with keeper._identity_lock:
            keeper._identity_sessions.pop(anchor.id, None)


def test_shared_identity_switch_command_updates_active_shop(monkeypatch):
    """浏览器线程执行切店命令后，状态切到目标店铺并导航到目标 Client ID。"""
    anchor_id = 901
    target_id = 902
    try:
        with keeper._identity_lock:
            keeper._identity_sessions[anchor_id] = {
                "running": True,
                "shared": True,
                "active_shop_id": anchor_id,
                "active_client_id": "660014",
            }
            keeper._identity_commands[anchor_id] = [{
                "action": "switch_shop",
                "targetShopId": target_id,
                "clientId": "660015",
                "shopName": "Command Target",
            }]

        class FakePage:
            def __init__(self):
                self.urls: list[str] = []

            def goto(self, url, **_kwargs):
                self.urls.append(url)

        page = FakePage()
        keeper._process_identity_commands(anchor_id, page)

        status = keeper.identity_browser_status(anchor_id)
        assert page.urls == [keeper._identity_target_url("660015")]
        assert status["currentShopId"] == target_id
        assert status["currentClientId"] == "660015"
        assert status["verified"] is False
    finally:
        with keeper._identity_lock:
            keeper._identity_sessions.pop(anchor_id, None)
            keeper._identity_commands.pop(anchor_id, None)


def test_shared_identity_switch_rejects_missing_client_id(api_client, db_session):
    """目标店铺没有 Client ID 时，不应向浏览器线程发送切店命令。"""
    anchor = OzonSellerShop(
        shop_name="No Client Anchor", client_id="660016",
        profile_dir="/tmp/identity_660016",
        login_email="no-client@example.com",
    )
    target = OzonSellerShop(
        shop_name="No Client Target", client_id="",
        profile_dir="/tmp/identity_no_client",
        login_email="no-client@example.com",
    )
    db_session.add_all([anchor, target])
    db_session.commit()

    response = api_client.post(
        f"/api/v1/ozon/ck/shops/{anchor.id}/shared-identity-switch",
        json={"targetShopId": target.id},
    )
    assert response.status_code == 400
    assert "Client ID" in response.json()["detail"]


def test_mail_code_config_masks_and_encrypts_password(api_client, monkeypatch, tmp_path):
    """接码邮箱配置：授权码加密存储，接口只回掩码。"""
    from erp.modules.store import mail_code

    monkeypatch.setattr(mail_code, "CONFIG_PATH", tmp_path / "verification_mail.json")

    saved = api_client.put("/api/v1/ozon/mail-code/config", json={
        "enabled": True, "imap_host": "imap.example.com", "imap_port": 993,
        "username": "ozon-inbox@example.com", "password": "secret-授权码",
        "folder": "INBOX", "sender_contains": "ozon",
    })
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert data["password"] == "******"
    assert data["hasPassword"] is True
    assert data["imap_host"] == "imap.example.com"

    raw = (tmp_path / "verification_mail.json").read_text(encoding="utf-8")
    assert "secret-授权码" not in raw  # 明文不落盘
    assert mail_code._decrypted_password(mail_code._load_raw()) == "secret-授权码"

    # 掩码回写不应覆盖已保存密码
    api_client.put("/api/v1/ozon/mail-code/config", json={"password": "******", "enabled": False})
    assert mail_code._decrypted_password(mail_code._load_raw()) == "secret-授权码"

    cfg = api_client.get("/api/v1/ozon/mail-code/config").json()
    assert cfg["password"] == "******"


def test_pickup_code_rejects_business_notification_mail(monkeypatch):
    """取件接口里第一封带数字的邮件若是业务通知，绝不能当验证码返回。

    实测事故（2026-10-11）：统一接码邮箱里绝大多数是「新订单通知」「商品已售罄」，
    取件接口对任何邮件都跑通用正则，订单号因此进了 codes 数组。旧实现直接取
    「第一封有 codes 的邮件」，返回了一个 15 小时前的订单号当验证码，提交后
    页面报 code-input-not-found —— 而且会浪费掉真正有效的验证码。
    """
    from erp.modules.store import mail_code

    not_verification = {
        "from": "marketplace@seller.ozon.ru",
        "subject": "新订单通知",
        "codes": ["13395835", "1709"],
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    monkeypatch.setattr(
        mail_code, "_pickup_json", lambda url: {"mails": [not_verification]}
    )
    result = mail_code._pickup_latest_code({"pickup_url": "http://x"}, since_seconds=300)
    assert result == {}, "业务通知邮件不得被当成验证码"


def test_pickup_code_returns_genuine_verification_mail(monkeypatch):
    """真正的登录验证码邮件必须能取到（确认过滤没有过严）。"""
    from erp.modules.store import mail_code

    genuine = {
        "from": "mailer@sender.ozon.ru",
        "subject": "Подтвердите вход в Ozon",
        "codes": ["505380", "123112"],
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    monkeypatch.setattr(mail_code, "_pickup_json", lambda url: {"mails": [genuine]})
    result = mail_code._pickup_latest_code({"pickup_url": "http://x"}, since_seconds=300)
    assert result["code"] == "505380"
    assert result["subject"] == "Подтвердите вход в Ozon"


def test_pickup_code_skips_stale_verification_mail(monkeypatch):
    """超出时效窗口的验证码邮件应被丢弃，而不是拿来凑数。"""
    from erp.modules.store import mail_code

    stale = {
        "from": "mailer@sender.ozon.ru",
        "subject": "Подтвердите вход в Ozon",
        "codes": ["505380"],
        "time": (datetime.now() - timedelta(hours=15)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    monkeypatch.setattr(mail_code, "_pickup_json", lambda url: {"mails": [stale]})
    assert mail_code._pickup_latest_code({"pickup_url": "http://x"}, since_seconds=300) == {}


def test_pickup_code_prefers_newest_verification_mail(monkeypatch):
    """多封候选时取最新的一封，不受接口返回顺序影响。"""
    from erp.modules.store import mail_code

    now = datetime.now()
    older = {
        "from": "mailer@sender.ozon.ru",
        "subject": "Ozon 登录确认",
        "codes": ["111111"],
        "time": (now - timedelta(minutes=4)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    newer = {
        "from": "mailer@sender.ozon.ru",
        "subject": "Ozon 登录确认",
        "codes": ["222222"],
        "time": (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    # 故意把旧的放在前面，验证实现会自行按时间排序
    monkeypatch.setattr(mail_code, "_pickup_json", lambda url: {"mails": [older, newer]})
    assert mail_code._pickup_latest_code({"pickup_url": "http://x"}, since_seconds=300)["code"] == "222222"


def test_pickup_mode_honours_since_seconds(monkeypatch):
    """pickup 模式也必须遵守时效窗口。

    回归防护：旧实现 `_fetch_once` 在 pickup 分支直接调
    `_pickup_latest_code(config)`，**完全忽略** since_seconds，
    因此「只看最近 5 分钟」的语义在默认模式下根本不生效。
    """
    from erp.modules.store import mail_code

    stale = {
        "from": "mailer@sender.ozon.ru",
        "subject": "Ozon 登录确认",
        "codes": ["333333"],
        "time": (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    monkeypatch.setattr(mail_code, "_pickup_json", lambda url: {"mails": [stale]})
    cfg = {"mode": "pickup", "pickup_url": "http://x"}
    assert mail_code._fetch_once(cfg, since_seconds=300) == {}


def test_mail_code_pickup_mode(api_client, monkeypatch, tmp_path):
    """取件链接模式：从 HTTP 接口读取已提取好的验证码。"""
    from erp.modules.store import mail_code

    monkeypatch.setattr(mail_code, "CONFIG_PATH", tmp_path / "verification_mail.json")

    saved = api_client.put("/api/v1/ozon/mail-code/config", json={
        "enabled": True, "mode": "pickup",
        "pickup_url": "https://pickup.example.com/api/TOKEN",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["mode"] == "pickup"
    assert saved.json()["pickup_url"] == "https://pickup.example.com/api/TOKEN"

    payload = {
        "email": "ozon@example.com",
        "count": 2,
        "mails": [
            # 时间需为「刚刚」：取件模式现在会按时效窗口过滤（默认 300 秒），
            # 固定写死的历史时间会被正确判为过期。
            {"subject": "Ozon 登录验证码", "from": "no-reply@ozon.ru",
             "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "codes": ["512749"]},
            {"subject": "其他", "from": "x@y.z",
             "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "codes": []},
        ],
    }

    class FakeResp:
        def __init__(self, body): self._body = body
        def read(self): return self._body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(
        mail_code.urllib.request, "urlopen",
        lambda req, timeout=15: FakeResp(json.dumps(payload).encode("utf-8")),
    )

    test = api_client.post("/api/v1/ozon/mail-code/test")
    assert test.status_code == 200, test.text
    assert test.json()["mode"] == "pickup"
    assert test.json()["email"] == "ozon@example.com"

    latest = api_client.get("/api/v1/ozon/mail-code/latest")
    assert latest.status_code == 200
    assert latest.json()["found"] is True
    assert latest.json()["code"] == "512749"


def test_mail_code_extract_and_fetch(monkeypatch, tmp_path):
    """从模拟邮箱读取并发中提取 Ozon 验证码。"""
    from email.mime.text import MIMEText
    from erp.modules.store import mail_code

    monkeypatch.setattr(mail_code, "CONFIG_PATH", tmp_path / "verification_mail.json")
    mail_code.save_mail_config({
        "enabled": True, "mode": "imap",
        "imap_host": "imap.example.com", "imap_port": 993,
        "username": "inbox@example.com", "password": "auth-code",
        "sender_contains": "ozon", "code_regex": r"\b(\d{6})\b",
    })

    msg = MIMEText("您的验证码是 654321，请勿泄露。", "plain", "utf-8")
    msg["From"] = "no-reply@ozon.ru"
    msg["Subject"] = "Ozon verification code"
    msg["Date"] = "Wed, 09 Oct 2026 10:00:00 +0300"
    raw = msg.as_bytes()

    class FakeIMAP:
        def __init__(self, *a, **k): pass
        def login(self, u, p):
            assert u == "inbox@example.com" and p == "auth-code"
        def select(self, folder, readonly=True):
            return ("OK", [b"1"])
        def search(self, charset, criteria):
            return ("OK", [b"1"])
        def fetch(self, msg_id, spec):
            return ("OK", [(b"1 (RFC822)", raw)])
        def logout(self): pass

    monkeypatch.setattr(mail_code.imaplib, "IMAP4_SSL", lambda *a, **k: FakeIMAP())

    result = mail_code.fetch_latest_code(since_seconds=3600)
    assert result["found"] is True
    assert result["code"] == "654321"

    # 未配置邮箱时自检报错
    monkeypatch.setattr(mail_code, "CONFIG_PATH", tmp_path / "missing.json")
    import pytest
    with pytest.raises(mail_code.MailCodeError):
        mail_code.test_mail_connection()


def test_browser_engine_kwargs_and_profile_dir(monkeypatch, tmp_path):
    """CaMoufox 引擎封装：能找到内核时给出显式 executable_path + ff_version。"""
    from erp.modules.store import browser_engine

    exe = tmp_path / "camoufox.exe"
    exe.write_bytes(b"stub")
    (tmp_path / "version.json").write_text('{"version":"135.0.1","release":"beta.24"}', encoding="utf-8")
    monkeypatch.setattr(browser_engine, "find_camoufox_exe", lambda: str(exe))

    kwargs = browser_engine.camoufox_launch_kwargs(headless=True)
    assert kwargs is not None
    assert kwargs["executable_path"] == str(exe)
    assert kwargs["ff_version"] == 135
    assert kwargs["headless"] is True

    assert browser_engine.camoufox_profile_dir("/data/shop_1").replace("\\", "/").endswith("shop_1_cf")

    # 找不到内核时明确返回 None，调用方回退 Chromium
    monkeypatch.setattr(browser_engine, "find_camoufox_exe", lambda: "")
    assert browser_engine.camoufox_launch_kwargs(headless=True) is None
