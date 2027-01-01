"""Tiny branching module split across two complementary pytest shards."""


def classify_amount(amount: int) -> str:
    if amount >= 100:
        return "high"
    return "standard"
