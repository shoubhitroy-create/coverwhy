"""Shipping rate and free-shipping eligibility helpers."""

from __future__ import annotations

FREE_SHIPPING_THRESHOLD_CENTS: dict[str, int] = {
    "US-OR": 5_000,
    "US-CA": 5_000,
    "US-NY": 7_500,
    "EU": 10_000,
}


def qualifies_for_free_shipping(subtotal_cents: int, region: str) -> bool:
    """Return True when the order subtotal meets the region threshold."""
    if subtotal_cents < 0:
        raise ValueError("subtotal_cents must be non-negative")
    threshold = FREE_SHIPPING_THRESHOLD_CENTS.get(region)
    if threshold is None:
        raise ValueError(f"unsupported shipping region: {region}")
    return subtotal_cents >= threshold


def estimate_shipping(
    weight_grams: int,
    region: str,
    *,
    express: bool = False,
    fragile: bool = False,
) -> int:
    """Estimate shipping fee in cents from parcel weight and options."""
    if weight_grams <= 0:
        raise ValueError("weight_grams must be positive")
    if region not in FREE_SHIPPING_THRESHOLD_CENTS:
        raise ValueError(f"unsupported shipping region: {region}")

    if region == "EU":
        base = 1_500
        per_500g = 400
    else:
        base = 600
        per_500g = 200

    extra_blocks = (weight_grams - 1) // 500
    cost = base + extra_blocks * per_500g

    if weight_grams > 5_000:
        cost += 750
    if express:
        cost += 1_200 if region != "EU" else 2_000
    if fragile:
        cost += 350

    return cost
