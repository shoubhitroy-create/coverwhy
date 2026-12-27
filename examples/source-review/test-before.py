# Synthetic, parser-only test-source evidence.
@pytest.fixture(scope="function")
def fixture():
    pass
@pytest.mark.parametrize("x", [1, 2])
def test_example(x):
    assert x

@pytest.fixture
def independent():
    pass
@pytest.fixture
def dependent(independent):
    pass
