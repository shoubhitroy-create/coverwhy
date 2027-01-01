from shop.pricing import labels, shipping


def test_shipping_light():
    assert shipping(1) == 5


def test_labels():
    assert len(labels()) == 60
