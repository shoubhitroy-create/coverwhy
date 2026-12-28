"""Git patch contracts and real Git-generated differential fixtures."""
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from coverwhy_changes import (
    MAX_BYTES, MAX_LINE_BYTES, PatchError, classify_path, compare_changes,
    format_changes, parse_patch, summarize_changes,
)

ROOT = Path(__file__).resolve().parent


def patch(path="src/example.py", hunk="@@ -1 +1 @@\n-old\n+new\n"):
    return (f"diff --git a/{path} b/{path}\nindex 1234..5678 100644\n"
            f"--- a/{path}\n+++ b/{path}\n" + hunk).encode()


class PatchContracts(unittest.TestCase):
    def test_context_add_delete_and_hunk_references(self):
        text = patch(hunk="@@ -1,4 +1,5 @@\n same\n-old\n+new\n+extra\n two\n last\n")
        report = summarize_changes(parse_patch(text))
        self.assertEqual(report["text_counts"], {"added": 2, "deleted": 1, "context": 3, "hunks": 1})
        self.assertEqual(report["sections"][0]["patch_line"], 1)
        self.assertEqual(report["sections"][0]["hunk_refs"], [5])
        hunk, = report["sections"][0]["hunk_ranges"]
        self.assertEqual((hunk["old_start"], hunk["old_count"], hunk["new_start"], hunk["new_count"]), (1, 4, 1, 5))
        self.assertEqual(report["composition"]["source"]["sections"], 1)

    def test_zero_context_separated_hunks(self):
        r = summarize_changes(parse_patch(patch(hunk="@@ -1 +1,2 @@\n-a\n+b\n+c\n@@ -5,2 +6 @@\n-d\n-e\n+f\n")))
        self.assertEqual(r["text_counts"], {"added": 3, "deleted": 3, "context": 0, "hunks": 2})

    def test_hunk_content_that_looks_like_metadata(self):
        p = patch(hunk="@@ -1,2 +1,2 @@\n--- a/not/a/header\n-@@ content\n+++ b/not/a/header\n+diff --git hi\n")
        r = summarize_changes(parse_patch(p))
        self.assertEqual(r["section_count"], 1)
        self.assertEqual(r["text_counts"]["added"], 2)
        self.assertEqual(r["text_counts"]["deleted"], 2)

    def test_newline_marker_on_each_side(self):
        p = patch(hunk="@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file\n")
        self.assertEqual(summarize_changes(parse_patch(p))["text_counts"]["added"], 1)

    def test_empty_patch_is_not_a_gate(self):
        r = summarize_changes(parse_patch(b""))
        self.assertEqual(r["section_count"], 0)
        self.assertTrue(r["advisory_only"])

    def test_malformed_hunks_rejected(self):
        malformed = [
            "@@ -1,2 +1 @@\n-x\n+y\n",  # missing old content
            "@@ -1 +1 @@\n-x\n+y\n+z\n", # overflow after valid count
            "@@ -0 +1 @@\n-x\n+y\n",
            "@@ -1 +1 @@\n x\n",  # no changed lines
            "@@ -1 +2 @@\n-x\n+y\n",  # impossible first gap
            "@@ -1 +1 @@\n-x\n+y\n@@ -1 +1 @@\n-a\n+b\n",
            "@@ -1 +1 @@\n-x\n+y\n@@ -5 +6 @@\n-a\n+b\n",
            "@@ -1 +1 @@\n\\ No newline at end of file\n-x\n+y\n",
            "@@ -1 +1 @@\n-x\n\\ No newline at end of file\n\\ No newline at end of file\n+y\n",
            "@@ -1 +1 @@\n-x\n\\ No newline at end of file\n+y\n@@ -4 +4 @@\n-a\n+b\n",
            "@@@ -1 -1 +1 @@@\n-x\n+y\n",
        ]
        for hunk in malformed:
            with self.subTest(hunk=hunk), self.assertRaises(PatchError):
                parse_patch(patch(hunk=hunk))

    def test_truncated_and_conflicting_metadata_rejected(self):
        rows = [
            b"diff --git a/a b/a\n",
            b"diff --git a/a b/a\nold mode 100644\n",
            b"diff --git a/a b/a\nnew file mode 100644\n",
            b"diff --git a/a b/a\nnew file mode 100644\nindex 0000000..abcdef1\n",
            b"diff --git a/a b/b\nsimilarity index 99%\nrename from a\nrename to b\n",
            b"diff --git a/a b/b\nsimilarity index 100%\nrename from a\n",
            b"diff --git a/a b/a\nnew file mode 100644\ndeleted file mode 100644\n",
            patch().replace(b"+++ b/src/example.py", b"+++ b/private.py"),
            patch().replace(b"index 1234..5678", b"index 0000..5678"),
            patch().replace(b"index 1234..5678 100644\n", b""),
            patch()[:-1],
            patch()+patch(),
        ]
        for raw in rows:
            with self.subTest(raw=raw), self.assertRaises(PatchError):
                parse_patch(raw)

    def test_size_encoding_and_path_bounds(self):
        for invalid in (b"x" * (MAX_BYTES + 1), b"x" * (MAX_LINE_BYTES + 1) + b"\n",
                        b"\xff\n", b"\0\n", b"\n"*100001,
                        patch("../escape.py"), patch("bad\\path.py"),
                        b'diff --git "a/some\\001name" "b/some\\001name"\nold mode 100644\nnew mode 100755\n'):
            with self.subTest(size=len(invalid)), self.assertRaises(PatchError):
                parse_patch(invalid)

    def test_empty_file_records_and_mode_change(self):
        p = (b"diff --git a/empty b/empty\nnew file mode 100644\nindex 0000000..e69de29\n"
             b"diff --git a/del b/del\ndeleted file mode 100644\nindex e69de29..0000000\n"
             b"diff --git a/run.sh b/run.sh\nold mode 100644\nnew mode 100755\n")
        r = summarize_changes(parse_patch(p))
        self.assertEqual(r["lifecycle_counts"], {"create": 1, "delete": 1, "mode_only": 1})
        self.assertEqual(r["text_counts"]["added"], 0)

    def test_rename_and_copy_with_no_fabricated_counts(self):
        p = (b"diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
             b"diff --git a/new.py b/copy.py\nsimilarity index 100%\ncopy from new.py\ncopy to copy.py\n")
        r = summarize_changes(parse_patch(p), show_paths=True)
        self.assertEqual(r["lifecycle_counts"], {"copy": 1, "rename": 1})
        self.assertEqual(r["text_counts"]["deleted"], 0)
        self.assertEqual({(a["before_path"], a["after_path"]) for a in r["sections"]},
                         {("old.py", "new.py"), ("new.py", "copy.py")})

    def test_binary_marker_without_text_counts(self):
        p = b"diff --git a/a b/a\nindex 1234..5678 100644\nBinary files a/a and b/a differ\n"
        r = summarize_changes(parse_patch(p))
        self.assertEqual(r["binary_sections"], 1)
        self.assertEqual(r["sections"][0]["binary"], "marker_only")
        self.assertFalse(r["sections"][0]["text_counts_available"])
        pair = compare_changes(parse_patch(p), parse_patch(patch("a")))["matches"][0]
        self.assertIsNone(pair["text_count_delta"])
        self.assertEqual(r["text_counts"]["added"], 0)
        self.assertIn("binary evidence", format_changes(r))
        with self.assertRaises(PatchError):
            parse_patch(p.replace(b"b/a differ", b"b/b differ"))

    def test_path_classification_transparent(self):
        checks = {"docs/api.py": "docs", "README.md": "docs", ".github/workflows/ci.yml": "config",
                  "pyproject.toml": "config", "tests/example.py": "test", "FooTest.java": "test",
                  "src/main_test.go": "test", "src/index.spec.ts": "test", "src/contest.py": "source",
                  "src/main.ts": "source", "data/values.json": "unknown"}
        for name, expected in checks.items():
            with self.subTest(name=name):
                self.assertEqual(classify_path(name), expected)

    def test_review_prompts_are_fact_bound(self):
        r = summarize_changes(parse_patch(patch("config/secret.yml")+patch("src/private.py")+patch("other.data")))
        codes = {row["code"] for row in r["review_checklist"]}
        self.assertTrue({"config_changes", "source_without_recognized_test_paths", "unknown_paths"} <= codes)
        with_tests = summarize_changes(parse_patch(patch("src/private.py")+patch("tests/test_private.py")))
        self.assertNotIn("source_without_recognized_test_paths", {row["code"] for row in with_tests["review_checklist"]})

    def test_exact_pair_comparison_and_reversal(self):
        old = parse_patch(patch("a.py")+patch("b.py"))
        new = parse_patch(patch("a.py", "@@ -1 +1,2 @@\n-a\n+b\n+c\n")+patch("c.py"))
        forward = compare_changes(old, new)
        back = compare_changes(new, old)
        self.assertEqual(forward["presence_counts"], {"both_supplied": 1, "only_in_base_patch": 1, "only_in_candidate_patch": 1})
        self.assertFalse(forward["scope_verified"])
        a, = [x for x in forward["matches"] if x["presence"] == "both_supplied"]
        b, = [x for x in back["matches"] if x["presence"] == "both_supplied"]
        self.assertEqual(a["text_count_delta"]["added"], 1)
        self.assertEqual(b["text_count_delta"]["added"], -1)
        self.assertTrue(all(x["text_count_delta"] is None for x in forward["matches"] if x["presence"] != "both_supplied"))

    def test_privacy_default_comparison_and_errors(self):
        p = patch("src/private_token.py", "@@ -1 +1 @@\n-SECRET_OLD\n+SECRET_NEW\n")
        report = summarize_changes(parse_patch(p))
        cmp = compare_changes(parse_patch(p), [])
        for text in (format_changes(report), json.dumps(report), format_changes(cmp), json.dumps(cmp)):
            self.assertNotIn("private_token", text)
            self.assertNotIn("SECRET_OLD", text)
            self.assertNotIn("SECRET_NEW", text)
        self.assertIn("src/private_token.py", json.dumps(summarize_changes(parse_patch(p), show_paths=True)))

    def test_cli_success_is_not_original_job_status(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "private_name.diff"
            p.write_bytes(patch("secret.py"))
            args = [sys.executable, "-m", "coverwhy_changes", "summarize", str(p), "--json"]
            run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(run.stdout)["text_counts"]["added"], 1)
            self.assertNotIn("secret.py", run.stdout)
            self.assertNotIn("private_name", run.stdout)
            p.write_bytes(b"PRIVATE MALFORMED\n")
            run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertNotIn("PRIVATE MALFORMED", run.stderr)
            self.assertNotIn("private_name", run.stderr)
            self.assertFalse(run.stdout)

    def test_pipe_and_no_file_writes(self):
        run = subprocess.run([sys.executable, "-m", "coverwhy_changes", "summarize", "-", "--json"],
                             cwd=ROOT, input=patch(), capture_output=True, check=True)
        self.assertEqual(json.loads(run.stdout)["text_counts"]["added"], 1)


