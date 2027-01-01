"""Ordinary native Go weighted statements versus changed-line block states."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
GIT = shutil.which("git")
GO = shutil.which("go")


def actual_go():
    if not GO:
        return False
    try:
        return subprocess.check_output([GO, "version"], stderr=subprocess.DEVNULL,
                                       text=True, timeout=10).startswith("go version go")
    except (OSError, subprocess.SubprocessError):
        return False


class PatchDisplaySemantics(unittest.TestCase):
    def test_ordinary_line_scope_and_missing_measurement_are_distinct(self):
        from coverwhy_pr_local_summary import _patch_state_details
        checks=[(1,{"kind":"patch","rule":"min","status":"inconclusive","scope":"total"})]
        patch={"covered":1,"uncovered":1,"partial":0,"unmeasured":2,"measured":2}
        report={"scopes":{"total":{"unit":"lines","patch":patch}}}
        text="\n".join(_patch_state_details(report,checks))
        self.assertIn("1 covered, 1 uncovered, 0 partial; 2 measured changed lines. 2 unmeasured additions outside that denominator.",text)
        self.assertIn("complete comparable patch evidence is unproven",text)
        self.assertNotIn("fully covered",text)
        self.assertNotIn("weighted Go statements",text)
        # A regular historical receipt may lack the optional breakdown.
        # Do not invent missing counts in that case.
        del patch["partial"]
        self.assertEqual(_patch_state_details(report,checks),[])

@unittest.skipUnless(GIT and actual_go(), "requires existing Git and actual native Go toolchain")
class NativeGoPatchReview(unittest.TestCase):
    def test_partial_changed_line_differs_from_weighted_statement_result(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-go-patch-review.") as temp:
            root = Path(temp).resolve()
            source = root/"source"
            source.mkdir()
            reports = root/"reports"
            reports.mkdir()
            env={k:v for k,v in os.environ.items() if not k.startswith(("GIT_",))}
            env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                       GIT_CONFIG_NOSYSTEM="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                       GIT_AUTHOR_NAME="Controlled fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                       GIT_COMMITTER_NAME="Controlled fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                       GOTOOLCHAIN="local", GOPROXY="off", GOSUMDB="off")
            # A caller may select their already-available local Go cache.
            if not env.get("GOCACHE"):
                env["GOCACHE"] = str(root/"go-cache")

            def git(*args):
                return subprocess.check_output([GIT,"-c","core.hooksPath="+os.devnull,
                                                "-c","commit.gpgsign=false",*args],
                                               cwd=source,env=env,text=True).strip()

            def invoke(tag, command, expected=0):
                result=subprocess.run(list(map(str,command)),cwd=source,env=env,text=True,encoding="utf-8",
                                      capture_output=True,timeout=120)
                (reports/(tag+".stdout")).write_text(result.stdout,encoding="utf-8")
                (reports/(tag+".stderr")).write_text(result.stderr,encoding="utf-8")
                (reports/(tag+".exit")).write_text(str(result.returncode)+"\n",encoding="utf-8")
                self.assertEqual(result.returncode,expected,(tag,result.stdout[-1000:],result.stderr))
                return result.stdout

            def cli(tag,module,*args,expected=0):
                return invoke(tag,[sys.executable,"-B","-m",module,*args],expected)

            def sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()

            git("init","-q")
            (source/"go.mod").write_text("module example.org/pricing\n\ngo 1.20\n",encoding="utf-8")
            cfg=source/"coverwhy.json"
            cfg.write_text(json.dumps({
                "schema_version":1, "flags":{"unit":{"format":"go","reports":["coverage.out"],"expected_reports":1}},
                "project":{"min":"75"}, "patch":{"min":"75"}, "ignore":["*_test.go"]
            }),encoding="utf-8")
            (source/".gitignore").write_text("coverage.out\n",encoding="utf-8")
            code=source/"pricing.go"
            tests=source/"pricing_test.go"
            code.write_text("package pricing\n\nfunc Price(n int) int {\n"
                            "    if n > 0 { return n * 2 }; return 0\n}\n"
                            "func Bonus() int {\n    return 6\n}\n",encoding="utf-8")
            def write_tests(price,bonus):
                tests.write_text('package pricing\nimport "testing"\n'
                                 f'func TestPositive(t *testing.T) {{ if Price(2) != {price} || Bonus() != {bonus} {{ t.Fatal("wrong quote") }} }}\n',
                                 encoding="utf-8")
            write_tests(4,6)
            git("add","--all")
            git("commit","-qm","native Go baseline")
            base=git("rev-parse","HEAD")
            policy_sha=sha(cfg)

            def native(label):
                invoke(label+"-native",[GO,"test","-p","1","-count=1","-covermode=count","-coverprofile=coverage.out","./..."])
                copy=reports/(label+"-coverage.out")
                shutil.copyfile(source/"coverage.out",copy)
                invoke(label+"-native-totals",[GO,"tool","cover","-func",copy])
                return copy

            before=native("base")
            snapshot=reports/"base.snapshot.json"
            cli("baseline","coverwhy_policy","--json","--advisory","--expect-tested-commit",base,
                "--expect-policy-sha256",policy_sha,"--save-snapshot",snapshot)
            code.write_text("package pricing\n\n// Price uses an updated quote.\nfunc Price(n int) int {\n"
                            "    if n > 0 { return n * 3 }; return 1\n}\n"
                            "func Bonus() int {\n    return 7\n}\n",encoding="utf-8")
            write_tests(6,7)
            git("add","-u")
            git("commit","-qm","update positive quote and bonus")
            head=git("rev-parse","HEAD")
            (reports/"patch.diff").write_text(git("diff","--no-renames",base,head)+"\n",encoding="utf-8")
            candidate=native("head")

            # Independent arithmetic directly from native block coordinates.
            # Go NumStmt weights the project denominator, whereas physical
            # changed-line status uses whether all/some/no intersecting blocks ran.
            blocks=[]
            for entry in candidate.read_text().splitlines()[1:]:
                coords,weight,hits=entry.rsplit(" ",2)
                found=re.search(r":(\d+)\.(\d+),(\d+)\.(\d+)$",coords)
                self.assertIsNotNone(found)
                start,col,end,endcol=map(int,found.groups())
                blocks.append((start,end-(endcol==1 and end>start),int(weight),int(hits)>0))
            self.assertEqual((sum(weight for _,_,weight,hit in blocks if hit),
                              sum(weight for _,_,weight,_ in blocks)),(3,4))
            states={}
            for line in (3,5,8):
                hit=[hit for start,end,_,hit in blocks if start<=line<=end]
                states[line]=("unmeasured" if not hit else "covered" if all(hit) else
                              "partial" if any(hit) else "uncovered")
            self.assertEqual(states,{3:"unmeasured",5:"partial",8:"covered"})
            self.assertIn("75.0%",(reports/"head-native-totals.stdout").read_text())

            policy=reports/"policy.json"
            policy.write_text(cli("strict-policy","coverwhy_policy","--json","--policy-commit",base,
                                  "--expect-tested-commit",head,"--expect-policy-sha256",policy_sha,
                                  "--baseline",snapshot,"--expect-baseline-commit",base,"--git-base",base,
                                  expected=1),encoding="utf-8")
            doc=json.loads(policy.read_text())
            self.assertEqual(doc["problems"],[])
            checks=doc["checks"]
            self.assertEqual([(c["kind"],c["status"],c["actual"]) for c in checks],
                             [("project","pass","75.00"),("patch","fail","50.00")])
            total=doc["scopes"]["total"]
            self.assertEqual((total["covered"],total["measured"],total["unit"]),(3,4,"statements"))
            self.assertEqual({k:total["patch"][k] for k in ("covered","partial","uncovered","unmeasured","measured")},
                             {"covered":1,"partial":1,"uncovered":0,"unmeasured":1,"measured":2})
            self.assertEqual(doc["patch_files"]["pricing.go"],
                             {"covered":[8],"partial":[5],"uncovered":[],"unmeasured":[3]})
            args=["--base",base,"--head",head,"--native-exit",0,"--policy-exit",1,
                  "--policy-report",policy,"--policy-sha256",sha(policy)]
            default=cli("summary","coverwhy_pr_local_summary",*args,expected=1)
            optin=cli("summary-with-locations","coverwhy_pr_local_summary",*args,
                      "--patch-git-root",source,expected=1)
            counts=cli("summary-with-scope-counts","coverwhy_pr_local_summary",*args,"--scope-evidence",expected=1)
            self.assertIn("| 1 | measured statements | 3 | 4 | — | pass |",counts)
            self.assertIn("| 2 | measured changed lines | 1 | 2 | — | fail |",counts)
            self.assertIn("Outcome: `failed_policy`",counts)
            self.assertNotIn("pricing.go",counts)
            saved=os.environ.get("CW_GO_PATCH_REVIEW_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True)
                shutil.copytree(reports,target/"reports",dirs_exist_ok=True)
                shutil.copytree(source,target/"source",dirs_exist_ok=True,ignore=shutil.ignore_patterns(".git"))
                subprocess.run([GIT,"bundle","create",str(target/"source.bundle"),"--all"],
                               cwd=source,env=env,check=True,capture_output=True)
                (target/"revision.json").write_text(json.dumps({"base":base,"head":head}),encoding="utf-8")

            self.assertIn("Outcome: `failed_policy`",default)
            self.assertIn("Check #2: 1 fully covered, 0 uncovered, 1 partial; 2 measured changed lines. 1 unmeasured addition outside that denominator.",default)
            self.assertIn("Same scope records 3/4 weighted Go statements in the project metric; the patch states are block-derived changed lines, not branch coverage.",default)
            self.assertIn("Partial changed lines count in the measured denominator, but not as covered.",default)
            self.assertNotIn("pricing.go",default)
            self.assertIn("| ` pricing.go ` | Reported partial | 5 |",optin)
            self.assertIn("| ` pricing.go ` | Unmeasured (not classified as uncovered) | 3 |",optin)
            self.assertIn("Check #2: 1 fully covered, 0 uncovered, 1 partial",optin)


if __name__=="__main__":
    unittest.main()
