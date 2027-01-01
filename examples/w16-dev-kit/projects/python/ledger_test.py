from ledger import classify_entry


def test_ledger_credit():
    assert classify_entry(10) == "credit"


def test_ledger_debit():
    assert classify_entry(-5) == "debit"


def test_ledger_flat():
    assert classify_entry(0) == "flat"
