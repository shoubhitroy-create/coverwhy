"""Baseline pytest tests for shipping.py (intentionally partial)."""

from __future__ import annotations

from shipping import estimate_shipping


def test_estimate_shipping_domestic_standard() -> None:
    assert estimate_shipping(400, "US-OR") == 600
