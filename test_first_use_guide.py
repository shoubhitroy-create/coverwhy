"""Curated guide: actual analyzer replay, safe sample lookup and private output."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import coverwhy_first_use_guide as guide_module
from coverwhy_first_use_guide import GUIDES, guide_for, list_guides
from coverwhy_preview_resources import example_path

ROOT = Path(__file__).resolve().parent
MODULE_ROOT = Path(guide_module.__file__).resolve().parent
INSTALLED = MODULE_ROOT != ROOT
CANARY = "PRIVATE_GUIDE_PATH_93612"


class FirstUseGuide(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-guide-installed-smoke-")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name).resolve() if INSTALLED else ROOT

    @staticmethod
    def command(module: str, args: tuple[str, ...] | list[str]) -> list[str]:
        # In a wheel smoke, the test file still resides in the source tree.
        # Its subprocess must not silently import that source via cwd or PYTHONPATH.
        return [sys.executable, *(["-I"] if INSTALLED else []), "-B", "-m", module, *args]

    def call(self, *args: str):
        return subprocess.run(self.command("coverwhy_first_use_guide", args),
                              cwd=self.cwd, capture_output=True, text=True, timeout=20)

    def test_fixed_index_and_route_help(self):
        listing = self.call("list", "--json")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        index = json.loads(listing.stdout)
        self.assertTrue(index["curated_only"])
        self.assertEqual({(row["family"],row["workflow"]) for row in index["routes"]}, set(GUIDES))
        self.assertEqual(len(index["routes"]), 16)
        self.assertNotIn(str(MODULE_ROOT), listing.stdout)
        for family, workflow in GUIDES:
            with self.subTest(workflow=workflow):
                q = self.call("show", family, workflow, "--json")
                self.assertEqual(q.returncode, 0, q.stderr)
                report = json.loads(q.stdout)
                if (family, workflow) == ("actions-artifact", "review"):
                    self.assertEqual(report["command_template_argv"][:3], ["coverwhy-platform", family, "ARTIFACTS.json"])
                    self.assertNotIn("review", report["command_template_argv"])
                else:
                    self.assertEqual(report["command_template_argv"][:3], ["coverwhy-platform", family, workflow])
                self.assertTrue(report["input_contract"] and report["trusted_capture_steps"] and report["scope_attestation"])
                self.assertIsNone(report["sample"]["local_argv"])
                self.assertEqual(report["sample"]["files"], [])
                self.assertNotIn(str(MODULE_ROOT), q.stdout)
                self.assertTrue("not" in report["read_result"] or "no " in report["read_result"])

    def test_default_does_not_open_or_locate_samples(self):
        with mock.patch("coverwhy_first_use_guide.example_path", side_effect=AssertionError), \
             mock.patch("coverwhy_first_use_guide.read_selected_bytes", side_effect=AssertionError):
            self.assertEqual(len(list_guides()["routes"]), 16)
            for family, workflow in GUIDES:
                self.assertIsNone(guide_for(family,workflow)["sample"]["local_argv"])

    def test_verified_sample_arguments_replay_real_analyzers(self):
        expected = {
            ("repository-review","range-series-review"):("counts","paired_changed_patch",1),
            ("native-supply","elf-dynamic"):("counts","recorded_needed_library_entry_not_in_prior",2),
            ("test-quality","screenshot-diff"):("metrics","changed_pixels",2),
            ("test-ops","acceptance-criteria"):("facts","criteria_without_test_links",1),
        }
        for (family, workflow), (group, metric, value) in expected.items():
            with self.subTest(workflow=workflow):
                q = self.call("show", family, workflow, "--sample-paths", "--json")
                self.assertEqual(q.returncode,0,q.stderr)
                report=json.loads(q.stdout); sample=report["sample"]
                self.assertEqual(sample["status"],"located")
                files=sample["files"]
                self.assertEqual(len(files),len(GUIDES[(family,workflow)].samples))
                self.assertTrue(all(Path(row["local_path"]).is_absolute() for row in files))
                self.assertTrue(all(MODULE_ROOT in Path(row["local_path"]).parents for row in files))
                args=sample["local_argv"]
                self.assertEqual(args[:3],["coverwhy-platform",family,workflow])
                if family!="repository-review":args.append("--json")
                result=subprocess.run(self.command("coverwhy_platform", args[1:]),
                                      cwd=self.cwd,capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(result.stdout)[group][metric],value)
        for family,workflow in set(GUIDES)-set(expected):
            report=guide_for(family,workflow,True)
            self.assertEqual(report["sample"]["status"],"no_bundled_sample")
            self.assertIsNone(report["sample"]["local_argv"])

    def test_rejected_samples_never_disclose_partial_or_unverified_paths(self):
        guide = GUIDES[("test-quality","screenshot-diff")]
        with tempfile.TemporaryDirectory(prefix="cw-guide-boundary-") as d:
            root=Path(d).resolve()
            first=root/(CANARY+"-first.png");second=root/(CANARY+"-second.png")
            first.write_bytes(example_path(guide.samples[0].relative).read_bytes())
            second.write_bytes(example_path(guide.samples[1].relative).read_bytes())
            def locate(name: str):
                return first if name==guide.samples[0].relative else second
            with mock.patch("coverwhy_first_use_guide.example_path",side_effect=locate):
                report=guide_for("test-quality","screenshot-diff",True)
                self.assertEqual(report["sample"]["status"],"located")
                self.assertIn(CANARY,json.dumps(report))
                # Second invalid asset: not even the valid first path is emitted.
                second.write_bytes(b"X"+second.read_bytes()[1:])
                self.assert_unavailable()
                second.write_bytes(example_path(guide.samples[1].relative).read_bytes())
                try:
                    hard=root/"other.png";os.link(second,hard)
                except OSError:
                    pass
                else:
                    self.assert_unavailable();hard.unlink()
                target=root/"target.png";second.rename(target)
                try:
                    second.symlink_to(target)
                except OSError:
                    pass
                else:
                    self.assert_unavailable();second.unlink()
                target.unlink()
                self.assert_unavailable()

    def assert_unavailable(self):
        report=guide_for("test-quality","screenshot-diff",True)
        self.assertEqual(report["sample"]["status"],"unavailable")
        self.assertIsNone(report["sample"]["local_argv"])
        self.assertEqual(report["sample"]["files"],[])
        self.assertNotIn(CANARY,json.dumps(report))

    def test_private_invalid_args_and_local_only_sample_opt_in(self):
        for args in (("show",CANARY,"parameter-contract"),("show","source-review",CANARY),
                     ("list",CANARY),("show","native-supply","elf-dynamic","--sample-paths",CANARY)):
            p=self.call(*args)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY,p.stdout+p.stderr)
            self.assertEqual(p.stdout,"")
        public=self.call("show","test-quality","screenshot-diff")
        self.assertEqual(public.returncode,0)
        self.assertIn("--sample-paths",public.stdout)
        self.assertNotIn(str(MODULE_ROOT),public.stdout)
        local=self.call("show","test-quality","screenshot-diff","--sample-paths")
        self.assertEqual(local.returncode,0)
        self.assertIn("not a shell command",local.stdout)
        self.assertIn("pixels-base.png",local.stdout)
        self.assertIn(str(MODULE_ROOT),local.stdout)

    def test_real_closed_output_pipe_guide_and_help(self):
        for args in (["--help"],["list","--json"],["show","test-quality","screenshot-diff","--sample-paths"]):
            with subprocess.Popen(self.command("coverwhy_first_use_guide", args),
                                  cwd=self.cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
                assert p.stdout is not None
                p.stdout.close();p.stdout=None
                _,err=p.communicate(timeout=20)
                self.assertEqual(p.returncode,0,err)
                self.assertEqual(err,b"")


if __name__=="__main__":unittest.main()
