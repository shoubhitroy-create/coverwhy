"""Synthetic source for lexical API review. It is never executed."""
__all__ = ["read", "Writer", "extra"]
async def read(key: bytes, *, default=2, required) -> int:
    return 1
class Writer:
    @classmethod
    def store(cls, value):
        return value
def extra():
    yield 1
