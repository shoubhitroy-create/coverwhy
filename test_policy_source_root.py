"""CLI regression: a change's config cannot authorize sibling reads or outside go.mod."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

MODULE = Path(__file__).resolve().with_name("coverwhy_policy.py")


class PolicySourceRoot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.project = self.top / "project"
        self.outside = self.top / "outside"
        self.project.mkdir()
        self.outside.mkdir()
        (self.outside / "x.py").write_text("value = 1\n", encoding="utf-8")
        (self.outside / "report.info").write_text(
            "SF:x.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n", encoding="utf-8")
        self.config = {"schema_version": 1, "flags": {"unit": {
            "format": "lcov", "reports": ["../outside/report.info"]}},
            "project": {"min": "100"}}

    def cli(self, *args, config=None, expected=0):
        if config is not None:
            (self.project / "coverwhy.json").write_text(json.dumps(config), encoding="utf-8")
        run = subprocess.run([sys.executable, "-B", str(MODULE), "--json", *map(str, args)],
                             cwd=self.project, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        return json.loads(run.stdout) if run.stdout else run.stderr

    def symlink(self, path, target, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation is unavailable: {exc}")

    def test_config_cannot_authorize_sibling_source_root(self):
        for root in ("../outside", str(self.outside)):
            with self.subTest(root=root):
                err = self.cli(config={**self.config, "source_root": root}, expected=2)
                self.assertIn("config source_root must stay inside", err)
        # A trusted caller's explicit CLI root is the opt-in; valid selected
        # report paths remain available from that independently chosen root.
        actual = self.cli("--root", self.outside, config=self.config)
        self.assertEqual(actual["scopes"]["total"]["covered"], 1)
        self.assertEqual(actual["verdict"], "pass")

    def test_symlinked_root_cannot_escape_config_subtree(self):
        self.symlink(self.project / "escape", self.outside, directory=True)
        error = self.cli(config={**self.config, "source_root": "escape"}, expected=2)
        self.assertIn("config source_root must stay inside", error)

    def test_internal_source_root_still_works(self):
        inside = self.project / "src"
        inside.mkdir()
        (inside / "x.py").write_text("value = 1\n", encoding="utf-8")
        (self.project / "report.info").write_bytes((self.outside / "report.info").read_bytes())
        config = {**self.config, "source_root": "src", "flags": {"unit": {
            "format": "lcov", "reports": ["report.info"]}}}
        actual = self.cli(config=config)
        self.assertEqual(actual["verdict"], "pass")

    def test_default_config_symlink_cannot_select_external_project(self):
        (self.outside / "coverwhy.json").write_text(json.dumps({**self.config,
            "flags": {"unit": {"format": "lcov", "reports": ["report.info"]}}}), encoding="utf-8")
        self.symlink(self.project / "coverwhy.json", self.outside / "coverwhy.json")
        error = self.cli(expected=2)
        self.assertIn("configuration must be a regular non-symlink file", error)

    def go_fixture(self):
        (self.project / "x.go").write_text("package fixture\nfunc f() { _ = 1 }\n", encoding="utf-8")
        (self.project / "unit.out").write_text(
            "mode: set\nsynthetic.invalid/private-fixture/x.go:2.1,2.10 1 1\n", encoding="utf-8")
        return {"schema_version": 1, "flags": {"unit": {"format": "go", "reports": ["unit.out"]}},
                "project": {"min": "100"}}

    def test_external_go_mod_link_not_used_as_path_identity(self):
        config = self.go_fixture()
        (self.outside / "go.mod").write_text("module synthetic.invalid/private-fixture\n", encoding="utf-8")
        self.symlink(self.project / "go.mod", self.outside / "go.mod")
        actual = self.cli(config=config, expected=1)
        self.assertEqual(actual["verdict"], "inconclusive")
        self.assertTrue(actual["problems"])
        # Regular in-root metadata still supplies the canonical Go module root.
        (self.project / "go.mod").unlink()
        (self.project / "go.mod").write_bytes((self.outside / "go.mod").read_bytes())
        actual = self.cli(config=config)
        self.assertEqual(actual["verdict"], "pass")

    def test_oversized_module_metadata_is_not_used(self):
        config = self.go_fixture()
        with (self.project / "go.mod").open("wb") as stream:
            stream.write(b"module synthetic.invalid/private-fixture\n")
            stream.truncate(8 * 1024 * 1024 + 1)
        actual = self.cli(config=config, expected=1)
        self.assertEqual(actual["verdict"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
