"""Coupon codes and discounts."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


class UnknownCoupon(Exception):
    pass


@dataclass(frozen=True)
class Coupon:
    code: str
    percent: Decimal
    max_discount: Decimal

    def discount(self, subtotal: Decimal) -> Decimal:
        d = (subtotal * self.percent / 100).quantize(CENT, ROUND_HALF_UP)
        return min(d, self.max_discount)


COUPONS = {c.code: c for c in [
    Coupon("WELCOME10", Decimal("10"), Decimal("50.00")),
    Coupon("FESTIVE25", Decimal("25"), Decimal("150.00")),
    Coupon("STAFF40", Decimal("40"), Decimal("400.00")),
]}


def find_coupon(code: str) -> Coupon | None:
    return COUPONS.get(code.strip().upper())


def apply_coupon(code: str, subtotal: Decimal) -> Decimal:
    """Discount for code on subtotal; raises UnknownCoupon."""
    coupon = find_coupon(code)
    if coupon is None:
        raise UnknownCoupon(code)
    return coupon.discount(subtotal)
