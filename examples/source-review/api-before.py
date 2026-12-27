"""Synthetic source for lexical API review. It is never executed."""
__all__ = ["read", "Writer"]
def read(key: str, *, default=1) -> int:
    return 1
class Writer:
    @staticmethod
    def store(value):
        return value
