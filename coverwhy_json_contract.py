"""Pure, opt-in JSON evidence boundary primitives shared by local diagnostics.

Callers still own format-specific byte/depth/item/number validation, exception
classes and messages, schema versions, privacy projection and exit statuses.
In particular, existing numeric JSON schemas are not silently converted.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

MAX_EXACT_JSON_INTEGER = (1 << 53) - 1


def unique_object(pairs: Iterable[tuple[str, Any]], duplicate_error: Callable[[], Exception]) -> dict[str, Any]:
    """Strict object-pairs hook; preserve first-key order and the local error."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            # The caller supplies its existing error; never expose the key.
            raise duplicate_error()
        result[key] = value
    return result


def lossless_json_integers(value: Any, *, include_tuples: bool = False,
                           maximum: int = MAX_EXACT_JSON_INTEGER) -> Any:
    """Project large exact integers only in an explicitly opted-in schema.

    A bool is not an integer for this contract. Dictionary keys and other
    scalars are not rewritten. Existing list-only callers keep tuples intact;
    callers which already projected tuples to lists explicitly opt in here.
    This is not a parser, recursive structure validator or redactor.
    """
    def project(item: Any) -> Any:
        if type(item) is int and abs(item) > maximum:
            return str(item)
        if isinstance(item, dict):
            return {key: project(child) for key, child in item.items()}
        if isinstance(item, list) or (include_tuples and isinstance(item, tuple)):
            return [project(child) for child in item]
        return item

    return project(value)
