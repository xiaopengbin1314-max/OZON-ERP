"""Online-list projection of durable optimizer state. No upstream calls."""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from erp.modules.content_optimizer.listing_status import list_statuses
from erp.modules.content_optimizer.models import ContentOptimizeGroup, ContentOptimizeItem, ContentOptimizeRecord
from erp.modules.online_products import service

AT = datetime(2026, 12, 7, 15, 48, 22)


def _product(db, number, offer, *, score=50):
    return service.upsert(db, {"store_id": 1, "ozon_product_id": number, "ozon_offer_id": offer,
                               "sku": offer, "title": offer, "content_score": score})


def _record(db, product, status, *, at=AT, finished=True, **overrides):
    identity = {"store_id": product["storeId"], "ozon_product_id": product["ozonProductId"],
                "offer_id": product["ozonOfferId"], "sku": product["sku"]}
    row = ContentOptimizeRecord(**(identity | overrides), status=status, started_at=at,
                                finished_at=at if finished else None)
    db.add(row)
    db.flush()
    return row.id


def _listing(client, **params):
    response = client.get('/api/online-products', params=params)
    assert response.status_code == 200
    return {row["id"]: row["optimizationStatus"] for row in response.json()["list"]}


def test_status_uses_latest_exact_identity_not_the_ozon_score(api_client, db_session):
    done = _product(db_session, '1001', 'offer-one')
    pending = _product(db_session, '1002', 'offer-two', score=100)
    no_attempt = _product(db_session, '1003', 'offer-two', score=100)
    done_id = _record(db_session, done, 'done')
    _record(db_session, pending, 'done', at=AT - timedelta(days=1))
    pending_id = _record(db_session, pending, 'pending_submission')
    for different_identity in ({"store_id": 2}, {"ozon_product_id": '1004'}, {"offer_id": 'previous-offer'}):
        _record(db_session, done, 'failed', at=AT + timedelta(seconds=1), **different_identity)
    db_session.commit()

    rows = _listing(api_client)
    assert rows[done['id']] == {"status": 'done', "at": '2026-12-07 15:48:22', "recordId": done_id}
    assert rows[pending['id']] == {"status": 'pending_submission', "at": '2026-12-07 15:48:22', "recordId": pending_id}
    assert rows[no_attempt['id']] == {"status": 'not_run', "at": None, "recordId": None}
    assert _listing(api_client, keyword='offer-one', pageSize=1) == {done['id']: rows[done['id']]}


def test_durable_queue_and_interruption_override_old_or_stale_history(api_client, db_session):
    queued = _product(db_session, '1001', 'offer-queued')
    interrupted = _product(db_session, '1002', 'offer-interrupted')
    unmatched = _product(db_session, '1003', 'offer-new')
    _record(db_session, queued, 'done', at=AT - timedelta(days=1))
    interrupted_record = _record(db_session, interrupted, 'writing', finished=False)
    stop = AT + timedelta(seconds=40)
    db_session.add_all([ContentOptimizeGroup(id='queued-group', status='running', started_at=AT),
                        ContentOptimizeGroup(id='old-group', status='interrupted', started_at=AT, finished_at=stop)])
    db_session.flush()
    db_session.add_all([
        ContentOptimizeItem(group_id='queued-group', product_id=queued['id'], sku=queued['sku'],
                            offer_id=queued['ozonOfferId'], status='pending'),
        ContentOptimizeItem(group_id='old-group', product_id=interrupted['id'], sku=interrupted['sku'],
                            offer_id=interrupted['ozonOfferId'], record_id=interrupted_record, status='interrupted'),
        ContentOptimizeItem(group_id='queued-group', product_id=unmatched['id'], sku=unmatched['sku'],
                            offer_id='offer-old', status='pending'),
    ])
    db_session.commit()

    rows = _listing(api_client)
    assert rows[queued['id']] == {"status": 'queued', "at": '2026-12-07 15:48:22', "recordId": None}
    assert rows[interrupted['id']] == {"status": 'interrupted', "at": '2026-12-07 15:49:02', "recordId": interrupted_record}
    assert rows[unmatched['id']]['status'] == 'not_run'


def test_status_carries_projected_score_until_ozon_resyncs(api_client, db_session):
    import json

    projected = _product(db_session, '2001', 'offer-projected')
    synced = _product(db_session, '2002', 'offer-synced')
    plain = _product(db_session, '2003', 'offer-plain')
    plan = json.dumps({"scorePlan": {"before": 87.0, "expected": 100.0}})
    projected_id = _record(db_session, projected, 'done', rating_before=87.0, report_after=plan)
    synced_id = _record(db_session, synced, 'done', rating_before=62.5, rating_after=87.5, report_after=plan)
    plain_id = _record(db_session, plain, 'done')
    db_session.commit()

    rows = _listing(api_client)
    assert rows[projected['id']] == {"status": 'done', "at": '2026-12-07 15:48:22', "recordId": projected_id,
                                     "scoreBefore": 87.0, "scoreExpected": 100.0, "scoreSynced": False}
    assert rows[synced['id']] == {"status": 'done', "at": '2026-12-07 15:48:22', "recordId": synced_id,
                                  "scoreBefore": 62.5, "scoreExpected": 87.5, "scoreSynced": True}
    assert rows[plain['id']] == {"status": 'done', "at": '2026-12-07 15:48:22', "recordId": plain_id}


def test_optional_optimizer_schema_keeps_online_listing_available():
    engine = create_engine('sqlite://')
    try:
        with Session(engine) as db:
            assert list_statuses(db, [{"id": 1, "storeId": 1, "ozonProductId": '1001', "ozonOfferId": 'offer-one'}]) == {
                1: {"status": 'unavailable', "at": None, "recordId": None}
            }
    finally:
        engine.dispose()
