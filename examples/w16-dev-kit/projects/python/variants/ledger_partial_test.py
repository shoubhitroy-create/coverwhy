from ledger import classify_entry


def test_ledger_credit():
    assert classify_entry(10) == "credit"
