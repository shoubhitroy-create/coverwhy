"""Independent synthetic and native Git standalone entrypoint controls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
CANARY = "AUDIT_CANARY_98324"
A, B, C = b"a"*40, b"b"*40, b"c"*40

class RepoReviewLater(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-later-git-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def invoke(self, route, *data, extra=(), scope=True):
        paths=[]
        for i, raw in enumerate(data):
            p = self.root / f"{CANARY}-{i}.dat"
            p.write_bytes(raw if isinstance(raw,bytes) else raw.encode())
            paths.append(str(p))
        args=[sys.executable,"-B","-m","coverwhy_repo_review_later",route,*paths,*extra]
        if scope:args.append("--scope-attested")
        out=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,check=False,timeout=15)
        self.assertNotIn(CANARY,out.stdout+out.stderr)
        return out

    def report(self, route, *data, extra=(), scope=True):
        out=self.invoke(route,*data,extra=extra,scope=scope)
        self.assertEqual(out.returncode,0,(route,out.stderr))
        report=json.loads(out.stdout)
        self.assertTrue(report["advisory_only"])
        self.assertFalse(report["scope_verified"])
        return report

    def reject(self, route, *data, extra=()):
        out=self.invoke(route,*data,extra=extra)
        self.assertEqual(out.returncode,2,(route,out.stdout,out.stderr))
        self.assertEqual(out.stdout,"")

    def test_range_series(self):
        rows=(b"1:  aaaaaaa = 1:  bbbbbbb "+CANARY.encode()+b"\n"
              b"2:  ccccccc ! 3:  ddddddd amended\n"
              b"3:  eeeeeee < -:  ------- removed\n"
              b"-:  ------- > 2:  fffffff added\n")
        r=self.report("range-series-review",rows)
        self.assertEqual(r["counts"],{"paired_equal_patch":1,"paired_changed_patch":1,"before_only_patch":1,
            "after_only_patch":1,"paired_position_changed":1})
        self.assertEqual(r["review_observations"],3)
        self.assertEqual(self.report("range-series-review",b"1: aaaaaaa = 1: bbbbbbb equal\n")["status"],"observations_only")
        self.reject("range-series-review",rows+b"2: aaaaaaa = 4: bbbbbbb duplicate position\n")
        self.reject("range-series-review",b"1: aaaaaaa > -: ------- invalid direction\n")
        self.assertEqual(self.report("range-series-review",b"")["status"],"limited_evidence")

    def test_bisect_history(self):
        base=b"git bisect start\n# status: waiting\n"+b"git bisect good "+A+b"\n"+b"git bisect bad "+B+b"\n"
        valid=base+b"# first 'bad' commit: ["+B+b"] "+CANARY.encode()+b"\n"
        r=self.report("bisect-history-review",valid)
        self.assertEqual(r["counts"]["first_bad_result_records"],1)
        self.assertEqual(r["status"],"observations_only")
        uncertain=self.report("bisect-history-review",base)
        self.assertEqual(uncertain["status"],"limited_evidence")
        conflict=self.report("bisect-history-review",valid+b"git bisect bad "+A+b"\n")
        self.assertIn("same_commit_recorded_good_and_bad",[x["kind"] for x in conflict["details"]])
        self.reject("bisect-history-review",base+b"echo "+CANARY.encode()+b"\n")

    @staticmethod
    def blame(oid,orig,final,text):
        return oid+b" "+str(orig).encode()+b" "+str(final).encode()+b" 1\nfilename "+CANARY.encode()+b"\n\t"+text+b"\n"

    def test_blame(self):
        a=self.blame(A,1,1,b"same")+self.blame(A,2,2,b"keep")
        b=self.blame(B,1,1,b"same")+self.blame(A,2,2,b"keep")
        r=self.report("blame-attribution-drift",a,b)
        self.assertEqual((r["counts"]["attribution_changed"],r["counts"]["attribution_same"]),(1,1))
        self.assertEqual(self.report("blame-attribution-drift",a,a)["counts"]["attribution_changed"],0)
        source_a=self.blame(A,1,1,b"same")
        source_b=source_a.replace(CANARY.encode(),b"other-origin.txt")
        renamed=self.report("blame-attribution-drift",source_a,source_b)
        self.assertEqual(renamed["counts"]["attribution_changed"],1)
        self.assertFalse(renamed["details"][0]["recorded_object_changed"])
        self.assertTrue(renamed["details"][0]["recorded_origin_filename_changed"])
        quoted=source_a.replace(CANARY.encode(),b'"other-origin.txt"')
        uncertain=self.report("blame-attribution-drift",source_a,quoted)
        self.assertEqual(uncertain["counts"]["attribution_changed"],0)
        self.assertEqual(uncertain["counts"]["unresolved_unique_matches"],1)
        repeated=self.blame(B,2,2,b"same")
        amb=self.report("blame-attribution-drift",a,self.blame(B,1,1,b"same")+repeated)
        self.assertEqual(amb["status"],"limited_evidence")
        self.assertEqual(amb["counts"]["ambiguous_common_text_groups"],1)
        self.assertEqual(self.report("blame-attribution-drift",a,self.blame(A,2,2,b"keep"))["status"],"limited_evidence")
        self.reject("blame-attribution-drift",a,b"bad native header\n")
        self.assertEqual(self.report("blame-attribution-drift",a,self.blame(b"0"*40,1,1,b"same"))["counts"]["unresolved_unique_matches"],1)

    def test_cochange(self):
        history=A+b"\0\n1\t0\ta.py\0"+"2\t0\t".encode()+CANARY.encode()+b"\0"+B+b"\0\n1\t0\ta.py\0-\t-\t"+CANARY.encode()+b"\0"+C+b"\0\n1\t0\tother.py\0"
        r=self.report("history-cochange",history,b"a.py\0")
        self.assertEqual(r["counts"]["commits_touching_focus"],2)
        self.assertEqual(r["counts"]["other_paths_with_observed_cochange"],1)
        self.assertEqual(r["details"][0]["selected_focus_commit_count"],2)
        self.assertEqual(self.report("history-cochange",history,b"missing.py\0")["status"],"limited_evidence")
        self.reject("history-cochange",history,b"a.py\0a.py\0")
        self.reject("history-cochange",A+b"\0\n1\t0\t\0old\0new\0",b"a.py\0")
        self.reject("history-cochange",A+b"\0\n-\t2\ta.py\0",b"a.py\0")

    def test_storage(self):
        a=b"count: 5\nsize: 8\nin-pack: 10\npacks: 1\nsize-pack: 50\nprune-packable: 2\ngarbage: 0\nsize-garbage: 0\n"
        b=a.replace(b"size: 8\n",b"size: 16\n")
        r=self.report("object-store-footprint",a,b)
        self.assertEqual(r["counts"]["after_loose_kib"],16)
        self.assertEqual(r["details"][0]["delta"],8)
        self.assertEqual(self.report("object-store-footprint",a,a)["review_observations"],0)
        self.assertEqual(self.report("object-store-footprint",a,a+b"alternate: "+CANARY.encode()+b"\n")["status"],"limited_evidence")
        self.reject("object-store-footprint",a,a.replace(b"size: 8\n",b"size: 8 KiB\n"))

    def test_integrity(self):
        d=b"dangling blob "+A+b"\nunreachable tree "+B+b"\n"
        r=self.report("object-integrity-receipts",d,extra=("--observed-exit","0"))
        self.assertEqual((r["counts"]["dangling_object"],r["counts"]["unreachable_object"],r["review_observations"]),(1,1,0))
        missing=b"missing blob "+A+b"\nbroken link from tree "+B+b"\n              to blob "+A+b"\nerror: "+CANARY.encode()+b"\n"
        m=self.report("object-integrity-receipts",missing,extra=("--observed-exit","1"))
        self.assertEqual((m["counts"]["missing_object"],m["counts"]["broken_link"],m["counts"]["producer_error_or_fatal"]),(1,1,1))
        self.assertEqual(self.report("object-integrity-receipts",b"")["status"],"limited_evidence")
        self.assertEqual(self.report("object-integrity-receipts",missing,extra=("--observed-exit","0"))["status"],"limited_evidence")
        self.reject("object-integrity-receipts",b"              to blob "+A+b"\n")
        self.reject("object-integrity-receipts",d,extra=("--observed-exit","-1"))

    def test_attestation(self):
        data=A+b"\0N\0\0"+B+b"\0G\0"+CANARY.encode()+b"\x1fother\0"+C+b"\0E\0\0"
        r=self.report("commit-attestation-review",data,extra=("--require-signoff-trailer","--require-recorded-good-signature"))
        self.assertEqual(r["counts"]["records_with_signoff_trailer"],1)
        self.assertEqual(r["counts"]["recorded_unsigned"],1)
        self.assertEqual(r["review_observations"],2)
        self.assertEqual(r["status"],"limited_evidence")
        self.assertEqual(self.report("commit-attestation-review",B+b"\0G\0signed text\0",extra=("--require-signoff-trailer","--require-recorded-good-signature"))["review_observations"],0)
        self.reject("commit-attestation-review",A+b"\0?\0\0")
        self.reject("commit-attestation-review",A+b"\0N\0\0"+A+b"\0G\0\0")

    def test_codeowners(self):
        rules=b"* @"+CANARY.encode()+b"\n/docs/ @team/docs\n/docs/private.txt\n*.py @python\n"
        changed=b"docs/readme.md\0docs/private.txt\0src/file.py\0"
        r=self.report("codeowners-coverage",rules,changed)
        self.assertEqual((r["counts"]["paths_with_owner_in_last_supported_rule"],r["counts"]["paths_without_owner_in_supported_projection"]),(2,1))
        self.assertEqual([x["matched_supported_rule_line"] for x in r["details"]],[2,3,4])
        self.assertEqual(self.report("codeowners-coverage",b"/docs @team/docs\n",b"docs/a/b.md\0")["counts"]["paths_with_owner_in_last_supported_rule"],1)
        uncertain=self.report("codeowners-coverage",b"/docs/ @team/docs\n**/f.py @other\n",changed)
        self.assertEqual(uncertain["status"],"limited_evidence")
        self.assertEqual(uncertain["review_observations"],0)
        self.reject("codeowners-coverage",rules,b"../secret.txt\0")

    def test_refs(self):
        data=A+b" refs/heads/"+CANARY.encode()+b"\n"+B+b" refs/tags/"+CANARY.encode()+b"\n"
        r=self.report("ref-shorthand-ambiguity",data)
        self.assertEqual(r["counts"]["ambiguous_shorthand_groups"],1)
        self.assertEqual(r["details"][0]["distinct_recorded_object_ids"],2)
        self.assertEqual(self.report("ref-shorthand-ambiguity",A+b" refs/heads/first\n"+A+b" refs/tags/second\n")["counts"]["ambiguous_shorthand_groups"],0)
        self.reject("ref-shorthand-ambiguity",data+A+b" refs/heads/"+CANARY.encode()+b"\n")
        self.reject("ref-shorthand-ambiguity",A+b" refs/tags/v1^{}\n")

    def test_grammar_targets(self):
        r=self.report("python-grammar-targets","x = 1\n",f"if ({CANARY} := 2):\n    pass\n",extra=("--target","3.7","--target","3.8"))
        self.assertEqual(r["counts"]["changed_parse_results"],1)
        self.assertEqual(r["details"][0]["after"],"post_target_syntax_marker_observed")
        self.assertEqual(r["details"][0]["after_known_post_target_markers"],{"assignment_expression":1})
        self.assertIn(r["details"][0]["after_target_parser"],("grammar_parse_accepted","syntax_rejected"))
        self.assertEqual(r["details"][1]["after"],"grammar_parse_accepted")
        self.assertEqual(self.report("python-grammar-targets","x=1\n","x=2\n",extra=("--target","3.8"))["review_observations"],0)
        self.assertEqual(self.report("python-grammar-targets","x=1\n","x=2\n",extra=("--target","3.19"))["status"],"limited_evidence")
        self.reject("python-grammar-targets",b"\xff",b"pass")
        self.reject("python-grammar-targets",b"x\x00",b"pass")
        self.reject("python-grammar-targets","pass","pass",extra=("--target",CANARY))

    def test_scope_privacy_limits_and_catalog(self):
        from coverwhy_repo_review_later.__main__ import WORKFLOWS
        self.assertEqual(len(WORKFLOWS),10)
        r=self.report("ref-shorthand-ambiguity",A+b" refs/heads/one\n",scope=False)
        self.assertEqual(r["status"],"limited_evidence")
        self.reject("ref-shorthand-ambiguity",b"x"*(2*1024*1024+1))
        self.reject("range-series-review",b"1: aaaaaaa = 1: bbbbbbb ok\n",extra=("--target","3.9"))
        self.assertEqual(self.report("ref-shorthand-ambiguity",b"")["status"],"limited_evidence")
        # Empty ref inventory is supported but limited; arbitrary argv remains private.
        out=subprocess.run([sys.executable,"-B","-m","coverwhy_repo_review_later",CANARY],cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(out.returncode,2);self.assertNotIn(CANARY,out.stdout+out.stderr)

    def test_checked_in_example_catalog(self):
        from coverwhy_repo_review_later.__main__ import WORKFLOWS
        catalogue=json.loads((ROOT/"docs/repo-review-later-catalog.json").read_text())
        self.assertEqual(catalogue["count"],10)
        self.assertEqual({r["workflow"] for r in catalogue["workflows"]},set(WORKFLOWS))
        options={"object-integrity-receipts":("--observed-exit","0"),"commit-attestation-review":("--require-signoff-trailer",),
                 "python-grammar-targets":("--target","3.7","--target","3.8")}
        for row in catalogue["workflows"]:
            name=row["workflow"]
            with self.subTest(name=name):
                selected=[(ROOT/"examples/repo-review-later"/p).read_bytes() for p in row["evidence_files"]]
                self.assertEqual(len(selected),WORKFLOWS[name][0])
                out=self.report(name,*selected,extra=options.get(name,()))
                self.assertEqual(out["workflow"],name)
                self.assertEqual(row["boundary"],WORKFLOWS[name][1])

    @unittest.skipUnless(shutil.which("git"),"native Git fixture producer unavailable")
    def test_native_blame_same_object_different_origin(self):
        repo=self.root/"origin-repo";repo.mkdir()
        env=dict(os.environ,GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,
                 GIT_AUTHOR_NAME="Synthetic fixture",GIT_AUTHOR_EMAIL="fixture@example.invalid",
                 GIT_COMMITTER_NAME="Synthetic fixture",GIT_COMMITTER_EMAIL="fixture@example.invalid")
        def git(*args):
            return subprocess.run(["git","-c","commit.gpgsign=false","-c","core.autocrlf=false",*args],
                                  cwd=repo,env=env,capture_output=True,check=True,timeout=15).stdout
        git("init","-q","-b","main")
        (repo/"a-origin.txt").write_bytes(b"one unique line\nalpha source\n")
        (repo/"b-origin.txt").write_bytes(b"one unique line\nbeta source\n")
        git("add","a-origin.txt","b-origin.txt");git("commit","-qm","base")
        base=git("rev-parse","HEAD").decode().strip()
        receipts=[]
        for branch,origin in (("first","a-origin.txt"),("second","b-origin.txt")):
            git("switch","-qc",branch,base);git("mv",origin,"target.txt");git("commit","-qm","rename")
            receipts.append(git("blame","--line-porcelain","--no-abbrev","HEAD","--","target.txt"))
        self.assertIn(b"filename a-origin.txt",receipts[0]);self.assertIn(b"filename b-origin.txt",receipts[1])
        r=self.report("blame-attribution-drift",*receipts)
        self.assertEqual(r["counts"]["unique_common_text_lines_compared"],1)
        self.assertEqual(r["counts"]["attribution_changed"],1)
        self.assertEqual(r["counts"]["attribution_same"],0)
        changed=r["details"][0]
        self.assertTrue(changed["recorded_origin_filename_changed"])
        self.assertFalse(changed["recorded_object_changed"])
        self.assertFalse(changed["recorded_original_line_changed"])
        self.assertNotIn("a-origin.txt",json.dumps(r));self.assertNotIn("b-origin.txt",json.dumps(r))

    @unittest.skipUnless(shutil.which("git"),"native Git fixture producer unavailable")
    def test_actual_git_producer(self):
        repo=self.root/"synthetic-repo";repo.mkdir()
        env=dict(os.environ,GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,
                 GIT_AUTHOR_NAME="Synthetic fixture",GIT_AUTHOR_EMAIL="fixture@example.invalid",
                 GIT_COMMITTER_NAME="Synthetic fixture",GIT_COMMITTER_EMAIL="fixture@example.invalid",
                 GIT_AUTHOR_DATE="2020-01-01T00:00:00Z",GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
        def git(*args,stdin=None):
            p=subprocess.run(["git","-c","commit.gpgsign=false","-c","core.autocrlf=false",*args],cwd=repo,env=env,
                input=stdin,capture_output=True,check=True,timeout=15)
            return p.stdout
        git("init","-q","-b","main")
        (repo/"a.txt").write_bytes(b"base alpha\nbase beta\n");(repo/"b.txt").write_bytes(b"one\n")
        git("add","a.txt","b.txt");git("commit","-qm","base")
        base=git("rev-parse","HEAD").decode().strip()
        before_objects=git("count-objects","-v")
        git("switch","-qc","old-series")
        (repo/"a.txt").write_bytes(b"new alpha\nbase beta\n");(repo/"b.txt").write_bytes(b"two\n")
        git("commit","-qam","old patch")
        old=git("rev-parse","HEAD").decode().strip()
        old_blame=git("blame","--line-porcelain","--no-abbrev",old,"--","a.txt")
        git("switch","-qc","new-series",base)
        (repo/"a.txt").write_bytes(b"new alpha\nbase beta\n");(repo/"b.txt").write_bytes(b"three\n")
        git("commit","-qam","new patch","-m","Signed-off-by: Synthetic Fixture <fixture@example.invalid>")
        new=git("rev-parse","HEAD").decode().strip()
        actual=git("range-diff","--no-color","--no-patch",base+".."+old,base+".."+new)
        r=self.report("range-series-review",actual)
        self.assertGreater(r["review_observations"],0)
        new_blame=git("blame","--line-porcelain","--no-abbrev",new,"--","a.txt")
        b=self.report("blame-attribution-drift",old_blame,new_blame)
        self.assertEqual((b["counts"]["attribution_changed"],b["counts"]["attribution_same"]),(1,1))
        git("commit","--allow-empty","-qm","empty checkpoint")
        newest=git("rev-parse","HEAD").decode().strip()
        native_history=git("log","-z","--format=%H","--numstat","--no-renames","HEAD")
        co=self.report("history-cochange",native_history,git("diff","--name-only","-z",base,new))
        self.assertEqual(co["counts"]["listed_commits"],3)
        self.assertEqual(co["counts"]["commits_touching_focus"],2)
        current_objects=git("count-objects","-v")
        self.assertGreater(self.report("object-store-footprint",before_objects,current_objects)["counts"]["after_loose_object_count"],0)
        git("hash-object","-w","--stdin",stdin=b"synthetic unreferenced blob")
        fsck=git("fsck","--full","--no-progress")
        self.assertGreaterEqual(self.report("object-integrity-receipts",fsck,extra=("--observed-exit","0"))["counts"]["dangling_object"],1)
        attest=git("log","-z","--format=%H%x00%G?%x00%(trailers:key=Signed-off-by,valueonly,separator=%x1f)",newest)
        self.assertEqual(self.report("commit-attestation-review",attest)["counts"]["records_with_signoff_trailer"],1)
        git("branch","shared",new);git("tag","shared",base)
        refs=self.report("ref-shorthand-ambiguity",git("show-ref"))
        self.assertEqual(refs["counts"]["ambiguous_shorthand_groups"],1)
        git("bisect","start");git("bisect","bad",newest);git("bisect","good",new)
        self.assertEqual(self.report("bisect-history-review",git("bisect","log"))["counts"]["first_bad_result_records"],1)

if __name__ == "__main__":
    unittest.main()
