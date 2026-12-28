"""Saved scanner selection and exact, local expiry policy regressions."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import coverwhy_security_changes as obs
import coverwhy_security_policy as policy

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "examples" / "security-policy"
CLI = [sys.executable, "-m", "coverwhy_security_policy"]
TODAY = date(2026, 12, 26)
DEFAULT_SELECTION = policy.Selection()


def finding(vid: str = "DEMO-1", name: str = "sample", version: str = "1.0", severity: str = "HIGH",
            **extra: Any) -> dict[str, Any]:
    return {"VulnerabilityID": vid, "PkgName": name, "InstalledVersion": version, "Severity": severity, **extra}


def trivy(rows: list[dict[str, Any]], target: str = "lock.json") -> dict[str, Any]:
    return {"SchemaVersion": 2, "ArtifactType": "filesystem",
            "Results": [{"Target": target, "Class": "lang-pkgs", "Type": "npm", "Vulnerabilities": rows}]}


def osv(vulns: list[dict[str, Any]], version: str = "1.0", groups: Any = None) -> dict[str, Any]:
    row = {"package": {"ecosystem": "PyPI", "name": "sample", "version": version}, "vulnerabilities": vulns}
    if groups is not None:
        row["groups"] = groups
    return {"results": [{"source": {"path": "requirements.txt", "type": "lockfile"}, "packages": [row]}]}


def entry(vid: str = "DEMO-1", name: str = "sample", version: str = "1.0", expiry: str = "2027-01-01",
          **extra: Any) -> dict[str, Any]:
    row = {"scanner": "trivy", "target": {"artifact_type": "filesystem", "class": "lang-pkgs",
                                           "type": "npm", "target": "lock.json"},
           "package": {"ecosystem": "npm", "name": name, "package_path": "", "purl": ""},
           "installed_version": version, "advisory_id": vid, "expires_on": expiry,
           "reason": "PRIVATE-CANARY temporary review reason"}
    row.update(extra)
    return row


def osv_entry(vid: str = "DEMO-1", version: str = "1.0") -> dict[str, Any]:
    return entry(vid, version=version, scanner="osv",
                 target={"source_type": "lockfile", "source_path": "requirements.txt"},
                 package={"ecosystem": "PyPI", "name": "sample", "os_package_name": "", "purl": ""})


def manifest(*rows: dict[str, Any]) -> tuple[policy.Suppression, ...]:
    return policy.parse_suppressions({"schema_version": 1, "entries": list(rows)})


def review(a: Any, b: Any, selection: policy.Selection = DEFAULT_SELECTION,
           entries: tuple[policy.Suppression, ...] = (), as_of: Any = TODAY,
           attest: bool = True) -> dict[str, Any]:
    return policy.review_policy(obs.parse_report(a), obs.parse_report(b), selection, entries, as_of, attest)


def run(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(CLI + args, cwd=HERE, input=data, capture_output=True, check=False, timeout=25)


class TestSecurityPolicy(unittest.TestCase):
    def test_01_actual_cli_demo_expiry_fix_filter_and_selection(self) -> None:
        proc = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"),
                    "--only-fixable", "--suppressions", str(EXAMPLES / "suppressions.json"),
                    "--as-of", "2026-12-26", "--attest-comparable-scope", "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        r = json.loads(proc.stdout)
        self.assertEqual(r["observation_counts"], {"absent_observation": 1, "inconclusive": 0,
                                                   "newly_reported": 3, "preexisting": 1})
        self.assertEqual(r["review_counts"]["review_requested"], 1)
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 1)
        self.assertEqual(r["review_counts"]["fix_reference_filter_excluded"], 1)
        self.assertEqual(r["review_counts"]["preexisting_outside_selection"], 1)
        self.assertEqual(r["suppression_counts"]["expiry"], {"active": 2, "expired": 1})
        self.assertEqual(r["suppression_counts"]["match"], {"matched": 2, "unmatched": 1})
        self.assertEqual(r["review_result"], "matching_observations_to_review")
        self.assertNotIn(b"sample-new", proc.stdout)
        self.assertNotIn(b"DEMO-NEW-A", proc.stdout)
        self.assertNotIn(b"lock.json", proc.stdout)
        self.assertNotIn(b"Example temporary exception", proc.stdout)

    def test_02_default_new_only_vs_include_preexisting(self) -> None:
        a = trivy([finding()])
        new = review(a, a)
        self.assertEqual(new["review_counts"]["preexisting_outside_selection"], 1)
        self.assertEqual(new["review_result"], "no_unsuppressed_matching_observations")
        all_ = review(a, a, policy.Selection("all"))
        self.assertEqual(all_["review_counts"]["review_requested"], 1)

    def test_03_absent_does_not_count_as_fixed(self) -> None:
        r = review(trivy([finding()]), trivy([]))
        self.assertEqual(r["observation_counts"]["absent_observation"], 1)
        self.assertEqual(r["review_counts"]["not_candidate_observation"], 1)
        self.assertIn("never proof", policy.render_text(r))

    def test_04_no_explicit_attestation_no_advisory_outcome(self) -> None:
        r = review(trivy([]), trivy([finding()]), attest=False)
        self.assertFalse(r["comparison_eligible_for_advisory"])
        self.assertEqual(r["scope_eligibility_limits"], ["caller_attestation_missing"])
        self.assertEqual(r["review_counts"]["provisional_match_inconclusive_scope"], 1)
        self.assertEqual(r["review_result"], "inconclusive")

    def test_05_attestation_does_not_override_scope_drift(self) -> None:
        r = review(trivy([], "old"), trivy([finding()], "new"))
        self.assertIn("recorded_scope_unavailable", r["scope_eligibility_limits"])
        self.assertEqual(r["observation_counts"]["inconclusive"], 1)
        self.assertEqual(r["review_counts"]["inconclusive_scope"], 1)
        self.assertEqual(r["review_result"], "inconclusive")

    def test_06_import_limits_inconclusive_even_if_some_scope_matches(self) -> None:
        a = trivy([])
        b = trivy([finding()])
        b["Results"].append({"Class": "secret", "Target": "PRIVATE-CANARY"})
        r = review(a, b)
        self.assertEqual(r["scope_eligibility_limits"], ["import_limitations_present"])
        self.assertEqual(r["review_counts"]["provisional_match_inconclusive_scope"], 1)
        self.assertNotIn("PRIVATE-CANARY", json.dumps(r))

    def test_07_no_targets_inconclusive(self) -> None:
        a = {"SchemaVersion": 2, "ArtifactType": "filesystem", "Results": []}
        r = review(a, a)
        self.assertIn("no_recorded_targets", r["scope_eligibility_limits"])
        self.assertEqual(r["review_result"], "inconclusive")

    def test_08_fix_reference_presence_selection_not_fix_claim(self) -> None:
        a = trivy([])
        b = trivy([finding("DEMO-A", FixedVersion="2.0"), finding("DEMO-B")])
        present = review(a, b, policy.Selection(fix_reference="present"))
        self.assertEqual(present["review_counts"]["review_requested"], 1)
        self.assertEqual(present["review_counts"]["fix_reference_filter_excluded"], 1)
        missing = review(a, b, policy.Selection(fix_reference="not-reported"))
        self.assertEqual(missing["review_counts"]["review_requested"], 1)
        self.assertFalse(missing["details"][0]["candidate"]["fixed_reference_recorded"])
        self.assertIn("Missing references do not mean no fix exists", policy.render_text(missing))

    def test_09_numeric_score_not_promoted_to_high_or_critical(self) -> None:
        a = osv([])
        b = osv([{"id": "DEMO-A", "aliases": []}], groups=[{"ids": ["DEMO-A"], "max_severity": "9.8"}])
        r = review(a, b)
        self.assertEqual(r["review_counts"]["inconclusive_severity"], 1)
        self.assertEqual(r["review_counts"]["review_requested"], 0)
        self.assertEqual(r["review_result"], "inconclusive")
        self.assertEqual(r["details"][0]["candidate"]["reported_max_score"], "9.8")
        self.assertFalse(r["details"][0]["matched_explicit_labels"])
        self.assertIn("not a severity label", policy.render_text(r))

    def test_10_exact_high_critical_filter_only(self) -> None:
        a = trivy([])
        b = trivy([finding("DEMO-H", severity="HIGH"), finding("DEMO-C", severity="CRITICAL"),
                   finding("DEMO-M", severity="MEDIUM")])
        r = review(a, b, policy.Selection(severities=frozenset(("CRITICAL",))))
        self.assertEqual(r["review_counts"]["review_requested"], 1)
        self.assertEqual(r["review_counts"]["severity_filter_excluded"], 2)
        self.assertEqual(r["details"][0]["matched_explicit_labels"], ["CRITICAL"])

    def test_11_unknown_alias_label_not_silent_exclusion(self) -> None:
        a = osv([])
        b = osv([{"id": "DEMO-A", "aliases": ["DEMO-X"], "database_specific": {"severity": "LOW"}},
                 {"id": "DEMO-B", "aliases": ["DEMO-X"]}])
        r = review(a, b)
        self.assertEqual(r["review_result"], "inconclusive")
        self.assertEqual(r["review_counts"]["inconclusive_severity"], 1)

    def test_12_active_suppression_exact_and_expiry_day_inclusive(self) -> None:
        a, b = trivy([]), trivy([finding()])
        r = review(a, b, entries=manifest(entry(expiry="2026-12-26")))
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 1)
        self.assertEqual(r["suppression_entries"][0]["expiry_status"], "active")
        self.assertEqual(r["suppression_entries"][0]["application_status"], "applied_to_review_selection")
        self.assertEqual(r["review_result"], "no_unsuppressed_matching_observations")

    def test_13_expired_suppression_never_applied(self) -> None:
        r = review(trivy([]), trivy([finding()]), entries=manifest(entry(expiry="2026-12-25")))
        self.assertEqual(r["review_counts"]["review_requested"], 1)
        self.assertEqual(r["suppression_entries"][0]["expiry_status"], "expired")
        self.assertEqual(r["suppression_entries"][0]["application_status"], "not_applied_expired")

    def test_14_exact_version_target_and_package_required(self) -> None:
        a, b = trivy([]), trivy([finding(version="2.0")])
        for e in (entry(version="1.0"), entry(version="2.0", name="other"),
                  entry(version="2.0", target={"artifact_type":"filesystem", "class":"lang-pkgs",
                                               "type":"npm", "target":"wrong-lock.json"})):
            r = review(a, b, entries=manifest(e))
            self.assertEqual(r["suppression_entries"][0]["match_status"], "unmatched")
            self.assertEqual(r["review_counts"]["review_requested"], 1)

    def test_15_precise_path_and_purl_qualifier_binding(self) -> None:
        a = trivy([])
        b = trivy([finding(PkgPath="path-a", PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=x"})])
        matched = entry(package={"ecosystem":"npm", "name":"sample", "package_path":"path-a",
                                 "purl":"pkg:npm/sample@1.0?arch=x"})
        r = review(a, b, entries=manifest(matched))
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 1)
        mismatch = deepcopy(matched)
        mismatch["package"]["purl"] = "pkg:npm/sample@1.0?arch=y"
        r = review(a, b, entries=manifest(mismatch))
        self.assertEqual(r["suppression_entries"][0]["match_status"], "unmatched")

    def test_16_osv_explicit_alias_match_candidate_only(self) -> None:
        a, b = osv([]), osv([{"id": "DEMO-A", "aliases": ["DEMO-X"], "database_specific": {"severity": "HIGH"}}])
        r = review(a, b, entries=manifest(osv_entry("DEMO-X")))
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 1)
        before = osv([{"id":"DEMO-A", "aliases":["DEMO-OLD"], "database_specific":{"severity":"HIGH"}}])
        r = review(before, b, policy.Selection("all"), manifest(osv_entry("DEMO-OLD")))
        self.assertEqual(r["suppression_entries"][0]["match_status"], "unmatched")

    def test_17_two_alias_suppressions_same_group_ambiguous(self) -> None:
        a, b = osv([]), osv([{"id": "DEMO-A", "aliases": ["DEMO-X"], "database_specific": {"severity": "HIGH"}}])
        r = review(a, b, entries=manifest(osv_entry("DEMO-A"), osv_entry("DEMO-X")))
        self.assertEqual(r["suppression_counts"]["match"], {"ambiguous": 2})
        self.assertEqual(r["review_counts"]["review_requested"], 1)
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 0)

    def test_18_multiple_installed_versions_do_not_suppress_whole_group(self) -> None:
        a = trivy([])
        b = trivy([finding(version="1.0"), finding(version="1.1")])
        r = review(a, b, entries=manifest(entry(version="1.0")))
        self.assertEqual(r["suppression_entries"][0]["match_status"], "ambiguous")
        self.assertEqual(r["review_counts"]["review_requested"], 1)

    def test_19_duplicate_target_ambiguous_not_applied(self) -> None:
        a, b = trivy([]), trivy([finding()])
        b["Results"].append(deepcopy(b["Results"][0]))
        r = review(a, b, entries=manifest(entry()))
        self.assertEqual(r["suppression_entries"][0]["match_status"], "ambiguous")
        self.assertEqual(r["review_result"], "inconclusive")

    def test_20_unattested_matching_suppression_never_applied(self) -> None:
        r = review(trivy([]), trivy([finding()]), entries=manifest(entry()), attest=False)
        self.assertEqual(r["suppression_entries"][0]["match_status"], "matched")
        self.assertEqual(r["suppression_entries"][0]["application_status"], "not_applied_inconclusive_scope")
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 0)

    def test_21_preexisting_or_filter_excluded_manifest_entry_matches_not_applied(self) -> None:
        a = trivy([finding()])
        r = review(a, a, entries=manifest(entry()))
        self.assertEqual(r["suppression_entries"][0]["application_status"], "matched_not_selected")
        r = review(trivy([]), trivy([finding(severity="LOW")]), entries=manifest(entry()))
        self.assertEqual(r["suppression_entries"][0]["application_status"], "matched_not_selected")

    def test_22_expired_unmatched_reported_separately(self) -> None:
        r = review(trivy([]), trivy([]), entries=manifest(entry(expiry="2026-12-01")))
        self.assertEqual(r["suppression_entries"][0]["expiry_status"], "expired")
        self.assertEqual(r["suppression_entries"][0]["match_status"], "unmatched")

    def test_23_reason_required_exact_fields_and_date(self) -> None:
        for key, value in (("reason", ""), ("reason", "   "), ("reason", "\x1bPRIVATE"),
                           ("advisory_id", "*"), ("installed_version", ""), ("expires_on", "tomorrow"),
                           ("expires_on", "2026-02-30"), ("scanner", "random")):
            with self.subTest(key=key), self.assertRaises(policy.PolicyError):
                manifest(entry(**{key: value}))
        with self.assertRaises(policy.PolicyError):
            manifest(entry(extra_field="PRIVATE-CANARY"))
        with self.assertRaises(policy.PolicyError):
            manifest(entry(), entry())

    def test_24_manifest_expiry_asof_explicit(self) -> None:
        with self.assertRaises(policy.PolicyError):
            review(trivy([]), trivy([finding()]), entries=manifest(entry()), as_of=None)
        proc = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"),
                    "--suppressions", str(EXAMPLES / "suppressions.json")])
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"explicit --as-of", proc.stderr)

    def test_25_private_manifest_and_raw_scan_never_echo(self) -> None:
        token = "PRIVATE-CANARY"
        a = trivy([], target=token)
        b = trivy([finding(name=token, Description=token, PrimaryURL="https://example.invalid/" + token)], target=token)
        e = entry(name=token, target={"artifact_type":"filesystem", "class":"lang-pkgs", "type":"npm", "target":token})
        r = review(a, b, entries=manifest(e))
        self.assertEqual(r["review_counts"]["suppressed_by_local_manifest"], 1)
        self.assertNotIn(token, json.dumps(r))
        self.assertNotIn(token, policy.render_text(r))

    def test_26_invalid_manifest_cli_errors_no_echo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "MANIFEST-PRIVATE-CANARY"
            for text in ('{"schema_version":1,"entries":[],"entries":[]}', '{"private":"PRIVATE-CANARY"}'):
                file.write_text(text, encoding="utf-8")
                proc = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"),
                            "--suppressions", str(file), "--as-of", "2026-12-26"])
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(proc.stdout)
                self.assertNotIn(b"PRIVATE-CANARY", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_27_manifest_file_and_scan_unchanged(self) -> None:
        files = [EXAMPLES / name for name in ("before.json", "after.json", "suppressions.json")]
        data = [f.read_bytes() for f in files]
        proc = run([str(files[0]), str(files[1]), "--suppressions", str(files[2]), "--as-of", "2026-12-26",
                    "--attest-comparable-scope", "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([f.read_bytes() for f in files], data)

    def test_28_bounded_detail_enumeration_retains_total_counts(self) -> None:
        n = policy.MAX_DETAILS + 1
        a = trivy([])
        b = trivy([finding(f"DEMO-{i}") for i in range(n)])
        r = review(a, b)
        self.assertEqual(r["observation_counts"]["newly_reported"], n)
        self.assertEqual(r["review_counts"]["review_requested"], n)
        self.assertEqual(len(r["details"]), policy.MAX_DETAILS)
        self.assertEqual(r["omitted_details"], 1)

    def test_29_late_selected_row_retained_despite_earlier_exclusions(self) -> None:
        n = policy.MAX_DETAILS + 1
        b = trivy([finding(f"DEMO-{i}", severity="LOW") for i in range(n)] + [finding("DEMO-LAST")])
        r = review(trivy([]), b)
        self.assertEqual(r["review_counts"]["review_requested"], 1)
        self.assertEqual(r["details"][0]["review_status"], "review_requested")

    def test_30_conflicting_filters_and_invalid_date_cli(self) -> None:
        common = [str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json")]
        for args in (["--only-fixable", "--fix-reference", "not-reported"], ["--as-of", "2026-02-30"],
                     ["--severity", "MEDIUM"]):
            self.assertEqual(run(common + args).returncode, 2)

    def test_31_mixed_scanner_formats_rejected(self) -> None:
        with self.assertRaises(obs.ReportError):
            review(trivy([]), osv([]))

    def test_32_scope_limit_missing_supported_record(self) -> None:
        missing = finding()
        del missing["InstalledVersion"]
        r = review(trivy([]), trivy([finding("DEMO-VALID"), missing]))
        self.assertIn("not_all_supported_records_imported", r["scope_eligibility_limits"])
        self.assertEqual(r["review_result"], "inconclusive")

    def test_33_manifest_stdin_and_size_limit(self) -> None:
        proc = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"), "--suppressions", "-",
                    "--as-of", "2026-12-26", "--json"], (EXAMPLES / "suppressions.json").read_bytes())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        oversized = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"), "--suppressions", "-",
                         "--as-of", "2026-12-26"], b" " * (policy.MAX_MANIFEST_BYTES + 1))
        self.assertEqual(oversized.returncode, 2)
        self.assertIn(b"512 KiB", oversized.stderr)

    def test_34_only_fixable_never_proves_available_patch(self) -> None:
        proc = run([str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"), "--only-fixable",
                    "--attest-comparable-scope"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"not that a fix is available", proc.stdout)
        self.assertIn(b"not a security gate", proc.stdout)

    @unittest.skipUnless(os.name == "posix", "POSIX pipe harness")
    def test_35_broken_pipe(self) -> None:
        read, write = os.pipe()
        os.close(read)
        try:
            proc = subprocess.run(CLI + [str(EXAMPLES / "before.json"), str(EXAMPLES / "after.json"), "--json"],
                                  cwd=HERE, stdout=write, stderr=subprocess.PIPE, check=False, timeout=15)
        finally:
            os.close(write)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))


class TestBaselineAliasBridge(unittest.TestCase):
    """A baseline alias must not carry an exception to a different candidate advisory."""

    BASE = osv([{"id": "GHSA-1", "aliases": ["CVE-1", "CVE-2"], "database_specific": {"severity": "CRITICAL"}}])

    def result(self, *vulns: dict[str, Any]) -> dict[str, Any]:
        rows = [{"database_specific": {"severity": "CRITICAL"}, **row} for row in vulns]
        return review(self.BASE, osv(rows), policy.Selection(observations="all"), manifest(osv_entry("CVE-1")))

    def test_unlinked_candidate_records_leave_the_exception_unapplied(self) -> None:
        report = self.result({"id": "CVE-1"}, {"id": "CVE-2"})
        self.assertEqual(report["review_result"], "matching_observations_to_review")
        self.assertEqual(report["suppression_entries"][0]["match_status"], "ambiguous")
        self.assertEqual(report["suppression_entries"][0]["application_status"], "not_applied_ambiguous")

    def test_other_ambiguity_is_decided_without_regrouping_records(self) -> None:
        report = osv([{"id": "CVE-1", "aliases": ["CVE-2"]}])
        entries = manifest(osv_entry("CVE-1"), osv_entry("CVE-2"))
        groups = policy._groups(obs.parse_report(report), obs.parse_report(report))
        with patch.object(policy.observations, "_clusters", side_effect=AssertionError("regrouped")):
            states, active = policy._manifest_state(groups, entries, date(2020, 1, 1), "osv")
        self.assertEqual({row["match_status"] for row in states.values()}, {"ambiguous"})
        self.assertEqual(active, {})

    def test_records_linked_by_candidate_aliases_are_still_suppressed(self) -> None:
        for vulns in (({"id": "CVE-1"},), ({"id": "CVE-1", "aliases": ["CVE-2"]}, {"id": "CVE-2"})):
            with self.subTest(records=len(vulns)):
                report = self.result(*vulns)
                self.assertEqual(report["review_result"], "no_unsuppressed_matching_observations")
                self.assertEqual(report["review_counts"]["suppressed_by_local_manifest"], 1)


if __name__ == "__main__":
    unittest.main()
