"""Fixed reviewed Python unittest+coverage.py worker for local proof only."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as xml

import coverage

MAX_PACKAGE_BYTES = 64 * 1024 * 1024


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(stream.read()).hexdigest()


def identify() -> dict:
    # This identifies the actual chosen interpreter and imported coverage
    # implementation, not the complete transitive OS/runtime environment.
    root = Path(coverage.__file__).resolve().parent
    digest = hashlib.sha256()
    total = 0
    paths = sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".so", ".pyd"))
    if not paths or len(paths) > 1024:
        raise ValueError("unsupported coverage implementation")
    for path in paths:
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("linked coverage implementation")
        size = path.stat().st_size
        total += size
        if total > MAX_PACKAGE_BYTES:
            raise ValueError("oversized coverage implementation")
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + _hash(path).encode("ascii") + b"\n")
    return {"runner": "python-unittest-coverage-json-v1", "python_sha256": _hash(Path(sys.executable).resolve()),
            "python_version": ".".join(map(str, sys.version_info[:3])), "coverage_version": coverage.__version__,
            "coverage_implementation_sha256": digest.hexdigest(), "worker_sha256": _hash(Path(__file__).resolve())}


class Cases(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.rows: dict[str, str] = {}
        self.unsupported = False

    def record(self, test, outcome):
        name = test.id()
        if not isinstance(name, str) or not name or not name.isprintable() or len(name) > 512 or name in self.rows:
            self.unsupported = True
        self.rows[name] = outcome

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "pass")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "failure")

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "error")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "skipped")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.unsupported = True

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.unsupported = True

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        self.unsupported = True


def execute(source: Path, output: Path, expected: dict) -> int:
    if identify() != expected or Path.cwd() != source or not (source / "src").is_dir() or not (source / "tests").is_dir():
        return 2
    # A reviewed project is executed, not sandboxed. No report/config-provided
    # command, plugin, coverage config, hook, test filter or discovery path.
    sys.path.insert(0, str(source))
    run = coverage.Coverage(data_file=str(source / ".coverage"), config_file=False, source=["src"], branch=False)
    run.start()
    result = Cases()
    try:
        suite = unittest.TestLoader().discover(str(source / "tests"), pattern="test_*.py")
        suite.run(result)
    finally:
        run.stop()
        run.save()
    if result.unsupported or not 0 < result.testsRun == len(result.rows) <= 10000:
        return 2
    for name in ("head.report", "head.xml"):
        if os.path.lexists(output / name):
            return 2
    run.json_report(outfile=str(output / "head.report"))
    report = xml.Element("testsuite", name="reviewed-unittest", tests=str(result.testsRun), failures=str(len(result.failures)),
                         errors=str(len(result.errors)), skipped=str(len(result.skipped)))
    for name, outcome in sorted(result.rows.items()):
        entry = xml.SubElement(report, "testcase", classname="reviewed-unittest", name=name)
        if outcome != "pass":
            xml.SubElement(entry, outcome)
    with (output / "head.xml").open("xb") as stream:
        stream.write(xml.tostring(report, encoding="utf-8"))
    return 0 if result.wasSuccessful() else 1


def main() -> int:
    try:
        if sys.argv[1:] == ["identify"]:
            print(json.dumps(identify(), sort_keys=True))
            return 0
        if len(sys.argv) == 5 and sys.argv[1] == "run":
            return execute(Path(sys.argv[2]), Path(sys.argv[3]), json.loads(sys.argv[4]))
    except (ValueError, RuntimeError, OSError, ImportError, TypeError, AssertionError):
        pass
    return 2


if __name__ == "__main__":
    sys.exit(main())
