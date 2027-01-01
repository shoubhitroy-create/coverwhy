"""Minimal pricing module for W28 migration control tests."""


def subtotal(unit_price: int, qty: int) -> int:
    if qty < 0:
        raise ValueError("negative quantity")
    return unit_price * qty


def apply_discount(amount: int, pct: int) -> int:
    if pct <= 0:
        return amount
    if pct >= 100:
        return 0
    return amount - (amount * pct // 100)
