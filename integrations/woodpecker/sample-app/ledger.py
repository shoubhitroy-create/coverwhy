"""Minimal ledger module for the Woodpecker CI CoverWhy sample project."""


def apply_discount(amount_cents: int, pct: int) -> int:
    if amount_cents < 0:
        raise ValueError("amount must be non-negative")
    if pct <= 0:
        return amount_cents
    if pct >= 100:
        return 0
    return amount_cents - (amount_cents * pct) // 100


def compute_tax(amount_cents: int, rate_pct: int) -> int:
    if amount_cents <= 0 or rate_pct <= 0:
        return 0
    return (amount_cents * rate_pct) // 100


def format_total(amount_cents: int, currency: str = "USD") -> str:
    sign = "-" if amount_cents < 0 else ""
    cents = abs(amount_cents)
    return f"{sign}{currency} {cents // 100}.{cents % 100:02d}"
