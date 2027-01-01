"""Minimal billing module for W28 migration control tests."""


def invoice_total(amount: int, tax_pct: int) -> int:
    if tax_pct <= 0:
        return amount
    return amount + (amount * tax_pct // 100)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}{value // 100}.{value % 100:02d}"


def refund_amount(paid: int, fee: int) -> int:
    if fee < 0:
        raise ValueError("negative fee")
    if fee >= paid:
        return 0
    return paid - fee
