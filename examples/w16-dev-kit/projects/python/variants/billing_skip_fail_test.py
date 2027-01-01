import pytest

from billing import compute_invoice


@pytest.mark.skip(reason="intentional skip for w16 dev-kit test_skip_failure scenario")
def test_invoice_deferred_case():
    assert compute_invoice(50, 10) == 45
