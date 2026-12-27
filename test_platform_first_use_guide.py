"""Separate proposed launcher/package integration for the curated guide."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_platform

ROOT=Path(__file__).resolve().parent
MODULE_ROOT=Path(coverwhy_platform.__file__).resolve().parent
INSTALLED=MODULE_ROOT!=ROOT
CANARY="PRIVATE_GUIDE_ARG_93874"


class PlatformFirstUseGuide(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-platform-guide-installed-")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name).resolve() if INSTALLED else ROOT

    def run_cli(self, routed: bool, *args: str):
        if routed and INSTALLED:
            command=[str(Path(sys.executable).parent/("coverwhy-platform.exe" if os.name=="nt" else "coverwhy-platform")),"guide",*args]
        else:
            command=[sys.executable,*(["-I"] if INSTALLED else []),"-B","-m",
                     "coverwhy_platform" if routed else "coverwhy_first_use_guide",*(["guide"] if routed else []),*args]
        return subprocess.run(command,cwd=self.cwd,capture_output=True,text=True,timeout=20)

    def test_guide_is_discoverable_but_not_new_diagnostic_catalog_entry(self):
        self.assertIn("coverwhy-platform guide",coverwhy_platform._help())
        self.assertNotIn("guide",coverwhy_platform.WORKFLOWS)
        self.assertFalse(coverwhy_platform.catalog()["published_release_claim"])
        self.assertEqual(self.run_cli(True).stdout,self.run_cli(False,"list").stdout)
        for args in (("list","--json"),("show","source-review","parameter-contract","--json"),
                     ("show","repository-review","range-series-review","--sample-paths","--json"),
                     ("show",CANARY,"parameter-contract")):
            direct,routed=self.run_cli(False,*args),self.run_cli(True,*args)
            self.assertEqual((direct.returncode,direct.stdout,direct.stderr),(routed.returncode,routed.stdout,routed.stderr))
            self.assertEqual(routed.returncode,2 if CANARY in args else 0)
            self.assertNotIn(CANARY,routed.stdout+routed.stderr)

    def test_routed_local_sample_paths_reference_actual_analyzer(self):
        result=self.run_cli(True,"show","test-quality","screenshot-diff","--sample-paths","--json")
        self.assertEqual(result.returncode,0,result.stderr)
        sample=json.loads(result.stdout)["sample"]
        self.assertEqual(sample["status"],"located")
        self.assertTrue(all(MODULE_ROOT in Path(item["local_path"]).parents for item in sample["files"]))
        args=sample["local_argv"][1:]+["--json"]
        if INSTALLED:
            launcher=Path(sys.executable).parent/("coverwhy-platform.exe" if os.name=="nt" else "coverwhy-platform")
            command=[str(launcher),*args]
        else:
            command=[sys.executable,"-B","-m","coverwhy_platform",*args]
        proc=subprocess.run(command,cwd=self.cwd,capture_output=True,text=True,timeout=20)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["metrics"]["changed_pixels"],2)

    def test_actual_routed_closed_pipe(self):
        with tempfile.TemporaryDirectory() as d:
            cwd=Path(d) if INSTALLED else ROOT
            if INSTALLED:
                command=[str(Path(sys.executable).parent/("coverwhy-platform.exe" if os.name=="nt" else "coverwhy-platform"))]
            else:command=[sys.executable,"-B","-m","coverwhy_platform"]
            for args in (["guide","--help"],["guide","show","native-supply","elf-dynamic","--sample-paths"]):
                with subprocess.Popen(command+args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
                    assert p.stdout is not None
                    p.stdout.close();p.stdout=None
                    _,err=p.communicate(timeout=20)
                    self.assertEqual(p.returncode,0,err)
                    self.assertEqual(err,b"")


if __name__=="__main__":unittest.main()
