"""Tiny pricing module for the W28 mixed-language monorepo CI example."""


def calculate_price(unit_cents: int, quantity: int, discount_pct: int = 0) -> int:
    """Return total price in cents after bounded integer discount."""
    if unit_cents < 0 or quantity < 0:
        raise ValueError("unit_cents and quantity must be nonnegative")
    if discount_pct < 0 or discount_pct > 50:
        raise ValueError("discount_pct must be between 0 and 50")
    subtotal = unit_cents * quantity
    if discount_pct == 0:
        return subtotal
    return subtotal - (subtotal * discount_pct) // 100
