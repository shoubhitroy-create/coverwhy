"""Contract parity for the pure local JSON validation/projection leaf."""
from __future__ import annotations

import importlib
import json
import random
import unittest
from decimal import Decimal

from coverwhy_json_contract import MAX_EXACT_JSON_INTEGER, lossless_json_integers, unique_object

# Existing private entrypoints and their established exception messages. The
# common leaf does not establish a new public exception or error vocabulary.
HOOKS = (
    ("coverwhy_ops_preview._core", "_pairs", "InputError", "Duplicate JSON key."),
    ("coverwhy_supply_diagnostics.common", "_pairs", "EvidenceError", "duplicate JSON field"),
    ("coverwhy_test_ops.common", "_pairs", "InputError", "duplicate JSON key"),
    ("coverwhy_runtime_diagnostics.core", "_pairs", "InputError", "Duplicate JSON object key."),
    ("coverwhy_native_interop.common", "_pairs", "EvidenceError", "duplicate JSON key"),
    ("coverwhy_supply_evidence_next.json_input", "_pairs", "EvidenceError", "duplicate JSON key"),
    ("coverwhy_native_runtime", "no_duplicate_json_pairs", "Invalid", "Invalid or unsupported saved runtime evidence."),
    ("coverwhy_native_runtime_contracts", "duplicate_pairs", None, "Invalid or unsupported saved runtime evidence."),
)
PROJECTIONS = (
    ("coverwhy_runtime_diagnostics.core", "_lossless", True),
    ("coverwhy_native_source_later.core", "lossless_json", True),
    ("coverwhy_native_runtime", "lossless", False),
    ("coverwhy_python_qa_evidence.core", "lossless", False),
    ("coverwhy_run_pack", "_lossless", False),
)
PRIVATE = "PRIVATE_DUPLICATE_FIELD_7493"


def reference_projection(value, tuples):
    """Independent oracle: the pre-consolidation projection's exact domain."""
    if type(value) is int and (value > 9007199254740991 or value < -9007199254740991):
        return str(value)
    if isinstance(value, dict):
        return {k: reference_projection(v, tuples) for k, v in value.items()}
    if isinstance(value, list):
        return [reference_projection(v, tuples) for v in value]
    if tuples and isinstance(value, tuple):
        return [reference_projection(v, tuples) for v in value]
    return value


class SharedJsonContractTests(unittest.TestCase):
    def test_unique_object_factory_is_lazy_preserves_order_and_error(self):
        calls = []
        expected = ValueError("local curated message")
        def error():
            calls.append(1)
            return expected
        payload = [1, {"nested": True}]
        result = unique_object(iter([("β", payload), ("A", 1), ("a", 2)]), error)
        self.assertEqual(list(result), ["β", "A", "a"])
        self.assertIs(result["β"], payload)
        self.assertEqual(calls, [])
        with self.assertRaises(ValueError) as caught:
            unique_object([(PRIVATE, 1), (PRIVATE, 2), ("later", 3)], error)
        self.assertIs(caught.exception, expected)
        self.assertNotIn(PRIVATE, str(caught.exception))
        self.assertEqual(calls, [1])

    def test_eight_existing_hooks_keep_error_class_message_and_nested_rejection(self):
        native_invalid = importlib.import_module("coverwhy_native_runtime").Invalid
        for module, name, exc_name, message in HOOKS:
            m = importlib.import_module(module)
            hook = getattr(m, name)
            expected = getattr(m, exc_name) if exc_name else native_invalid
            with self.subTest(module=module):
                self.assertEqual(hook([]), {})
                self.assertEqual(list(hook([("a", 1), ("A", 2), ("é", 3), ("e\u0301", 4)])),
                                 ["a", "A", "é", "e\u0301"])
                for raw in ('{"'+PRIVATE+'":1,"'+PRIVATE+'":2}',
                            '{"outer":[{"'+PRIVATE+'":true,"'+PRIVATE+'":false}]}',
                            '{"a":0,"\\u0061":1}'):
                    with self.assertRaises(expected) as caught:
                        json.loads(raw, object_pairs_hook=hook)
                    self.assertIs(type(caught.exception), expected)
                    self.assertEqual(str(caught.exception), message)
                    self.assertNotIn(PRIVATE, str(caught.exception))

    def test_lossless_integer_boundaries_types_and_explicit_tuple_policy(self):
        limit = MAX_EXACT_JSON_INTEGER
        class IntSubclass(int):
            pass
        v = IntSubclass(2**60)
        dec = Decimal("12345678901234567890")
        value = {"positive": [limit, limit+1, -(limit+1), -limit, True, False, None],
                 "subclass": v, "decimal": dec, "float": float(2**54),
                 "tuple": (limit+1, {"more": -(limit+1)}), limit+1: "key"}
        list_only = lossless_json_integers(value)
        self.assertEqual(list_only["positive"], [limit, str(limit+1), str(-(limit+1)), -limit, True, False, None])
        self.assertIs(type(list_only["positive"][4]), bool)
        self.assertIs(list_only["subclass"], v)
        self.assertIs(list_only["decimal"], dec)
        self.assertIs(list_only["tuple"], value["tuple"])
        self.assertIn(limit+1, list_only)
        self.assertEqual(lossless_json_integers(value, include_tuples=True)["tuple"],
                         [str(limit+1), {"more": str(-(limit+1))}])
        self.assertEqual(lossless_json_integers([9, 10, -10, True], maximum=9), [9, "10", "-10", True])

    def test_generated_nested_wrapper_object_and_byte_parity(self):
        rng = random.Random(58129)
        limit = MAX_EXACT_JSON_INTEGER
        scalars = [True, False, None, "β", "", "9007199254740993", 0, 1, -1, limit, -limit,
                   limit+1, -(limit+1), 2**64-1, -(2**100), 3.5]
        def model(depth):
            kind = rng.randrange(4) if depth else 0
            if kind == 0:
                return rng.choice(scalars)
            if kind == 1:
                return {f"key{i}": model(depth-1) for i in range(rng.randrange(5))}
            children = [model(depth-1) for _ in range(rng.randrange(5))]
            return tuple(children) if kind == 2 else children
        examples = [model(5) for _ in range(500)]
        for module, name, include_tuples in PROJECTIONS:
            project = getattr(importlib.import_module(module), name)
            for index, raw in enumerate(examples):
                with self.subTest(module=module, index=index):
                    expected = reference_projection(raw, include_tuples)
                    actual = project(raw)
                    self.assertEqual(actual, expected)
                    self.assertIs(type(actual), type(expected))
                    self.assertEqual(json.dumps(actual, ensure_ascii=True, allow_nan=False, separators=(",", ":")),
                                     json.dumps(expected, ensure_ascii=True, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    unittest.main()
