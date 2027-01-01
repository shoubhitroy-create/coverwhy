#!/usr/bin/env python3
"""Run py-pricing unit tests under stdlib trace and emit LCOV coverage."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import trace
import unittest


def executable_lines(py_file: Path) -> list[int]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and not isinstance(node, (ast.Import, ast.ImportFrom, ast.Pass)):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                continue
            lines.add(node.lineno)
    return sorted(lines)


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("coverage.info")
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    target = (here / "pricing.py").resolve()

    tracer = trace.Trace(count=1, trace=0)
    suite = unittest.defaultTestLoader.discover(str(here), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=0)
    result = tracer.runfunc(runner.run, suite)

    counts = tracer.results().counts
    hit_map: dict[int, int] = {}
    for (fname, lineno), hits in counts.items():
        if Path(fname).resolve() == target:
            hit_map[lineno] = hit_map.get(lineno, 0) + hits

    exec_lines = executable_lines(target)
    lf = len(exec_lines)
    lh = sum(1 for ln in exec_lines if hit_map.get(ln, 0) > 0)
    rows = ["TN:", "SF:monorepo/py-pricing/pricing.py"]
    for ln in exec_lines:
        rows.append(f"DA:{ln},{hit_map.get(ln, 0)}")
    rows.extend([f"LF:{lf}", f"LH:{lh}", "end_of_record", ""])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(rows), encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
