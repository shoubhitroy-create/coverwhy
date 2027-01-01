import pytest

from billing import apply_cap


def test_apply_cap_below_limit():
    assert apply_cap(50, 100) == 50


def test_apply_cap_above_limit():
    assert apply_cap(150, 100) == 100


def test_apply_cap_negative_rejected():
    with pytest.raises(ValueError):
        apply_cap(10, -5)
