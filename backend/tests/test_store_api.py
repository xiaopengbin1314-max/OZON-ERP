"""store 模块测试：CRUD、掩码、批量、Cookie 绑定、凭据 provider、默认币种接缝。"""
from __future__ import annotations

from erp.modules.pricing import service as pricing_service
from erp.shared.security import decrypt_secret


def test_store_crud_and_masking(api_client, db_session):
    created = api_client.post(
        "/api/stores",
        json={
            "storeId": "123456",
            "alias": "主店铺",
            "currency": "RUB",
            "clientId": "100",
            "apiKey": "super-secret-key",
            "authStatus": "active",
        },
    )
    assert created.status_code == 200, created.text
    store = created.json()
    assert store["storeId"] == "123456"
    assert store["hasApiKey"] is True
    assert store["apiKey"] == "******"
    assert "api_key" not in store
    pk = store["id"]

    duplicate = api_client.post(
        "/api/stores", json={"storeId": "123456", "alias": "重复店铺"}
    )
    assert duplicate.status_code == 400
    assert "已存在" in duplicate.json()["detail"]

    updated = api_client.put(f"/api/stores/{pk}", json={"alias": "改名店铺", "apiKey": ""})
    assert updated.status_code == 200
    # 空 apiKey = 不修改密钥，掩码仍在
    assert updated.json()["alias"] == "改名店铺"
    assert updated.json()["hasApiKey"] is True

    # 明文密钥不落库：解密应还原（用与 client 同库的会话）
    from erp.modules.store.models import Store

    row = db_session.get(Store, pk)
    assert row is not None
    assert row.api_key.startswith("enc$v1$")
    assert decrypt_secret(row.api_key) == "super-secret-key"

    deleted = api_client.delete(f"/api/stores/{pk}")
    assert deleted.status_code == 200
    assert api_client.get("/api/stores").json()["total"] == 0


def test_store_batch_and_groups(api_client):
    ids = []
    for index, group in enumerate(["A组", "A组", "B组"]):
        response = api_client.post(
            "/api/stores",
            json={"storeId": f"s{index}", "alias": f"店铺{index}", "group": group, "notifyOn": index % 2 == 0},
        )
        ids.append(response.json()["id"])

    # 筛选
    by_group = api_client.get("/api/stores", params={"group": "A组"}).json()
    assert by_group["total"] == 2
    by_notify = api_client.get("/api/stores", params={"notify": "on"}).json()
    assert by_notify["total"] == 2

    # 批量移动分组 + 币种
    moved = api_client.put("/api/stores/batch/group", json={"ids": ids, "group": "B组"})
    assert moved.status_code == 200
    currency = api_client.put("/api/stores/batch/currency", json={"ids": ids, "currency": "CNY"})
    assert currency.status_code == 200

    groups = api_client.get("/api/stores/groups").json()
    assert "B组" in groups
    assert "默认" in groups

    listed = api_client.get("/api/stores").json()["list"]
    assert all(s["storeGroup"] == "B组" and s["currency"] == "CNY" for s in listed)

    batch_deleted = api_client.post("/api/stores/batch/delete", json={"ids": ids})
    assert batch_deleted.status_code == 200
    assert api_client.get("/api/stores").json()["total"] == 0


def test_refresh_auth(api_client):
    pk = api_client.post(
        "/api/stores", json={"storeId": "auth1", "alias": "授权测试"}
    ).json()["id"]
    refreshed = api_client.post(f"/api/stores/{pk}/refresh-auth")
    assert refreshed.status_code == 200
    assert api_client.get(f"/api/stores/{pk}").json()["authStatus"] == "active"
    assert api_client.post(f"/api/stores/{pk}/metrics").status_code == 400


def test_store_ck_status_uses_client_id_and_filters(api_client, db_session):
    from erp.modules.store.models import OzonSellerShop
    from erp.modules.store.service import get_default_profile_dir

    store = api_client.post("/api/stores", json={
        "storeId": "ozon-store-1", "alias": "API 店铺", "clientId": "company-1", "apiKey": "api-key"
    }).json()
    db_session.add(OzonSellerShop(
        shop_name="API 店铺", client_id="company-1", api_key="", profile_dir=get_default_profile_dir("company-1"),
        cookie_header="opaque persisted state", ck_status="active",
    ))
    db_session.commit()

    listed = api_client.get("/api/stores").json()["list"]
    assert listed[0]["id"] == store["id"]
    assert listed[0]["ckStatus"] == "有效"
    assert api_client.get("/api/stores", params={"ckStatus": "有效"}).json()["total"] == 1
    assert api_client.get("/api/stores", params={"ckStatus": "已失效"}).json()["total"] == 0


def test_batch_refresh_store_metrics(api_client, monkeypatch):
    from erp.modules.store import service as store_service

    api_client.post("/api/stores", json={"storeId": "m1", "alias": "指标店1", "clientId": "c1", "apiKey": "k1"})
    api_client.post("/api/stores", json={"storeId": "m2", "alias": "指标店2"})
    monkeypatch.setattr(store_service, "fetch_store_metrics", lambda _session, pk: {"metricsError": None} if pk == 1 else {"metricsError": "test"})
    result = api_client.post("/api/stores/refresh-all-metrics")
    assert result.status_code == 200
    assert result.json()["total"] == 2
    assert result.json()["succeeded"] == 1
    assert [row["ok"] for row in result.json()["results"]] == [True, False]


