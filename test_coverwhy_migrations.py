from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_migrations as cm


def checksum(text):
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def migration(name, contents=None, **kwargs):
    return dict(id=name, path=f"migrations/{name}.sql", sha256=checksum(contents if contents is not None else name),
                **kwargs)


def inv(*items, complete=True, order=None):
    return dict(schema_version=1, complete=complete, order=order or {"kind": "none"}, migrations=list(items))


def integers(*, contiguous=False, first=None, append_only=False):
    result = dict(kind="integer", contiguous=contiguous, append_only=append_only)
    if first is not None:
        result["first"] = first
    return result


def parse(value):
    return cm.parse_inventory(json.dumps(value).encode())


def lint_row(file="migrations/001.sql", rule="ban-drop-column", level="Warning", line=0, **updates):
    return dict({"file": file, "rule_name": rule, "level": level, "line": line, "column": 2,
                 "line_end": line, "column_end": 8, "message": "SECRET SQL and identifier",
                 "note": "SECRET note", "help": "SECRET help"}, **updates)


def run(a, b, *, lint=None, show=False):
    return cm.compare_inventories(parse(a), parse(b),
                                  lint=cm.parse_squawk(json.dumps(lint).encode()) if lint is not None else None,
                                  show_identifiers=show)


def codes(result):
    return {(r["code"], r["status"]) for r in result["findings"]}


