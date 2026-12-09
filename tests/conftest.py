"""Test setup.

By default tests run on a throwaway SQLite file. To run the concurrency tests (which need a
real multi-user database), point TEST_DATABASE_URL at PostgreSQL, e.g.
    TEST_DATABASE_URL=postgresql+psycopg://shop:shop@localhost:5432/shop_test pytest
"""
import os

# Must be set BEFORE the app is imported so the app's engine points at the test database.
TEST_DB_URL = os.getenv("TEST_DATABASE_URL", "sqlite:///./test_ecommerce.db")
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["AUTO_CREATE_TABLES"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

IS_POSTGRES = TEST_DB_URL.startswith("postgresql")


@pytest.fixture(autouse=True)
def fresh_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    if not IS_POSTGRES and os.path.exists("test_ecommerce.db"):
        os.remove("test_ecommerce.db")


# ---------- helpers ----------
def make_product(client, sku="SKU-001", price="100.00", stock=10, **extra):
    body = {"sku": sku, "name": f"Product {sku}", "price": price, "initial_stock": stock, **extra}
    r = client.post("/products", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def place_order(client, items, key="order-key-0001", customer="cust-1"):
    return client.post("/orders", headers={"Idempotency-Key": key},
                       json={"customer_id": customer, "items": items})


def stock(client, pid):
    return client.get(f"/inventory/{pid}").json()