def test_set_seller_cookies_creates_store(api_client):
    cookies = [
        {"name": "sc_company_id", "value": "888777"},
        {"name": "other", "value": "x"},
    ]
    response = api_client.post(
        "/api/stores/set_cookies",
        json={"platform": "ozon", "cookies": __import__("json").dumps(cookies), "source": "extension"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["storeId"] == "888777"
    assert data["cookieCount"] == 2

    # 再绑定一次 → 更新同一店铺
    again = api_client.post(
        "/api/stores/set_cookies",
        json={"platform": "ozon", "cookies": __import__("json").dumps(cookies)},
    ).json()
    assert again["storePk"] == data["storePk"]

    stores = api_client.get("/api/stores").json()["list"]
    assert len(stores) == 1
    assert stores[0]["authType"] == "Cookie授权"
    assert stores[0]["authStatus"] == "active"

    invalid = api_client.post("/api/stores/set_cookies", json={"cookies": "[]"})
    assert invalid.status_code == 400
    no_company = api_client.post(
        "/api/stores/set_cookies",
        json={"cookies": __import__("json").dumps([{"name": "a", "value": "b"}])},
    )
    assert no_company.status_code == 400
    assert "sc_company_id" in no_company.json()["detail"]


def test_shops_lists_for_extension(api_client):
    api_client.post("/api/stores", json={"storeId": "ext1", "alias": "扩展店铺"})
    response = api_client.get("/api/shops/lists", params={"keyword": "扩展"})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    item = data["list"][0]
    assert set(item) == {"id", "storeId", "alias", "currency", "storeGroup", "authStatus", "todayLimit"}


def test_credentials_provider_and_default_currency_seam(api_client, db_session):
    """DB 店铺 → ozon_client 凭据；店铺币种 → pricing 默认币种。"""
    from erp.modules.store import service as store_service
    from erp.shared import ozon_client

    # bootstrap 已把 DB 版 provider 注册到 ozon_client
    assert ozon_client._credentials_provider is not None

    api_client.post(
        "/api/stores",
        json={
            "storeId": "cred-store",
            "alias": "凭据店铺",
            "currency": "CNY",
            "clientId": "8888",
            "apiKey": "key-abc",
            "authStatus": "active",
        },
    )
    db_session.commit()

    client_id, api_key = store_service.get_store_credentials(db_session)
    assert client_id == "8888"
    assert api_key == "key-abc"

    from erp.modules.store.bootstrap import _pricing_default_currency_provider

    assert _pricing_default_currency_provider(db_session) == "CNY"

    # 删除店铺后 provider 返回 None（环境变量兜底路径不受影响）
    api_client.delete(f"/api/stores/{api_client.get('/api/stores').json()['list'][0]['id']}")
    db_session.commit()
    assert store_service.get_store_credentials(db_session) == (None, None)


def test_find_by_store_id_accepts_int(api_client, db_session):
    """store_id 列是 varchar；传 int 不能让 PG 报类型错误。

    回归：`get_store_credentials(session, 3)`（int）曾触发
    「character varying = integer 操作符不存在」，因为 find_by_store_id 直接拿
    原值去比。调用方从 query/JSON 拿到的常常就是 int。
    """
    from erp.modules.store import service as store_service

    created = api_client.post(
        "/api/stores",
        json={
            "storeId": "5883543",
            "alias": "数字ID店铺",
            "currency": "CNY",
            "clientId": "5883543",
            "apiKey": "key-num",
            "authStatus": "active",
        },
    ).json()
    db_session.commit()

    # int 与字符串两种写法都要能查到同一行
    as_int = store_service.find_by_store_id(db_session, 5883543)
    as_str = store_service.find_by_store_id(db_session, "5883543")
    assert as_int is not None and as_str is not None
    assert as_int.id == as_str.id == created["id"]

    # 凭据按 Ozon 店铺 ID（int）取，也要走通
    client_id, api_key = store_service.get_store_credentials(db_session, 5883543)
    assert client_id == "5883543"
    assert api_key == "key-num"

    # 空值不炸
    assert store_service.find_by_store_id(db_session, None) is None
    assert store_service.find_by_store_id(db_session, "") is None


def test_get_store_credentials_accepts_pk_and_ozon_id(api_client, db_session):
    """凭据解析要同时认本地主键与 Ozon 店铺 ID。

    回归：发布任务落库的是本地主键，`_store_creds` 传主键进来；
    老前端传的是 Ozon ID 字符串。只认一种会静默取不到凭据，
    表现为"未配置 Ozon API 凭证"但店铺管理里明明配好了。
    """
    from erp.modules.store import service as store_service

    api_client.post(
        "/api/stores",
        json={
            "storeId": "778899",
            "alias": "双标识店铺",
            "currency": "RUB",
            "clientId": "778899",
            "apiKey": "key-dual",
            "authStatus": "active",
        },
    )
    db_session.commit()
    store = store_service.find_by_store_id(db_session, "778899")

    # 两种标识都必须拿到同一份凭据
    assert store_service.get_store_credentials(db_session, store.id) == ("778899", "key-dual")
    assert store_service.get_store_credentials(db_session, "778899") == ("778899", "key-dual")
    assert store_service.get_store_credentials(db_session, str(store.id)) == ("778899", "key-dual")

    # 不存在的店 → (None, None)，不抛异常
    assert store_service.get_store_credentials(db_session, 999999) == (None, None)
    assert store_service.get_store_credentials(db_session, None) is not None  # 兜底查 active
