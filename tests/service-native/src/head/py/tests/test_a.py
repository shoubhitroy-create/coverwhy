import pytest

from shop.pricing import discount, tax


def test_tax_standard():
    assert tax(200) == 40


def test_tax_low():
    assert tax(100, "low") == 5


def test_discount():
    assert discount(10, "HALF") == 5
    assert discount(10, "") == 10


@pytest.mark.skip(reason="fixture: a genuinely skipped test")
def test_tax_unknown():
    tax(1, "none")
