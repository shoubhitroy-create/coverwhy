"""Baseline pytest tests for pricing.py."""

from __future__ import annotations

import pytest
from pricing import apply_discount, calculate_tax, invoice_total


def test_apply_discount_none() -> None:
    assert apply_discount(2_000, None) == 2_000


def test_apply_discount_save10() -> None:
    assert apply_discount(2_000, "SAVE10") == 1_800


def test_apply_discount_save20_high_subtotal() -> None:
    assert apply_discount(10_000, "SAVE20") == 8_000


def test_apply_discount_save20_low_subtotal() -> None:
    assert apply_discount(4_000, "SAVE20") == 3_600


def test_apply_discount_welcome() -> None:
    assert apply_discount(1_200, "WELCOME") == 700


def test_apply_discount_vip_bonus() -> None:
    assert apply_discount(6_000, "SAVE10", is_vip=True) == 5_150


def test_apply_discount_unknown_code() -> None:
    with pytest.raises(ValueError, match="unknown discount code"):
        apply_discount(1_000, "NOPE")


def test_apply_discount_negative_subtotal() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        apply_discount(-10, None)


def test_calculate_tax_exempt_and_rated() -> None:
    assert calculate_tax(1_000, "US-OR") == 0
    assert calculate_tax(1_000, "US-CA") == 83
    assert calculate_tax(1_000, "EU") == 200


def test_calculate_tax_errors() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        calculate_tax(-1, "US-OR")
    with pytest.raises(ValueError, match="unsupported tax region"):
        calculate_tax(100, "XX")


def test_invoice_total_happy_path() -> None:
    assert invoice_total([(1_500, 2)], discount_code="SAVE10", region="US-OR") == 2_700


def test_invoice_total_invalid_item() -> None:
    with pytest.raises(ValueError, match="positive quantity"):
        invoice_total([(1_000, 0)])
