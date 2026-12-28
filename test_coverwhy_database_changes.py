"""Bounded saved evidence tests; only the fixture exporter opens a local memory DB."""
from __future__ import annotations

import copy
import errno
import io
import os
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import coverwhy_database_changes as db


def node(kind="Seq Scan", rows=100, **extra):
    return dict({"Node Type": kind, "Startup Cost": 0, "Total Cost": 10, "Plan Rows": rows, "Plan Width": 8}, **extra)


def actual(kind="Seq Scan", rows=100, actual_rows=100, loops=1, time=1.0, blocks=0, **extra):
    return node(kind, rows, **dict({"Actual Rows": actual_rows, "Actual Loops": loops,
                                  "Actual Startup Time": 0, "Actual Total Time": time,
                                  "Shared Read Blocks": blocks, "Shared Hit Blocks": 2}, **extra))


def wrap(plan, capture="estimate", *, query="query-1", scope="scope-1", complete=True, **top):
    return dict(schema_version=1, producer="postgresql", query_id=query, scope_id=scope, capture=capture,
                complete=complete, explain=[dict({"Plan": plan}, **top)])


def parse_plan(value):
    return db.parse_plan(json.dumps(value).encode())


def plan_report(a, b, same=True, show=False):
    return db.compare_plans(parse_plan(a), parse_plan(b), same_scope=same, show_identifiers=show)


def col(name, typ="TEXT", notnull=False, default=False, **extra):
    return dict(name=name, type=typ, not_null=notnull, default_present=default, **extra)


def table(name="items", columns=None, indexes=(), constraints=()):
    return dict(schema="main", name=name, columns=list(columns if columns is not None else [col("id")]),
                indexes=list(indexes), constraints=list(constraints))


def schema(*tables, producer="explicit-v1", complete=True, scope="db-scope"):
    return dict(schema_version=1, producer=producer, scope_id=scope, complete=complete, tables=list(tables))


def schema_report(a, b, same=True, show=False):
    return db.compare_schemas(db.parse_schema(json.dumps(a).encode()), db.parse_schema(json.dumps(b).encode()),
                              same_scope=same, show_identifiers=show)


def codes(r):
    return {(x["code"], x["status"]) for x in r["findings"]}


def sqlite_export(statements, tables):
    # Real SQLite object metadata from a private in-memory synthetic fixture.
    # The production analyzer never imports sqlite3 or executes these queries.
    conn = sqlite3.connect(":memory:")
    try:
        conn.row_factory = sqlite3.Row
        conn.executescript(statements)
        result = []
        for name in tables:
            columns = [dict(row) for row in conn.execute("SELECT * FROM pragma_table_xinfo(?)", (name,))]
            indexes = [dict(row) for row in conn.execute("SELECT * FROM pragma_index_list(?)", (name,))]
            details = {idx["name"]: [dict(row) for row in conn.execute(
                "SELECT * FROM pragma_index_xinfo(?)", (idx["name"],))] for idx in indexes}
            fks = [dict(row) for row in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,))]
            result.append(dict(schema="main", name=name, table_xinfo=columns, index_list=indexes,
                               index_xinfo=details, foreign_key_list=fks))
        return schema(*result, producer="sqlite-pragma-v1")
    finally:
        conn.close()


