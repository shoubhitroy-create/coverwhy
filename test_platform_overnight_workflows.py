"""Actual six-family direct/routed preview verification from source or installed wheel."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

import coverwhy_platform
from coverwhy_preview_resources import example_path

SOURCE = Path(__file__).resolve().parent
INSTALLED = Path(coverwhy_platform.__file__).resolve().parent != SOURCE
CANARY = "PRIVATE_FAMILY_PREVIEW_CANARY_59552"

# Each case has a substantive result assertion. JSON fixtures are explicitly
# packaged, except the source-review Python inputs kept source only. In both
# environments copy only these reviewed samples into a new regular local file.
CASES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...], Any]] = {
    "operations-preview": ("rollout-convergence", ("@ops-preview/rollout-convergence.review.json",),
                           (), ("counts", "review"), 1),
    "supply-review": ("constraints", ("@supply-diagnostics/constraints.json",), ("--json",),
                      ("counts", "selected_version_outside_required_interval"), 2),
    "test-ops": ("acceptance-criteria", ("@test-operations/acceptance-criteria.json",), ("--json",),
                 ("facts", "criteria_without_test_links"), 1),
    "runtime-diagnostics": ("cgroup-cpu-throttling", ("@runtime-diagnostics/cgroup-cpu-throttling.json",),
                            (), ("observations", "observed_deltas", "nr_throttled"), 6),
    "source-review": ("parameter-contract", ("examples/source-review/api-before.py", "examples/source-review/api-after.py"),
                      ("--same-scope", "--json"), ("counts", "changed"), 2),
    "interop-diagnostics": ("avro-reader", ("@interop-diagnostics/batch1/avro-reader-finding.json",),
                            (), ("observation_counts", "reader_field_missing_without_default"), 1),
}


class OvernightPlatformTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="cw-overnight-smoke-")
        self.addCleanup(temp.cleanup)
        self.neutral=Path(temp.name).resolve()

    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module=="coverwhy_platform":
            executable=Path(sys.executable).parent/("coverwhy-platform.exe" if os.name=="nt" else "coverwhy-platform")
            return [str(executable),*args]
        return [sys.executable,*(["-I"] if INSTALLED else []),"-B","-m",module,*args]

    def invoke(self,module: str,args: list[str]):
        return subprocess.run(self.command(module,args),cwd=self.neutral if INSTALLED else SOURCE,
                              capture_output=True,text=True,timeout=35,check=False)

    def fixture(self, spec: str, route: str, i: int) -> str:
        if spec.startswith("@"):
            source=SOURCE/"examples"/spec[1:]
            bundled=example_path(spec[1:])
            data=bundled.read_bytes()
            self.assertEqual(data,source.read_bytes())
        else:
            # Reviewed source-only fixture is not shipped executable in wheel.
            source=SOURCE/spec
            data=source.read_bytes()
        target=self.neutral/(route+"-"+str(i)+source.suffix)
        target.write_bytes(data)
        return str(target)

    def arguments(self, route: str):
        workflow, paths, flags, _, _ = CASES[route]
        return [workflow,*(self.fixture(p,route,i) for i,p in enumerate(paths)),*flags]

    def test_all_six_static_catalog_and_direct_routed_actual_reports(self):
        listed={item["command"]:item for item in coverwhy_platform.catalog()["workflows"]}
        self.assertFalse(coverwhy_platform.catalog()["published_release_claim"])
        for route,(_,_,_,key,value) in CASES.items():
            with self.subTest(route=route):
                self.assertIn(route,listed)
                self.assertTrue(listed[route]["decision"].startswith("Advisory;"))
                self.assertEqual(listed[route]["availability"],"experimental source and local preview wheel")
                args=self.arguments(route)
                module=coverwhy_platform.WORKFLOWS[route].module.removesuffix(".__main__")
                direct=self.invoke(module,args)
                routed=self.invoke("coverwhy_platform",[route,*args])
                self.assertEqual(direct.returncode,0,direct.stderr)
                self.assertEqual(routed.returncode,0,routed.stderr)
                self.assertEqual(direct.stdout,routed.stdout)
                self.assertEqual(direct.stderr,routed.stderr)
                result=json.loads(routed.stdout)
                actual=result
                for part in key:actual=actual[part]
                self.assertEqual(actual,value)

    def test_all_six_reject_invalid_local_evidence_and_arguments(self):
        for route in CASES:
            with self.subTest(route=route):
                args=self.arguments(route)
                malformed=self.neutral/("malformed-"+route+".json")
                malformed.write_text("\x00"+CANARY,encoding="utf-8")
                invalid=[args[0],str(malformed),*args[2:]]
                result=self.invoke("coverwhy_platform",[route,*invalid])
                self.assertEqual(result.returncode,2,result.stderr)
                self.assertEqual(result.stdout,"")
                self.assertNotIn(CANARY,result.stderr)
                self.assertNotIn("Traceback",result.stderr)
                result=self.invoke("coverwhy_platform",[route,CANARY])
                self.assertEqual(result.returncode,2)
                self.assertNotIn(CANARY,result.stderr)
                self.assertNotIn("Traceback",result.stderr)

    def test_all_six_routed_report_and_help_closed_pipes(self):
        for route in CASES:
            for arguments in (self.arguments(route),["--help"]):
                with self.subTest(route=route,help=arguments==["--help"]):
                    command=self.command("coverwhy_platform",[route,*arguments])
                    with subprocess.Popen(command,cwd=self.neutral if INSTALLED else SOURCE,
                                          stdout=subprocess.PIPE,stderr=subprocess.PIPE) as process:
                        assert process.stdout is not None
                        process.stdout.close()
                        process.stdout=None
                        _,stderr=process.communicate(timeout=35)
                    self.assertEqual(process.returncode,0,stderr)
                    self.assertEqual(stderr,b"")


if __name__=="__main__":
    unittest.main()
