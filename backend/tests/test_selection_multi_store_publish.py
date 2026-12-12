"""Tests for multi-store selection asset publishing & quota fill allocation."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from erp.core.database import session_scope
from erp.modules.selection import service as selection_service
from erp.modules.selection.models import SelectionAsset, SelectionSource
from erp.modules.catalog.models import Product
from erp.modules.publish.models import PublishTask, PublishRecord
from erp.modules.store.models import Store


def test_assets_publish_multi_store(db_session, monkeypatch):
    monkeypatch.setattr("erp.modules.publish.service.jobs.submit", lambda *args, **kwargs: {"id": "job"})
    session = db_session
    # Setup test stores
    s1 = Store(id=101, store_id="shop_101", alias="Shop A", auth_status="active")
    s2 = Store(id=102, store_id="shop_102", alias="Shop B", auth_status="active")
    session.add_all([s1, s2])
    session.flush()

    # Setup test assets
    now = datetime.now(timezone.utc)
    a1 = SelectionAsset(id="ast_1", task_name="T1", competitor_sku="SKU1", title="Title 1",
                        category="Электроника", current_price_rub=Decimal("100"), observed_at=now)
    a2 = SelectionAsset(id="ast_2", task_name="T1", competitor_sku="SKU2", title="Title 2",
                        category="Электроника", current_price_rub=Decimal("200"), observed_at=now)
    a3 = SelectionAsset(id="ast_3", task_name="T1", competitor_sku="SKU3", title="Title 3",
                        category="Электроника", current_price_rub=Decimal("300"), observed_at=now)
    session.add_all([a1, a2, a3])
    session.flush()

    # 1. Test quota_fill / partition mode
    targets = [
        {"storeId": 101, "warehouseId": 1001, "stock": 5, "count": 2},
        {"storeId": 102, "warehouseId": 1002, "stock": 10, "count": 1},
    ]
    res = selection_service.assets_publish(
        session, ["ast_1", "ast_2", "ast_3"], targets=targets, mode="quota_fill"
    )
    print("TEST RES:", res)
    assert res["converted"] == 3
    assert len(res["taskIds"]) == 3
    assert len(res["storeSummary"]) == 2
    assert res["storeSummary"][0]["count"] == 2
    assert res["storeSummary"][1]["count"] == 1


def test_assets_publish_full_copy(db_session, monkeypatch):
    monkeypatch.setattr("erp.modules.publish.service.jobs.submit", lambda *args, **kwargs: {"id": "job"})
    session = db_session
    s1 = Store(id=201, store_id="shop_201", alias="Shop X", auth_status="active")
    s2 = Store(id=202, store_id="shop_202", alias="Shop Y", auth_status="active")
    session.add_all([s1, s2])
    session.flush()

    now = datetime.now(timezone.utc)
    a1 = SelectionAsset(id="ast_fc1", task_name="T2", competitor_sku="SKU_FC1", title="FC Title 1",
                        category="Электроника", current_price_rub=Decimal("150"), observed_at=now)
    session.add(a1)
    session.flush()

    targets = [
        {"storeId": 201, "warehouseId": 2001, "stock": 5},
        {"storeId": 202, "warehouseId": 2002, "stock": 8},
    ]
    res = selection_service.assets_publish(
        session, ["ast_fc1"], targets=targets, mode="full_copy"
    )
    assert len(res["taskIds"]) == 2
    assert res["storeSummary"][0]["count"] == 1
    assert res["storeSummary"][1]["count"] == 1
