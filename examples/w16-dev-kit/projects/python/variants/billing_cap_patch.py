def compute_invoice(amount: int, discount_pct: int = 0) -> int:
    """Compute an integer invoice total after an optional percentage discount."""
    if amount < 0:
        raise ValueError("amount must be non-negative")
    if discount_pct <= 0:
        return amount
    discount = (amount * discount_pct) // 100
    return amount - discount


def apply_cap(total: int, cap: int) -> int:
    if cap < 0:
        raise ValueError("cap must be non-negative")
    if total > cap:
        return cap
    return total
