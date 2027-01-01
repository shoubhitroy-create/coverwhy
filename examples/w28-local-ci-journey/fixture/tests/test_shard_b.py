from pyapp.calc import classify_amount


def test_classify_standard_amount() -> None:
    assert classify_amount(25) == "standard"
