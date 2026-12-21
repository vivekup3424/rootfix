"""payments: charges orders.

POST /charge {"order_id","amount_usd":"12.34","currency":"EUR"}
  -> 200 {"charge_id","status":"captured","amount_usd","amount_local","currency","fee_usd"}
  -> 402 {"status":"declined","reason"} above the per-charge limit
"""

import uuid
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from common.web import create_app
from payments import fees

LIMIT_USD = Decimal("2500.00")

app, log = create_app("payments")


class ChargeRequest(BaseModel):
    order_id: str = Field(min_length=1)
    amount_usd: Decimal = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)  # the customer's statement currency


@app.post("/charge")
def charge(req: ChargeRequest) -> dict:
    if req.amount_usd > LIMIT_USD:
        log.warning("charge declined for order %s: %s USD over limit", req.order_id, req.amount_usd)
        raise HTTPException(status_code=402, detail={"status": "declined", "reason": "over limit"})
    return {
        "charge_id": f"ch_{uuid.uuid4().hex[:16]}",
        "status": "captured",
        "amount_usd": str(req.amount_usd),
        "amount_local": str(fees.to_local(req.amount_usd, req.currency)),
        "currency": req.currency,
        "fee_usd": str(fees.processing_fee(req.amount_usd)),
    }
