"""Invented example reports for `coverwhy-tests demo`. docs/index.html builds the same data for its examples."""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import quoteattr

# name, outcome ("", "failure", "error" or "skipped"), message, milliseconds
Row = Tuple[str, str, str, int]


def junit(modules: Dict[str, List[Row]], stamp: str = "2026-01-05T09:00:00", declared: Optional[int] = None) -> str:
    rows = [(module, row) for module, tests in modules.items() for row in tests]
    counts = {kind: sum(row[1] == kind for _, row in rows) for kind in ("failure", "error", "skipped")}
    out = ['<?xml version="1.0" encoding="utf-8"?>\n<testsuites>',
           f'<testsuite name="pytest" errors="{counts["error"]}" failures="{counts["failure"]}" skipped="{counts["skipped"]}" '
           f'tests="{len(rows) if declared is None else declared}" timestamp="{stamp}">']
    for module, (name, outcome, message, ms) in rows:
        head = f'<testcase classname={quoteattr(module)} name={quoteattr(name)} time="{ms // 1000}.{ms % 1000:03d}"'
        out.append(f"{head}><{outcome} message={quoteattr(message)}/></testcase>" if outcome else head + "/>")
    return "\n".join(out) + "\n</testsuite>\n</testsuites>\n"


def _passing(prefix: str, count: int, ms: int = 12) -> List[Row]:
    return [(f"test_{prefix}_{i}", "", "", ms + i) for i in range(1, count + 1)]


def _refused(port: int) -> str:
    return f"ConnectionRefusedError: [Errno 111] Connection refused: orders-db at 127.0.0.1:{port}"


def failures() -> str:
    """One run: 100 tests, 12 failures with one error, 2 setup errors with another, 5 skips."""
    orders: List[Row] = [(f"test_order_{i}", "failure", _refused(50000 + i), 5000 + i) if i <= 9 else row
                         for i, row in enumerate(_passing("order", 30), 1)]
    cart: List[Row] = [(f"test_cart_{i}", "failure", _refused(50020 + i), 5000 + i) if i <= 3 else row
                       for i, row in enumerate(_passing("cart", 30), 1)]
    reports: List[Row] = [(f"test_report_{i}", "error", "failed on setup with \"FileNotFoundError: [Errno 2] No such file or directory: "
                           "'fixtures/report.json'\"", 1) if i <= 2 else row for i, row in enumerate(_passing("report", 15), 1)]
    users: List[Row] = [(f"test_user_{i}", "skipped", "needs a browser", 0) if i <= 5 else row
                        for i, row in enumerate(_passing("user", 25), 1)]
    return junit({"tests.test_orders": orders, "tests.test_cart": cart, "tests.test_users": users, "tests.test_reports": reports})


def vanished() -> Tuple[str, str]:
    """Two runs: a whole test module is gone, one test is newly skipped, and nothing fails."""
    old = {"tests.test_orders": _passing("order", 20), "tests.test_cart": _passing("cart", 18), "tests.test_payments": _passing("payment", 12)}
    new = {"tests.test_orders": _passing("order", 20), "tests.test_cart": [("test_cart_1", "skipped", "slow in CI", 0)] + _passing("cart", 18)[1:]}
    return junit(old), junit(new, "2026-01-06T09:00:00")


def coverage() -> Tuple[str, str]:
    """coverage.py JSON: 71% to 78% while fewer lines are covered, because payments.py is not measured."""
    def report(files: Dict[str, Tuple[int, int]]) -> str:
        return json.dumps({
            "meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
            "files": {name: {"executed_lines": list(range(1, hit + 1)), "missing_lines": list(range(hit + 1, total + 1)), "excluded_lines": []}
                      for name, (hit, total) in files.items()},
            "totals": {"covered_lines": sum(h for h, _ in files.values()), "num_statements": sum(t for _, t in files.values()),
                       "missing_lines": sum(t - h for h, t in files.values()), "excluded_lines": 0}}, separators=(",", ":"))

    kept = {"app/orders.py": (310, 400), "app/cart.py": (314, 400)}
    return report({**kept, "app/payments.py": (86, 200)}), report(kept)


def runs() -> List[str]:
    """Six runs, oldest first: one test changes back and forth, one starts to fail, one always fails, one gets slower."""
    result = []
    for day in range(1, 7):
        rows = _passing("order", 8)
        if day in (2, 5):
            rows[1] = ("test_order_2", "failure", "TimeoutError: no answer from the queue after 5.0s", 5000)
        if day >= 4:
            rows[2] = ("test_order_3", "failure", "AssertionError: assert 41 == 42", 14)
        rows[3] = ("test_order_4", "failure", "KeyError: 'currency'", 3)
        rows[4] = ("test_order_5", "", "", 200 + day if day < 4 else 900 + day)
        result.append(junit({"tests.test_orders": rows}, f"2026-01-{day:02d}T09:00:00"))
    return result
