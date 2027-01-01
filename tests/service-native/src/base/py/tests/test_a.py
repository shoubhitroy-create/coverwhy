import pytest

from shop.pricing import tax


def test_tax_standard():
    assert tax(200) == 40


@pytest.mark.skip(reason="fixture: a genuinely skipped test")
def test_tax_unknown():
    tax(1, "none")
