"""Tiny deterministic pricing module for the bulk CI workflow fixture."""


def apply_discount(amount_cents: int, percent: int) -> int:
    if amount_cents < 0:
        raise ValueError("amount_cents must be non-negative")
    if percent <= 0:
        return amount_cents
    if percent >= 100:
        return 0
    return amount_cents - (amount_cents * percent) // 100


def tax_cents(amount_cents: int, rate_percent: int) -> int:
    if rate_percent <= 0:
        return 0
    return (amount_cents * rate_percent) // 100
