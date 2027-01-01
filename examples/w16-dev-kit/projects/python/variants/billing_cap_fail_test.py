from billing import apply_cap


def test_apply_cap_below_limit():
    assert apply_cap(50, 100) == 50
