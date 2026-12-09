from decimal import Decimal

from .conftest import make_product, place_order, stock


def test_order_reserves_stock_and_is_pending(client):
    p = make_product(client, price="1200.00", stock=5)
    r = place_order(client, [{"product_id": p["id"], "quantity": 2}])
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "PENDING" and Decimal(body["total_amount"]) == Decimal("2400.00")
    assert stock(client, p["id"]) == {"product_id": p["id"], "available_qty": 3, "reserved_qty": 2}


def test_idempotent_retry_returns_same_order_and_reserves_once(client):
    p = make_product(client, stock=5)
    items = [{"product_id": p["id"], "quantity": 2}]
    first = place_order(client, items, key="same-key-123")
    second = place_order(client, items, key="same-key-123")
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert second.headers.get("Idempotent-Replay") == "true"
    assert stock(client, p["id"])["available_qty"] == 3  # decremented once, not twice


def test_same_key_different_payload_is_409(client):
    p = make_product(client, stock=5)
    place_order(client, [{"product_id": p["id"], "quantity": 1}], key="same-key-123")
    r = place_order(client, [{"product_id": p["id"], "quantity": 2}], key="same-key-123")
    assert r.status_code == 409
    assert stock(client, p["id"])["available_qty"] == 4


def test_idempotency_keys_are_scoped_per_customer(client):
    p = make_product(client, stock=5)
    items = [{"product_id": p["id"], "quantity": 1}]
    a = place_order(client, items, key="shared-key-1", customer="alice")
    b = place_order(client, items, key="shared-key-1", customer="bob")
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]


def test_prevents_overselling(client):
    p = make_product(client, stock=1)
    items = [{"product_id": p["id"], "quantity": 1}]
    assert place_order(client, items, key="key-aaaa-1").status_code == 201
    assert place_order(client, items, key="key-aaaa-2", customer="cust-2").status_code == 409
    assert stock(client, p["id"])["available_qty"] == 0


def test_multi_item_order_rolls_back_fully_when_one_item_short(client):
    plenty = make_product(client, sku="PLENTY", stock=10)
    scarce = make_product(client, sku="SCARCE", stock=1)
    r = place_order(client, [{"product_id": plenty["id"], "quantity": 3},
                             {"product_id": scarce["id"], "quantity": 5}])
    assert r.status_code == 409
    assert stock(client, plenty["id"])["available_qty"] == 10  # first decrement was undone
    assert client.get("/orders", params={"customer_id": "cust-1"}).json() == []


def test_duplicate_lines_are_merged_for_stock_check(client):
    p = make_product(client, stock=3)
    r = place_order(client, [{"product_id": p["id"], "quantity": 2}, {"product_id": p["id"], "quantity": 2}])
    assert r.status_code == 409


def test_unknown_product_and_validation(client):
    assert place_order(client, [{"product_id": 999, "quantity": 1}]).status_code == 404
    assert place_order(client, [{"product_id": 1, "quantity": 0}]).status_code == 422
    assert place_order(client, []).status_code == 422
    r = client.post("/orders", json={"customer_id": "c", "items": [{"product_id": 1, "quantity": 1}]})
    assert r.status_code == 422  # missing Idempotency-Key header


def test_payment_success_confirms_and_commits_reservation(client):
    p = make_product(client, stock=5)
    oid = place_order(client, [{"product_id": p["id"], "quantity": 2}]).json()["id"]
    r = client.post(f"/orders/{oid}/pay", json={"simulate_outcome": "success"})
    assert r.status_code == 200 and r.json()["status"] == "CONFIRMED"
    assert stock(client, p["id"]) == {"product_id": p["id"], "available_qty": 3, "reserved_qty": 0}


def test_payment_failure_cancels_and_releases_stock(client):
    p = make_product(client, stock=5)
    oid = place_order(client, [{"product_id": p["id"], "quantity": 2}]).json()["id"]
    r = client.post(f"/orders/{oid}/pay", json={"simulate_outcome": "failure"})
    assert r.json()["status"] == "CANCELLED"
    assert stock(client, p["id"]) == {"product_id": p["id"], "available_qty": 5, "reserved_qty": 0}


def test_cancel_releases_stock_and_cannot_repeat(client):
    p = make_product(client, stock=5)
    oid = place_order(client, [{"product_id": p["id"], "quantity": 2}]).json()["id"]
    assert client.post(f"/orders/{oid}/cancel").json()["status"] == "CANCELLED"
    assert stock(client, p["id"])["available_qty"] == 5
    assert client.post(f"/orders/{oid}/cancel").status_code == 409  # no double release
    assert client.post(f"/orders/{oid}/pay").status_code == 409
    assert stock(client, p["id"])["available_qty"] == 5


def test_confirmed_order_cannot_be_paid_twice_or_cancelled(client):
    p = make_product(client, stock=5)
    oid = place_order(client, [{"product_id": p["id"], "quantity": 1}]).json()["id"]
    assert client.post(f"/orders/{oid}/pay").status_code == 200
    assert client.post(f"/orders/{oid}/pay").status_code == 409
    assert client.post(f"/orders/{oid}/cancel").status_code == 409


def test_missing_order_returns_404(client):
    assert client.get("/orders/999").status_code == 404
    assert client.post("/orders/999/pay").status_code == 404


def test_list_orders_by_customer(client):
    p = make_product(client, stock=10)
    place_order(client, [{"product_id": p["id"], "quantity": 1}], key="key-list-1", customer="alice")
    place_order(client, [{"product_id": p["id"], "quantity": 1}], key="key-list-2", customer="bob")
    assert len(client.get("/orders", params={"customer_id": "alice"}).json()) == 1
