# E-commerce & Inventory Backend

A FastAPI + PostgreSQL backend that focuses on the hard parts of e-commerce correctness:
**never overselling stock, never creating duplicate orders on client retries, and keeping stock
consistent when orders are paid or cancelled**, verified by concurrency tests against a real database.

> **Scope, stated honestly:** this is a single service (a modular monolith), not a distributed
> system. Kafka, Redis, multiple deployable services and real payments are **not implemented**
> (see [Limitations](#limitations) and [Roadmap](#roadmap)).

## What is implemented

| Area | Details |
|---|---|
| Products | Create, get, partial update, soft delete. Search, category and price filters, sorting, offset **and keyset** pagination, total count |
| Inventory | Stock tracking (`available` / `reserved`), atomic restock, `CHECK` constraints against negative stock |
| Orders | `PENDING -> CONFIRMED / CANCELLED` lifecycle, per-customer order listing, price snapshot per line item |
| Overselling protection | Atomic conditional `UPDATE ... WHERE available_qty >= qty`, with a DB `CHECK` as a second layer |
| Idempotency | `Idempotency-Key` header, request fingerprint, replay of the original order, 409 on key reuse with a different body, keys scoped per customer, safe under concurrent retries |
| Deadlock avoidance | Inventory rows are always updated in sorted product-id order |
| Payment | **Simulated** only: `POST /orders/{id}/pay` with `simulate_outcome` of `success` or `failure`. Failure releases the reservation |
| Engineering | Layered code (routers / services), exact money (`NUMERIC` / `Decimal`), env config, structured JSON logs, input validation, `/health` with DB check, Docker Compose, GitHub Actions CI |
| Tests | 27 tests, including 4 multi-threaded concurrency tests that run on PostgreSQL |

## Architecture

```mermaid
flowchart LR
    C[Client] -->|HTTP + Idempotency-Key| R[FastAPI routers]
    R --> S[Service layer: order lifecycle, stock rules]
    S -->|SQLAlchemy 2.0| DB[(PostgreSQL)]
```

```
app/
  main.py             app wiring, error handler, /health
  config.py           environment configuration
  database.py         engine and session
  models.py           tables, constraints, indexes
  schemas.py          request/response validation (Pydantic)
  exceptions.py       domain errors -> HTTP status codes
  logging_config.py   JSON structured logging
  routers/            products.py, inventory.py, orders.py    (HTTP layer)
  services/orders.py  order creation, payment, cancellation   (business logic + transactions)
tests/                products, orders, concurrency
```

### Order lifecycle

```
POST /orders --> PENDING   (available -= qty, reserved += qty)
                   |-- pay (success) ------------> CONFIRMED (reserved -= qty)
                   |-- pay (failure) / cancel ---> CANCELLED (reserved -= qty, available += qty)
```

State changes use a guarded update (`WHERE status = 'PENDING'`), so two simultaneous cancels or
payments cannot both succeed and release stock twice.

## Run it

**With Docker (PostgreSQL + API):**
```bash
docker compose up --build
```

**Locally (SQLite, zero setup):**
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```
Interactive API docs: http://127.0.0.1:8000/docs

**Locally against PostgreSQL:** copy `.env.example` to `.env`, set `DATABASE_URL`, and start
Postgres (for example `docker compose up db`).

## Try it

```bash
curl -X POST localhost:8000/products -H 'content-type: application/json' \
  -d '{"sku":"KB-1","name":"Keyboard","price":"1200.50","category":"accessories","initial_stock":5}'

curl -X POST localhost:8000/orders -H 'content-type: application/json' \
  -H 'Idempotency-Key: demo-key-001' \
  -d '{"customer_id":"c1","items":[{"product_id":1,"quantity":2}]}'
# Running the exact same command again returns the same order (header Idempotent-Replay: true)

curl -X POST localhost:8000/orders/1/pay -H 'content-type: application/json' \
  -d '{"simulate_outcome":"success"}'
```

## API summary

| Method | Path | Purpose |
|---|---|---|
| POST | `/products` | Create product with initial stock |
| GET | `/products` | Search / filter / sort / paginate (`search`, `category`, `min_price`, `max_price`, `sort`, `limit`, `offset`, `after_id`) |
| GET / PATCH / DELETE | `/products/{id}` | Read, update, soft-delete |
| GET | `/inventory/{id}` | Available and reserved quantity |
| POST | `/inventory/{id}/restock` | Atomically add stock |
| POST | `/orders` | Create order (requires `Idempotency-Key`) |
| GET | `/orders?customer_id=` | List a customer's orders |
| GET | `/orders/{id}` | Get order |
| POST | `/orders/{id}/pay` | **Simulated** payment |
| POST | `/orders/{id}/cancel` | Cancel a pending order and release stock |
| GET | `/health` | Liveness and DB connectivity |

## Tests

```bash
pytest -v        # SQLite; the 4 concurrency tests are skipped
TEST_DATABASE_URL=postgresql+psycopg://shop:shop@localhost:5432/shop_test pytest -v   # full suite
```

The concurrency tests use separate database sessions in parallel threads:

- 50 buyers compete for 10 units: exactly 10 orders succeed, stock ends at 0, never negative.
- 20 simultaneous retries of the same request: exactly one order, stock reserved once.
- 100 orders that list the same two products in opposite order: no deadlocks.
- 10 simultaneous cancels of one order: stock is released exactly once.

I checked that the deadlock test is meaningful: removing the sorted-lock-order line makes
PostgreSQL raise `DeadlockDetected`. Removing the stock condition from the `UPDATE` is still
caught by the `CHECK (available_qty >= 0)` constraint, which is the reason for having both layers.

## Design decisions and trade-offs

- **Atomic conditional UPDATE instead of read-then-write.** A read followed by a write lets two
  requests both see stock = 1. Putting the check in the `WHERE` clause lets the database decide
  atomically. The alternative, `SELECT ... FOR UPDATE`, is easier to extend with custom logic but
  holds locks longer.
- **Idempotency record in the same transaction as the order.** Stock, order, items and key all
  commit together or not at all, so a crash cannot leave a key without an order.
- **Soft delete for products** so historical orders keep a valid reference.
- **Keyset pagination** alongside offset: `OFFSET n` scans and discards `n` rows, keyset seeks via the index.
- **Decimal money.** Floats cannot represent values like 0.10 exactly.
- **Synchronous SQLAlchemy.** Simpler to reason about; async would improve I/O concurrency per process.

## Limitations

- **Not distributed.** One service, one database. No Kafka, Redis or service separation.
- **Payment is simulated.** No payment table, gateway or refunds. Confirmed orders cannot be cancelled.
- **No authentication or authorization.** `customer_id` is a plain field supplied by the caller.
- **No migrations.** Tables are created on startup (`AUTO_CREATE_TABLES`); Alembic is not set up.
- **No caching, rate limiting or metrics.** Search uses `ILIKE '%x%'`, which cannot use a normal index (a trigram index would fix this).
- **No performance benchmarks yet.** No throughput or latency numbers are claimed.
- **Idempotency keys never expire.**

## Roadmap

1. Alembic migrations and a `pg_trgm` index for search.
2. Locust load tests and published benchmarks.
3. Redis cache-aside for product reads, with invalidation on update.
4. Split Inventory and Payment into separate services; transactional outbox + Kafka events
   (`order.created`, `inventory.reserved`, `payment.completed`) with idempotent consumers and a dead-letter topic.
5. JWT authentication and idempotency-key expiry.