class MigrationsTest(unittest.TestCase):
    def test_shared_id_edited_applied_deleted_and_additions(self):
        old = inv(migration("001", applied=True), migration("002", applied=False), migration("003"))
        new = inv(migration("001", "changed"), migration("003"), migration("004"))
        result = run(old, new)
        self.assertEqual(codes(result), {("historical_digest_changed", "risk"),
                                         ("historical_id_removed", "review"), ("candidate_id_added", "observation")})
        self.assertEqual(result["inventory_delta"], dict(base_entries=3, candidate_entries=3, shared_ids=2,
                         base_only_ids=1, candidate_only_ids=1, changed_digests=1,
                         changed_paths=0, possible_id_renames=0, changed_sequences=0))
        self.assertFalse(result["scope_verified"])
        self.assertTrue(result["advisory_only"])

    def test_path_change_same_id_vs_possible_id_rename(self):
        old = inv(migration("001", applied=True), migration("002", applied=True))
        moved = migration("001")
        moved["path"] = "alternate/first.sql"
        new = inv(moved, migration("003", "002"))
        r = run(old, new, show=True)
        self.assertEqual(codes(r), {("historical_path_changed", "risk"), ("possible_id_rename", "risk")})
        self.assertEqual(r["inventory_delta"]["possible_id_renames"], 1)
        self.assertEqual(r["inventory_delta"]["changed_paths"], 1)
        ren = next(f for f in r["findings"] if f["code"] == "possible_id_rename")
        self.assertEqual(ren["identifiers"]["id"], "002")
        self.assertEqual(ren["related_identifiers"]["id"], "003")
        self.assertIn("not proven", ren["explanation"])

    def test_digest_swaps_exact_id_precedes_content_matching(self):
        old = inv(migration("a"), migration("b"))
        new = inv(migration("a", "b"), migration("b", "a"))
        r = run(old, new)
        self.assertEqual(r["inventory_delta"]["changed_digests"], 2)
        self.assertEqual(r["inventory_delta"]["possible_id_renames"], 0)
        self.assertEqual(sum(f["code"] == "digest_identity_changed" for f in r["findings"]), 2)

    def test_applied_checksum_is_explicit_fact_not_database_assertion(self):
        row = migration("001", "on_disk", applied=True, applied_sha256=checksum("reported_applied"))
        r = run(inv(row), inv(migration("001", "on_disk")))
        self.assertEqual(codes(r), {("inventory_differs_from_applied_digest", "risk"),
                                     ("candidate_differs_from_applied_digest", "risk")})
        self.assertEqual(r["inventory_delta"]["changed_digests"], 0)
        self.assertFalse(r["scope_verified"])
        self.assertNotIn(checksum("reported_applied"), json.dumps(r))

    def test_incomplete_inventories_never_infer_missing_or_rename(self):
        a = inv(migration("001", applied=True), complete=False)
        b = inv(migration("different", "001"), complete=False)
        r = run(a, b)
        self.assertEqual(r["inventory_delta"]["possible_id_renames"], 0)
        self.assertIn(("historical_id_unobserved", "inconclusive"), codes(r))
        self.assertIn(("candidate_id_unobserved_in_base", "inconclusive"), codes(r))
        self.assertTrue(r["partial"])
        self.assertNotIn(("historical_id_removed", "risk"), codes(r))

    def test_integer_order_rank_changes_gaps_and_append_only(self):
        policy = integers(contiguous=True, first=1, append_only=True)
        a = inv(migration("001", sequence=1, applied=True), migration("003", sequence=3), order=policy)
        b = inv(migration("001", sequence=1), migration("002", sequence=2), migration("003", sequence=4),
                order=policy)
        r = run(a, b, show=True)
        self.assertEqual(r["inventory_delta"]["changed_sequences"], 1)
        self.assertIn(("historical_sequence_changed", "review"), codes(r))
        self.assertIn(("candidate_sequence_not_appended", "review"), codes(r))
        gaps = [f for f in r["findings"] if f["code"] == "declared_sequence_gap"]
        self.assertEqual([(f["snapshot"], f["missing_sequence_range"]) for f in gaps],
                         [("base", [2, 2]), ("candidate", [3, 3])])

    def test_order_inferred_never_from_names_array_or_unordered_policy(self):
        a = inv(migration("0003"), migration("0100"))
        b = inv(migration("0100"), migration("0003"), migration("0001"))
        r = run(a, b)
        self.assertEqual(codes(r), {("candidate_id_added", "observation")})
        self.assertEqual(r["inventory_delta"]["changed_sequences"], 0)
        policy = integers(contiguous=True)
        a = inv(migration("a", sequence=1), migration("b", sequence=10), complete=False, order=policy)
        r = run(a, a)
        self.assertIn(("gap_scope_incomplete", "inconclusive"), codes(r))
        self.assertNotIn(("declared_sequence_gap", "review"), codes(r))

    def test_huge_gap_constant_size_and_different_policy(self):
        a = inv(migration("a", sequence=0), migration("b", sequence=cm.MAX_SEQUENCE),
                order=integers(contiguous=True, first=0))
        r = run(a, a)
        self.assertEqual([f["missing_integer_count"] for f in r["findings"]], [cm.MAX_SEQUENCE - 1] * 2)
        self.assertLess(len(json.dumps(r)), 6000)
        b = inv(migration("a", sequence=1), migration("b", sequence=9), order=integers())
        r = run(a, b)
        self.assertIn(("order_policy_changed", "inconclusive"), codes(r))
        self.assertEqual(r["inventory_delta"]["changed_sequences"], 0)

    def test_sequence_json_safe_integer_boundary(self):
        policy = integers(contiguous=True, first=0, append_only=True)
        highest = cm.MAX_SEQUENCE
        a = inv(migration("a", sequence=0), migration("b", sequence=highest), order=policy)
        r = run(a, a, show=True)
        gaps = [f for f in r["findings"] if f["code"] == "declared_sequence_gap"]
        self.assertEqual(gaps[0]["missing_integer_count"], highest - 1)
        self.assertEqual(gaps[0]["missing_sequence_range"], [1, highest - 1])
        for value in (highest + 1, 999999999999999999):
            with self.subTest(value=value), self.assertRaises(cm.MigrationError):
                parse(inv(migration("a", sequence=value), order=policy))
            with self.assertRaises(cm.MigrationError):
                parse(inv(order=integers(contiguous=True, first=value)))

    def test_squawk_shape_hazards_bind_only_explicit_candidate_paths(self):
        a = inv(migration("001"))
        lint = [lint_row("./migrations/001.sql"), lint_row("migrations\\001.sql", "require-concurrent-index-creation"),
                lint_row("unknown/private.sql", "secret-private-rule"), lint_row(rule="syntax-error", level="Error")]
        r = run(a, a, lint=lint)
        self.assertEqual(r["lint"]["finding_occurrences"], 4)
        self.assertEqual(r["lint"]["matched_path_occurrences"], 3)
        self.assertEqual(r["lint"]["unmatched_path_occurrences"], 1)
        self.assertEqual(r["lint"]["analysis_error_occurrences"], 1)
        self.assertEqual(r["lint"]["category_counts"], dict(analysis_error=1, destructive_change=1,
                                                              locking_or_rewrite=1, other=1))
        self.assertTrue(r["partial"])
        self.assertFalse(r["lint"]["scope_verified"])
        self.assertEqual({f["rule"] for f in r["findings"]},
                         {"ban-drop-column", "require-concurrent-index-creation", "unclassified", "syntax-error"})
        encoded = json.dumps(r)
        for secret in ("unknown/private.sql", "secret-private-rule", "migrations/001.sql", "SECRET"):
            self.assertNotIn(secret, encoded)
        exposed = json.dumps(run(a, a, lint=lint, show=True))
        self.assertIn("unknown/private.sql", exposed)
        self.assertNotIn("SECRET", exposed)
        self.assertNotIn("secret-private-rule", exposed)

    def test_empty_lint_is_not_certification_and_no_lint_differs(self):
        a = inv(migration("001"))
        self.assertFalse(run(a, a)["lint"]["supplied"])
        r = run(a, a, lint=[])
        self.assertTrue(r["lint"]["supplied"])
        self.assertFalse(r["lint"]["scope_verified"])
        self.assertEqual(r["lint"]["finding_occurrences"], 0)
        self.assertEqual(r["findings"], [])

    def test_duplicate_ids_paths_digests_and_sequences_rejected(self):
        a = migration("001")
        cases = [inv(a, a), inv(a, migration("a", "001")), inv(migration("ABC"), migration("abc")),
                 inv(migration("x", sequence=1), migration("y", sequence=1), order=integers())]
        b = migration("other")
        b["path"] = "Migrations/001.sql"
        cases.append(inv(a, b))
        for sample in cases:
            with self.subTest(sample=sample), self.assertRaisesRegex(cm.MigrationError, "duplicate"):
                parse(sample)

    def test_malformed_and_truncated_input_rejected(self):
        for value in (b"", b"{", b"\xff", b'{"schema_version":1,"schema_version":1}',
                      b'{"schema_version":NaN}', b'{"schema_version":1.0}', b'{"x":1e2}',
                      b'{"x":' + b"[" * 1500 + b"0" + b"]" * 1500 + b"}"):
            with self.subTest(value=value[:100]), self.assertRaises(cm.MigrationError):
                cm.parse_inventory(value)
        for sample in [inv(migration("001", applied=None)),
                       inv(migration("001", applied_sha256=checksum("reported"))),
                       inv(migration("001", sequence=5)),
                       inv(migration("001"), order=integers()),
                       inv(migration("001", sequence=True), order=integers()),
                       inv(migration("001", sequence=0), order=integers(contiguous=True, first=1))]:
            with self.assertRaises(cm.MigrationError):
                parse(sample)

    def test_portable_paths_and_no_traversal_or_runtime_reads(self):
        bad_paths = ("/absolute.sql", "../up.sql", "migrations/../x.sql", "migrations//f.sql",
                     "C:/drive.sql", "\\\\host\\share", "migrations/./x.sql", "migrations/trailing. ",
                     "migrations/ x.sql", "migrations/nul\x00.sql", "migrations/a\n.sql")
        for path in bad_paths:
            item = migration("a")
            item["path"] = path
            with self.subTest(path=path), self.assertRaises(cm.MigrationError):
                parse(inv(item))
        # Existing files do not matter. Arbitrary valid relative labels are
        # compared without ever opening migration contents.
        item = migration("private-id")
        item["path"] = "nonexistent/private.sql"
        self.assertEqual(run(inv(item), inv(item))["findings"], [])

    def test_actual_pinned_squawk_reporter_snapshot(self):
        # Upstream v2.77.0 reporter.rs, skip_lint_on_syntax_error snapshot.
        # Verify the source-level producer contract; this test does not run Squawk.
        raw = b'[{"file":"test.sql","line":0,"column":36,"level":"Error","message":"expected `,`, found `RENAME`","note":null,"help":null,"rule_name":"syntax-error","column_end":36,"line_end":0}]'
        rows = cm.parse_squawk(raw)
        self.assertEqual((rows[0].category, rows[0].level, rows[0].line0, rows[0].column),
                         ("analysis_error", "Error", 0, 36))

    def test_squawk_rejects_truncated_or_unknown_schema(self):
        for value in ({}, [dict(file="a.sql")], [lint_row(level="error")],
                      [lint_row(line=True)], [lint_row(line=2, line_end=1)], [lint_row(extra="x")]):
            with self.subTest(value=value), self.assertRaises(cm.MigrationError):
                cm.parse_squawk(json.dumps(value).encode())
        with self.assertRaises(cm.MigrationError):
            cm.parse_squawk(b'[{"file":"a.sql"')
        with patch.object(cm, "MAX_LINT_ROWS", 1), self.assertRaises(cm.MigrationError):
            cm.parse_squawk(json.dumps([lint_row(), lint_row()]).encode())

    def test_report_cap_prioritizes_risks_over_observations(self):
        a = inv(migration("001"))
        b = inv(migration("001"), *(migration(f"new{i}") for i in range(8)))
        with patch.object(cm, "MAX_FINDINGS", 2):
            r = run(a, b, lint=[lint_row()])
        self.assertEqual(len(r["findings"]), 2)
        self.assertEqual(r["findings"][0]["status"], "risk")
        self.assertEqual(r["omitted_findings"], 7)
        self.assertTrue(r["partial"])
        self.assertEqual(sum(r["finding_counts"].values()), 9)

    def test_determinism_privacy_and_no_input_mutation(self):
        rng = random.Random(42)
        items = [migration(f"secret-{i}", f"secret-sql-{i}") for i in range(20)]
        a = inv(*items)
        b = inv(*[migration(f"secret-{i}", f"changed-{i}") for i in range(20)])
        before = copy.deepcopy(a)
        x = run(a, b)
        rng.shuffle(a["migrations"])
        rng.shuffle(b["migrations"])
        self.assertEqual(x, run(a, b))
        self.assertEqual(sorted(a["migrations"], key=lambda row: row["id"]),
                         sorted(before["migrations"], key=lambda row: row["id"]))
        data = json.dumps(x)
        self.assertNotIn("secret-", data)
        self.assertNotIn(checksum("secret-sql-1"), data)

    def test_combined_entrypoint_private_labels_and_advisory_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, head, lint = (root / name for name in ("private-old.json", "private-new.json", "private-lint.json"))
            base.write_text(json.dumps(inv(migration("001", applied=True))))
            head.write_text(json.dumps(inv(migration("001", "new"))))
            lint.write_text(json.dumps([lint_row()]))
            args = [sys.executable, "-B", "-m", "coverwhy_migrations", str(base), str(head), "--squawk-json", str(lint)]
            for extra in ([], ["--json"]):
                got = subprocess.run(args + extra, text=True, capture_output=True, timeout=10)
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertNotIn(str(base), got.stdout)
                self.assertNotIn("migrations/001.sql", got.stdout)
                self.assertNotIn("SECRET", got.stdout)
                shown = subprocess.run(args + extra + ["--show-identifiers"], text=True, capture_output=True, timeout=10)
                self.assertIn("migrations/001.sql", shown.stdout)
            bad = subprocess.run([sys.executable, "-B", "-m", "coverwhy_migrations", "https://private.example/a", str(head)],
                                 text=True, capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn("private.example", bad.stderr)
            try:
                link = root / "link"
                link.symlink_to(base)
            except OSError:
                return
            with self.assertRaises(cm.MigrationError):
                cm.compare_files(str(link), str(head))

    @unittest.skipUnless(shutil.which("git"), "native Git unavailable")
    def test_real_git_snapshot_bytes_not_sql_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")

            def git(*args):
                return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                       "-c", "commit.gpgsign=false", *args], cwd=root, env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=10).stdout

            git("init", "--quiet", "--template=")
            folder = root / "migrations"
            folder.mkdir()
            target = folder / "001.sql"
            target.write_bytes(b"CREATE TABLE example (id integer);\n")
            git("add", "--", "migrations/001.sql")
            git("commit", "--quiet", "-m", "fixture baseline")
            old_bytes = git("show", "HEAD:migrations/001.sql")
            target.write_bytes(b"CREATE TABLE example (id bigint);\n")
            git("add", "--", "migrations/001.sql")
            git("commit", "--quiet", "-m", "fixture changed")
            new_bytes = git("show", "HEAD:migrations/001.sql")
            a = inv(migration("001", old_bytes, applied=True, applied_sha256=checksum(old_bytes)))
            b = inv(migration("001", new_bytes))
            r = run(a, b)
            self.assertEqual(codes(r), {("historical_digest_changed", "risk"),
                                         ("candidate_differs_from_applied_digest", "risk")})


if __name__ == "__main__":
    unittest.main()
