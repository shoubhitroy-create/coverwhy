from __future__ import annotations

import hashlib
import json
import os
import random
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import coverwhy_doc_evidence as evidence

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples" / "doc-evidence"
PRODUCER = {"name": "PRIVATE_CANARY_PRODUCER", "version": "v1", "configuration": "PRIVATE_CANARY_CONFIG"}
SCOPE = "PRIVATE_CANARY_SCOPE"


def raw(obj: Any) -> bytes:
    return json.dumps(obj).encode("utf-8")


def link(name: str, status: int | None = 200, **extra: Any) -> dict[str, Any]:
    item = {
        "document": "PRIVATE_CANARY_DOC", "target": "https://private.example.test/PRIVATE_CANARY/" + name,
        "kind": "http", "observation": "http_response" if status is not None else "timeout",
        "fragment": "not_applicable", **extra,
    }
    if status is not None:
        item["http_status"] = status
    return item


def links(rows: list[dict[str, Any]], **extra: Any) -> evidence.LinkReport:
    return evidence.parse_links(raw({"schema": "coverwhy-doc-links-v1", "scope": SCOPE, "producer": PRODUCER,
                                     "complete": True, "links": rows, **extra}))


def command(*tokens: str) -> dict[str, Any]:
    return {"kind": "command", "command": list(tokens)}


def inventory(role: str, rows: list[dict[str, Any]], pins: list[dict[str, Any]] | None = None,
              **extra: Any) -> evidence.Inventory:
    return evidence.parse_inventory(raw({"schema": "coverwhy-doc-interface-v1", "scope": SCOPE, "role": role,
                                         "complete": True, "entries": rows, "pins": pins or [], **extra}))