class DatabaseTest(unittest.TestCase):
    def test_estimates_and_actuals_distinct_per_loop_and_buffer_units(self):
        left = actual(rows=10, actual_rows=12.5, loops=4, time=0.5, blocks=20)
        right = actual(rows=20, actual_rows=30, loops=3, time=1.25, blocks=40)
        a = wrap(left, "analyze", **{"Planning Time": 0.1, "Execution Time": 2.5, "Planning": {"Shared Hit Blocks": 2}})
        b = wrap(right, "analyze", **{"Planning Time": 0.2, "Execution Time": 4.0, "Planning": {"Shared Hit Blocks": 3}})
        r = plan_report(a, b)
        c = r["comparison"]
        self.assertEqual(c["phase_changes"]["Execution Time"]["delta"], "1.5")
        self.assertEqual(c["root_statement_metrics"]["Shared Read Blocks"]["unit"], "reported_buffer_blocks_inclusive")
        self.assertEqual(c["root_statement_metrics"]["Shared Read Blocks"]["delta"], "20")
        self.assertEqual(c["planning_buffer_changes"]["Shared Hit Blocks"]["delta"], "1")
        self.assertEqual(r["base"]["root_cardinality"]["approximate_rows_times_loops"], "50")
        self.assertEqual(r["base"]["root_cardinality"]["approximate_actual_to_estimate_ratio"], "1.25")
        self.assertEqual(r["candidate"]["root_cardinality"]["approximate_rows_times_loops"], "90")
        self.assertFalse(r["scope_verified"])
        self.assertIn("Never sum", " ".join(r["evidence_limits"]))

    def test_official_postgresql_explain_json_example(self):
        # PostgreSQL 19 documentation, EXPLAIN examples: the saved JSON shape.
        official = {"Plan": {"Node Type": "Seq Scan", "Relation Name": "foo", "Alias": "foo",
                             "Startup Cost": 0.00, "Total Cost": 155.00, "Plan Rows": 10000, "Plan Width": 4}}
        capture = dict(schema_version=1, producer="postgresql", query_id="doc-example",
                       scope_id="doc-example", capture="estimate", complete=True, explain=[official])
        r = plan_report(capture, capture)
        self.assertEqual(r["base"]["root_cardinality"]["estimated_rows_per_invocation"], "10000")
        self.assertEqual(r["comparison"]["root_statement_metrics"]["Total Cost"]["base"], "155")

    def test_index_and_parallel_flags_changed_without_raw_names(self):
        a = wrap(node("Index Scan", **{"Index Name": "secret_ix1", "Parallel Aware": False}))
        b = wrap(node("Index Scan", **{"Index Name": "secret_ix2", "Parallel Aware": True}))
        r = plan_report(a, b)
        self.assertEqual(r["comparison"]["node_changes"][0]["structural_fields_changed"], ["Index Name", "Parallel Aware"])
        self.assertNotIn("secret_ix", json.dumps(r))

    def test_mixed_capture_does_not_compare_actual_to_estimate(self):
        r = plan_report(wrap(node(rows=1)), wrap(actual(rows=2), "analyze", **{"Execution Time": 1}))
        self.assertTrue(r["comparison"]["mixed_capture_modes"])
        self.assertTrue(r["partial"])
        self.assertEqual(r["comparison"]["root_statement_metrics"]["Plan Rows"]["delta"], "1")
        self.assertNotIn("Actual Rows", r["comparison"]["root_statement_metrics"])
        self.assertEqual(r["comparison"]["phase_changes"]["Execution Time"]["direction"], "unavailable")

    def test_scope_identity_or_completeness_mismatch_withholds_deltas(self):
        a = wrap(node())
        for b in (wrap(node(), query="different"), wrap(node(), scope="different"), wrap(node(), complete=False)):
            r = plan_report(a, b)
            self.assertEqual(r["status"], "inconclusive")
            self.assertIsNone(r["comparison"])
        self.assertIsNone(plan_report(a, a, same=False)["comparison"])

    def test_structural_changes_unpaired_and_root_cost_not_time(self):
        a = wrap(node("Seq Scan", **{"Relation Name": "private_table"}))
        b = wrap(node("Index Scan", **{"Relation Name": "private_table", "Index Name": "private_index", "Total Cost": 3}))
        r = plan_report(a, b)
        changes = r["comparison"]["node_changes"]
        self.assertEqual(changes[0]["status"], "positional_operator_or_reference_changed")
        self.assertIsNone(changes[0]["metric_changes"])
        self.assertEqual(r["comparison"]["root_statement_metrics"]["Total Cost"]["unit"], "planner_cost_units")
        self.assertNotIn("private", json.dumps(r))
        self.assertIn("private_index", json.dumps(plan_report(a, b, show=True)))

    def test_repeated_signatures_and_changed_ancestor_do_not_pair_metrics(self):
        scan = node("Seq Scan", **{"Relation Name": "t"})
        a = wrap(node("Append", Plans=[scan, scan]))
        b = wrap(node("Append", Plans=[copy.deepcopy(scan), node("Seq Scan", 10, **{"Relation Name": "t"})]))
        r = plan_report(a, b)
        self.assertEqual(r["comparison"]["node_status_counts"]["ambiguous_identity_or_ancestor"], 2)
        self.assertTrue(r["partial"])
        c = wrap(node("Hash Join", Plans=[node("Seq Scan", **{"Relation Name": "t"})]))
        d = wrap(node("Nested Loop", Plans=[node("Seq Scan", **{"Relation Name": "t"})]))
        r = plan_report(c, d)
        self.assertEqual(r["comparison"]["node_status_counts"]["ambiguous_identity_or_ancestor"], 1)

    def test_matched_node_highlights_separate_units_and_cap(self):
        def make(increase):
            children = [actual("Seq Scan", time=1 + increase * i, blocks=increase * (6 - i),
                               **{"Relation Name": f"r{i}"}) for i in range(6)]
            return wrap(actual("Append", Plans=children), "analyze", **{"Execution Time": 2})
        r = plan_report(make(0), make(1))
        top = r["comparison"]["top_matched_node_increases"]
        self.assertEqual(top["Actual Total Time"][0]["delta"], "5")
        self.assertEqual(top["Shared Read Blocks"][0]["delta"], "6")
        self.assertEqual(top["Actual Total Time"][0]["unit"], "reported_mean_ms_per_loop")
        self.assertEqual(top["Shared Read Blocks"][0]["unit"], "reported_buffer_blocks_inclusive")
        self.assertEqual(len(top["Shared Read Blocks"]), 5)

    def test_zero_loops_and_zero_estimate_no_division(self):
        p = actual(rows=0, actual_rows=0, loops=0, time=0, blocks=0)
        a = wrap(p, "analyze", **{"Execution Time": 0.1})
        r = plan_report(a, a)
        self.assertEqual(r["base"]["root_cardinality"]["observation"], "not_executed")
        self.assertIsNone(r["base"]["root_cardinality"]["approximate_actual_to_estimate_ratio"])
        b = wrap(actual(rows=0), "analyze", **{"Execution Time": 1})
        self.assertIsNone(plan_report(b, b)["base"]["root_cardinality"]["approximate_actual_to_estimate_ratio"])

    def test_timing_off_and_unknown_worker_details_are_explicitly_partial(self):
        a = wrap(node(**{"Actual Rows": 1, "Actual Loops": 1, "Workers": [{"Actual Rows": 20}]}),
                 "analyze", **{"Execution Time": 2})
        r = plan_report(a, a)
        self.assertIn("per_node_timing_unavailable", r["base"]["issues"])
        self.assertIn("worker_details_not_compared", r["base"]["issues"])
        self.assertTrue(r["partial"])

    def test_invalid_and_overbound_plan_inputs(self):
        bad = [wrap(actual()), wrap(node(), "analyze"), wrap(actual(loops=0)),
               wrap(node(**{"Plan Rows": True})), wrap(node(**{"Total Cost": -1})),
               wrap(node(**{"Total Cost": 10**16})), wrap(node(**{"Plans": {}})),
               wrap(node(**{"Startup Cost": 11}))]
        for sample in bad:
            with self.subTest(sample=sample), self.assertRaises(db.DatabaseError):
                parse_plan(sample)
        for raw in (b"", b"{", b'{"schema_version":1,"schema_version":1}',
                    b'{"bad":NaN}', b"[" * 1500 + b"0" + b"]" * 1500):
            with self.assertRaises(db.DatabaseError):
                db.parse_plan(raw)
        with patch.object(db, "MAX_PLAN_NODES", 2):
            with self.assertRaises(db.DatabaseError):
                parse_plan(wrap(node(Plans=[node(), node()])))

    def test_decimal_deltas_exact_and_output_cap(self):
        a = wrap(node(**{"Total Cost": 0.1}))
        b = wrap(node(**{"Total Cost": 0.3}))
        self.assertEqual(plan_report(a, b)["comparison"]["root_statement_metrics"]["Total Cost"]["delta"], "0.2")
        a = wrap(node("Append", Plans=[node(**{"Relation Name": str(i)}) for i in range(10)]))
        b = wrap(node("Append", Plans=[node(rows=1000, **{"Relation Name": str(i)}) for i in range(10)]))
        with patch.object(db, "MAX_OUT", 3):
            r = plan_report(a, b)
        self.assertEqual(r["comparison"]["omitted_rows"], 7)
        self.assertTrue(r["partial"])

    def test_raw_query_filters_never_exposed_even_opt_in(self):
        n = node(**{"Relation Name": "explicit-table", "Filter": "SECRET literal", "Index Cond": "SECRET parameter"})
        a = wrap(n, query="opaque-id", **{"Query Text": "SECRET query"})
        b = wrap(node(**{"Relation Name": "explicit-table", "Plan Rows": 1000}), query="opaque-id")
        for show in (False, True):
            output = json.dumps(plan_report(a, b, show=show))
            self.assertNotIn("SECRET", output)
            if show:
                self.assertIn("explicit-table", output)
                self.assertIn("opaque-id", output)
            else:
                self.assertNotIn("explicit-table", output)
                self.assertNotIn("opaque-id", output)

    def test_schema_table_column_type_nullability_and_indexes(self):
        a = schema(table("gone"), table("kept", [col("old"), col("id", "INTEGER"), col("maybe")],
                                        indexes=[dict(name="ix", columns=["id"], unique=False, partial=False)]))
        b = schema(table("new"), table("kept", [col("id", "BIGINT"), col("maybe", notnull=True),
                                               col("required", notnull=True)],
                                        indexes=[dict(name="ix", columns=["id"], unique=True, partial=False)]))
        result = schema_report(a, b)
        self.assertEqual(codes(result), {
            ("table_removed", "breaking_candidate"), ("table_added", "additive"),
            ("column_removed", "breaking_candidate"), ("column_added", "breaking_candidate"),
            ("column_type_changed", "review"), ("column_nullability_changed", "breaking_candidate"),
            ("index_definition_changed", "breaking_candidate")})
        self.assertNotIn("kept", json.dumps(result))

    def test_schema_incomplete_scope_and_case_spelling_ambiguity(self):
        a = schema(table("Items", [col("Name")]), complete=False)
        b = schema(table("items", [col("name")]))
        result = schema_report(a, b)
        self.assertEqual(codes(result), {("possible_table_spelling_or_identity_change", "inconclusive")})
        self.assertTrue(result["partial"])
        a = schema(table("items", [col("Name")]))
        result = schema_report(a, b)
        self.assertEqual(codes(result), {("possible_column_spelling_or_identity_change", "inconclusive")})
        self.assertIsNone(schema_report(a, b, same=False)["findings"])
        self.assertIsNone(schema_report(a, schema(table(), scope="other"))["findings"])

    def test_schema_unknown_check_and_index_definitions_are_not_equivalent(self):
        a = schema(table(columns=[col("id", typ=None, notnull=None)],
                         indexes=[dict(name="ix", columns=[None], unique=False, partial=True)],
                         constraints=[dict(kind="check", columns=["id"])]))
        result = schema_report(a, a)
        self.assertEqual(codes(result), {("index_definition_partial", "inconclusive"),
                                         ("constraint_semantics_unavailable", "inconclusive")})
        self.assertTrue(result["partial"])
        self.assertEqual(result["base"]["unknown_column_declarations"], 1)

    def test_schema_duplicate_and_invalid_references_rejected(self):
        cases = [
            schema(table("name"), table("NAME")),
            schema(table(columns=[col("name"), col("NAME")])),
            schema(table(columns=[col("id", pk_position=1), col("other", pk_position=1)])),
            schema(table(indexes=[dict(name="index", columns=["missing"], unique=False, partial=False)])),
            schema(table(columns=[])),
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(db.DatabaseError):
                db.parse_schema(json.dumps(value).encode())

    def test_native_sqlite_pragma_adapter_real_changed_schema(self):
        a = sqlite_export("""
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE items(id INTEGER PRIMARY KEY, tag TEXT, parent_id INTEGER REFERENCES parent(id));
            CREATE INDEX idx_items_tag ON items(tag);
        """, ["parent", "items"])
        b = sqlite_export("""
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE items(id INTEGER PRIMARY KEY, tag TEXT NOT NULL, parent_id INTEGER REFERENCES parent(id) ON DELETE CASCADE,
                               title TEXT);
            CREATE UNIQUE INDEX idx_items_tag ON items(tag);
        """, ["parent", "items"])
        result = schema_report(a, b)
        self.assertIn(("column_nullability_changed", "breaking_candidate"), codes(result))
        self.assertIn(("column_added", "additive"), codes(result))
        self.assertIn(("index_definition_changed", "breaking_candidate"), codes(result))
        self.assertIn(("constraint_records_removed", "review"), codes(result))
        self.assertIn(("constraint_records_added", "review"), codes(result))
        self.assertNotIn("idx_items_tag", json.dumps(result))
        self.assertIn("idx_items_tag", json.dumps(schema_report(a, b, show=True)))

    def test_native_sqlite_default_text_change_is_reported_without_the_text(self):
        def export(default):
            return sqlite_export(f"CREATE TABLE items(id INTEGER, state TEXT{default});", ["items"])
        a, b = export(" DEFAULT 'PRIVATE_ONE'"), export(" DEFAULT 'PRIVATE_TWO'")
        result = schema_report(a, b)
        self.assertEqual(codes(result), {("column_metadata_changed", "review")})
        shown = schema_report(a, b, show=True)
        for text in (json.dumps(result), json.dumps(shown), repr(db.parse_schema(json.dumps(a).encode()))):
            self.assertNotIn("PRIVATE_", text)
        self.assertEqual(schema_report(a, a)["findings"], [])
        # Spelling differences are changes of the declaration, not of its meaning.
        spaced = schema_report(export(" DEFAULT (1+1)"), export(" DEFAULT (1 + 1)"))
        self.assertEqual(codes(spaced), {("column_metadata_changed", "review")})
        self.assertIn("may be equivalent", json.dumps(spaced))
        # Adding or dropping a default stays one finding with its original wording.
        dropped = schema_report(a, export(""))["findings"]
        self.assertEqual(len(dropped), 1)
        self.assertIn("Default presence", json.dumps(dropped))

    def test_native_sqlite_column_order_change_is_a_review_observation(self):
        def export(columns):
            return sqlite_export(f"CREATE TABLE items({columns});", ["items"])
        base = export("a TEXT DEFAULT 'PRIVATE_ONE', b TEXT")
        changed = ("column_order_changed", "review")
        result = schema_report(base, export("b TEXT, a TEXT DEFAULT 'PRIVATE_ONE'"))
        self.assertEqual(codes(result), {changed})
        self.assertEqual(result["finding_counts"]["review"], 1)
        self.assertNotIn("PRIVATE_", json.dumps(result))
        # The recorded position counts, not the order of the saved rows.
        shuffled = copy.deepcopy(base)
        shuffled["tables"][0]["table_xinfo"].reverse()
        self.assertEqual(schema_report(base, shuffled)["findings"], [])
        # Adding or dropping a column does not reorder the shared ones.
        wider = export("c TEXT, a TEXT DEFAULT 'PRIVATE_ONE', d TEXT, b TEXT")
        for left, right in ((base, wider), (wider, base)):
            self.assertNotIn(changed, codes(schema_report(left, right)))
        # The explicit format records no positions, so list order is not evidence.
        self.assertEqual(schema_report(schema(table(columns=[col("a"), col("b")])),
                                       schema(table(columns=[col("b"), col("a")])))["findings"], [])

    def test_native_sqlite_expression_partial_index_and_generated_metadata(self):
        a = sqlite_export("""
            CREATE TABLE items(id INTEGER PRIMARY KEY, tag TEXT, generated TEXT GENERATED ALWAYS AS (tag) VIRTUAL);
            CREATE INDEX idx_expr ON items(length(tag)) WHERE tag IS NOT NULL;
        """, ["items"])
        result = schema_report(a, a)
        self.assertIn(("index_definition_partial", "inconclusive"), codes(result))
        self.assertEqual(result["base"]["incomplete_index_definitions"], 1)
        self.assertTrue(result["partial"])

    def test_sqlite_inconsistent_saved_metadata_fails_closed(self):
        a = sqlite_export("CREATE TABLE items(id INTEGER); CREATE INDEX ix ON items(id);", ["items"])
        a["tables"][0]["index_xinfo"] = {}
        with self.assertRaises(db.DatabaseError):
            db.parse_schema(json.dumps(a).encode())

    def test_cli_advisory_no_gate_and_safe_file_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, b = root / "private-base.json", root / "private-head.json"
            a.write_text(json.dumps(wrap(node(rows=1))))
            b.write_text(json.dumps(wrap(node(rows=2))))
            args = [sys.executable, "-B", "-m", "coverwhy_database_changes", "plan", str(a), str(b), "--same-scope"]
            proc = subprocess.run(args + ["--json"], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["comparison"]["root_statement_metrics"]["Plan Rows"]["delta"], "1")
            self.assertNotIn(str(a), proc.stdout)
            rejected = subprocess.run([sys.executable, "-B", "-m", "coverwhy_database_changes", "plan",
                                       "https://private.example/example", str(b), "--json"], capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 2)
            self.assertNotIn("private.example", rejected.stderr)
            try:
                link = root / "link.json"
                link.symlink_to(a)
            except OSError:
                return
            with self.assertRaises(db.DatabaseError):
                db._read(str(link))


class DatabaseOutputTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent

    def args_for(self, mode="plan"):
        examples = self.ROOT / "examples" / "database-changes"
        return [mode, str(examples / f"{mode}-base.json"),
                str(examples / f"{mode}-candidate.json"), "--same-scope"]

    def test_closed_pipe_no_shutdown_error(self):
        for mode in ("plan", "schema"):
            for flags in ([], ["--json"]):
                with self.subTest(mode=mode, flags=flags):
                    proc = subprocess.Popen(
                        [sys.executable, "-B", "-m", "coverwhy_database_changes", *self.args_for(mode), *flags],
                        cwd=self.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    )
                    assert proc.stdout is not None
                    proc.stdout.close()
                    proc.stdout = None
                    _, err = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, err)
                    self.assertEqual(err, b"")

    def test_windows_pipe_codes_only_on_pipe(self):
        with patch.object(db.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated closed CRT pipe")
            self.assertTrue(db._broken_stdout_error(err, True))
            self.assertFalse(db._broken_stdout_error(err, False))
            for winerror in (109, 232, 233):
                err = OSError(errno.EINVAL, "simulated private message")
                err.winerror = winerror
                self.assertTrue(db._broken_stdout_error(err, True))
                self.assertFalse(db._broken_stdout_error(err, False))
            for code in (errno.ENOSPC, errno.EIO):
                self.assertFalse(db._broken_stdout_error(OSError(code, "write failure"), True))
        self.assertTrue(db._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_persistent_output_buffer_quarantined(self):
        stale = Mock(spec=io.TextIOBase)
        stale.fileno.return_value = 1
        stale.flush.side_effect = OSError(errno.EINVAL, "simulated persistent buffer")
        stale.close.side_effect = OSError(errno.EINVAL, "simulated closed handle")
        sink = Mock(spec=io.TextIOBase)
        sink.fileno.return_value = 9
        with patch.object(db.sys, "stdout", stale), patch.object(db.sys, "__stdout__", stale), \
                patch("coverwhy_safe_output.open", return_value=sink, create=True), \
                patch.object(db.os, "dup2") as redirect:
            db._discard_failed_stdout()
            redirect.assert_called_once_with(9, 1)
            stale.flush.assert_called_once()
            stale.close.assert_called_once()
            self.assertIs(db.sys.stdout, sink)
            self.assertIs(db.sys.__stdout__, sink)

    def test_nonpipe_eio_enospc_invalid_write_do_not_succeed(self):
        for code in (errno.EIO, errno.ENOSPC, errno.EINVAL):
            with self.subTest(code=code):
                # TextIOBase spec is needed for argparse's Python 3.14
                # color/stream capability checks. A generic Mock is not enough.
                bad = Mock(spec=io.TextIOBase)
                bad.fileno.return_value = 1
                bad.isatty.return_value = False
                bad.encoding = "utf-8"
                bad.write.side_effect = OSError(code, "private output canary")
                with patch.object(db.sys, "stdout", bad), \
                        patch.object(db.sys, "stderr", io.StringIO()) as diagnostics, \
                        patch.object(db, "_stdout_is_pipe", return_value=False), \
                        patch.object(db, "_discard_failed_stdout") as discard:
                    self.assertEqual(db.main(self.args_for()), 2)
                    self.assertIn("Cannot write report output", diagnostics.getvalue())
                    self.assertNotIn("private output canary", diagnostics.getvalue())
                    discard.assert_called_once()

    @unittest.skipUnless(os.name == "posix" and Path("/dev/full").is_char_device(),
                         "native /dev/full not available")
    def test_native_output_device_full_not_treated_as_closed_pipe(self):
        with open("/dev/full", "wb") as sink:
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_database_changes", *self.args_for(), "--json"],
                cwd=self.ROOT, stdout=sink, stderr=subprocess.PIPE, timeout=10,
            )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn(b"Cannot write report output", proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)
        self.assertNotIn(b"Exception ignored", proc.stderr)


if __name__ == "__main__":
    unittest.main()
