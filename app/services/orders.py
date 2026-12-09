"""Order business logic.

Order lifecycle:
    create_order -> PENDING   (stock moved available -> reserved)
    pay(success) -> CONFIRMED (reservation committed: reserved decremented)
    pay(failure) / cancel -> CANCELLED (reservation released: reserved -> available)

All stock changes are single conditional UPDATE statements, so the database (not Python)
decides whether the change is allowed. That is what makes concurrent requests safe.
"""
import hashlib
import json
import logging
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..exceptions import ConflictError, DomainError, NotFoundError
from ..models import IdempotencyRecord, Inventory, Order, OrderItem, OrderStatus, Product
from ..schemas import OrderCreate

log = logging.getLogger("orders")


def _fingerprint(payload: OrderCreate) -> str:
    """Canonical hash of the request, so a reused key with a different body is detected."""
    canonical = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _load_order(db: Session, order_id: int) -> Order | None:
    return db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    ).scalar_one_or_none()


def _replay(db: Session, customer_id: str, key: str, fingerprint: str) -> Order | None:
    """Return the original order if this idempotency key was already used."""
    record = db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.customer_id == customer_id, IdempotencyRecord.key == key
        )
    ).scalar_one_or_none()
    if record is None:
        return None
    if record.request_fingerprint != fingerprint:
        raise ConflictError("Idempotency key was already used with a different request")
    log.info("idempotent_replay", extra={"order_id": record.order_id, "customer_id": customer_id})
    return _load_order(db, record.order_id)


def create_order(db: Session, payload: OrderCreate, idempotency_key: str) -> tuple[Order, bool]:
    """Create an order. Returns (order, created); created=False means an idempotent replay."""
    fingerprint = _fingerprint(payload)
    existing = _replay(db, payload.customer_id, idempotency_key, fingerprint)
    if existing is not None:
        return existing, False

    # Merge duplicate lines, then process products in SORTED order. Every transaction locks
    # inventory rows in the same order, so two orders can never wait on each other (deadlock).
    quantities: dict[int, int] = {}
    for item in payload.items:
        quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity

    try:
        total = Decimal("0.00")
        prices: dict[int, Decimal] = {}
        for product_id in sorted(quantities):
            qty = quantities[product_id]
            product = db.get(Product, product_id)
            if product is None or not product.is_active:
                raise NotFoundError(f"Product {product_id} not found")
            # Atomic check-and-decrement: the WHERE clause is the stock check.
            result = db.execute(
                update(Inventory)
                .where(Inventory.product_id == product_id, Inventory.available_qty >= qty)
                .values(
                    available_qty=Inventory.available_qty - qty,
                    reserved_qty=Inventory.reserved_qty + qty,
                )
            )
            if result.rowcount != 1:
                log.info("insufficient_stock", extra={"product_id": product_id, "requested": qty})
                raise ConflictError(f"Insufficient stock for product {product_id}")
            prices[product_id] = product.price
            total += product.price * qty

        order = Order(customer_id=payload.customer_id, status=OrderStatus.PENDING.value, total_amount=total)
        db.add(order)
        db.flush()
        for product_id, qty in quantities.items():
            db.add(OrderItem(order_id=order.id, product_id=product_id,
                             quantity=qty, unit_price=prices[product_id]))
        db.add(IdempotencyRecord(customer_id=payload.customer_id, key=idempotency_key,
                                 request_fingerprint=fingerprint, order_id=order.id))
        db.commit()  # stock, order, items and idempotency record commit together or not at all
    except DomainError:
        db.rollback()
        raise
    except IntegrityError:
        # A concurrent request with the same key won the unique-constraint race.
        # Our rollback also undoes our stock decrement, so nothing is double-reserved.
        db.rollback()
        replay = _replay(db, payload.customer_id, idempotency_key, fingerprint)
        if replay is not None:
            return replay, False
        raise ConflictError("Could not create order; retry with the same idempotency key")
    except Exception:
        db.rollback()
        log.exception("order_creation_failed")
        raise

    log.info("order_created", extra={"order_id": order.id, "customer_id": payload.customer_id,
                                     "total": str(total)})
    return _load_order(db, order.id), True


def _finalize(db: Session, order_id: int, new_status: OrderStatus, release_stock: bool) -> Order:
    """Move a PENDING order to a final state and settle its reservation, atomically."""
    try:
        # Guarded transition: only one concurrent caller can flip PENDING -> final.
        result = db.execute(
            update(Order)
            .where(Order.id == order_id, Order.status == OrderStatus.PENDING.value)
            .values(status=new_status.value)
        )
        if result.rowcount != 1:
            order = db.get(Order, order_id)
            if order is None:
                raise NotFoundError("Order not found")
            raise ConflictError(f"Order is {order.status}; only PENDING orders can be changed")

        items = db.execute(select(OrderItem).where(OrderItem.order_id == order_id)).scalars().all()
        for item in sorted(items, key=lambda i: i.product_id):  # same lock order as create_order
            if release_stock:
                values = dict(available_qty=Inventory.available_qty + item.quantity,
                              reserved_qty=Inventory.reserved_qty - item.quantity)
            else:
                values = dict(reserved_qty=Inventory.reserved_qty - item.quantity)
            db.execute(update(Inventory).where(Inventory.product_id == item.product_id).values(**values))
        db.commit()
    except DomainError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        log.exception("order_finalize_failed", extra={"order_id": order_id})
        raise
    log.info("order_finalized", extra={"order_id": order_id, "status": new_status.value})
    return _load_order(db, order_id)


def pay_order(db: Session, order_id: int, outcome: str) -> Order:
    """SIMULATED payment. success -> CONFIRMED; failure -> CANCELLED and stock released."""
    if outcome == "success":
        return _finalize(db, order_id, OrderStatus.CONFIRMED, release_stock=False)
    return _finalize(db, order_id, OrderStatus.CANCELLED, release_stock=True)


def cancel_order(db: Session, order_id: int) -> Order:
    return _finalize(db, order_id, OrderStatus.CANCELLED, release_stock=True)


def get_order(db: Session, order_id: int) -> Order:
    order = _load_order(db, order_id)
    if order is None:
        raise NotFoundError("Order not found")
    return order


def list_orders(db: Session, customer_id: str, limit: int, offset: int) -> list[Order]:
    return list(db.execute(
        select(Order).options(selectinload(Order.items))
        .where(Order.customer_id == customer_id)
        .order_by(Order.id.desc()).limit(limit).offset(offset)
    ).scalars().all())
