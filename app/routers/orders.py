from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import OrderCreate, OrderOut, PaymentIn
from ..services import orders as service

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=OrderOut, status_code=201)
def create_order(
    payload: OrderCreate,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=200),
    db: Session = Depends(get_db),
):
    order, created = service.create_order(db, payload, idempotency_key)
    if not created:
        response.headers["Idempotent-Replay"] = "true"
    return OrderOut.model_validate(order)


@router.get("", response_model=list[OrderOut])
def list_orders(
    customer_id: str = Query(min_length=1),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return [OrderOut.model_validate(o) for o in service.list_orders(db, customer_id, limit, offset)]


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: int, db: Session = Depends(get_db)):
    return OrderOut.model_validate(service.get_order(db, order_id))


@router.post("/{order_id}/pay", response_model=OrderOut)
def pay_order(order_id: int, payload: PaymentIn | None = None, db: Session = Depends(get_db)):
    """SIMULATED payment. Body: {"simulate_outcome": "success" | "failure"}."""
    outcome = payload.simulate_outcome if payload else "success"
    return OrderOut.model_validate(service.pay_order(db, order_id, outcome))


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: int, db: Session = Depends(get_db)):
    return OrderOut.model_validate(service.cancel_order(db, order_id))
