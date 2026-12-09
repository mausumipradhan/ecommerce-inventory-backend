from fastapi import APIRouter, Depends
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..database import get_db
from ..exceptions import NotFoundError
from ..models import Inventory
from ..schemas import InventoryOut, RestockIn

router = APIRouter(prefix="/inventory", tags=["inventory"])


@router.get("/{product_id}", response_model=InventoryOut)
def get_inventory(product_id: int, db: Session = Depends(get_db)):
    stock = db.get(Inventory, product_id)
    if stock is None:
        raise NotFoundError("Inventory not found")
    return stock


@router.post("/{product_id}/restock", response_model=InventoryOut)
def restock(product_id: int, payload: RestockIn, db: Session = Depends(get_db)):
    # Atomic increment in SQL: two concurrent restocks never overwrite each other.
    result = db.execute(
        update(Inventory).where(Inventory.product_id == product_id)
        .values(available_qty=Inventory.available_qty + payload.quantity)
    )
    if result.rowcount != 1:
        db.rollback()
        raise NotFoundError("Inventory not found")
    db.commit()
    return db.get(Inventory, product_id, populate_existing=True)
