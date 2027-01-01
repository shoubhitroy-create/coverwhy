def classify_entry(delta: int) -> str:
    """Classify a signed ledger delta as credit, debit, or flat."""
    if delta > 0:
        return "credit"
    if delta < 0:
        return "debit"
    return "flat"
