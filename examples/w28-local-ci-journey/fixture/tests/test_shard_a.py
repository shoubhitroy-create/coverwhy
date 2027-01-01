import os

from pyapp.calc import classify_amount


def test_classify_high_amount() -> None:
    expected = "wrong-on-purpose" if os.environ.get("CW_JOURNEY_FAIL_NATIVE") == "1" else "high"
    assert classify_amount(150) == expected
