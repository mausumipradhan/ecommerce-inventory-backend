from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import OrderStatus

Money = Field(gt=0, max_digits=12, decimal_places=2)


# ---------- products ----------
class ProductCreate(BaseModel):
    sku: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=1000)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    price: Decimal = Money
    initial_stock: int = Field(default=0, ge=0)


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    sku: str
    name: str
    description: str
    category: str | None
    price: Decimal


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int
    next_cursor: int | None = None  # pass as ?after_id= for keyset pagination


# ---------- inventory ----------
class InventoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int
    available_qty: int
    reserved_qty: int


class RestockIn(BaseModel):
    quantity: int = Field(gt=0, le=1_000_000)


# ---------- orders ----------
class OrderItemIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0, le=10_000)


class OrderCreate(BaseModel):
    customer_id: str = Field(min_length=1, max_length=100)
    items: list[OrderItemIn] = Field(min_length=1, max_length=50)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    product_id: int
    quantity: int
    unit_price: Decimal


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer_id: str
    status: OrderStatus
    total_amount: Decimal
    items: list[OrderItemOut]


class PaymentIn(BaseModel):
    # SIMULATED payment: the caller chooses the outcome. No real gateway is involved.
    simulate_outcome: Literal["success", "failure"] = "success"
