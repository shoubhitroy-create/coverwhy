"""Saved source graph regressions and a deliberately narrow native AST fixture generator."""
import ast
import copy
import errno
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_architecture_changes as cw

ROOT = Path(__file__).resolve().parent
CANARY = "CUSTOMER_MODULE_DO_NOT_PRINT_73012"


def graph(modules, edges=(), unknown=(), scope="same-source-export", complete=True):
    return {"schema": cw.GRAPH, "scope": {"id": scope, "complete": complete},
            "modules": [{"id": n, "layer": layer} for n, layer in modules.items()],
            "edges": [{"importer": a, "dependency": b} for a, b in edges],
            "unknown": [{"module": n, "kind": kind, "count": count} for n, kind, count in unknown]}


def policy(layers=(), directions=(), boundaries=(), exemptions=()):
    return {"schema": cw.POLICY, "layers": list(layers),
            "allowed_directions": [{"importer_layer": a, "dependency_layer": b} for a, b in directions],
            "forbidden_boundaries": [{"id": key, "importer_prefix": a, "dependency_prefix": b} for key, a, b in boundaries],
            "exemptions": [{"rule": rule, "importer": a, "dependency": b, "reason_id": reason} for rule, a, b, reason in exemptions]}


BASE_SOURCE = {"pkg.api": "from pkg.domain import calc\nimport pkg.util\nimport os\nraise RuntimeError('do not import this fixture')\n",
               "pkg.domain": "from pkg.data import datum\n", "pkg.data": "datum = 1\n", "pkg.util": "enabled = True\n"}
HEAD_SOURCE = {"pkg.api": "from pkg.domain import calc\nimport pkg.data\nimport os\nraise RuntimeError('do not import this fixture')\n",
               "pkg.domain": "from pkg.data import datum\n", "pkg.data": "from pkg.api import dispatch\n", "pkg.worker": "import pkg.domain\n"}
LAYERS = {"pkg.api": "application", "pkg.domain": "domain", "pkg.data": "storage", "pkg.util": "support", "pkg.worker": "application"}
FIXTURE_POLICY = policy(("application", "domain", "storage", "support"),
                        (("application", "domain"), ("application", "support"), ("domain", "storage")),
                        (("api-storage", "pkg.api", "pkg.data"), ("storage-api", "pkg.data", "pkg.api")),
                        (("layer-direction", "pkg.api", "pkg.data", "temporary-migration"),))


