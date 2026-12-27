@pytest.mark.skip("illustrative marker, not an executed test")  # noqa: F821
def test_total():
    assert 2 + 2 == 4
