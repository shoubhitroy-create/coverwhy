import pytest

from billing import compute_invoice


def test_invoice_plain():
    assert compute_invoice(100) == 100


def test_invoice_discount():
    assert compute_invoice(200, 15) == 170


def test_invoice_negative_rejected():
    with pytest.raises(ValueError):
        compute_invoice(-1)
