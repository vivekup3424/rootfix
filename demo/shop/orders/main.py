"""orders: prices an order, reserves stock, charges payment.

POST /orders {"customer_id","items":[{"sku","qty"}],"currency":"USD","coupon":null}
  201 order | 400 unknown coupon | 404 unknown sku | 409 out of stock | 402 declined
GET  /orders/{id}
"""

import uuid
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from common.web import create_app
from orders import clients, coupons

app, log = create_app("orders")
ORDERS: dict[str, dict] = {}


class Line(BaseModel):
    sku: str = Field(min_length=1)
    qty: int = Field(gt=0, le=100)


class OrderRequest(BaseModel):
    customer_id: str = Field(min_length=1)
    items: list[Line] = Field(min_length=1, max_length=20)
    currency: Literal["USD", "EUR", "GBP", "INR"] = "USD"  # statement currency; prices are USD
    coupon: str | None = None


def price(req: OrderRequest) -> tuple[Decimal, Decimal]:
    """(subtotal, discount) in USD, the catalog currency."""
    items, missing = clients.lookup_items([line.sku for line in req.items])
    if missing:
        raise HTTPException(status_code=404, detail={"error": "unknown sku", "skus": missing})
    subtotal = sum((Decimal(items[line.sku]["unit_price"]) * line.qty for line in req.items), Decimal(0))
    discount = Decimal(0)
    if req.coupon:
        try:
            discount = coupons.apply_coupon(req.coupon, subtotal)
        except coupons.UnknownCoupon:
            raise HTTPException(status_code=400, detail={"error": "unknown coupon"})
    return subtotal, discount


@app.post("/orders", status_code=201)
def create_order(req: OrderRequest) -> dict:
    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    subtotal, discount = price(req)
    total = subtotal - discount

    reserved: list[tuple[str, int]] = []

    def release_all() -> None:
        for sku, qty in reserved:
            clients.release(sku, qty)

    try:
        for line in req.items:
            reserved.append((line.sku, clients.reserve(line.sku, line.qty)))
        charge = clients.charge(order_id, total, req.currency)
    except clients.OutOfStock as e:
        release_all()
        raise HTTPException(status_code=409, detail={"error": "out of stock", "sku": str(e)})
    except clients.PaymentDeclined:
        release_all()
        raise HTTPException(status_code=402, detail={"error": "payment declined"})
    except Exception:
        release_all()
        raise

    order = {"id": order_id, "customer_id": req.customer_id, "status": "paid",
             "items": [line.model_dump() for line in req.items], "currency": req.currency,
             "subtotal_usd": str(subtotal), "discount_usd": str(discount), "total_usd": str(total),
             "charged_local": charge["amount_local"], "charge_id": charge["charge_id"]}
    ORDERS[order_id] = order
    return order


@app.get("/orders/{order_id}")
def get_order(order_id: str) -> dict:
    if order_id not in ORDERS:
        raise HTTPException(status_code=404, detail="no such order")
    return ORDERS[order_id]
