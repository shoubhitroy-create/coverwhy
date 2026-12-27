"""Changed-source pack tests: native Git receipts, direct AST parity and local boundaries."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_changed_source_pack as pack

ROOT = Path(__file__).resolve().parent
PRIVATE = "PRIVATE_PACK_CANARY_8294"
FIRST = "module_" + PRIVATE + ".py"
SECOND = "test_module.py"
BASE = {
    FIRST: ("def func_" + PRIVATE + "(x=1):\n    return {1: '" + PRIVATE + "'}\n").encode(),
    SECOND: b"def test_example():\n    assert True\n    assert True\n",
}
HEAD = {
    FIRST: ("async def func_" + PRIVATE + "(x=2, *, y):\n    return {1: '" + PRIVATE + "', 1: 2}\n").encode(),
    SECOND: b"@pytest.mark.skip('local reason')\ndef test_example():\n    assert True\n",
}


class ChangedSourcePack(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cw-source-pack-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.before = self.root / ("before_" + PRIVATE)
        self.after = self.root / "after"
        self.before.mkdir(); self.after.mkdir()
        for folder, data in ((self.before, BASE), (self.after, HEAD)):
            for name, raw in data.items():
                (folder / name).write_bytes(raw)
        self.receipt = self.root / "paths.bin"
        self.receipt.write_bytes(FIRST.encode() + b"\x00" + SECOND.encode() + b"\x00")

    def call(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_changed_source_pack", *map(str,args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=30)

    def assert_private(self, result):
        self.assertNotIn(PRIVATE, result.stdout + result.stderr)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)

    def report(self, response):
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assert_private(response)
        return json.loads(response.stdout)

    def selection(self):
        return ["--paths0", self.receipt]

    def plan(self, *args, local=True):
        return self.report(self.call("plan", self.before, self.after, *args, *(["--local-view"] if local else []), "--json"))

    def run_plan(self, token, *args):
        return self.call("run", self.before, self.after, *args, "--confirm-plan", token, "--confirm-scope", "--json")

    def test_default_plan_and_review_private(self):
        p = self.plan(*self.selection(), local=False)
        self.assertEqual(p["status"], "plan_readable_pairs")
        self.assertIsNone(p["local_plan_sha256"])
        self.assertFalse(p["scope_confirmed_by_caller"])
        self.assertEqual(p["counts"]["paired_readable_files"], 2)
        self.assertTrue(all(not item["checks"] for item in p["file_rows"]))
        private = self.plan(*self.selection())
        token = private["local_plan_sha256"]
        self.assertRegex(token, r"^[a-f0-9]{64}$")
        reviewed = self.report(self.run_plan(token, *self.selection()))
        self.assertEqual(reviewed["status"], "changes_observed")
        self.assertTrue(reviewed["advisory_only"])
        self.assertTrue(reviewed["scope_confirmed_by_caller"])
        self.assertFalse(reviewed["scope_verified"])
        self.assertIsNone(reviewed["local_plan_sha256"])
        self.assertEqual(reviewed["counts"]["reviewed_pairs"], 2)
        self.assertEqual(reviewed["counts"]["checks_observed_changes"], 6)
        self.assertNotIn(token, json.dumps(reviewed))
        # The private root and identifiers are never printed, even opt-in.
        text = self.call("plan", self.before, self.after, *self.selection(), "--local-view")
        self.assertEqual(text.returncode, 0)
        self.assert_private(text)
        self.assertIn(token, text.stdout)
        out = self.call("run",self.before,self.after,*self.selection(),"--confirm-plan",token,"--confirm-scope")
        self.assertEqual(out.returncode,0);self.assert_private(out)
        self.assertIn("before line 1, after line 1",out.stdout)

    @unittest.skipUnless(shutil.which("git"), "Git unavailable; native producer receipt not tested")
    def test_native_git_selected_two_file_exact_direct_engine_parity(self):
        repo = self.root / "repo"
        repo.mkdir()
        hooks = self.root / "no-hooks"
        hooks.mkdir()
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_AUTHOR_NAME":"Synthetic Test", "GIT_AUTHOR_EMAIL":"synthetic@example.invalid",
               "GIT_COMMITTER_NAME":"Synthetic Test", "GIT_COMMITTER_EMAIL":"synthetic@example.invalid",
               "GIT_TERMINAL_PROMPT":"0"}
        def git(*args):
            result = subprocess.run(["git", "-c", "core.hooksPath="+str(hooks), "-c", "commit.gpgsign=false", *args],
                                    cwd=repo, env=env, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0)
            return result.stdout
        git("init", "-q")
        for data in (BASE, HEAD):
            for name, raw in data.items():
                (repo / name).write_bytes(raw)
            git("add", "--", FIRST, SECOND)
            git("commit", "-qm", "synthetic revision")
        raw = git("diff", "--name-only", "--no-renames", "-z", "HEAD^", "HEAD", "--")
        names = [s.decode("utf-8") for s in raw[:-1].split(b"\x00")]
        self.assertEqual(set(names), {FIRST,SECOND})
        self.receipt.write_bytes(raw)
        p = self.plan(*self.selection())
        actual = self.report(self.run_plan(p["local_plan_sha256"], *self.selection()))
        self.assertEqual(len(actual["file_rows"]), 2)
        for slot, (name,row) in enumerate(zip(names,actual["file_rows"]),1):
            self.assertEqual(row["file_slot"],slot)
            for check in row["checks"]:
                direct = subprocess.run([sys.executable,"-B","-m","coverwhy_source_review",check["workflow"],
                                         str(self.before/name),str(self.after/name),"--same-scope","--json"],
                                        cwd=ROOT,capture_output=True,text=True,timeout=20)
                self.assertEqual(direct.returncode,0,direct.stderr)
                self.assert_private(direct)
                self.assertEqual(check,json.loads(direct.stdout))

    def test_plan_mutations_no_review_and_unselected_files_ignore(self):
        token = self.plan(*self.selection())["local_plan_sha256"]
        (self.before/"not-selected.py").write_text("raise Exception('never executed')\n",encoding="utf-8")
        self.assertEqual(token,self.plan(*self.selection())["local_plan_sha256"])
        for bad in [self.run_plan(token,"--file",FIRST,"--file",SECOND),
                    self.call("run",self.after,self.before,*self.selection(),"--confirm-plan",token,"--confirm-scope","--json"),
                    self.call("run",self.before,self.after,*self.selection(),"--confirm-plan",token,"--json")]:
            self.assertEqual(bad.returncode,2);self.assertEqual(bad.stdout,"");self.assert_private(bad)
        original=self.receipt.read_bytes()
        self.receipt.write_bytes(SECOND.encode()+b"\x00"+FIRST.encode()+b"\x00")
        bad=self.run_plan(token,*self.selection());self.assertEqual(bad.returncode,2);self.assert_private(bad)
        self.receipt.write_bytes(original)
        (self.after/FIRST).write_bytes(HEAD[FIRST]+b"\n")
        bad=self.run_plan(token,*self.selection());self.assertEqual(bad.returncode,2);self.assertEqual(bad.stdout,"");self.assert_private(bad)
        self.assertNotIn(token,bad.stderr)
        new=self.plan(*self.selection())["local_plan_sha256"]
        self.assertNotEqual(token,new)
        self.assertEqual(self.run_plan(new,*self.selection()).returncode,0)

    def test_equal_bytes_distinct_roots_and_root_identity_mutation(self):
        token=self.plan("--file",FIRST)["local_plan_sha256"]
        moved=self.root/"original-before"
        self.before.rename(moved)
        self.before.mkdir();(self.before/FIRST).write_bytes(BASE[FIRST])
        bad=self.run_plan(token,"--file",FIRST)
        self.assertEqual(bad.returncode,2);self.assert_private(bad)
        same=self.call("plan",self.before,self.before,"--file",FIRST,"--json")
        self.assertEqual(same.returncode,2);self.assert_private(same)
        (self.after/FIRST).write_bytes(BASE[FIRST])
        token2=self.plan("--file",FIRST)["local_plan_sha256"]
        out=self.report(self.run_plan(token2,"--file",FIRST))
        self.assertEqual(out["status"],"observations_only")
        self.assertTrue(out["file_rows"][0]["byte_equality"])

    def test_one_sided_unsupported_invalid_and_ambiguous_remain_unknown(self):
        only="only.py"; txt="not-python.txt"; broken="broken.py"; ambiguous="ambiguous.py"
        (self.before/only).write_bytes(b"def only(): pass\n")
        for folder in (self.before,self.after):
            (folder/txt).write_bytes(b"no source is selected here")
            (folder/broken).write_bytes(b"def syntax(\n")
            (folder/ambiguous).write_bytes(b"def duplicate(x): pass\ndef duplicate(y): pass\n")
        args=[flag for name in (only,txt,broken,ambiguous) for flag in ("--file",name)]
        p=self.plan(*args)
        self.assertEqual(p["status"],"plan_partial")
        out=self.report(self.run_plan(p["local_plan_sha256"],*args))
        self.assertEqual(out["status"],"needs_evidence")
        a,b,c,d=out["file_rows"]
        self.assertEqual((a["pair_status"],a["after_evidence"],a["checks"]),("unpaired","not_observed",[]))
        self.assertEqual((b["pair_status"],b["byte_equality"],b["checks"]),("unsupported_type",None,[]))
        self.assertEqual((c["pair_status"],c["checks"]),("invalid_source_pair",[]))
        self.assertEqual(d["pair_status"],"limited_evidence")
        first=d["checks"][0]
        self.assertGreater(first["ambiguous_identities"],0)
        self.assertEqual(first["counts"]["changed"],0)

    def test_invalid_receipts_relative_aliases_bounds_and_private_argv(self):
        malformed=[b"", b"x.py", b"x.py\x00\x00", b"\xff.py\x00", b"a.py\x00A.py\x00",
                   "e\u0301.py\x00é.py\x00".encode(), b"../bad.py\x00",b"/ab.py\x00",
                   b"a/./b.py\x00",b"a//b.py\x00",b".secrets/a.py\x00",b"NUL.py\x00",
                   b"a.py:stream\x00",b"a\\b.py\x00",b"a.py\x00a.py\x00"]
        for raw in malformed:
            with self.subTest():
                self.receipt.write_bytes(raw)
                result=self.call("plan",self.before,self.after,*self.selection(),"--json")
                self.assertEqual(result.returncode,2);self.assertEqual(result.stdout,"");self.assert_private(result)
        too_many=[arg for i in range(pack.MAX_PATHS+1) for arg in ("--file",f"x{i}.py")]
        self.assertEqual(self.call("plan",self.before,self.after,*too_many).returncode,2)
        result=self.call("plan",self.before,self.after,"--file",PRIVATE+"/../x.py")
        self.assertEqual(result.returncode,2);self.assert_private(result)
        (self.after/FIRST).write_bytes(b" "*(pack.MAX_BYTES+1))
        p=self.plan("--file",FIRST)
        self.assertEqual(p["file_rows"][0]["after_evidence"],"unavailable")
        out=self.report(self.run_plan(p["local_plan_sha256"],"--file",FIRST))
        self.assertEqual(out["status"],"needs_evidence");self.assertEqual(out["file_rows"][0]["checks"],[])

    def test_links_and_unsupported_do_not_become_pairs(self):
        target=self.root/"outside.py"
        target.write_bytes(("def outside_"+PRIVATE+"(): pass\n").encode())
        file=self.after/FIRST
        file.unlink()
        try:
            file.symlink_to(target)
        except OSError:
            pass
        else:
            r=self.plan("--file",FIRST)
            self.assertEqual(r["file_rows"][0]["after_evidence"],"unavailable")
            file.unlink()
        try:
            os.link(target,file)
        except OSError:
            pass
        else:
            r=self.plan("--file",FIRST)
            self.assertEqual(r["file_rows"][0]["after_evidence"],"unavailable")
            file.unlink()
        nested=self.after/"nested"
        try:
            nested.symlink_to(self.root,target_is_directory=True)
        except OSError:
            pass
        else:
            r=self.plan("--file","nested/outside.py")
            self.assertEqual(r["file_rows"][0]["after_evidence"],"unavailable")
        alt=self.root/"linked-root"
        try:
            alt.symlink_to(self.before,target_is_directory=True)
        except OSError:
            pass
        else:
            r=self.call("plan",alt,self.after,"--file",FIRST)
            self.assertEqual(r.returncode,2);self.assert_private(r)
        if hasattr(os,"mkfifo"):
            os.mkfifo(self.after/"unsupported.txt")
            os.mkfifo(self.after/"named-pipe.py")
            p=self.plan("--file","unsupported.txt","--file","named-pipe.py")
            self.assertEqual(p["file_rows"][0]["after_evidence"],"unsupported_type")
            self.assertEqual(p["file_rows"][1]["after_evidence"],"unavailable")

    def test_documented_static_fixture_and_closed_pipe(self):
        root=ROOT/"examples"/"changed-source-pack"
        select=["--paths0",root/"changed-paths.bin"]
        args=[root/"base",root/"head",*select]
        p=self.report(self.call("plan",*args,"--local-view","--json"))
        out=self.report(self.call("run",*args,"--confirm-plan",p["local_plan_sha256"],"--confirm-scope","--json"))
        self.assertEqual(out["counts"]["checks_observed_changes"],6)
        self.assertEqual(out["counts"]["paired_readable_files"],2)
        for args2 in (["--help"],["plan",*map(str,args),"--json"]):
            with subprocess.Popen([sys.executable,"-B","-m","coverwhy_changed_source_pack",*args2],
                                  cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
                assert child.stdout is not None
                child.stdout.close();child.stdout=None
                _,err=child.communicate(timeout=20)
                self.assertEqual(child.returncode,0,err)
                self.assertEqual(err,b"")

    def test_captured_bytes_review_no_reopen_and_global_details_cap(self):
        selected=["stress0.py","stress1.py","stress2.py"]
        a="\n".join(f"def test_{i}(x=1):\n    assert True\n    return {{1: 2}}" for i in range(200)).encode()
        b="\n".join(f"@pytest.mark.skip\nasync def test_{i}(x=2, *, y):\n    assert True\n    assert True\n    return {{1: 2, 1: 3}}" for i in range(200)).encode()
        for name in selected:
            (self.before/name).write_bytes(a);(self.after/name).write_bytes(b)
        captured=pack.capture(str(self.before),str(self.after),selected,None)
        # The API's confirmed review uses this exact capture without reopening.
        (self.after/selected[0]).write_bytes(a)
        result=pack.review(captured,captured.token,True)
        self.assertEqual(result["counts"]["checks_observed_changes"],18)
        self.assertEqual(result["counts"]["retained_changed_rows"],pack.MAX_DETAILS)
        self.assertEqual(result["counts"]["omitted_changed_rows"],3600-pack.MAX_DETAILS)
        self.assertEqual(sum(len(check["rows"]) for row in result["file_rows"] for check in row["checks"]),pack.MAX_DETAILS)
        self.assertNotIn(PRIVATE,json.dumps(result))
        self.assertEqual(self.run_plan(captured.token,*[arg for name in selected for arg in ("--file",name)]).returncode,2)


if __name__=="__main__":unittest.main()
