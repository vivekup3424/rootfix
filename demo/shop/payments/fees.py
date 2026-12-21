"""Currency conversion and processing fees. All money is Decimal."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")

# Units of each currency per 1 USD.
RATES: dict[str, Decimal] = {
    "USD": Decimal("1"),
    "EUR": Decimal("0.92"),
    "GBP": Decimal("0.79"),
    "INR": Decimal("83.10"),
}

FEE_RATE = Decimal("0.029")
FEE_FIXED_USD = Decimal("0.30")


def to_local(amount_usd: Decimal, currency: str) -> Decimal:
    """Convert a USD amount into the customer's currency."""
    return (amount_usd * RATES[currency]).quantize(CENT, ROUND_HALF_UP)


def processing_fee(amount_usd: Decimal) -> Decimal:
    return (amount_usd * FEE_RATE + FEE_FIXED_USD).quantize(CENT, ROUND_HALF_UP)
