"""Synthetic saved eval receipts; no actual model/API invocations."""
from __future__ import annotations

import copy
import errno
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_eval_changes as ev

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples" / "eval-changes"
CANARY = "PRIVATE_EVAL_CANARY_1947"


def docs():
    old = json.loads((EXAMPLES / "base.json").read_text())
    lines = [json.loads(line) for line in (EXAMPLES / "candidate.jsonl").read_text().splitlines()]
    return old, {**lines[0], "samples": lines[1:]}


def contract():
    return ev.parse_contract((EXAMPLES / "contract.json").read_bytes())


def parse(data):
    return ev.parse_snapshot(json.dumps(data).encode())


def report(a, b, *, scope=True, policy=None):
    return ev.compare(parse(a), parse(b), same_scope=scope, contract=policy)


class EvalTests(unittest.TestCase):
    def test_exact_synthetic_fixture_and_mixed_format(self):
        a = ev.parse_snapshot((EXAMPLES / "base.json").read_bytes())
        b = ev.parse_snapshot((EXAMPLES / "candidate.jsonl").read_bytes(), "jsonl")
        result = ev.compare(a, b, same_scope=True, contract=contract())
        self.assertEqual(result, json.loads((EXAMPLES / "expected.json").read_text()))
        comp = result["comparison"]
        self.assertEqual(comp["score"]["mean_base"], {"numerator": "11", "denominator": "20"})
        self.assertEqual(comp["score"]["mean_base"], comp["score"]["mean_candidate"])
        self.assertEqual(comp["score"]["regressions"], 3)
        self.assertEqual(comp["score"]["improvements"], 3)
        self.assertEqual(comp["grades"]["pass_to_fail"], 1)
        self.assertEqual(comp["grades"]["fail_to_pass"], 1)
        self.assertEqual(comp["cohorts"]["declines_despite_non_decreasing_global_paired_mean"], 1)
        self.assertEqual(comp["usage"]["cost"]["mean_delta"], {"numerator": "1", "denominator": "10000"})
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_mean_score_regression"], "within_reported_bound")
        self.assertEqual(checks["max_paired_score_regressions"], "outside_requested_bound")
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["review_contract"]["status"], "review_observation_outside_bound")

    def test_model_prompt_variant_changes_not_causal_or_scope_failure(self):
        a, b = docs()
        result = report(a, b)
        self.assertTrue(result["recorded_variant_changes"]["model_identity_or_version_changed"])
        self.assertTrue(result["recorded_variant_changes"]["prompt_version_changed"])
        self.assertEqual(result["scope"]["status"], "caller_attested_metadata_match")
        self.assertEqual(result["comparison"]["usage"]["input_tokens"]["paired_measurements"], 6)
        self.assertFalse(result["scope"]["independently_verified"])

    def test_scope_not_attested_dataset_revision_split_grader_scale(self):
        a, b = docs()
        result = report(a, b, scope=False, policy=contract())
        self.assertIsNone(result["comparison"])
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_paired_score_regressions"], "inconclusive")
        for field, key, value, expected in (
            ("dataset", "id", "other", "dataset_identity_changed"),
            ("dataset", "revision", "new-revision", "dataset_revision_changed"),
            ("dataset", "split", "train", "dataset_split_changed"),
            ("evaluation", "grader_version", "new-rubric", "grader_or_rubric_version_changed"),
            ("scoring", "direction", "lower", "score_scale_or_direction_changed"),
            ("scoring", "maximum", "2", "score_scale_or_direction_changed"),
        ):
            with self.subTest(key=key):
                _, c = docs()
                c[field][key] = value
                result = report(a, c)
                self.assertIsNone(result["comparison"])
                self.assertIn(expected, result["scope"]["metadata_mismatches"])

    def test_duplicate_one_side_and_missing_excluded_from_both(self):
        a, b = docs()
        b["samples"].append(copy.deepcopy(b["samples"][0]))
        b["samples"].pop(2)
        result = report(a, b, policy=contract())
        ids = result["comparison"]["identities"]
        self.assertEqual((ids["paired_unique_samples"], ids["base_only_unique_samples"]), (4, 1))
        self.assertEqual(ids["ambiguous_duplicate_groups"], 1)
        self.assertEqual(ids["base_records_in_ambiguous_groups"], 1)
        self.assertEqual(ids["candidate_records_in_ambiguous_groups"], 2)
        self.assertFalse(ids["eligible_for_complete_claim"])
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_paired_score_regressions"], "inconclusive")
        self.assertEqual(checks["max_candidate_ungraded"], "inconclusive")

    def test_lower_is_better_direction_and_equal_total(self):
        a, b = docs()
        a["scoring"]["direction"] = b["scoring"]["direction"] = "lower"
        result = report(a, b)
        score = result["comparison"]["score"]
        self.assertEqual(score["regressions"], 3)
        declined = result["comparison"]["cohorts"]["rows"][0]
        self.assertEqual(declined["score"]["mean_base"], {"numerator": "3", "denominator": "10"})
        self.assertEqual(declined["score"]["mean_candidate"], {"numerator": "2", "denominator": "5"})
        self.assertTrue(declined["decline_despite_non_decreasing_global_paired_mean"])

    def test_exact_nonterminating_mean_and_tiny_decimal(self):
        a, b = docs()
        a["samples"], b["samples"] = a["samples"][:3], b["samples"][:3]
        a["expected_samples"] = b["expected_samples"] = 3
        for i, values in enumerate([("0", "0"), ("0", "0"), ("1", "0.999999999999")]):
            a["samples"][i]["score"], b["samples"][i]["score"] = values
        result = report(a, b)
        score = result["comparison"]["score"]
        self.assertEqual(score["mean_base"], {"numerator": "1", "denominator": "3"})
        self.assertEqual(score["mean_delta"], {"numerator": "-1", "denominator": "3000000000000"})
        self.assertEqual(score["regressions"], 1)

    def test_score_only_grade_only_and_ungraded_pair_unknown_separate(self):
        a, b = docs()
        b["samples"][0]["score"] = None  # still has a recorded grade
        b["samples"][1]["grade"] = None  # still has a score
        b["samples"][2].update(status="error", score=None, grade=None)
        result = report(a, b, policy=contract())
        score, grade = result["comparison"]["score"], result["comparison"]["grades"]
        self.assertEqual(score["unscored_pairs"], 2)
        self.assertEqual(grade["ungraded_pairs"], 2)
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_paired_score_regressions"], "inconclusive")
        self.assertEqual(checks["max_paired_grade_regressions"], "inconclusive")
        self.assertEqual(checks["max_candidate_ungraded"], "outside_requested_bound")
        b["complete"] = False
        result = report(a, b, policy=contract())
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_candidate_ungraded"], "inconclusive")

    def test_missing_expected_inventory_makes_review_bounds_unknown(self):
        a, b = docs()
        b["expected_samples"] = 7
        result = report(a, b, policy=contract())
        self.assertTrue(result["candidate"]["declared_count_mismatch"])
        self.assertFalse(result["comparison"]["identities"]["eligible_for_complete_claim"])
        self.assertTrue(all(row["status"] == "inconclusive" for row in result["review_contract"]["checks"]))

    def test_cohort_membership_changed_and_missing_dimensions(self):
        a, b = docs()
        b["samples"][0]["cohorts"]["task-family"] = "b"
        b["samples"][4]["cohorts"] = {}
        result = report(a, b, policy=contract())
        cohorts = result["comparison"]["cohorts"]
        dimension = cohorts["dimension_counts"][0]
        self.assertEqual(dimension["paired_samples_missing_membership"], 1)
        self.assertEqual(dimension["paired_samples_membership_changed"], 1)
        self.assertFalse(cohorts["scored_cohort_scope_eligible_for_complete_claim"])
        self.assertTrue(any(row["evidence_limits"] for row in cohorts["rows"]))
        checks = {row["check"]: row["status"] for row in result["review_contract"]["checks"]}
        self.assertEqual(checks["max_masked_cohort_declines"], "inconclusive")

    def test_resource_accounting_and_execution_settings_change_abstain(self):
        a, b = docs()
        b["evaluation"]["settings_id"] = "different"
        result = report(a, b)
        self.assertTrue(all(row["status"] == "model_execution_settings_changed" and row["paired_measurements"] == 0
                            for row in result["comparison"]["usage"].values()))
        self.assertEqual(result["comparison"]["score"]["paired_samples"], 6)
        a, b = docs()
        b["measurement"]["tokens"]["tokenizer_id"] = "other"
        b["measurement"]["cost"]["currency"] = "EUR"
        b["measurement"]["latency"]["unit"] = "s"
        result = report(a, b)
        self.assertTrue(all(row["status"] == "declared_accounting_contract_changed" for row in result["comparison"]["usage"].values()))

    def test_partial_resource_values_not_zero_and_ranked_deltas(self):
        a, b = docs()
        b["samples"][0]["resources"]["cost"] = None
        b["samples"][1]["resources"]["latency"] = "100"
        usage = report(a, b)["comparison"]["usage"]
        self.assertEqual(usage["cost"]["status"], "partial_recorded_comparison")
        self.assertEqual(usage["cost"]["paired_measurements"], 5)
        self.assertEqual(usage["cost"]["unavailable_pairs"], 1)
        self.assertEqual(usage["cost"]["mean_delta"], {"numerator": "1", "denominator": "10000"})
        self.assertEqual(usage["latency"]["largest_recorded_increases"][0]["candidate_position"], 2)
        self.assertEqual(usage["latency"]["largest_recorded_increases"][0]["delta"], "80")

    def test_incompatible_bad_values_grade_score_scale_contract(self):
        edits = [
            lambda d: d["samples"][0].update(score="1.000000000001"),
            lambda d: d["samples"][0].update(score="NaN"),
            lambda d: d["samples"][0].update(score="1e-3"),
            lambda d: d["samples"][0].update(score=0.8),
            lambda d: d["samples"][0].update(status="ungraded"),
            lambda d: d["samples"][0]["resources"].update(input_tokens=-1),
            lambda d: d["samples"][0]["resources"].update(cost="-0.1"),
            lambda d: d["measurement"].update(cost=None),
            lambda d: d["scoring"].update(minimum="1"),
            lambda d: d["samples"][0].update(prompt=CANARY),
        ]
        for alter in edits:
            a, _ = docs()
            alter(a)
            with self.assertRaises(ev.EvalError):
                parse(a)
        with self.assertRaises(ev.EvalError):
            ev.parse_contract(b'{"schema":"coverwhy-eval-review-contract-v1","checks":{"nonsense":1}}')
        with self.assertRaises(ev.EvalError):
            ev.parse_contract(b'{"schema":"coverwhy-eval-review-contract-v1","checks":{"min_cohort_samples":0}}')

    def test_jsonl_invalid_duplicate_blank_and_shape(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":0.1}', b'{"a":'+b'['*40+b'0'+b']'*40+b'}'):
            with self.subTest(raw=raw), self.assertRaises(ev.EvalError):
                ev.parse_snapshot(raw)
        p = (EXAMPLES / "candidate.jsonl").read_bytes()
        lines = p.splitlines()
        with self.assertRaises(ev.EvalError):
            ev.parse_snapshot(lines[0]+b"\n\n"+b"\n".join(lines[1:]), "jsonl")
        with self.assertRaises(ev.EvalError):
            ev.parse_snapshot(p)
        with self.assertRaises(ev.EvalError):
            ev.parse_snapshot((EXAMPLES / "base.json").read_bytes(), "jsonl")

    def test_privacy_names_and_invalid_fields_withheld(self):
        a, b = docs()
        for doc in (a, b):
            doc["dataset"]["id"] = CANARY + "-dataset"
            doc["evaluation"]["model_id"] = CANARY + "-model"
            doc["evaluation"]["grader_version"] = CANARY + "-grader"
            for i, sample in enumerate(doc["samples"], 1):
                sample["id"] = CANARY + str(i)
                sample["cohorts"] = {CANARY + "-dimension": CANARY + "-tag"}
        result = report(a, b)
        for text in (json.dumps(result), ev.render(result)):
            self.assertNotIn(CANARY, text)
        a["samples"][0]["prompt"] = CANARY
        with self.assertRaises(ev.EvalError) as err:
            parse(a)
        self.assertNotIn(CANARY, str(err.exception))

    def test_stress_exact_detail_omission(self):
        a, b = docs()
        size = 2000
        a["expected_samples"] = b["expected_samples"] = size
        for doc, score in ((a, "0.7"), (b, "0.6")):
            doc["samples"] = [{"id": f"sample-{i}", "status": "graded", "score": score, "grade": "pass",
                               "cohorts": {"task": "a" if i % 2 else "b"}, "resources": {}} for i in range(size)]
        comp = report(a, b)["comparison"]
        self.assertEqual(comp["score"]["regressions"], size)
        self.assertEqual(len(comp["changed_or_unavailable_sample_rows"]), ev.MAX_DETAILS)
        self.assertEqual(comp["omitted_sample_rows"], size - ev.MAX_DETAILS)
        self.assertEqual(len(comp["cohorts"]["rows"]), 2)

    def test_cli_result_invalid_private_argument_and_link(self):
        args = [sys.executable, "-B", "-m", "coverwhy_eval_changes",
                str(EXAMPLES / "base.json"), str(EXAMPLES / "candidate.jsonl"),
                "--candidate-format", "jsonl", "--same-scope", "--contract", str(EXAMPLES / "contract.json"), "--json"]
        p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), json.loads((EXAMPLES / "expected.json").read_text()))
        p = subprocess.run([*args[:4], CANARY, str(EXAMPLES / "base.json")], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn(CANARY.encode(), p.stderr + p.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            pth = Path(tmp) / CANARY
            try:
                pth.symlink_to(EXAMPLES / "base.json")
            except OSError:
                return
            p = subprocess.run([*args[:4], str(pth), str(EXAMPLES / "base.json")], cwd=ROOT,
                               capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY.encode(), p.stderr + p.stdout)

    def test_closed_pipe_and_nonpipe_errors(self):
        args = [str(EXAMPLES / "base.json"), str(EXAMPLES / "candidate.jsonl"), "--candidate-format", "jsonl", "--json"]
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_eval_changes", *args],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdout is not None
        p.stdout.close()
        p.stdout = None
        _, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual(err, b"")
        for code in (errno.EIO, errno.ENOSPC, errno.EINVAL):
            bad = Mock(spec=io.TextIOBase)
            bad.fileno.return_value = 1
            bad.isatty.return_value = False
            bad.encoding = "utf-8"
            bad.write.side_effect = OSError(code, CANARY)
            with patch.object(ev.sys, "stdout", bad), patch.object(ev.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(ev, "_stdout_is_pipe", return_value=False), patch.object(ev, "_discard_stdout") as discard:
                self.assertEqual(ev.main(args), 2)
                self.assertNotIn(CANARY, errors.getvalue())
                discard.assert_called_once()


if __name__ == "__main__":
    unittest.main()
