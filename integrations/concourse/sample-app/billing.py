"""Minimal billing module for the Concourse CI CoverWhy sample project."""


def prorate(monthly_cents: int, days_used: int, days_in_month: int = 30) -> int:
    if days_in_month <= 0:
        raise ValueError("days_in_month must be positive")
    if days_used <= 0:
        return 0
    if days_used >= days_in_month:
        return monthly_cents
    return (monthly_cents * days_used) // days_in_month


def invoice_status(balance_cents: int) -> str:
    if balance_cents < 0:
        return "credit"
    if balance_cents == 0:
        return "paid"
    return "due"
