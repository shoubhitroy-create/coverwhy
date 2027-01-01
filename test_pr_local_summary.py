"""Actual local Git/coverage.py/pytest comparison and strict check summary."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_pr_local_summary as local
import coverwhy_pr_check_preview as check

GIT=shutil.which("git")


@unittest.skipUnless(GIT and importlib.util.find_spec("coverage") and importlib.util.find_spec("pytest"),"requires Git, native coverage.py and pytest")
class LocalPRSummary(unittest.TestCase):
    def test_actual_native_pass_policy_failure_and_test_failure(self):
        with tempfile.TemporaryDirectory(prefix="cw-local-pr-summary.") as temp:
            root=Path(temp).resolve();repo=root/"source";repo.mkdir();logs=root/"logs";logs.mkdir();reports=root/"reports";reports.mkdir()
            env={**{k:v for k,v in os.environ.items() if not k.startswith(("GIT_","PYTEST_","COVERAGE_"))},
                 "PYTHONPATH":os.pathsep.join([str(Path(local.__file__).parent),str(Path(check.__file__).parent)]+os.environ.get("PYTHONPATH","").split(os.pathsep)),
                 "PYTHONDONTWRITEBYTECODE":"1","PYTHONIOENCODING":"utf-8","PYTEST_DISABLE_PLUGIN_AUTOLOAD":"1","GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,
                 "GIT_AUTHOR_NAME":"Controlled fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid","GIT_COMMITTER_NAME":"Controlled fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def git(*args):return subprocess.check_output([GIT,"-c","core.hooksPath="+os.devnull,"-c","commit.gpgsign=false",*args],cwd=repo,env=env).decode().strip()
            def cli(tag,module,*args,expected=0):
                cmd=list(map(str,[sys.executable,"-B","-m",module,*args]));p=subprocess.run(cmd,cwd=repo,env=env,capture_output=True,timeout=90)
                (logs/(tag+".stdout")).write_bytes(p.stdout);(logs/(tag+".stderr")).write_bytes(p.stderr);(logs/(tag+".exit")).write_text(str(p.returncode)+"\n")
                self.assertEqual(p.returncode,expected,(tag,p.stdout[-3000:],p.stderr[-3000:]));return p.stdout
            def put(path,data):path.write_bytes(data);return path
            def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
            git("init","-q");app=repo/"app.py";tests=repo/"test_app.py";cfg=repo/"coverwhy.json"
            cfg.write_text(json.dumps({"schema_version":1,"flags":{"unit":{"format":"coverage-py","reports":["coverage.json"],"expected_reports":1}},
                                       "project":{"min":"100"},"patch":{"min":"100"},"ignore":["test_app.py"]},sort_keys=True))
            base_code="def quote(quantity):\n    if quantity < 0:\n        return 0\n    return quantity * 2\n"
            healthy=base_code.replace("* 2","* 3");uncovered=healthy.replace("    return quantity * 3","    if quantity == 99:\n        # ordinary explanatory line\n        return 1\n    return quantity * 3")
            def test_code(expect):return f"from app import quote\n\ndef test_positive():\n    assert quote(3) == {expect}\n\ndef test_negative():\n    assert quote(-1) == 0\n"
            app.write_text(base_code);tests.write_text(test_code(6));(repo/".gitignore").write_text("coverage.json\n.coverage*\n__pycache__/\n.pytest_cache/\n")
            git("add","--all");git("commit","-qm","baseline reviewed quote and tests");base=git("rev-parse","HEAD");cfg_sha=sha(cfg)
            def native(label,wanted):
                folder=reports/label;folder.mkdir();junit=folder/"junit.xml";data=folder/".coverage"
                cli(label+"-native","coverage","run","--data-file",data,"--source=app","-m","pytest","-q","-p","no:cacheprovider","--junitxml",junit,"test_app.py",expected=wanted)
                cli(label+"-coverage-export","coverage","json","--data-file",data,"-o",repo/"coverage.json")
                cov=folder/"coverage.json";shutil.copyfile(repo/"coverage.json",cov);return cov,junit
            before,junit_before=native("base",0)
            snapshot=reports/"base.snapshot.json"
            # Base capture uses advisory to save a baseline even though no
            # comparison patch exists yet; all candidate evaluations strict.
            cli("baseline-snapshot","coverwhy_policy","--json","--advisory","--expect-tested-commit",base,"--expect-policy-sha256",cfg_sha,"--save-snapshot",snapshot)
            previous=None;cases=[]
            for label,source,expect,native_rc,policy_rc,reason in (("healthy",healthy,9,0,0,"passed"),("coverage-regression",uncovered,9,0,1,"failed_policy"),("native-regression",healthy,8,1,0,"native_failed")):
                app.write_text(source);tests.write_text(test_code(expect));git("add","-u");git("commit","-qm",label);head=git("rev-parse","HEAD")
                current,junit_current=native(label,native_rc);folder=reports/label
                raw=cli(label+"-policy","coverwhy_policy","--json","--policy-commit",base,"--expect-tested-commit",head,"--expect-policy-sha256",cfg_sha,
                        "--baseline",snapshot,"--expect-baseline-commit",base,"--git-base",base,expected=policy_rc)
                policy=put(folder/"policy.json",raw);doc=json.loads(raw);self.assertEqual(doc["baseline_commit"],base)
                cov=put(folder/"coverage-pair.json",cli(label+"-coverage-pair","coverwhy","--format","coverage-py","--json",before,current))
                junit=put(folder/"test-pair.json",cli(label+"-tests-pair","testhealth",junit_before,junit_current,"--json","--comparable","--base-revision",base,"--head-revision",head))
                plan=json.loads(cli(label+"-old-check","coverwhy_pr_check_preview","--head",head,"--native-exit",native_rc,"--policy-exit",policy_rc,"--report",policy,"--report-sha256",sha(policy),expected=native_rc or policy_rc));self.assertEqual(plan["reason"],reason)
                cli(label+"-old-advisory","coverwhy_pr_health","--expect","coverage","--expect","tests","--same-pr-scope","--baseline-revision",base,"--candidate-revision",head,"--report","coverage",cov,"--report","tests",junit)
                args=["--base",base,"--head",head,"--native-exit",native_rc,"--policy-exit",policy_rc,"--policy-report",policy,"--policy-sha256",sha(policy)]
                combined=cli(label+"-local-summary","coverwhy_pr_local_summary",*args,"--coverage",cov,"--coverage-sha256",sha(cov),"--tests",junit,"--tests-sha256",sha(junit),expected=native_rc or policy_rc).decode()
                self.assertIn(f"Outcome: `{reason}`",combined);self.assertIn(f"CoverWhy check: {'failure' if native_rc or policy_rc else 'success'}",combined)
                self.assertIn("Evaluated gate details",combined);self.assertIn("Threshold | Actual | Status",combined)
                self.assertIn("Observed coverage:",combined);self.assertIn("Saved JUnit caller revision labels match",combined)
                self.assertIn("Advisory observations do not alter the strict outcome",combined)
                if label=="coverage-regression":self.assertIn("measured units change: +2",combined);self.assertIn("project / min | 100 |",combined)
                if label=="native-regression":self.assertIn("Failure/error records: 0 → 1",combined);self.assertIn("Policy result: `passed`",combined)
                self.assertNotIn("app.py",combined)  # default retains W23 minimized navigation
                locations=cli(label+"-local-locations","coverwhy_pr_local_summary",*args,"--coverage",cov,"--coverage-sha256",sha(cov),"--tests",junit,"--tests-sha256",sha(junit),"--patch-git-root",repo,expected=native_rc or policy_rc).decode()
                self.assertIn("Policy-reported changed coordinates match",locations)
                self.assertIn(f"Outcome: `{reason}`",locations)
                if label=="coverage-regression":
                    self.assertIn("| ` app.py ` | Reported uncovered | 6 |",locations)
                    self.assertIn("| ` app.py ` | Unmeasured (not classified as uncovered) | 5 |",locations)
                    self.assertIn("Reported uncovered: 1; partial: 0; unmeasured: 1",locations)
                else:self.assertIn("No uncovered, partial or unmeasured locations were recorded",locations)
                cases.append((label,args,cov,junit,native_rc or policy_rc))
            label,args,cov,junit,rc=cases[0]
            missing=cli("ordinary-advisory-not-supplied","coverwhy_pr_local_summary",*args,expected=rc).decode()
            self.assertEqual(missing.count("Not supplied with both a file"),2);self.assertIn("CoverWhy check: success",missing)
            # Ordinary developer chooses another saved report from the wrong
            # comparison. Keep the independently validated strict decision;
            # do not merge different caller revision labels into it.
            wrong=cases[-1][3]
            wrong_summary=cli("ordinary-other-saved-test-pair","coverwhy_pr_local_summary",*args,"--coverage",cov,"--coverage-sha256",sha(cov),"--tests",wrong,"--tests-sha256",sha(wrong),expected=rc).decode()
            self.assertIn("Saved JUnit revision labels differ",wrong_summary);self.assertIn("CoverWhy check: success",wrong_summary)
            wrong_root=cli("ordinary-no-git-at-selected-folder","coverwhy_pr_local_summary",*args,"--patch-git-root",reports,expected=rc).decode()
            self.assertIn("Locations unavailable",wrong_root);self.assertIn("CoverWhy check: success",wrong_root)
            saved=os.environ.get("CW_LOCAL_PR_SUMMARY_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True);shutil.copytree(root,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','__pycache__'))
                subprocess.run([GIT,"bundle","create",target/"source.bundle","--all"],cwd=repo,env=env,check=True)
