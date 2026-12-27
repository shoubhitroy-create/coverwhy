"""Offline synthetic, producer-fixture, privacy and comparability checks."""
from __future__ import annotations

import ast
import copy
from decimal import Decimal
import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_web_quality as wq

HERE = Path(__file__).resolve().parent


def enc(value):
    return json.dumps(value).encode()


def node(target="#private-button", impact="serious"):
    return {"target": [target], "impact": impact, "html": "<private>secret-html</private>",
            "failureSummary": "private diagnostic", "any": [], "all": [], "none": []}


def rule(nodes, ident="private-rule", impact="serious", tags=None):
    return {"id": ident, "tags": tags or ["wcag2a", "cat.forms", "PRIVATE-TAG"],
            "impact": impact, "nodes": nodes, "description": "private-rule-description"}


def axe(**groups):
    return {
        "testEngine": {"name": "axe-core", "version": "4.13.0"},
        "testRunner": {"name": "axe"}, "url": "https://private-site.invalid/account?secret=1",
        "testEnvironment": {"userAgent": "private-user-agent", "windowWidth": 1280, "windowHeight": 720},
        "toolOptions": {}, **{g: groups.get(g, []) for g in wq.OUTCOMES},
    }


def audit(ident, score=1, mode="binary", **kwargs):
    return {"id": ident, "score": score, "scoreDisplayMode": mode, "title": "private title",
            "description": "private description", **kwargs}


def lhr(lcp=1000, cls=.1, tbt=100, accessibility=1):
    audits = {
        "largest-contentful-paint": audit("largest-contentful-paint", .9, "numeric",
                                          numericValue=lcp, numericUnit="millisecond"),
        "cumulative-layout-shift": audit("cumulative-layout-shift", .8, "numeric",
                                        numericValue=cls, numericUnit="unitless"),
        "total-blocking-time": audit("total-blocking-time", .7, "numeric",
                                    numericValue=tbt, numericUnit="millisecond"),
        "private-a11y-audit": audit("private-a11y-audit", accessibility),
        "manual-test": audit("manual-test", None, "manual"),
    }
    return {
        "lighthouseVersion": "12.0.0", "gatherMode": "navigation",
        "requestedUrl": "https://private-page.invalid", "finalDisplayedUrl": "https://private-page.invalid",
        "userAgent": "private-browser", "environment": {"hostUserAgent": "private-browser", "benchmarkIndex": 1000},
        "configSettings": {"formFactor": "mobile", "throttlingMethod": "simulate",
                           "throttling": {"rttMs": 100}, "screenEmulation": {"mobile": True}},
        "runWarnings": [], "audits": audits,
        "categories": {
            "performance": {"id": "performance", "score": .8,
                            "auditRefs": [{"id": a, "weight": 1} for a in list(audits)[:3]]},
            "accessibility": {"id": "accessibility", "score": accessibility,
                              "auditRefs": [{"id": "private-a11y-audit", "weight": 1},
                                            {"id": "manual-test", "weight": 0}]},
        },
    }


def diffaxe(a, b, **kwargs):
    return wq.compare_axe(wq.parse_axe(enc(a)), wq.parse_axe(enc(b)), **kwargs)


def difflhr(a, b, **kwargs):
    return wq.compare_lighthouse(wq.parse_lighthouse(enc(a)), wq.parse_lighthouse(enc(b)), **kwargs)


