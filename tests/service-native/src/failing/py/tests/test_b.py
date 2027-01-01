from shop.pricing import refund, shipping


def test_shipping_light():
    assert shipping(1) == 5


def test_refund_late():
    assert refund(10, 31) == 0


def test_refund_in_time():
    assert refund(10, 1) == 9
