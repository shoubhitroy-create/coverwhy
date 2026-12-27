# Synthetic, parser-only test-source evidence.
@pytest.fixture(scope="session")
def fixture():
    pass
@pytest.mark.parametrize("x", [1, 3])
@pytest.mark.xfail
def test_example(x):
    pass

@pytest.fixture
def independent(dependent):
    pass
@pytest.fixture
def dependent(independent):
    pass