class AxeTests(unittest.TestCase):
    def test_actual_node_outcomes_impact_wcag_and_new_matched_violation(self):
        base = axe(passes=[rule([node(impact=None)])])
        candidate = axe(violations=[rule([node()])])
        r = diffaxe(base, candidate, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["counts"]["new_violation_at_matched_target"], 1)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")
        self.assertEqual(r["candidate"]["violation_impacts"]["serious"], 1)
        self.assertEqual(r["candidate"]["violation_wcag_tag_counts_nonexclusive"], {"wcag2a": 1})
        self.assertEqual(r["candidate"]["violation_axe_category_counts_nonexclusive"], {"cat.forms": 1})

    def test_repeated_and_changed_impact_not_new_violation(self):
        r = diffaxe(axe(violations=[rule([node(impact="minor")])]),
                    axe(violations=[rule([node(impact="critical")])]),
                    confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["counts"]["repeated_violation_at_target"], 1)
        self.assertEqual(r["counts"]["changed_at_target"], 1)
        self.assertEqual(r["budget"]["status"], "within_reported_budget")

    def test_shifted_nodes_ambiguous_and_manual_review_not_fix(self):
        a = axe(violations=[rule([node("#old")])])
        b = axe(violations=[rule([node("#new")])])
        r = diffaxe(a, b, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["counts"]["ambiguous_groups"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")
        c = axe(incomplete=[rule([node("#old")])])
        r = diffaxe(a, c, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["counts"]["no_longer_violation_at_matched_target"], 1)
        self.assertEqual(r["candidate"]["node_outcome_counts"]["incomplete"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_duplicate_target_is_ambiguous_across_outcomes(self):
        doc = axe(violations=[rule([node()])], passes=[rule([node(impact=None)])])
        r = diffaxe(doc, doc, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["counts"]["ambiguous_base_nodes"], 2)
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_rule_scope_and_result_type_limits(self):
        a = axe(inapplicable=[rule([], ident="rule-a", impact=None)])
        b = axe(violations=[rule([node()], ident="rule-b")])
        r = diffaxe(a, b, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["rule_ids_only_in_base"], 1)
        self.assertEqual(r["rule_ids_only_in_candidate"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")
        b = axe(violations=[rule([node()])])
        b["toolOptions"]["resultTypes"] = ["violations"]
        r = diffaxe(b, b, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["budget"]["status"], "inconclusive")
        self.assertIn("axe_result_types_may_limit_node_details", r["base"]["notes"])

    def test_changed_device_page_settings_withhold_identity(self):
        a = axe(violations=[rule([node()])])
        for mutate in (lambda d: d.update(url="https://other.invalid"),
                       lambda d: d["testEnvironment"].update(windowWidth=1000),
                       lambda d: d["toolOptions"].update(runOnly=["button-name"])):
            b = copy.deepcopy(a)
            mutate(b)
            r = diffaxe(a, b, confirm_comparable=True, max_new_violations=0)
            self.assertFalse(r["identity_comparison_performed"])
            self.assertIsNone(r["counts"])
            self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_shadow_target_preserved_and_private(self):
        a = axe(violations=[rule([dict(node(), target=[["#host", "#shadow"]])])])
        b = axe(passes=[rule([dict(node(), target=[["#host", "#shadow"]])])])
        r = diffaxe(a, b, show_identifiers=True)
        self.assertEqual(r["changes"][0]["private_base_targets"], [(("#host", "#shadow"),)])
        default = json.dumps(diffaxe(a, b))
        for private in ("#shadow", "private-rule", "secret-html", "private-site", "PRIVATE-TAG"):
            self.assertNotIn(private, default)

    def test_strict_missing_groups_duplicate_rule_unknown_impact(self):
        a = axe(violations=[rule([node()])])
        bad = [dict(a, passes=None),
               axe(violations=[rule([node()]), rule([node("#other")])]),
               axe(violations=[rule([node(impact="arbitrary")])]),
               axe(violations=[rule([dict(node(), target={})])]),
               axe(inapplicable=[rule([node()])])]
        for doc in bad:
            with self.subTest(doc=doc), self.assertRaises(wq.WebQualityError):
                wq.parse_axe(enc(doc))

    def test_native_axe_jsdom_projection(self):
        directory = HERE / "examples/web-quality"
        a = wq.parse_axe((directory / "axe-native-before.json").read_bytes())
        b = wq.parse_axe((directory / "axe-native-after.json").read_bytes())
        r = wq.compare_axe(a, b, confirm_comparable=True, max_new_violations=0)
        self.assertEqual(r["base"]["recorded_environment_kind"], "dom_only_jsdom")
        self.assertEqual(r["counts"]["new_violation_at_matched_target"], 2)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")

    def test_detail_cap_preserves_exact_counts_and_prioritizes_new(self):
        a = axe(violations=[rule([node(f"#{i}") for i in range(20)])],
                passes=[rule([node("#other")], ident="zz-rule")])
        b = axe(violations=[rule([node(f"#{i}") for i in range(20)]),
                            rule([node("#other")], ident="zz-rule")])
        with patch.object(wq, "MAX_ROWS", 2):
            r = diffaxe(a, b)
        self.assertEqual(r["counts"]["repeated_violation_at_target"], 20)
        self.assertEqual(r["counts"]["new_violation_at_matched_target"], 1)
        self.assertEqual(r["omitted_detail_rows"], 19)
        self.assertEqual(r["changes"][0]["status"], "new_violation_at_matched_target")


class LighthouseTests(unittest.TestCase):
    def test_metric_and_a11y_regressions_independent(self):
        r = difflhr(lhr(), lhr(1400, .12, 80, 0), confirm_comparable=True,
                    metric_budgets={"lcp": Decimal(200), "cls": Decimal(".03"), "tbt": Decimal(0)},
                    max_new_a11y_failures=0)
        self.assertEqual(r["metrics"]["lcp"]["delta"], "400")
        self.assertEqual(r["metrics"]["lcp"]["budget"]["status"], "exceeds_budget")
        self.assertEqual(r["metrics"]["cls"]["budget"]["status"], "within_reported_budget")
        self.assertEqual(r["metrics"]["tbt"]["status"], "reported_decrease")
        self.assertEqual(r["new_reported_binary_a11y_failures"], 1)
        self.assertEqual(r["accessibility_budget"]["status"], "exceeds_budget")
        self.assertEqual(r["base"]["accessibility_audit_states"], {"manual": 1, "passed": 1})

    def test_settings_device_drift_even_if_counts_same(self):
        a, b = lhr(), lhr(2000)
        b["configSettings"]["formFactor"] = "desktop"
        r = difflhr(a, b, confirm_comparable=True, metric_budgets={"lcp": Decimal(0)})
        self.assertFalse(r["identity_comparison_performed"])
        self.assertIsNone(r["metrics"]["lcp"]["delta"])
        self.assertEqual(r["metrics"]["lcp"]["budget"]["status"], "inconclusive")

    def test_missing_metric_wrong_unit_failed_run_and_warnings(self):
        a, b = lhr(), lhr()
        b["audits"]["largest-contentful-paint"]["numericUnit"] = "second"
        r = difflhr(a, b, confirm_comparable=True, metric_budgets={"lcp": Decimal(0)})
        self.assertIsNone(r["metrics"]["lcp"]["candidate"])
        self.assertEqual(r["metrics"]["lcp"]["budget"]["status"], "inconclusive")
        b = lhr()
        b["runtimeError"] = {"code": "SENSITIVE-ERR", "message": "private-error"}
        r = difflhr(a, b, confirm_comparable=True, metric_budgets={"lcp": Decimal(0)})
        self.assertFalse(r["identity_comparison_performed"])
        self.assertNotIn("SENSITIVE-ERR", json.dumps(r))
        b = lhr()
        b["runWarnings"] = ["private-warning"]
        r = difflhr(a, b, confirm_comparable=True, metric_budgets={"lcp": Decimal(0)})
        self.assertEqual(r["metrics"]["lcp"]["budget"]["status"], "inconclusive")
        self.assertNotIn("private-warning", json.dumps(r))

    def test_notapplicable_manual_error_availability_not_clean(self):
        a, b = lhr(), lhr()
        b["audits"]["private-a11y-audit"] = audit("private-a11y-audit", None, "notApplicable")
        r = difflhr(a, b, confirm_comparable=True, max_new_a11y_failures=0)
        self.assertEqual(r["candidate"]["accessibility_audit_states"]["not_applicable"], 1)
        self.assertEqual(r["new_reported_binary_a11y_failures"], 0)
        self.assertEqual(r["accessibility_budget"]["status"], "inconclusive")

    def test_audit_scope_missing_ref_and_changed_weights(self):
        a, b = lhr(), lhr()
        del b["audits"]["manual-test"]
        r = difflhr(a, b, confirm_comparable=True, max_new_a11y_failures=0)
        self.assertEqual(r["candidate"]["accessibility_audit_states"]["absent"], 1)
        self.assertEqual(r["accessibility_budget"]["status"], "inconclusive")
        b = lhr()
        b["categories"]["accessibility"]["auditRefs"][0]["weight"] = 2
        r = difflhr(a, b, confirm_comparable=True, max_new_a11y_failures=0)
        self.assertEqual(r["accessibility_budget"]["status"], "inconclusive")
        self.assertIsNone(next(x["delta"] for x in r["category_changes"] if x["category"] == "accessibility"))

    def test_calibration_change_is_not_settings_change(self):
        a, b = lhr(), lhr(1100)
        b["environment"]["benchmarkIndex"] = 980
        r = difflhr(a, b, confirm_comparable=True)
        self.assertTrue(r["identity_comparison_performed"])
        self.assertTrue(r["calibration_observation_changed"])
        self.assertEqual(r["metrics"]["lcp"]["delta"], "100")

    def test_budget_explicit_attestation_and_invalid_numeric_shape(self):
        a, b = lhr(), lhr(1100)
        r = difflhr(a, b, metric_budgets={"lcp": Decimal(0)})
        self.assertEqual(r["metrics"]["lcp"]["budget"]["status"], "inconclusive")
        for mutate in (
            lambda x: x["audits"]["private-a11y-audit"].update(score=.5),
            lambda x: x["audits"]["manual-test"].update(score=1),
            lambda x: x["audits"]["manual-test"].update(scoreDisplayMode="unsupported"),
            lambda x: x["audits"]["manual-test"].update(id="wrong"),
            lambda x: x["categories"]["accessibility"]["auditRefs"].append(
                x["categories"]["accessibility"]["auditRefs"][0]),
            lambda x: x.update(lighthouseVersion="99.0.0"),
        ):
            bad = lhr()
            mutate(bad)
            with self.assertRaises(wq.WebQualityError):
                wq.parse_lighthouse(enc(bad))

    def test_exact_metric_decimal_boundary(self):
        a, b = lhr(), lhr()
        raw_a = enc(a).replace(b'"numericValue": 0.1,', b'"numericValue": 0.1000000000000000000000000000001,')
        raw_b = enc(b).replace(b'"numericValue": 0.1,', b'"numericValue": 0.1000000000000000000000000000002,')
        r = wq.compare_lighthouse(wq.parse_lighthouse(raw_a), wq.parse_lighthouse(raw_b),
                                  confirm_comparable=True, metric_budgets={"cls": Decimal(0)})
        self.assertEqual(r["metrics"]["cls"]["delta"], "1E-31")
        self.assertEqual(r["metrics"]["cls"]["budget"]["status"], "exceeds_budget")

    def test_official_lighthouse_fixture_projection(self):
        r = wq.parse_lighthouse((HERE / "examples/web-quality/lhr-official-v6-projection.json").read_bytes())
        self.assertEqual(len(r.audits), 142)
        out = wq.compare_lighthouse(r, r, confirm_comparable=True, metric_budgets={"lcp": Decimal(0)})
        self.assertEqual(out["metrics"]["lcp"]["base"], "4927.278")
        self.assertEqual(out["metrics"]["cls"]["candidate"], "0.42")
        self.assertEqual(out["metrics"]["lcp"]["budget"]["status"], "inconclusive")

    def test_private_default_and_local_opt_in(self):
        a, b = lhr(), lhr(accessibility=0)
        out = json.dumps(difflhr(a, b))
        for secret in ("private-page", "private-browser", "private-a11y", "private description"):
            self.assertNotIn(secret, out)
        local = json.dumps(difflhr(a, b, show_identifiers=True))
        self.assertIn("private-a11y-audit", local)
        self.assertNotIn("private-page", local)


class CliTests(unittest.TestCase):
    def cli(self, args, data=b""):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_web_quality", *args], cwd=HERE,
                              input=data, capture_output=True, timeout=20)

    def test_axi_lighthouse_cli_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "private-base.json"
            p.write_bytes(enc(axe(passes=[rule([node()])])))
            r = self.cli(["axe", str(p), "-", "--confirm-comparable", "--max-new-violations", "0", "--json"],
                         enc(axe(violations=[rule([node()])])))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(b"exceeds_budget", r.stdout)
            self.assertNotIn(b"private-base", r.stdout)
            p.write_bytes(enc(lhr()))
            r = self.cli(["lighthouse", str(p), "-", "--confirm-comparable", "--max-lcp-increase-ms", "0"],
                         enc(lhr(3000)))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(b"exceeds_budget", r.stdout)

    def test_invalid_inputs_no_raw_error_echo(self):
        for bad in (b"\xff", b'{"private-canary":1,"private-canary":2}', b'[NaN]', b'['*70+b']'*70):
            with self.assertRaises(wq.WebQualityError):
                wq.parse_axe(bad)
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "private-canary"
            r = self.cli(["axe", str(missing), "-"], b"")
            self.assertEqual(r.returncode, 2)
            self.assertFalse(r.stdout)
            self.assertNotIn(b"private-canary", r.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX local path checks")
    def test_link_fifo_directory_denial(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "report"
            path.write_bytes(b"{}")
            link = root / "link"
            link.symlink_to(path)
            fifo = root / "fifo"
            os.mkfifo(fifo)
            for invalid in (root, link, fifo):
                with self.assertRaises(wq.WebQualityError):
                    wq._read(str(invalid))

    def test_early_closed_output_pipe(self):
        path = HERE / "examples/web-quality/axe-native-before.json"
        proc = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_web_quality",
                                 "axe", str(path), "-", "--json"],
                                cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None
        _, err = proc.communicate(input=enc(axe()), timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertNotIn(b"Traceback", err)

    def test_windows_pipe_errors_are_not_general_output_success(self):
        with patch.object(wq.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated closed CRT pipe")
            self.assertTrue(wq._broken_stdout_error(err, True))
            self.assertFalse(wq._broken_stdout_error(err, False))
            self.assertFalse(wq._broken_stdout_error(OSError(errno.ENOSPC, "full disk"), True))
        self.assertTrue(wq._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_python39_grammar(self):
        ast.parse(Path(wq.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


class LighthouseTextRowTests(unittest.TestCase):
    def pair(self, **extra):
        a, b = lhr(), lhr()
        for name, (old, new) in extra.items():
            for doc, value in ((a, old), (b, new)):
                if value is not None:
                    doc["audits"][name] = value
        return difflhr(a, b, confirm_comparable=True)

    def test_failure_is_listed_before_new_audits_and_total_is_stated(self):
        extra = {f"new{i}": (None, audit(f"new{i}", None, "informative")) for i in range(8)}
        text = wq._render(self.pair(zz=(audit("zz", 1), audit("zz", 0)), **extra))
        self.assertEqual(text.count("passed -> failed"), 1)
        self.assertIn("Showing 8 of 9 audit changes.", text)
        self.assertNotIn("zz", text)

    def test_failure_is_listed_among_score_changes(self):
        extra = {f"m{i}": (audit(f"m{i}", .9, "numeric"), audit(f"m{i}", .8, "numeric")) for i in range(20)}
        text = wq._render(self.pair(zz=(audit("zz", 1), audit("zz", 0)), **extra))
        self.assertIn("passed -> failed", text)
        self.assertIn("Showing 8 of 21 audit changes.", text)

    def test_short_list_has_no_total_line(self):
        self.assertNotIn("Showing", wq._render(self.pair(zz=(audit("zz", 0), audit("zz", 1)))))


if __name__ == "__main__":
    unittest.main()