@unittest.skipUnless(shutil.which("git"), "Git needed only for real fixture tests")
class RealGitPatches(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.quotePath", "true")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, stderr=subprocess.PIPE, timeout=20)

    def write(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, str):
            value = value.encode()
        p.write_bytes(value)
        return p

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def stage(self):
        self.git("add", ".")

    def diff(self, *args):
        return self.git("diff", "--cached", "--no-ext-diff", "--no-color", *args)

    def numstat(self, *args):
        raw = self.git("diff", "--cached", "--numstat", "-z", *args)
        plus = minus = 0
        for token in raw.split(b"\0"):
            fields = token.split(b"\t", 2)
            if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
                plus += int(fields[0])
                minus += int(fields[1])
        return plus, minus

    def test_real_hunks_quoting_unicode_and_lifecycle(self):
        self.write("folder b/internal space.txt", "old\n")
        self.write("é.py", "a\nlast")
        self.write("rename old.py", "one\ntwo\nthree\n")
        self.write("delete.py", "bye\n")
        self.write("tests/test_thing.py", "old\n")
        self.commit()
        self.write("folder b/internal space.txt", "new\nextra\n")
        self.write("é.py", "a\nchanged")
        (self.root/"rename old.py").rename(self.root/"moved é.py")
        (self.root/"delete.py").unlink()
        self.write("empty.py", b"")
        self.write("tests/test_thing.py", "new\n")
        self.stage()
        for opts in (("-M",), ("-M", "-U0")):
            with self.subTest(opts=opts):
                r = summarize_changes(parse_patch(self.diff(*opts)), show_paths=True)
                self.assertEqual((r["text_counts"]["added"], r["text_counts"]["deleted"]), self.numstat(*opts))
                self.assertEqual(r["lifecycle_counts"]["rename"], 1)
                self.assertEqual(r["lifecycle_counts"]["create"], 1)
                self.assertEqual(r["lifecycle_counts"]["delete"], 1)
                self.assertIn("folder b/internal space.txt", {x["after_path"] for x in r["sections"]})

    def test_native_copy_detection(self):
        self.write("src/a.py", "line1\nline2\nline3\nline4\n")
        self.commit()
        self.write("src/copy.py", "line1\nline2\nline3\nline4\n")
        self.stage()
        r = summarize_changes(parse_patch(self.diff("-C", "--find-copies-harder")))
        self.assertEqual(r["lifecycle_counts"], {"copy": 1})
        self.assertEqual(r["text_counts"]["added"], 0)

    def test_native_mode_change_and_binary_marker(self):
        self.write("script.sh", "echo hi\n")
        self.write("sample and blob.dat", b"\0old\x01"*100)
        self.commit()
        self.git("update-index", "--chmod=+x", "script.sh")
        self.write("sample and blob.dat", b"\0new\x02"*100)
        self.git("add", "sample and blob.dat")
        r = summarize_changes(parse_patch(self.diff()))
        self.assertEqual(r["binary_sections"], 1)
        self.assertEqual(r["lifecycle_counts"], {"mode_only": 1, "modify": 1})

    def test_encoded_binary_literal_delta_and_truncation(self):
        self.write("blob.dat", b"\0old"*100)
        rng = random.Random(4)
        source = b"\0" + bytes(rng.getrandbits(8) for _ in range(10000))
        self.write("delta.dat", source)
        self.commit()
        self.write("blob.dat", b"\0new"*100)
        self.write("delta.dat", source[:4000]+b"\0newbytes"+source[4009:])
        self.write("new.dat", b"\0new\x01")
        self.stage()
        p = self.diff("--binary")
        self.assertIn(b"literal ", p)
        self.assertIn(b"delta ", p)
        r = summarize_changes(parse_patch(p))
        self.assertEqual(r["binary_sections"], 3)
        self.assertEqual(r["text_counts"]["added"], 0)
        with self.assertRaises(PatchError):
            parse_patch(p[:-2])
        lines = p.splitlines(keepends=True)
        n = next(i for i, line in enumerate(lines) if line.startswith((b"literal ", b"delta "))) + 1
        lines[n] = lines[n][:2]+b" "+lines[n][3:]
        with self.assertRaises(PatchError):
            parse_patch(b"".join(lines))

    def test_random_edits_match_real_git_numstat(self):
        rng = random.Random(12)
        original = [f"line-{i}\n" for i in range(80)]
        self.write("sample.py", "".join(original))
        self.commit()
        for _ in range(12):
            rows = original[:]
            for j in range(10):
                at = rng.randrange(len(rows))
                choice = rng.randrange(3)
                if choice == 0:
                    rows.pop(at)
                elif choice == 1:
                    rows.insert(at, f"insert-{j}\n")
                else:
                    rows[at] = f"changed-{j}\n"
            self.write("sample.py", "".join(rows))
            self.stage()
            for opts in (("-U0",), ("-U3",), ("-U10",)):
                r = summarize_changes(parse_patch(self.diff(*opts)))
                self.assertEqual((r["text_counts"]["added"], r["text_counts"]["deleted"]), self.numstat(*opts))

    def test_crlf_source_lines_and_record_transport(self):
        self.write("text.py", b"a\r\nb\r\n")
        self.commit()
        self.write("text.py", b"a\r\nc\r\n")
        self.stage()
        original = self.diff()
        r = summarize_changes(parse_patch(original))
        self.assertEqual(r["text_counts"]["added"], 1)
        # Real CRLF in the source is still ordinary content on LF patch lines.
        self.assertEqual(r["text_counts"]["deleted"], 1)


if __name__ == "__main__":
    unittest.main()