def controlled_ast_fixture(files, directory):
    """ONLY the known synthetic files named here; not a general project scanner.

    Read/parse lexical Import/ImportFrom nodes with exact known names. No
    imports or code execution; unresolved, relative, external and dynamic
    inference is deliberately incomplete and is not a production graph producer.
    """
    mapping = {}
    for module, source in files.items():
        path = directory / (module.replace(".", "_") + ".py")
        mapping[module] = path
        path.write_text(source, encoding="utf-8")
    edges = set()
    unknown = {}
    for module, path in mapping.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            refs = [item.name for item in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
            for ref in refs:
                if ref in mapping:
                    edges.add((module, ref))
                else:
                    unknown[(module, "outside-scope")] = unknown.get((module, "outside-scope"), 0) + 1
    return graph({module: LAYERS[module] for module in mapping}, sorted(edges),
                 [(m, k, n) for (m, k), n in sorted(unknown.items())], scope="controlled-ast-fixture")


class ArchitectureChangesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cw-arch-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def write(self, name, raw):
        path = self.root / name
        path.write_bytes(raw if isinstance(raw, bytes) else json.dumps(raw).encode())
        return path

    def cli(self, *args, expected=0):
        p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_architecture_changes", *map(str, args), "--json"],
                           cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, expected, p.stderr + p.stdout)
        self.assertNotIn(CANARY, p.stdout + p.stderr)
        self.assertEqual(p.stderr, "")
        obj = json.loads(p.stdout)
        self.assertEqual(obj["schema"], cw.REPORT)
        self.assertTrue(obj["advisory_only"])
        return obj

    def fixture(self):
        a = self.root / "base-source"; b = self.root / "head-source"
        a.mkdir(); b.mkdir()
        before = controlled_ast_fixture(BASE_SOURCE, a)
        after = controlled_ast_fixture(HEAD_SOURCE, b)
        return before, after

    def test_real_ast_lexical_fixture_changes_and_policy(self):
        a, b = self.fixture()
        self.assertEqual(len(a["edges"]), 3)
        self.assertEqual(len(b["edges"]), 5)
        result = self.cli("compare", self.write("base.json", a), self.write("head.json", b), "--policy", self.write("policy.json", FIXTURE_POLICY))
        self.assertEqual(result["status"], "observed-comparison")
        self.assertEqual(result["edges"]["added_observed"]["count"], 3)
        self.assertEqual(result["edges"]["removed_observed"]["count"], 1)
        self.assertEqual(result["modules"]["only_baseline"]["count"], 1)
        self.assertEqual(result["modules"]["only_candidate"]["count"], 1)
        self.assertEqual(result["cycles"]["newly_observed_components"], 1)
        self.assertEqual(result["cycles"]["newly_observed_cyclic_modules"], 3)
        self.assertEqual(result["policy"]["newly_observed_unexempted"]["count"], 3)
        self.assertEqual(result["policy"]["candidate"]["edges_with_unexempted_findings"], 2)
        self.assertEqual(result["policy"]["candidate"]["exact_exempted_findings"], 1)
        self.assertEqual(result["candidate"]["declared_outside_scope_references"], 1)
        text = json.dumps(result)
        for private in (*BASE_SOURCE.keys(), *HEAD_SOURCE.keys(), "api-storage", "storage-api", "temporary-migration", "controlled-ast-fixture"):
            self.assertNotIn(private, text)
        self.assertFalse(result["scope"]["scope_proven"])

    def test_fixture_reach_forward_and_reverse(self):
        _, b = self.fixture()
        result = self.cli("reach", self.write("head.json", b), "pkg.data", "--local-view")
        self.assertEqual(result["status"], "observed-paths-only")
        row = result["roots"][0]
        self.assertEqual(row["dependencies"]["direct"], 1)
        self.assertEqual(row["dependencies"]["transitive_only"], 1)
        self.assertEqual(row["dependents"]["direct"], 2)
        self.assertEqual(row["dependents"]["transitive_only"], 1)
        self.assertEqual(row["dependents"]["max_shortest_observed_path"], 2)
        mapping = result["module_aliases"]
        self.assertEqual(mapping[row["root"]], "pkg.data")
        reached = {mapping[x["module"]] for x in row["dependents"]["members"]["rows"]}
        self.assertEqual(reached, {"pkg.api", "pkg.domain", "pkg.worker"})

    def test_changed_and_persisting_cycle_membership(self):
        mods = {n: "x" for n in ("a", "b", "c", "d", "e", "f", "g")}
        before = graph(mods, [("a", "b"), ("b", "a"), ("d", "d"), ("f", "g"), ("g", "f")])
        after = graph(mods, [("a", "b"), ("b", "c"), ("c", "a"), ("e", "e"), ("f", "g"), ("g", "f"), ("f", "f")])
        result = cw.compare(cw.parse_graph(before), cw.parse_graph(after))
        cycles = result["cycles"]
        self.assertEqual(cycles["baseline_components"], 3)
        self.assertEqual(cycles["candidate_components"], 3)
        self.assertEqual(cycles["persisting_membership_components"], 1)
        self.assertEqual(cycles["newly_observed_components"], 1)
        self.assertEqual(cycles["changed_membership_components"], 1)
        self.assertEqual(cycles["newly_observed_cyclic_modules"], 2)
        self.assertEqual(cycles["no_longer_observed_cyclic_modules"], 1)

    def test_iterative_scc_against_independent_reachability_oracle(self):
        rng = random.Random(722)
        for n in range(1, 10):
            names = [f"m{i}" for i in range(n)]
            for _ in range(12):
                edges = {(a, b) for a in names for b in names if rng.random() < 0.25}
                # Independent simple fixed-point expansion, not the SCC code.
                closure = {(a, a) for a in names} | edges
                changed = True
                while changed:
                    next_paths = closure | {(a, d) for a, b in closure for c, d in closure if b == c}
                    changed = next_paths != closure
                    closure = next_paths
                expected = set()
                for a in names:
                    group = tuple(sorted(b for b in names if (a, b) in closure and (b, a) in closure))
                    if len(group) > 1 or (a, a) in edges:
                        expected.add(group)
                g = cw.parse_graph(graph({x: None for x in names}, sorted(edges)))
                self.assertEqual(set(cw._cyclic_components(g, cw._adjacency(g))), expected)

    def test_long_cycle_and_member_detail_cap_no_recursion(self):
        names = [f"module{i}" for i in range(5000)]
        edges = list(zip(names, names[1:])) + [(names[-1], names[0])]
        g = cw.parse_graph(graph({name: None for name in names}, edges))
        result = cw.inspect(g)
        self.assertEqual(result["cycles"]["cyclic_modules"], 5000)
        group = result["cycles"]["components"]["rows"][0]
        self.assertEqual(group["member_count"], 5000)
        self.assertEqual(group["members_omitted"], 5000 - cw.MAX_MEMBERS)
        reach = cw.reach(g, [names[0]], "dependencies")
        self.assertEqual(reach["roots"][0]["dependencies"]["reachable_excluding_root"], 4999)
        self.assertEqual(reach["roots"][0]["dependencies"]["members"]["omitted"], 4999 - cw.MAX_ROWS)

    def test_unknown_scope_does_not_prove_removal_or_cycle_regression(self):
        a = cw.parse_graph(graph({"a": "web", "b": "core"}, [("a", "b")], [("a", "dynamic", 3)], complete=False))
        b = cw.parse_graph(graph({"a": "web"}, [("a", "a")], [("a", "unresolved", 1)], scope="different-export"))
        result = cw.compare(a, b)
        self.assertEqual(result["status"], "limited-scope-comparison")
        self.assertFalse(result["scope"]["same_declared_scope_id"])
        self.assertFalse(result["scope"]["complete_comparable_graph_asserted"])
        self.assertEqual(result["modules"]["only_baseline"]["count"], 1)
        self.assertEqual(result["cycles"]["newly_observed_cyclic_modules"], 1)
        self.assertEqual(result["baseline"]["unknown_internal_or_dynamic_references"], 3)
        self.assertTrue(any("not absence" in x for x in result["review_reasons"]))
        reach = cw.reach(a, ["b"], "dependents")
        self.assertEqual(reach["roots"][0]["dependents"]["unknown_internal_refs_in_whole_graph"], 3)

    def test_unknown_layers_and_unobserved_policy_scope_are_not_pass(self):
        g = cw.parse_graph(graph({"web": "web", "core": None}, [("web", "core")]))
        p = cw.parse_policy(policy(("web", "core"), (("web", "core"),), (("absent", "web", "unused"),)))
        result = cw.inspect(g, p)
        counts = result["policy"]["current"]
        self.assertEqual(counts["unreviewed_layer_edges"], 1)
        self.assertEqual(counts["boundary_rules_missing_observed_scope"], 1)
        self.assertEqual(counts["unexempted_findings"], 0)
        self.assertTrue(any("not passes" in x for x in result["review_reasons"]))

    def test_exact_exemption_only_matching_edge_and_rule(self):
        g = cw.parse_graph(graph({"svc.a": "svc", "svc.b": "svc", "db.a": "db", "service.a": "svc"},
                                 [("svc.a", "db.a"), ("svc.b", "db.a"), ("service.a", "db.a")]))
        p = cw.parse_policy(policy(("svc", "db"), (), (("no-db", "svc", "db"),),
                                   (("no-db", "svc.a", "db.a", "temporary"),
                                    ("layer-direction", "svc.b", "db.a", "temporary"),
                                    ("no-db", "svc.absent", "db.a", "unused"))))
        result = cw.inspect(g, p, local=True)
        counts = result["policy"]["current"]
        self.assertEqual(counts["unexempted_findings"], 3)  # three layer/2 boundary minus 2 waived
        self.assertEqual(counts["exact_exempted_findings"], 2)
        self.assertEqual(counts["unused_exemptions"], 1)
        rows = result["policy"]["findings"]["rows"]
        names = result["module_aliases"]
        self.assertEqual({(names[r["importer"]], r["rule"]) for r in rows},
                         {("svc.a", "layer-direction"), ("svc.b", "r1"), ("service.a", "layer-direction")})
        self.assertNotIn("temporary", json.dumps(result))

    def test_policy_persistent_new_removed_under_same_rules(self):
        mods = {"x": "top", "y": "bottom", "z": "bottom"}
        p = cw.parse_policy(policy(("top", "bottom"), ()))
        a = cw.parse_graph(graph(mods, [("x", "y"), ("z", "y")]))
        b = cw.parse_graph(graph(mods, [("x", "z"), ("z", "y")]))
        result = cw.compare(a, b, p)
        self.assertEqual(result["policy"]["newly_observed_unexempted"]["count"], 1)
        self.assertEqual(result["policy"]["persistent_unexempted"]["count"], 1)
        self.assertEqual(result["policy"]["no_longer_observed_unexempted"]["count"], 1)

    def test_fan_counts_only_common_modules_and_hotspot(self):
        a = cw.parse_graph(graph({"a": None, "b": None, "c": None}, [("a", "b"), ("c", "b")]))
        b = cw.parse_graph(graph({"a": None, "b": None, "d": None}, [("a", "b"), ("a", "d"), ("d", "b")]))
        result = cw.compare(a, b, local=True)
        changes = result["fan_changes"]
        self.assertEqual(changes["common_modules"], 2)
        self.assertEqual(changes["increased_fan_out"], 1)
        self.assertEqual(changes["increased_fan_in"], 0)
        mapping = result["module_aliases"]
        row = changes["changed"]["rows"][0]
        self.assertEqual(mapping[row["module"]], "a")
        self.assertEqual((row["baseline_fan_out"], row["candidate_fan_out"]), (1, 2))
        self.assertEqual(mapping[changes["candidate_hotspots"]["most_observed_dependents"][0]["module"]], "b")

    def test_deterministic_aliases_and_exact_edge_counts_despite_detail_limit(self):
        mods = {f"n{i}": None for i in range(6)}
        raw = graph(mods, [("n0", f"n{i}") for i in range(1, 6)])
        shuffled = copy.deepcopy(raw)
        shuffled["modules"].reverse(); shuffled["edges"].reverse()
        a = cw.parse_graph(graph(mods))
        with patch.object(cw, "MAX_ROWS", 2):
            first = cw.compare(a, cw.parse_graph(raw))
            second = cw.compare(a, cw.parse_graph(shuffled))
            self.assertEqual(first, second)
            added = first["edges"]["added_observed"]
            self.assertEqual((added["count"], len(added["rows"]), added["omitted"]), (5, 2, 3))

    def test_casefold_collision_not_merged(self):
        g = cw.parse_graph(graph({"pkg.A": None, "pkg.a": None}, [("pkg.A", "pkg.a")]))
        result = cw.inspect(g)
        self.assertEqual(result["current"]["modules"], 2)
        self.assertEqual(result["current"]["casefold_collisions"], 1)
        self.assertTrue(any("case" in item for item in result["review_reasons"]))

    def test_duplicate_foreign_and_unsafe_graph_fields_rejected(self):
        valid = graph({"foo": "a", "bar": "b"}, [("foo", "bar")], [("foo", "dynamic", 1)])
        for key in ("modules", "edges", "unknown"):
            bad = copy.deepcopy(valid); bad[key].append(copy.deepcopy(bad[key][0]))
            with self.assertRaises(cw.ArchitectureInputError):
                cw.parse_graph(bad)
        for bad in (graph({"../foo": None}), graph({"C:\\project": None}), graph({"foo/bar": None}),
                    graph({"foo": None}, [("foo", "missing")]), graph({"foo": None}, unknown=[("foo", "unknown-kind", 1)]),
                    graph({"foo": None}, unknown=[("foo", "dynamic", True)]), graph({"foo": None}, complete=1),
                    graph({"foo": None}, unknown=[("foo", "dynamic", 1_000_001)]), graph({"secret_api_key": None})):
            with self.assertRaises(cw.ArchitectureInputError):
                cw.parse_graph(bad)
        result = cw.inspect(cw.parse_graph(graph({})))
        self.assertEqual(result["status"], "partial-scope")

    def test_duplicate_rule_and_bad_exemptions_rejected(self):
        for bad in (policy(("a", "a")), policy(("a",), (("a", "b"),)),
                    policy((), (), (("x", "a", "b"), ("y", "a", "b"))),
                    policy((), (), (("layer-direction", "a", "b"),)),
                    policy((), (), (("x", "a", "b"),), (("missing", "a", "b", "reason"),)),
                    policy((), (), (("x", "a", "b"),), (("x", "a.*", "b", "reason"),))):
            with self.assertRaises(cw.ArchitectureInputError):
                cw.parse_policy(bad)

    def test_policy_work_and_finding_limits_are_explicit_errors(self):
        g = cw.parse_graph(graph({"svc": "a", "db": "b"}, [("svc", "db")]))
        p = cw.parse_policy(policy(("a", "b"), (), (("x", "svc", "db"),)))
        with patch.object(cw, "MAX_RULE_CHECKS", 0):
            with self.assertRaisesRegex(cw.ArchitectureInputError, "work limit"):
                cw.inspect(g, p)
        with patch.object(cw, "MAX_FINDINGS", 1):
            with self.assertRaisesRegex(cw.ArchitectureInputError, "detail-work limit"):
                cw.inspect(g, p)

    def test_private_aliases_and_missing_root_error(self):
        a = graph({CANARY: None, "other": None}, [(CANARY, "other")])
        path = self.write("graph.json", a)
        result = self.cli("inspect", path)
        self.assertNotIn("module_aliases", result)
        invalid = self.cli("reach", path, "missing." + CANARY, expected=2)
        self.assertEqual(invalid["status"], "invalid-input")
        p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_architecture_changes", "inspect", str(path), "--local-view", "--json"],
                           cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, 0)
        self.assertIn(CANARY, p.stdout)

    def test_explicit_root_direction_and_duplicates(self):
        g = cw.parse_graph(graph({"a": None, "b": None}, [("a", "b")]))
        with self.assertRaises(cw.ArchitectureInputError):
            cw.reach(g, ["a", "a"])
        result = cw.reach(g, ["a", "b"], "dependencies")
        self.assertNotIn("dependents", result["roots"][0])
        self.assertEqual(result["roots"][1]["dependencies"]["reachable_excluding_root"], 0)

    def test_input_bounds_duplicate_json_and_nonfinite(self):
        for data in (b'{"schema":1,"schema":2}', b'{"value":NaN}', b'{"value":' + b"9" * 5000 + b"}",
                     b"[" * 2000 + b"]" * 2000, b" " * (cw.MAX_BYTES + 1)):
            result = self.cli("inspect", self.write("graph.json", data), expected=2)
            self.assertEqual(result["status"], "invalid-input")
            self.assertNotIn("Traceback", json.dumps(result))

    def test_linked_private_and_special_files(self):
        value = graph({"a": None})
        self.assertEqual(self.cli("inspect", self.write(".env", value), expected=2)["status"], "invalid-input")
        actual = self.write("graph.json", value)
        linked = self.root / "linked.json"
        try:
            os.link(actual, linked)
        except OSError:
            self.skipTest("hardlinks unavailable")
        self.assertEqual(self.cli("inspect", linked, expected=2)["status"], "invalid-input")

    def test_symlink_unsupported(self):
        actual = self.write("graph.json", graph({"a": None}))
        linked = self.root / "link.json"
        try:
            linked.symlink_to(actual)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.cli("inspect", linked, expected=2)["status"], "invalid-input")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unsupported")
    def test_fifo_never_read(self):
        path = self.root / "stream.json"
        os.mkfifo(path)
        self.assertEqual(self.cli("inspect", path, expected=2)["status"], "invalid-input")

    def test_argument_error_private_and_closed_pipe_no_crash(self):
        path = self.write("graph.json", graph({"a": None}))
        bad = subprocess.run([sys.executable, "-B", "-m", "coverwhy_architecture_changes", "inspect", str(path), "--bad", CANARY],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn(CANARY, bad.stdout + bad.stderr)
        child = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_architecture_changes", "inspect", str(path), "--json"],
                                 cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert child.stdout is not None and child.stderr is not None
        child.stdout.close(); err = child.stderr.read(); child.stderr.close()
        self.assertEqual(child.wait(timeout=20), 0, err)
        self.assertNotIn("BrokenPipeError", err)
        mock = Mock(spec=io.TextIOBase)
        mock.fileno.side_effect = OSError(errno.EBADF, CANARY)
        mock.write.side_effect = OSError(errno.ENOSPC, CANARY)
        with patch("coverwhy_architecture_changes.sys.stdout", mock), patch("coverwhy_architecture_changes._quarantine_stdout") as quarantine:
            with patch("coverwhy_architecture_changes.sys.stderr", io.StringIO()) as err_stream:
                self.assertEqual(cw._emit("report", 0), 2)
                self.assertNotIn(CANARY, err_stream.getvalue())
            quarantine.assert_called_once()


class UnknownReferenceTextTests(unittest.TestCase):
    def text(self, before, after):
        docs = [cw.parse_graph(graph({CANARY: None}, unknown=[(CANARY, "outside-scope", n)])) for n in (before, after)]
        return cw._render(cw.compare(*docs))

    def test_changed_count_is_visible_without_identifiers(self):
        text = self.text(1, 50)
        self.assertIn("Changed counts of unknown or outside-scope references: 1.", text)
        self.assertNotIn(CANARY, text)

    def test_equal_count_is_zero(self):
        self.assertIn("Changed counts of unknown or outside-scope references: 0.", self.text(7, 7))


if __name__ == "__main__":
    unittest.main()