def fingerprint(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def snippet(name: str, text: str, required: bool = True) -> dict[str, Any]:
    return {"id": name, "fingerprint": fingerprint(text), "required": required}


def outcome(name: str, text: str, state: str) -> dict[str, Any]:
    return {"id": name, "fingerprint": fingerprint(text), "outcome": state}


def manifest(rows: list[dict[str, Any]], **extra: Any) -> evidence.SnippetManifest:
    return evidence.parse_snippets(raw({"schema": "coverwhy-doc-snippets-v1", "scope": SCOPE,
                                        "complete": True, "snippets": rows, **extra}))


def results(rows: list[dict[str, Any]], **extra: Any) -> evidence.SnippetResults:
    return evidence.parse_snippet_results(raw({"schema": "coverwhy-doc-snippet-results-v1", "scope": SCOPE,
                                               "complete": True, "producer": PRODUCER, "results": rows, **extra}))


class LinkTests(unittest.TestCase):
    def test_http_unknown_never_counts_as_broken_or_healthy(self) -> None:
        cases = [link(str(code), code) for code in (200, 204, 301, 401, 403, 404, 407, 410, 429, 451, 500, 503)]
        cases += [link("timeout", None), link("blocked", None, observation="blocked"),
                  link("network", None, observation="network_error"), link("excluded", None, observation="excluded"),
                  link("loop", None, observation="redirect_loop"), link("fragment-unchecked", 200, fragment="unknown")]
        summary = evidence.compare_links(links(cases), links(cases), True)
        candidate = summary["candidate"]
        self.assertEqual(candidate["broken_evidence_observations"], 2)
        self.assertEqual(candidate["reachable_observations"], 2)
        self.assertEqual(candidate["unknown_or_unchecked"], len(cases) - 4)
        self.assertEqual(summary["newly_broken_candidates_after_reachable_observation"], 0)
        self.assertTrue(summary["evidence_incomplete"])

    def test_same_scope_known_broken_preexisting_unknown_and_absence_separate(self) -> None:
        a = links([link("new"),link("old",404),link("gone",410),link("unknown",None),link("recover",404)])
        b = links([link("new",404),link("old",410),link("unknown",404),link("recover"),link("only-head",404)])
        report = evidence.compare_links(a,b,True)
        c = report["comparison_counts"]
        self.assertEqual(report["newly_broken_candidates_after_reachable_observation"],1)
        self.assertEqual(c["preexisting_broken_on_both"],1)
        self.assertEqual(c["baseline_only_broken_not_proven_fixed"],1)
        self.assertEqual(c["broken_after_unknown_baseline"],1)
        self.assertEqual(c["broken_to_reachable_observed"],1)
        self.assertEqual(c["candidate_only_broken_observations"],1)
        self.assertEqual(c["matched_exact_document_target"],4)
        self.assertEqual(c["baseline_only"],1)
        self.assertEqual(c["candidate_only"],1)
        self.assertNotIn("PRIVATE_CANARY", json.dumps(report))
        self.assertNotIn("private.example.test", evidence._render(report))

    def test_unattested_partial_or_producer_change_does_not_promote_regression(self) -> None:
        before=links([link("a")])
        for candidate, attested in (
            (links([link("a",404)],complete=False),True),
            (links([link("a",404)],producer={**PRODUCER,"version":"changed"}),True),
            (links([link("a",404)]),False),
        ):
            with self.subTest(candidate=candidate,attested=attested):
                report=evidence.compare_links(before,candidate,attested)
                self.assertEqual(report["comparison_counts"]["reachable_to_broken_observed"],1)
                self.assertIsNone(report["newly_broken_candidates_after_reachable_observation"])
                self.assertTrue(report["evidence_incomplete"])
        no_scope=evidence.compare_links(before,links([link("a",404)],scope="different"),True)
        self.assertIsNone(no_scope["comparison_counts"])
        self.assertEqual(no_scope["candidate"]["broken_evidence_observations"],1)
        self.assertEqual(no_scope["comparison_status"],"scope_mismatch")

    def test_redirect_fragment_local_file_explicit_and_missing_redirect_unknown(self) -> None:
        def local(obs: str, frag: str) -> dict[str, Any]:
            return {"document":"PRIVATE_CANARY_DOC","target":"PRIVATE_CANARY_LOCAL","kind":"local","observation":obs,
                    "fragment":frag,"line":8,"column":3}
        before=links([link("redirect",200,redirect={"hops":1,"final_target":"PRIVATE_CANARY_ONE"}),
                      link("uncertain",200,redirect={"hops":0}),local("local_file_present","present"),
                      link("fragment",200,fragment="present")])
        after=links([link("redirect",200,redirect={"hops":2,"final_target":"PRIVATE_CANARY_TWO"}),
                     link("uncertain"),local("local_file_missing","unknown"),link("fragment",200,fragment="missing")])
        report=evidence.compare_links(before,after,True)
        c=report["comparison_counts"]
        self.assertEqual(c["redirect_pairs_observed"],1)
        self.assertEqual(c["redirect_changed"],1)
        self.assertEqual(c["redirect_evidence_availability_changed"],1)
        self.assertEqual(c["explicit_fragment_changed"],1)
        self.assertEqual(c["fragment_evidence_availability_changed"],1)
        self.assertEqual(c["explicit_local_file_outcome_changed"],1)
        self.assertEqual(report["newly_broken_candidates_after_reachable_observation"],2)
        self.assertNotIn("PRIVATE_CANARY",json.dumps(report))
        self.assertTrue(any(row["candidate"]["line"]==8 for row in report["details"] if row["candidate"]))

    def test_kind_change_and_link_line_movement_are_not_guessed_identity(self) -> None:
        a=link("same",200,line=1)
        b=link("same",200,line=10)
        report=evidence.compare_links(links([a]),links([b]),True)
        self.assertEqual(report["comparison_counts"]["matched_exact_document_target"],1)
        self.assertEqual(report["comparison_counts"]["changed_observed_state"],0)
        local={"document":a["document"],"target":a["target"],"kind":"local","observation":"local_file_missing","fragment":"unknown"}
        report=evidence.compare_links(links([a]),links([local]),True)
        self.assertEqual(report["comparison_counts"]["incompatible_kind"],1)
        self.assertEqual(report["newly_broken_candidates_after_reachable_observation"],0)
        self.assertTrue(report["evidence_incomplete"])

    def test_duplicate_and_conflicting_evidence_fail_closed(self) -> None:
        for rows in (
            [link("a"),link("a",404)],
            [link("a",404,fragment="missing")],
            [link("a",200,kind="local")],
            [link("a",None,redirect={"hops":1,"final_target":"private"})],
            [link("a",200,redirect={"hops":1})],
            [link("a",200,redirect={"hops":0,"final_target":"private"})],
            [link("a",200,column=1)],
            [link("a",True)],
            [link("a",200,unknown_field="PRIVATE_CANARY")],
        ):
            with self.subTest(rows=rows), self.assertRaises(evidence.EvidenceError):
                links(rows)

    def test_scope_only_detail_flood_does_not_displace_broken_review(self) -> None:
        before=links([link(f"a{i:03}",200) for i in range(300)] + [link("z")])
        after=links([link("z",404)])
        report=evidence.compare_links(before,after,True)
        self.assertEqual(report["comparison_counts"]["baseline_only"],300)
        self.assertEqual(len(report["details"]),evidence.MAX_DETAILS)
        self.assertEqual(report["omitted_detail_rows"],301-evidence.MAX_DETAILS)
        self.assertEqual(report["details"][0]["candidate"]["state"],"not_found_observed")

    def test_disappeared_broken_only_preserves_evidence_gap(self) -> None:
        report=evidence.compare_links(links([link("gone",404)]),links([]),True)
        self.assertEqual(report["status"],"evidence_incomplete")
        self.assertEqual(report["comparison_counts"]["baseline_only_broken_not_proven_fixed"],1)

    def test_random_identity_partitions_and_known_regression_count(self) -> None:
        rng=random.Random(42)
        keys=set(range(40))
        for _ in range(100):
            a={i:rng.choice((200,404,429,None)) for i in keys if rng.choice((True,False))}
            b={i:rng.choice((200,404,429,None)) for i in keys if rng.choice((True,False))}
            report=evidence.compare_links(links([link(str(k),v) for k,v in a.items()]),links([link(str(k),v) for k,v in b.items()]),True)
            c=report["comparison_counts"]
            shared=a.keys()&b.keys()
            self.assertEqual(c["matched_exact_document_target"],len(shared))
            self.assertEqual(c["baseline_only"]+len(shared),len(a))
            self.assertEqual(c["candidate_only"]+len(shared),len(b))
            self.assertEqual(sum(report["matched_observed_state_transitions"].values()),len(shared))
            self.assertEqual(report["newly_broken_candidates_after_reachable_observation"],sum(a[k]==200 and b[k]==404 for k in shared))

    def test_large_synthetic_saved_evidence_bounded_exact_counts(self) -> None:
        before=links([link(f"a{i:05}") for i in range(10000)])
        after=links([link(f"a{i:05}",404) for i in range(10000)])
        report=evidence.compare_links(before,after,True)
        self.assertEqual(report["newly_broken_candidates_after_reachable_observation"],10000)
        self.assertEqual(report["comparison_counts"]["http_redirect_pairs_unavailable"],10000)
        self.assertEqual(report["comparison_counts"]["redirect_pairs_observed"],0)
        self.assertEqual(report["omitted_detail_rows"],10000-evidence.MAX_DETAILS)
        self.assertLess(len(json.dumps(report)),200000)


class InterfaceTests(unittest.TestCase):
    def test_exact_command_option_example_and_version_pin_drift(self) -> None:
        base=command("toy","PRIVATE_CANARY_COMPARE")
        old=command("toy","old")
        new=command("toy","new")
        def child(kind: str, token: str) -> dict[str, Any]:
            return {"kind":kind,"command":base["command"],"token":token}
        doc=inventory("documentation",[base,old,child("option","--old"),child("example","PRIVATE_CANARY_EXAMPLE")],
                      [{"name":"PRIVATE_CANARY_VERSION","value":"PRIVATE_CANARY_OLD"}])
        current=inventory("implementation",[base,new,child("option","--new"),child("example","new-id")],
                          [{"name":"PRIVATE_CANARY_VERSION","value":"PRIVATE_CANARY_NEW"}])
        previous=inventory("implementation",[base,old,child("option","--old")],
                           [{"name":"PRIVATE_CANARY_VERSION","value":"PRIVATE_CANARY_OLD"}])
        report=evidence.compare_inventory(doc,current,previous)
        for kind in ("command","option","example"):
            self.assertEqual(report["entry_counts"][kind]["documentation_only"],1)
            self.assertEqual(report["entry_counts"][kind]["implementation_only"],1)
        self.assertEqual(report["version_pin_counts"]["different"],1)
        self.assertEqual(report["previous_implementation_counts"]["previous_only_still_documented"],2)
        self.assertEqual(report["previous_implementation_counts"]["implementation_pin_different"],1)
        self.assertNotIn("PRIVATE_CANARY", json.dumps(report))

    def test_exact_options_belong_to_distinct_commands_and_no_alias_guess(self) -> None:
        a,b=command("toy","a"),command("toy","b")
        opt=lambda c: {"kind":"option","command":c["command"],"token":"--same"}
        report=evidence.compare_inventory(inventory("documentation",[a,b,opt(a)]),inventory("implementation",[a,b,opt(b)]))
        self.assertEqual(report["entry_counts"]["option"],{"matched":0,"documentation_only":1,"implementation_only":1})

    def test_partial_and_scope_mismatch_not_complete_absence(self) -> None:
        doc=inventory("documentation",[command("toy")])
        partial=inventory("implementation",[],complete=False)
        report=evidence.compare_inventory(doc,partial)
        self.assertEqual(report["entry_counts"]["command"]["documentation_only"],1)
        self.assertEqual(report["comparison_status"],"partial_descriptive_only")
        self.assertTrue(report["evidence_incomplete"])
        mismatch=evidence.compare_inventory(doc,inventory("implementation",[],scope="different"))
        self.assertIsNone(mismatch["entry_counts"])
        self.assertIsNone(mismatch["version_pin_counts"])
        prior=evidence.compare_inventory(doc,inventory("implementation",[command("toy")]),partial)
        self.assertEqual(prior["previous_implementation_status"],"partial_descriptive_only")
        self.assertTrue(prior["evidence_incomplete"])

    def test_duplicate_missing_parent_and_bad_role_rejected(self) -> None:
        c=command("toy")
        with self.assertRaises(evidence.EvidenceError):
            inventory("documentation",[c,c])
        with self.assertRaises(evidence.EvidenceError):
            inventory("implementation",[{"kind":"option","command":["toy"],"token":"--missing-parent"}])
        with self.assertRaises(evidence.EvidenceError):
            inventory("implementation",[c,{"kind":"option","command":["toy"],"token":"$(execute)"}])
        with self.assertRaises(evidence.EvidenceError):
            inventory("implementation",[c],[{"name":"toy","value":"1"},{"name":"toy","value":"2"}])
        with self.assertRaises(evidence.EvidenceError):
            evidence.compare_inventory(inventory("implementation",[c]),inventory("documentation",[c]))


class SnippetTests(unittest.TestCase):
    def test_link_exact_fingerprint_pass_fail_missing_stale_unknown_and_prior(self) -> None:
        declared=manifest([snippet("PRIVATE_CANARY_A","snippet-new"),snippet("b","b"),snippet("c","c"),
                           snippet("d","d"),snippet("e","e",False),snippet("f","f",False)])
        current=results([outcome("PRIVATE_CANARY_A","snippet-new","failed"),outcome("b","old","passed"),
                         outcome("d","d","passed"),outcome("e","e","skipped"),outcome("f","f","timeout"),
                         outcome("orphan","orphan","failed")])
        prior=results([outcome("PRIVATE_CANARY_A","snippet-new","passed"),outcome("b","old","passed"),outcome("d","d","failed")])
        report=evidence.review_snippets(declared,current,prior,True)
        counts=report["outcome_counts"]
        self.assertEqual(counts["failed"],1)
        self.assertEqual(counts["passed"],1)
        self.assertEqual(counts["stale_or_different_fingerprint"],1)
        self.assertEqual(counts["missing_result"],1)
        self.assertEqual(counts["timeout"],1)
        self.assertEqual(counts["skipped"],1)
        self.assertEqual(counts["result_only_undeclared"],1)
        self.assertEqual(report["required_outcome_counts"]["passed"],1)
        self.assertEqual(report["newly_failed_candidates"],1)
        self.assertEqual(report["prior_observed_state_transitions"]["failed_to_passed"],1)
        self.assertTrue(report["evidence_incomplete"])
        self.assertNotIn("PRIVATE_CANARY",json.dumps(report))

    def test_stale_prior_and_partial_scope_never_prove_regression(self) -> None:
        d=manifest([snippet("a","new")]);r=results([outcome("a","new","failed")])
        old=results([outcome("a","old","passed")])
        self.assertEqual(evidence.review_snippets(d,r,old,True)["newly_failed_candidates"],0)
        partial=results([outcome("a","new","passed")],complete=False)
        self.assertIsNone(evidence.review_snippets(d,r,partial,True)["newly_failed_candidates"])
        changed=results([outcome("a","new","passed")],producer={**PRODUCER,"configuration":"different"})
        self.assertIsNone(evidence.review_snippets(d,r,changed,True)["newly_failed_candidates"])
        mismatch=evidence.review_snippets(d,results([outcome("a","new","passed")],scope="other"))
        self.assertIsNone(mismatch["outcome_counts"])
        self.assertTrue(mismatch["evidence_incomplete"])

    def test_duplicate_invalid_fingerprint_and_unknown_outcome_rejected(self) -> None:
        with self.assertRaises(evidence.EvidenceError):
            manifest([snippet("a","x"),snippet("a","y")])
        with self.assertRaises(evidence.EvidenceError):
            results([outcome("a","x","passed"),outcome("a","x","failed")])
        with self.assertRaises(evidence.EvidenceError):
            manifest([{"id":"a","fingerprint":"PRIVATE_CANARY","required":True}])
        with self.assertRaises(evidence.EvidenceError):
            results([outcome("a","x","success-ish")])


class InputAndCliTests(unittest.TestCase):
    def test_strict_bounds_and_no_native_lychee_claim(self) -> None:
        for value in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1.5}',b'{"x":9999999999999}',
                      b'\xff',b'{"a":'+b'['*20+b'0'+b']'*20+b'}'):
            with self.subTest(value=value),self.assertRaises(evidence.EvidenceError):
                evidence._decode(value)
        with patch.object(evidence,"MAX_BYTES",10),self.assertRaises(evidence.EvidenceError):
            evidence._decode(b'{"x":"oversized"}')
        with patch.object(evidence,"MAX_RECORDS",1),self.assertRaises(evidence.EvidenceError):
            links([link("a"),link("b")])
        with self.assertRaises(evidence.EvidenceError):
            evidence.parse_links(raw({"total":1,"successful":1,"success_map":{},"error_map":{}}))

    def test_controlled_fixtures_reproduce_exact_saved_evidence(self) -> None:
        generated=runpy.run_path(str(EXAMPLE/"create_examples.py"))["generate"]()
        for name,report in generated.items():
            self.assertEqual(report,json.loads((EXAMPLE/name).read_text(encoding="utf-8")))
        # Synthetic HTML fixtures are actually checked locally in the fixture
        # generator; synthetic external statuses and snippet results are labeled.
        local=[x for x in generated["links-after.json"]["links"] if x["kind"]=="local"]
        self.assertEqual({x["observation"] for x in local},{"local_file_present","local_file_missing"})
        self.assertTrue(any(x["fragment"]=="missing" for x in local))

    def cli(self,*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable,"-B","-m","coverwhy_doc_evidence",*args],
                              cwd=ROOT,text=True,capture_output=True,check=False)

    def test_real_cli_all_three_modes_and_advisory_exit_status(self) -> None:
        tests=[
            (["links",str(EXAMPLE/"links-before.json"),str(EXAMPLE/"links-after.json"),"--confirm-comparable"],"newly_broken_candidates_after_reachable_observation",3),
            (["inventory",str(EXAMPLE/"documentation.json"),str(EXAMPLE/"implementation-after.json"),"--previous-implementation",str(EXAMPLE/"implementation-before.json")],"entry_counts",None),
            (["examples",str(EXAMPLE/"snippets.json"),str(EXAMPLE/"example-results-after.json"),"--previous-results",str(EXAMPLE/"example-results-before.json"),"--confirm-comparable"],"newly_failed_candidates",1),
        ]
        for args,key,expected in tests:
            with self.subTest(mode=args[0]):
                proc=self.cli(*args,"--json")
                self.assertEqual(proc.returncode,0,proc.stderr)
                result=json.loads(proc.stdout)
                self.assertTrue(result["advisory_only"])
                self.assertEqual(result["status"],"review_observations_present")
                if expected is not None:
                    self.assertEqual(result[key],expected)
                else:
                    self.assertEqual(result[key]["command"]["documentation_only"],1)
                text=self.cli(*args)
                self.assertEqual(text.returncode,0)
                self.assertIn("Documentation evidence review",text.stdout)
                self.assertNotIn("https://example.test",proc.stdout+text.stdout)
                self.assertNotIn("docs/quickstart.md",proc.stdout+text.stdout)

    def test_malformed_private_cli_diagnostic_and_no_source_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            malformed=Path(tmp)/"PRIVATE_CANARY_FILE.json"
            original=b'{"PRIVATE_CANARY_KEY":1,"PRIVATE_CANARY_KEY":2}'
            malformed.write_bytes(original)
            proc=self.cli("links",str(malformed),str(EXAMPLE/"links-after.json"),"--json")
            self.assertEqual(proc.returncode,2)
            self.assertEqual(json.loads(proc.stdout)["status"],"inconclusive")
            self.assertNotIn("PRIVATE_CANARY",proc.stdout+proc.stderr)
            self.assertEqual(malformed.read_bytes(),original)
            proc=self.cli("links","https://PRIVATE_CANARY.test",str(EXAMPLE/"links-after.json"),"--json")
            self.assertEqual(proc.returncode,2)
            self.assertNotIn("PRIVATE_CANARY",proc.stdout+proc.stderr)
            unknown=self.cli("links","--PRIVATE_CANARY")
            self.assertEqual(unknown.returncode,2)
            self.assertNotIn("PRIVATE_CANARY",unknown.stdout+unknown.stderr)
            if os.name!="nt":
                linked=Path(tmp)/"link.json"
                linked.symlink_to(malformed)
                with self.assertRaises(evidence.EvidenceError):
                    evidence._read(str(linked))

    def test_closed_pipe_no_shutdown_trace(self) -> None:
        proc=subprocess.Popen([sys.executable,"-B","-m","coverwhy_doc_evidence","links",
            str(EXAMPLE/"links-before.json"),str(EXAMPLE/"links-after.json"),"--json"],cwd=ROOT,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None and proc.stderr is not None
        proc.stdout.close()
        stderr=proc.stderr.read()
        proc.stderr.close()
        self.assertEqual(proc.wait(timeout=10),0,stderr)
        self.assertNotIn(b"Traceback",stderr)

    @unittest.skipUnless(os.path.exists("/dev/full"),"requires ordinary full-output device")
    def test_nonpipe_output_error_is_not_success(self) -> None:
        with open("/dev/full","wb") as sink:
            proc=subprocess.run([sys.executable,"-B","-m","coverwhy_doc_evidence","links",
                str(EXAMPLE/"links-before.json"),str(EXAMPLE/"links-after.json"),"--json"],cwd=ROOT,
                stdout=sink,stderr=subprocess.PIPE,check=False)
        self.assertEqual(proc.returncode,2)
        self.assertNotIn(b"Traceback",proc.stderr)


if __name__ == "__main__":
    unittest.main()
