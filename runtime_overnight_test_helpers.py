"""Shared test runner, never shipped as application runtime."""
from __future__ import annotations
import copy
import json
from pathlib import Path
import tempfile
import subprocess
import sys
from coverwhy_runtime_diagnostics.core import analyze, InputError
ROOT=Path(__file__).resolve().parent
EXAMPLES=ROOT/"examples/runtime-diagnostics"
def fixture(name):
    return json.loads((EXAMPLES/(name+".json")).read_text(encoding="utf-8"))
def invoke(name,path):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_runtime_diagnostics",name,str(path)],
                          cwd=ROOT,text=True,capture_output=True,timeout=30)
def contract(test,name,bad):
    raw=fixture(name)
    wanted=analyze(raw,name)
    test.assertEqual(wanted["evidence_status"],"listed_observations")
    p=invoke(name,EXAMPLES/(name+".json"))
    test.assertEqual(p.returncode,0,p.stderr);test.assertEqual(json.loads(p.stdout),wanted)
    test.assertNotIn("private-",p.stdout)
    for key in ("complete","same_scope"):
        partial=copy.deepcopy(raw);partial[key]=False
        test.assertEqual(analyze(partial)["evidence_status"],"inconclusive")
    broken=copy.deepcopy(raw);bad(broken["data"])
    with test.assertRaises(InputError):analyze(broken,name)
    with tempfile.TemporaryDirectory() as tmp:
        target=Path(tmp)/"private-invalid.json";target.write_text(json.dumps(broken),encoding="utf-8")
        q=invoke(name,target);test.assertEqual(q.returncode,2,q.stdout)
        test.assertEqual(q.stdout,"");test.assertNotIn("private-",q.stderr)
    return wanted["observations"]
