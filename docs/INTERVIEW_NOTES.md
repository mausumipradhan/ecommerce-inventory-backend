# Interview notes for this project

## 30-second pitch
"I built an e-commerce backend in FastAPI and PostgreSQL focused on correctness under concurrency:
it prevents overselling with atomic conditional updates, makes order creation idempotent so client
retries don't create duplicates, and keeps reserved stock consistent through payment and
cancellation. I wrote multi-threaded tests against PostgreSQL to verify it, and I deliberately kept
it a single service. Kafka and Redis are on my roadmap, not in the code."

## Likely questions and answers

**How do you prevent overselling?**
One SQL statement: `UPDATE inventory SET available = available - :q WHERE product_id = :id AND available >= :q`.
The check and the write are atomic. If `rowcount != 1`, there was not enough stock. A
`CHECK (available_qty >= 0)` constraint is a second safety net.

**Why not read the stock and then update it?**
Two requests can both read 1, both pass the check, and both decrement. That is a race condition (lost update).

**Compare conditional UPDATE with `SELECT ... FOR UPDATE`.**
`FOR UPDATE` locks the row so you can read, apply arbitrary logic, then write. It holds the lock longer
and is easier to misuse. The conditional UPDATE is one round trip and is enough when the rule is a simple comparison.

**How does idempotency work? What if two identical requests arrive at the same moment?**
The key and a hash of the body are stored with the order in the same transaction. Repeats return the
original order. For simultaneous requests, both may pass the first lookup, but `UNIQUE(customer_id, key)`
lets only one commit. The loser gets `IntegrityError`, rolls back (which also undoes its stock
decrement), and returns the winner's order. There is a test for this.

**Why scope keys per customer? Why a fingerprint?**
Scoping prevents collisions between customers. The fingerprint catches a client bug that reuses a key
with a different body (409 instead of silently returning the wrong order).

**What is a deadlock and how did you avoid it?**
Order A locks product 1 and waits for 2; order B holds 2 and waits for 1. Fix: acquire locks in a
consistent global order (sorted product id). Removing the sort makes my test fail with `DeadlockDetected`.

**What is reserved vs available stock?**
Creating an order moves units from available to reserved so nobody else can buy them while payment is
pending. Payment success consumes the reservation; failure or cancellation returns it.

**Why is cancel safe if called twice?**
The status change is `UPDATE ... WHERE status = 'PENDING'`. Only one caller sees `rowcount = 1`,
so stock is released once.

**Why Decimal instead of float for money?**
Binary floats cannot represent 0.10 exactly and errors accumulate. Use `NUMERIC(12,2)` and `Decimal`
(or integer minor units).

**Offset vs keyset pagination?**
Offset is O(offset + limit) because skipped rows are still scanned. Keyset
(`WHERE id > :cursor ORDER BY id LIMIT n`) is O(log n + limit) via the index and stays stable when
rows are inserted. Keyset cannot jump to an arbitrary page.

**Why does `ILIKE '%x%'` not use an index?**
A B-tree is ordered by prefix; a leading wildcard has no prefix to seek on. Use a `pg_trgm` GIN index or full-text search.

**Is this a distributed system?**
No, and the README says so. It is a modular monolith. I would split services when team or scaling needs
justify it, and use a transactional outbox plus Kafka to avoid the dual-write problem. Microservices add
network failure modes, eventual consistency and operational cost.

**What would you do next?**
Outbox + Kafka with idempotent consumers, Redis cache-aside, Alembic migrations, Locust load tests, auth.

## Complexity cheat-sheet
- Product by id or SKU: O(log n) (B-tree index).
- Keyset page: O(log n + limit). Offset page: O(offset + limit).
- Create an order with k distinct products: O(k log k) for the sort plus k indexed updates.
- Idempotency lookup: O(log n) on the unique index.
