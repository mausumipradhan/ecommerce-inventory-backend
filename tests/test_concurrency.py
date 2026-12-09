"""Concurrency tests. These need PostgreSQL: SQLite serialises all writers, so it cannot
demonstrate (or disprove) race-condition safety. They are skipped automatically on SQLite."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.exceptions import ConflictError
from app.models import Inventory, Order
from app.schemas import OrderCreate, OrderItemIn
from app.services import orders as service

from .conftest import IS_POSTGRES, make_product

pytestmark = pytest.mark.skipif(not IS_POSTGRES, reason="needs PostgreSQL (set TEST_DATABASE_URL)")


def _try_order(customer, items, key):
    """Each thread uses its own DB session, like separate web requests would."""
    payload = OrderCreate(customer_id=customer, items=[OrderItemIn(product_id=p, quantity=q) for p, q in items])
    with SessionLocal() as db:
        try:
            order, created = service.create_order(db, payload, key)
            return ("ok", order.id, created)
        except ConflictError:
            return ("conflict", None, None)


def test_no_overselling_under_concurrent_load(client):
    """50 buyers race for 10 units: exactly 10 succeed, stock never goes negative."""
    p = make_product(client, stock=10)
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(lambda i: _try_order(f"cust-{i}", [(p["id"], 1)], f"key-race-{i:04d}"),
                                range(50)))
    assert sum(r[0] == "ok" for r in results) == 10
    assert sum(r[0] == "conflict" for r in results) == 40
    with SessionLocal() as db:
        inv = db.get(Inventory, p["id"])
        assert (inv.available_qty, inv.reserved_qty) == (0, 10)
        assert db.execute(select(func.count()).select_from(Order)).scalar_one() == 10


def test_same_idempotency_key_sent_concurrently_creates_one_order(client):
    """20 simultaneous retries of one request: one order, stock reserved once."""
    p = make_product(client, stock=10)
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(lambda _: _try_order("cust-1", [(p["id"], 2)], "retry-storm-key"), range(20)))
    assert all(r[0] == "ok" for r in results)
    assert len({r[1] for r in results}) == 1  # everyone got the same order id
    with SessionLocal() as db:
        inv = db.get(Inventory, p["id"])
        assert (inv.available_qty, inv.reserved_qty) == (8, 2)
        assert db.execute(select(func.count()).select_from(Order)).scalar_one() == 1


def test_opposite_item_orders_do_not_deadlock(client):
    """Orders listing products in opposite order would deadlock without sorted locking."""
    a = make_product(client, sku="DL-A", stock=1000)
    b = make_product(client, sku="DL-B", stock=1000)

    def run(i):
        items = [(a["id"], 1), (b["id"], 1)] if i % 2 == 0 else [(b["id"], 1), (a["id"], 1)]
        return _try_order(f"cust-{i}", items, f"key-dl-{i:04d}")

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(run, range(100)))  # a deadlock would raise an exception here
    assert all(r[0] == "ok" for r in results)
    with SessionLocal() as db:
        assert db.get(Inventory, a["id"]).reserved_qty == 100
        assert db.get(Inventory, b["id"]).reserved_qty == 100


def test_concurrent_cancel_releases_stock_only_once(client):
    """Ten simultaneous cancels of one order: stock must be released exactly once."""
    p = make_product(client, stock=5)
    oid, _created = _try_order("cust-1", [(p["id"], 3)], "key-cancel-0001")[1:]

    def cancel(_):
        with SessionLocal() as db:
            try:
                service.cancel_order(db, oid)
                return "ok"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(cancel, range(10)))
    assert results.count("ok") == 1
    with SessionLocal() as db:
        inv = db.get(Inventory, p["id"])
        assert (inv.available_qty, inv.reserved_qty) == (5, 0)
