"""Invoice discount, tax, and total calculation helpers."""

from __future__ import annotations

from collections.abc import Iterable

TAX_RATES: dict[str, int] = {
    "US-OR": 0,
    "US-CA": 825,   # 8.25% in basis points
    "US-NY": 888,   # 8.88% in basis points
    "EU": 2000,     # 20.00% in basis points
}


def apply_discount(subtotal_cents: int, code: str | None, *, is_vip: bool = False) -> int:
    """Return the discounted subtotal in cents."""
    if subtotal_cents < 0:
        raise ValueError("subtotal_cents must be non-negative")

    discount = 0
    if code is None or code == "":
        discount = 0
    elif code == "SAVE10":
        discount = subtotal_cents // 10
    elif code == "SAVE20":
        if subtotal_cents >= 10_000:
            discount = subtotal_cents // 5
        else:
            discount = subtotal_cents // 10
    elif code == "WELCOME":
        discount = min(subtotal_cents, 500)
    else:
        raise ValueError(f"unknown discount code: {code}")

    if is_vip and subtotal_cents >= 5_000:
        discount += 250

    return max(0, subtotal_cents - discount)


def calculate_tax(amount_cents: int, region: str) -> int:
    """Return rounded integer tax in cents for a supported region."""
    if amount_cents < 0:
        raise ValueError("amount_cents must be non-negative")
    if region not in TAX_RATES:
        raise ValueError(f"unsupported tax region: {region}")
    rate_bps = TAX_RATES[region]
    if rate_bps == 0:
        return 0
    return (amount_cents * rate_bps + 5_000) // 10_000


def invoice_total(
    items: Iterable[tuple[int, int]],
    *,
    discount_code: str | None = None,
    region: str = "US-OR",
    is_vip: bool = False,
) -> int:
    """Compute final invoice total in cents from ``(unit_price_cents, qty)`` pairs."""
    subtotal = 0
    for unit_price_cents, qty in items:
        if unit_price_cents < 0 or qty <= 0:
            raise ValueError("items require non-negative price and positive quantity")
        subtotal += unit_price_cents * qty
    discounted = apply_discount(subtotal, discount_code, is_vip=is_vip)
    tax = calculate_tax(discounted, region)
    return discounted + tax
