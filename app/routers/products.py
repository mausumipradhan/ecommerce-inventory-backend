from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..exceptions import ConflictError, NotFoundError
from ..models import Inventory, Product
from ..schemas import ProductCreate, ProductOut, ProductPage, ProductUpdate

router = APIRouter(prefix="/products", tags=["products"])

SORTS = {"id": Product.id, "price": Product.price, "-price": Product.price.desc(),
         "name": Product.name}


def _active_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None or not product.is_active:
        raise NotFoundError("Product not found")
    return product


@router.post("", response_model=ProductOut, status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db)):
    product = Product(sku=payload.sku, name=payload.name, description=payload.description,
                      category=payload.category, price=payload.price)
    db.add(product)
    try:
        db.flush()
        db.add(Inventory(product_id=product.id, available_qty=payload.initial_stock, reserved_qty=0))
        db.commit()
    except IntegrityError:
        # The UNIQUE constraint is the real guard; a check-then-insert would race.
        db.rollback()
        raise ConflictError("SKU already exists")
    db.refresh(product)
    return product


@router.get("", response_model=ProductPage)
def list_products(
    search: str | None = None,
    category: str | None = None,
    min_price: Decimal | None = Query(default=None, ge=0),
    max_price: Decimal | None = Query(default=None, ge=0),
    sort: Literal["id", "price", "-price", "name"] = "id",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    after_id: int | None = Query(default=None, ge=0, description="Keyset cursor (sort=id only)"),
    db: Session = Depends(get_db),
):
    if after_id is not None and sort != "id":
        raise HTTPException(400, "after_id (keyset pagination) requires sort=id")

    filters = [Product.is_active.is_(True)]
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters.append(Product.name.ilike(f"%{escaped}%", escape="\\"))
    if category:
        filters.append(Product.category == category)
    if min_price is not None:
        filters.append(Product.price >= min_price)
    if max_price is not None:
        filters.append(Product.price <= max_price)

    total = db.execute(select(func.count()).select_from(Product).where(*filters)).scalar_one()

    query = select(Product).where(*filters)
    if after_id is not None:
        # Keyset pagination: seeks via the primary-key index, O(log n) regardless of depth,
        # whereas OFFSET must scan and discard `offset` rows first.
        query = query.where(Product.id > after_id).order_by(Product.id).limit(limit)
    else:
        query = query.order_by(SORTS[sort], Product.id).limit(limit).offset(offset)
    items = db.execute(query).scalars().all()

    next_cursor = items[-1].id if sort == "id" and len(items) == limit else None
    return ProductPage(items=items, total=total, limit=limit, offset=offset, next_cursor=next_cursor)


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    return _active_product(db, product_id)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(product_id: int, payload: ProductUpdate, db: Session = Depends(get_db)):
    product = _active_product(db, product_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(product, field, value)
    db.commit()
    db.refresh(product)
    return product


@router.delete("/{product_id}", status_code=204)
def delete_product(product_id: int, db: Session = Depends(get_db)):
    """Soft delete: old orders keep referencing the product row."""
    product = _active_product(db, product_id)
    product.is_active = False
    db.commit()
    return Response(status_code=204)
