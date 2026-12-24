"""Regression coverage for the opt-in full count-based comparison."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy import compare, parse_profile

CLI = [sys.executable, str(Path(__file__).parent / "coverwhy.py")]


def profiles(fmt):
    suffix = ".go" if fmt == "go" else ".py"
    counts = [
        ("stable/z" + suffix, 1, 1),
        ("stable/a" + suffix, 1, 1),
        ("empty/blank" + suffix, 0, 0),
        ("changed/main" + suffix, 0, 2),
    ]

    def report(head):
        rows = [(name, 2 if head and name.startswith("changed/") else covered, total)
                for name, covered, total in counts]
        if fmt == "go":
            return "mode: set\n" + "".join(
                f"{name}:1.1,1.2 {total} {int(covered > 0)}\n" for name, covered, total in rows
            )
        return json.dumps({
            "meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
            "files": {
                name: {"executed_lines": list(range(1, covered + 1)),
                       "missing_lines": list(range(covered + 1, total + 1))}
                for name, covered, total in rows
            },
        })

    return report(False), report(True), suffix


class ShowUnchanged(unittest.TestCase):
    def test_go_and_python_counts_and_order(self):
        for fmt in ("go", "coverage-py"):
            with self.subTest(fmt=fmt):
                raw_base, raw_head, suffix = profiles(fmt)
                base, head = parse_profile(raw_base), parse_profile(raw_head)
                default = compare(base, head, by_package=True)
                self.assertEqual([r["file"] for r in default["files"]], ["changed/main" + suffix])
                self.assertEqual([r["package"] for r in default["packages"]], ["changed"])
                full = compare(base, head, by_package=True, show_unchanged=True)
                self.assertEqual(set(full), set(default))
                self.assertEqual([r["file"] for r in full["files"]],
                                 [name + suffix for name in ("changed/main", "empty/blank", "stable/a", "stable/z")])
                self.assertEqual([r["package"] for r in full["packages"]], ["changed", "empty", "stable"])
                for key in ("files", "packages"):
                    self.assertEqual(full[key][0], default[key][0])
                    for row in full[key][1:]:
                        self.assertEqual(row["before"], row["after"])
                        self.assertEqual(row["scope"], "both")
                        self.assertEqual(row["impact_pp"], 0.0)
                    self.assertAlmostEqual(sum(r["impact_pp"] for r in full[key]), full["delta_pp"])
                self.assertEqual(full["files"][1]["before"], [0, 0])
                self.assertEqual(full["packages"][1]["before"], [0, 0])
                self.assertEqual(full["delta_pp"], 50.0)
                self.assertNotIn("packages", compare(base, head, show_unchanged=True))
                self.assertEqual(compare(base, base)["files"], [])
                self.assertEqual(len(compare(base, base, show_unchanged=True)["files"]), 4)

    def test_python_exclusion_only_and_scope_only_rows_are_not_hidden(self):
        def report(files):
            return parse_profile(json.dumps({
                "meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
                "files": files,
            }))

        live = {"executed_lines": [1], "missing_lines": [2]}
        empty = {"executed_lines": [], "missing_lines": []}
        base = report({"pkg/live.py": live, "pkg/empty.py": empty, "removed/blank.py": empty})
        head = report({"pkg/live.py": {**live, "excluded_lines": [3]},
                       "pkg/empty.py": empty, "added/blank.py": empty})
        default = compare(base, head)
        self.assertEqual([r["file"] for r in default["files"]],
                         ["added/blank.py", "pkg/live.py", "removed/blank.py"])
        full = compare(base, head, show_unchanged=True)
        self.assertEqual([r["file"] for r in full["files"]],
                         ["added/blank.py", "pkg/empty.py", "pkg/live.py", "removed/blank.py"])
        self.assertEqual(full["files"][2]["excluded_after"], 1)
        self.assertTrue(full["scope_changed"])
        self.assertTrue(all(r["impact_pp"] == 0.0 for r in full["files"]))

    def test_cli_pair_and_directory_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_dir, head_dir = root / "base", root / "head"
            base_dir.mkdir()
            head_dir.mkdir()
            expected = {}
            for fmt, ext in (("go", ".out"), ("coverage-py", ".json")):
                with self.subTest(fmt=fmt):
                    raw_base, raw_head, suffix = profiles(fmt)
                    base, head = base_dir / ("profile" + ext), head_dir / ("profile" + ext)
                    base.write_text(raw_base, encoding="utf-8")
                    head.write_text(raw_head, encoding="utf-8")
                    command = [*CLI, base, head, "--by-package"]
                    default = json.loads(subprocess.check_output([*command, "--json"], text=True))
                    self.assertEqual([r["file"] for r in default["files"]], ["changed/main" + suffix])
                    self.assertEqual([r["package"] for r in default["packages"]], ["changed"])
                    full = json.loads(subprocess.check_output(
                        [*command, "--json", "--show-unchanged"], text=True
                    ))
                    expected[base.name] = full
                    self.assertEqual(full, compare(parse_profile(raw_base), parse_profile(raw_head),
                                                   by_package=True, show_unchanged=True))
                    self.assertNotIn("empty/blank" + suffix,
                                     subprocess.check_output(command, text=True))
                    text = subprocess.check_output([*command, "--show-unchanged"], text=True)
                    self.assertIn("0/0 -> 0/0  empty/blank" + suffix, text)
                    self.assertIn("0/0 -> 0/0  empty\n", text)
                    self.assertIn("+0.000 pp", text)
            actual = json.loads(subprocess.check_output(
                [*CLI, base_dir, head_dir, "--json", "--by-package", "--show-unchanged"], text=True
            ))
            self.assertEqual(actual["profiles"], expected)

    def test_flag_rejects_non_count_comparison_modes(self):
        for args, error in (
            (["base.out"], "requires both base and head"),
            (["base.json", "head.json", "--diff", "patch.diff"], "not supported with --diff"),
        ):
            with self.subTest(args=args):
                run = subprocess.run([*CLI, *args, "--show-unchanged"], capture_output=True, text=True)
                self.assertEqual(run.returncode, 2)
                self.assertIn(error, run.stderr)


if __name__ == "__main__":
    unittest.main()
