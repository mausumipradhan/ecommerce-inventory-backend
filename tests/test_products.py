from decimal import Decimal

from .conftest import make_product


def test_create_and_get_product(client):
    p = make_product(client, price="1199.99", category="electronics")
    assert Decimal(p["price"]) == Decimal("1199.99")  # exact money, no float error
    r = client.get(f"/products/{p['id']}")
    assert r.status_code == 200 and r.json()["category"] == "electronics"


def test_duplicate_sku_returns_409(client):
    make_product(client, sku="DUP-1")
    r = client.post("/products", json={"sku": "DUP-1", "name": "Other", "price": "5.00"})
    assert r.status_code == 409


def test_validation_rejects_bad_input(client):
    assert client.post("/products", json={"sku": "X1", "name": "Bad", "price": "-1"}).status_code == 422
    assert client.post("/products", json={"sku": "X2", "name": "Bad", "price": "1.999"}).status_code == 422
    assert client.post("/products", json={"sku": "X3", "name": "Bad", "price": "1",
                                          "initial_stock": -5}).status_code == 422


def test_update_and_soft_delete(client):
    p = make_product(client)
    r = client.patch(f"/products/{p['id']}", json={"price": "250.50", "name": "Renamed"})
    assert r.status_code == 200 and r.json()["name"] == "Renamed"
    assert Decimal(r.json()["price"]) == Decimal("250.50")

    assert client.delete(f"/products/{p['id']}").status_code == 204
    assert client.get(f"/products/{p['id']}").status_code == 404
    assert client.get("/products").json()["total"] == 0


def test_search_filter_and_sort(client):
    make_product(client, sku="A-1", price="10.00", category="books")
    make_product(client, sku="B-1", price="30.00", category="books")
    make_product(client, sku="C-1", price="20.00", category="toys")

    assert client.get("/products", params={"category": "books"}).json()["total"] == 2
    assert client.get("/products", params={"min_price": "15", "max_price": "25"}).json()["total"] == 1
    assert client.get("/products", params={"search": "product a"}).json()["total"] == 1
    prices = [Decimal(i["price"]) for i in client.get("/products", params={"sort": "-price"}).json()["items"]]
    assert prices == sorted(prices, reverse=True)


def test_search_treats_wildcards_literally(client):
    make_product(client, sku="W-1")
    assert client.get("/products", params={"search": "%"}).json()["total"] == 0


def test_offset_and_keyset_pagination(client):
    for i in range(5):
        make_product(client, sku=f"P-{i}")
    page1 = client.get("/products", params={"limit": 2}).json()
    assert page1["total"] == 5 and len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = client.get("/products", params={"limit": 2, "after_id": page1["next_cursor"]}).json()
    ids = [i["id"] for i in page1["items"] + page2["items"]]
    assert ids == sorted(set(ids)) and len(ids) == 4
    assert client.get("/products", params={"sort": "price", "after_id": 1}).status_code == 400


def test_restock(client):
    p = make_product(client, stock=3)
    r = client.post(f"/inventory/{p['id']}/restock", json={"quantity": 7})
    assert r.status_code == 200 and r.json()["available_qty"] == 10
    assert client.post(f"/inventory/{p['id']}/restock", json={"quantity": 0}).status_code == 422
    assert client.post("/inventory/9999/restock", json={"quantity": 1}).status_code == 404


def test_health(client):
    assert client.get("/health").json() == {"status": "healthy", "database": "up"}
