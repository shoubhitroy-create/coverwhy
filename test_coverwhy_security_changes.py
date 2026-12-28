"""Synthetic scanner reports based on official JSON shapes; no scanner execution."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import random
from decimal import Decimal
from pathlib import Path
from typing import Any

import coverwhy_security_changes as sc

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "examples" / "security-changes"
CLI = [sys.executable, "-m", "coverwhy_security_changes"]


def finding(vid: str = "DEMO-1", name: str = "sample", version: str = "1.0", severity: str = "HIGH",
            **extra: Any) -> dict[str, Any]:
    return {"VulnerabilityID": vid, "PkgName": name, "InstalledVersion": version,
            "Severity": severity, **extra}


def target(rows: list[dict[str, Any]], name: str = "package-lock.json", **extra: Any) -> dict[str, Any]:
    return {"Target": name, "Class": "lang-pkgs", "Type": "npm", "Vulnerabilities": rows, **extra}


def trivy(*rows: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"SchemaVersion": 2, "ArtifactType": "filesystem", "Results": list(rows), **extra}


def vuln(vid: str = "DEMO-1", aliases: tuple[str, ...] = (), **extra: Any) -> dict[str, Any]:
    return {"id": vid, "aliases": list(aliases), **extra}


def package(rows: list[dict[str, Any]], name: str = "sample", version: str = "1.0",
            ecosystem: str = "PyPI", **extra: Any) -> dict[str, Any]:
    return {"package": {"name": name, "version": version, "ecosystem": ecosystem}, "vulnerabilities": rows, **extra}


def source(packages: list[dict[str, Any]], path: str = "requirements.txt", kind: str = "lockfile") -> dict[str, Any]:
    return {"source": {"path": path, "type": kind}, "packages": packages}


def osv(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"results": list(rows)}


def compare(a: Any, b: Any, private: bool = False) -> dict[str, Any]:
    return sc.compare_reports(sc.parse_report(a), sc.parse_report(b), private)


def run_cli(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(CLI + args, cwd=HERE, input=data, capture_output=True, check=False, timeout=20)


class TestSecurityChanges(unittest.TestCase):
    def test_01_trivy_example_actual_cli(self) -> None:
        proc = run_cli([str(EXAMPLES / "trivy-before.json"), str(EXAMPLES / "trivy-after.json"), "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status_counts"], {
            "absent": 1, "metadata_changed": 0, "new": 1, "scope_unavailable": 0, "unchanged": 0, "version_changed": 1})
        self.assertEqual(result["recorded_scope_counts"], {"matching": 2})
        self.assertEqual(result["base"]["severity_highest_reported_label"]["MEDIUM"], 1)
        self.assertEqual(result["candidate"]["severity_highest_reported_label"]["HIGH"], 1)
        self.assertEqual(result["matched_metadata_changes"]["severity_labels"], 1)
        self.assertEqual(result["candidate"]["groups_with_fix_reference"], 2)
        self.assertNotIn(b"package-lock.json", proc.stdout)
        self.assertNotIn(b"example-a", proc.stdout)
        self.assertNotIn(b"DEMO-1001", proc.stdout)

    def test_02_osv_example_alias_and_version_change_actual_cli(self) -> None:
        proc = run_cli([str(EXAMPLES / "osv-before.json"), str(EXAMPLES / "osv-after.json"), "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["base"]["observed_records"], 2)
        self.assertEqual(result["base"]["observed_alias_groups"], 1)
        self.assertEqual(result["candidate"]["observed_alias_groups"], 1)
        self.assertEqual(result["status_counts"]["version_changed"], 1)
        self.assertEqual(result["candidate"]["highest_reported_score"], "8.1")
        self.assertEqual(result["matched_metadata_changes"]["reported_scores"], 1)
        self.assertEqual(result["matched_metadata_changes"]["fixed_version_references"], 1)
        self.assertEqual(result["details"][0]["base"]["record_count"], 2)
        self.assertFalse(result["details"][0]["base"]["fixed_reference_recorded"])
        self.assertTrue(result["details"][0]["candidate"]["fixed_reference_recorded"])

    def test_03_same_vulnerability_different_packages_separate(self) -> None:
        a = trivy(target([finding(name="alpha"), finding(name="beta")]))
        b = trivy(target([finding(name="alpha")]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unchanged"], 1)
        self.assertEqual(r["status_counts"]["absent"], 1)

    def test_04_same_vulnerability_different_targets_separate(self) -> None:
        a = trivy(target([finding()], "a"), target([finding()], "b"))
        b = trivy(target([], "a"), target([finding()], "b"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unchanged"], 1)
        self.assertEqual(r["status_counts"]["absent"], 1)

    def test_05_target_drift_inconclusive_not_fixed(self) -> None:
        a = trivy(target([finding()], "a"))
        b = trivy(target([finding()], "b"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["scope_unavailable"], 2)
        self.assertEqual(r["status_counts"]["absent"], 0)
        self.assertEqual(r["status_counts"]["new"], 0)
        self.assertEqual(r["scope_reasons"], {"not_recorded_other_side": 2})
        self.assertIn("absence is never proof", sc.render_text(r))

    def test_06_duplicate_targets_inconclusive_even_identical(self) -> None:
        a = trivy(target([finding()]), target([finding()]))
        r = compare(a, a)
        self.assertEqual(r["status_counts"]["scope_unavailable"], 4)
        self.assertEqual(r["scope_reasons"], {"duplicate_identity": 4})

    def test_07_artifact_type_is_scope(self) -> None:
        a = trivy(target([finding()]))
        b = trivy(target([finding()]), ArtifactType="container_image")
        self.assertEqual(compare(a, b)["status_counts"]["scope_unavailable"], 2)

    def test_08_trivy_missing_vulnerability_array_is_unknown(self) -> None:
        a = trivy(target([finding()]))
        cand = target([])
        del cand["Vulnerabilities"]
        r = compare(a, trivy(cand))
        self.assertEqual(r["status_counts"]["scope_unavailable"], 1)
        self.assertEqual(r["scope_reasons"], {"incomplete_records": 1})
        self.assertIn("vulnerability_array_not_reported", r["candidate"]["issues"])

    def test_09_explicit_empty_target_is_absent_observation_only(self) -> None:
        r = compare(trivy(target([finding()])), trivy(target([])))
        self.assertEqual(r["status_counts"]["absent"], 1)
        self.assertIn("never proof", sc.render_text(r))

    def test_10_missing_version_inconclusive_not_false_new(self) -> None:
        a = trivy(target([finding(), finding("DEMO-2", name="other")]))
        malformed = finding("DEMO-2", name="other")
        del malformed["InstalledVersion"]
        r = compare(a, trivy(target([finding(), malformed])))
        self.assertEqual(r["status_counts"]["scope_unavailable"], 2)
        self.assertEqual(r["candidate"]["observed_records"], 1)
        self.assertEqual(r["candidate"]["input_records"], 2)
        self.assertEqual(r["candidate"]["issues"], {"missing_finding_identity_or_version": 1})

    def test_11_absent_targets_and_empty_root_no_pass_claim(self) -> None:
        r = compare(trivy(), trivy())
        self.assertEqual(r["recorded_scope_counts"], {})
        self.assertIn("comparison inconclusive", sc.render_text(r))
        self.assertIn("no_supported_targets_reported", r["base"]["issues"])

    def test_12_trivy_nonvulnerability_sections_never_parsed(self) -> None:
        secret = "PRIVATE-TOKEN-CANARY"
        a = trivy(target([finding()]),
                  {"Class": "secret", "Target": secret, "Secrets": [{"Match": secret}]})
        r = compare(a, a)
        text = sc.render_text(r)
        self.assertNotIn(secret, text)
        self.assertEqual(r["base"]["observed_records"], 1)
        self.assertEqual(r["base"]["issues"], {"unsupported_target_class": 1})

    def test_13_purl_version_changed_same_identity(self) -> None:
        a = trivy(target([finding(version="1.0", PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=x"})]))
        b = trivy(target([finding(version="1.1", PkgIdentifier={"PURL": "pkg:npm/sample@1.1?arch=x"})]))
        self.assertEqual(compare(a, b)["status_counts"]["version_changed"], 1)

    def test_14_purl_qualifier_and_package_path_never_conflated(self) -> None:
        a = trivy(target([finding(PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=x"}, PkgPath="a"),
                          finding(PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=y"}, PkgPath="a"),
                          finding(PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=x"}, PkgPath="b")]))
        b = trivy(target([finding(PkgIdentifier={"PURL": "pkg:npm/sample@1.0?arch=x"}, PkgPath="a")]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unchanged"], 1)
        self.assertEqual(r["status_counts"]["absent"], 2)

    def test_15_osv_aliases_link_only_same_scope_and_ecosystem(self) -> None:
        a = osv(source([package([vuln("DEMO-X", ("DEMO-A",))], ecosystem="PyPI"),
                        package([vuln("DEMO-X", ("DEMO-A",))], ecosystem="npm")]))
        b = osv(source([package([vuln("DEMO-A")], ecosystem="PyPI")]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unchanged"], 1)
        self.assertEqual(r["status_counts"]["absent"], 1)

    def test_16_related_advisory_id_not_an_alias(self) -> None:
        a = osv(source([package([vuln("DEMO-X", related=["DEMO-A"])])]))
        b = osv(source([package([vuln("DEMO-A")])]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["new"], 1)
        self.assertEqual(r["status_counts"]["absent"], 1)

    def test_17_explicit_groups_link_even_without_alias_field(self) -> None:
        a = osv(source([package([vuln("DEMO-A"), vuln("DEMO-B")],
                                groups=[{"ids": ["DEMO-A", "DEMO-B"], "max_severity": "7.2"}])]))
        b = osv(source([package([vuln("DEMO-B")], groups=[{"ids": ["DEMO-B"], "max_severity": "7.2"}])]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["metadata_changed"], 1)
        self.assertEqual(r["base"]["observed_alias_groups"], 1)
        self.assertEqual(r["candidate"]["observed_alias_groups"], 1)
        self.assertTrue(r["details"][0]["record_count_changed"])

    def test_18_multiple_installed_versions_retained_not_conflated(self) -> None:
        a = osv(source([package([vuln()], version="1.0"), package([vuln()], version="1.1")]))
        b = osv(source([package([vuln()], version="1.1")]))
        r = compare(a, b, True)
        self.assertEqual(r["status_counts"]["version_changed"], 1)
        self.assertEqual(r["details"][0]["base"]["installed_versions"], ["1.0", "1.1"])
        self.assertEqual(r["details"][0]["candidate"]["installed_versions"], ["1.1"])

    def test_19_unknown_or_wrong_source_not_paired(self) -> None:
        a = osv(source([package([vuln()])], kind="unknown"))
        r = compare(a, a)
        self.assertEqual(r["status_counts"]["scope_unavailable"], 2)
        self.assertEqual(r["scope_reasons"], {"identity_unavailable": 2})

    def test_20_osv_package_version_missing(self) -> None:
        a = osv(source([package([vuln()], version="")]))
        b = osv(source([package([vuln()])]))
        r = compare(a, b)
        self.assertEqual(r["base"]["issues"], {"missing_package_identity_or_version": 1})
        self.assertEqual(r["status_counts"]["scope_unavailable"], 1)

    def test_21_osv_fix_metadata_only_exact_package_non_git(self) -> None:
        def affected(name: str, kind: str, version: str, ecosystem: str = "PyPI") -> dict[str, Any]:
            return {"package": {"name": name, "ecosystem": ecosystem},
                    "ranges": [{"type": kind, "events": [{"fixed": version}]}]}
        a = osv(source([package([vuln(affected=[affected("sample", "SEMVER", "2.0"),
                                                      affected("other", "SEMVER", "9.0"),
                                                      affected("sample", "GIT", "commit-hash"),
                                                      affected("sample", "ECOSYSTEM", "8.0", "npm")])])]))
        r = compare(a, a, True)
        self.assertEqual(r["details"][0]["base"]["fixed_version_references"], ["2.0"])
        self.assertIn("not a tested", sc.render_text(r))

    def test_22_fix_metadata_not_present_and_severity_unknown(self) -> None:
        a = osv(source([package([vuln(severity=[{"type": "CVSS_V3", "score": "vector-not-decoded"}])])]))
        r = compare(a, a)
        self.assertEqual(r["base"]["severity_highest_reported_label"]["UNKNOWN"], 1)
        self.assertIsNone(r["base"]["highest_reported_score"])
        self.assertFalse(r["details"][0]["candidate"]["fixed_reference_recorded"])

    def test_23_numeric_score_preserved_no_risk_bucket(self) -> None:
        a = osv(source([package([vuln()], groups=[{"ids": ["DEMO-1"], "max_severity": "9.8"}])]))
        r = compare(a, a)
        self.assertEqual(r["base"]["severity_highest_reported_label"]["UNKNOWN"], 1)
        self.assertEqual(r["base"]["severity_highest_reported_label"]["CRITICAL"], 0)
        self.assertEqual(r["base"]["highest_reported_score"], "9.8")
        self.assertEqual(r["base"]["groups_with_reported_score"], 1)
        self.assertIn("Reported numeric maximum: 9.8", sc.render_text(r))

    def test_24_metadata_changes_and_fixed_version_reference_sets(self) -> None:
        a = trivy(target([finding(severity="LOW", FixedVersion="2, 3")]))
        b = trivy(target([finding(severity="HIGH", FixedVersion="3, 2, 4")]))
        r = compare(a, b)
        row = r["details"][0]
        self.assertEqual(row["status"], "metadata_changed")
        self.assertIs(row["version_strings_changed"], False)
        self.assertIs(row["severity_labels_changed"], True)
        self.assertIs(row["fixed_references_changed"], True)
        self.assertEqual(row["candidate"]["fixed_reference_count"], 3)

    def test_25_unknown_ids_in_group_rejected_without_echo(self) -> None:
        a = osv(source([package([vuln()], groups=[{"ids": ["PRIVATE-UNKNOWN-ID"]}])]))
        with self.assertRaises(sc.ReportError):
            sc.parse_report(a)

    def test_26_duplicate_source_group_ids_rejected(self) -> None:
        a = osv(source([package([vuln()], groups=[{"ids": ["DEMO-1"]}, {"ids": ["DEMO-1"]}])]))
        with self.assertRaises(sc.ReportError):
            sc.parse_report(a)

    def test_27_mixed_scanner_reports_rejected(self) -> None:
        with self.assertRaises(sc.ReportError):
            compare(trivy(target([])), osv(source([])))
        with self.assertRaises(sc.ReportError):
            sc.parse_report({"SchemaVersion": 2, "Results": [], "results": []})

    def test_28_secret_metadata_never_rendered_even_in_private_mode(self) -> None:
        secret = "PRIVATE-CANARY"
        a = trivy(target([finding(Title=secret, Description=secret, PrimaryURL="https://example.invalid/" + secret,
                                  InstalledVersion="1.0", PkgPath="/var/" + secret)],
                         name="private/" + secret),
                  Metadata={"ImageConfig": {"Env": ["TOKEN=" + secret]}})
        for opt in (False, True):
            r = compare(a, a, opt)
            self.assertNotIn(secret, json.dumps(r))
            self.assertNotIn(secret, sc.render_text(r))
            self.assertNotIn("https://", json.dumps(r))

    def test_29_private_names_disclosed_opt_in_safe_tokens_only(self) -> None:
        names = ["https://user:PRIVATE@example.invalid/a", "C:/PRIVATE/path", "ghp_PRIVATE",
                 "github.com/example/pkg", "@scope/example", "bad\n::error::PRIVATE"]
        rows = [finding(f"DEMO-{i}", name) for i, name in enumerate(names)]
        a = trivy(target(rows))
        default = compare(a, a)
        self.assertNotIn("example/pkg", json.dumps(default))
        private = compare(a, a, True)
        text = json.dumps(private)
        self.assertIn("github.com/example/pkg", text)
        self.assertIn("@scope/example", text)
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn("::error::", text)
        self.assertIn("withheld", text)

    def test_30_default_stdin_and_input_preservation(self) -> None:
        file = EXAMPLES / "trivy-before.json"
        before = file.read_bytes()
        proc = run_cli([str(file), "-", "--json"], (EXAMPLES / "trivy-after.json").read_bytes())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(json.loads(proc.stdout)["status_counts"]["new"], 1)
        self.assertEqual(run_cli(["-", "-"], before).returncode, 2)

    def test_31_invalid_input_private_generic_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "PRIVATE-CANARY"
            for path in (str(missing), "https://PRIVATE-CANARY.invalid/a", str(missing.parent)):
                proc = run_cli([path, str(EXAMPLES / "trivy-before.json")])
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn(b"PRIVATE-CANARY", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertFalse(proc.stdout)

    def test_32_invalid_json_duplicate_key_depth_bounds(self) -> None:
        for data in (b'{"results":[],"results":[]}', b"\xff", b"[]", b"{" + b'"x":[' * 200,
                     b"{" + b'"x":' + b"[" * 200 + b"0" + b"]" * 200 + b"}",
                     b'{"results":[],"x":NaN}', b"[" + b"0," * sc.MAX_STRUCTURE + b"0]"):
            proc = run_cli(["-", str(EXAMPLES / "trivy-before.json")], data)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(b"Traceback", proc.stderr)
            self.assertFalse(proc.stdout)

    def test_33_size_limit_and_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big"
            with big.open("wb") as stream:
                stream.truncate(sc.MAX_BYTES + 1)
            with self.assertRaises(sc.ReportError):
                sc.read_report(str(big))
            if os.name == "posix":
                link = Path(tmp) / "link"
                link.symlink_to(EXAMPLES / "trivy-before.json")
                with self.assertRaises(sc.ReportError):
                    sc.read_report(str(link))

    def test_34_source_reference_caps_and_exact_counts(self) -> None:
        a = trivy(target([finding()] * 100))
        r = compare(a, a)
        row = r["details"][0]
        self.assertEqual(r["base"]["observed_records"], 100)
        self.assertEqual(r["base"]["observed_alias_groups"], 1)
        self.assertEqual(len(row["base"]["source_positions"]), sc.MAX_REFS)
        self.assertEqual(row["base"]["omitted_source_positions"], 100 - sc.MAX_REFS)

    def test_35_detail_cap_does_not_change_totals(self) -> None:
        n = sc.MAX_DETAIL_ROWS + 1
        a = trivy(target([finding(f"DEMO-{i}") for i in range(n)]))
        r = compare(a, a)
        self.assertEqual(r["status_counts"]["unchanged"], n)
        self.assertEqual(len(r["details"]), sc.MAX_DETAIL_ROWS)
        self.assertEqual(r["omitted_details"], 1)

    def test_36_max_record_limit(self) -> None:
        a = trivy(target([finding()] * (sc.MAX_RECORDS + 1)))
        with self.assertRaises(sc.ReportError):
            sc.parse_report(a)

    def test_37_explicit_osv_db_label_vs_numeric_score(self) -> None:
        a = osv(source([package([vuln(database_specific={"severity": "critical"})],
                                groups=[{"ids": ["DEMO-1"], "max_severity": Decimal("6.00")}])]))
        r = compare(a, a)
        self.assertEqual(r["base"]["severity_highest_reported_label"]["CRITICAL"], 1)
        self.assertEqual(r["base"]["highest_reported_score"], "6")

    def test_38_reported_null_or_unknown_fields_are_not_success(self) -> None:
        report = {"results": None}
        r = compare(report, report)
        self.assertEqual(r["base"]["issues"], {"no_supported_sources_reported": 1})
        self.assertIn("comparison inconclusive", sc.render_text(r))
        incomplete = osv(source([package([vuln()], version="1.0")]))
        incomplete["results"][0]["packages"][0]["package"].pop("ecosystem")
        self.assertEqual(compare(incomplete, incomplete)["base"]["observed_records"], 0)

    def test_39_no_causation_or_gate_status_code(self) -> None:
        proc = run_cli([str(EXAMPLES / "trivy-before.json"), str(EXAMPLES / "trivy-after.json")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"not a security or merge gate", proc.stdout)
        self.assertIn(b"absence is never proof of a fix", proc.stdout)
        self.assertIn(b"not risk", proc.stdout)

    def test_41_purl_explicit_version_disagreement_inconclusive(self) -> None:
        a = trivy(target([finding(version="1.0", PkgIdentifier={"PURL": "pkg:npm/sample@9.9"})]))
        b = trivy(target([finding(version="1.0", PkgIdentifier={"PURL": "pkg:npm/sample@1.0"})]))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["scope_unavailable"], 1)
        self.assertEqual(r["base"]["issues"], {"missing_finding_identity_or_version": 1})

    def test_42_purl_percent_encoded_version_identity(self) -> None:
        a = trivy(target([finding(version="1:2.0", PkgIdentifier={"PURL": "pkg:deb/sample@1%3A2.0"})]))
        b = trivy(target([finding(version="1:2.1", PkgIdentifier={"PURL": "pkg:deb/sample@1%3A2.1"})]))
        self.assertEqual(compare(a, b)["status_counts"]["version_changed"], 1)

    def test_43_osv_moderate_explicit_label_preserved(self) -> None:
        a = osv(source([package([vuln(database_specific={"severity": "MODERATE"})])]))
        r = compare(a, a)
        self.assertEqual(r["candidate"]["severity_highest_reported_label"]["MODERATE"], 1)
        self.assertEqual(r["candidate"]["severity_highest_reported_label"]["UNKNOWN"], 0)

    def test_44_alias_transitive_bridge_scoped_to_package(self) -> None:
        a = osv(source([package([vuln("DEMO-A", ("DEMO-X",)), vuln("DEMO-B", ("DEMO-Y",))])]))
        b = osv(source([package([vuln("DEMO-C", ("DEMO-X", "DEMO-Y"))])]))
        r = compare(a, b)
        self.assertEqual(r["base"]["observed_alias_groups"], 1)
        self.assertEqual(r["candidate"]["observed_alias_groups"], 1)
        self.assertEqual(r["status_counts"]["metadata_changed"], 1)
        self.assertEqual(r["base"]["observed_records"], 2)

    def test_45_aggregate_invariant_under_record_order_permutations(self) -> None:
        rng = random.Random(1201)
        a = [finding(f"DEMO-{i % 12}", name=f"pkg-{i % 4}", version=str(i % 3),
                     severity=("LOW" if i % 2 else "HIGH")) for i in range(60)]
        b = [finding(f"DEMO-{i % 14}", name=f"pkg-{i % 4}", version=str(i % 5),
                     severity=("HIGH" if i % 3 else "LOW")) for i in range(75)]
        reference = compare(trivy(target(a)), trivy(target(b)))
        for _ in range(25):
            rng.shuffle(a)
            rng.shuffle(b)
            report = compare(trivy(target(a)), trivy(target(b)))
            for field in ("base", "candidate", "status_counts", "matched_metadata_changes"):
                self.assertEqual(reference[field], report[field])

    def test_46_invalid_field_shapes_fail_or_report_incomplete_never_crash(self) -> None:
        rng = random.Random(228)
        odd: list[Any] = [True, None, 3, [], {}, "bad\x00identity"]
        for _ in range(120):
            row = finding()
            row[rng.choice(list(row))] = rng.choice(odd)
            value = trivy(target([row]))
            try:
                result = compare(value, value)
            except sc.ReportError:
                continue
            self.assertTrue(result["advisory_only"])

    @unittest.skipUnless(os.name == "posix", "closed pipe uses POSIX test harness")
    def test_40_broken_pipe(self) -> None:
        read, write = os.pipe()
        os.close(read)
        try:
            proc = subprocess.run(CLI + [str(EXAMPLES / "trivy-before.json"), str(EXAMPLES / "trivy-after.json"),
                                         "--json"], cwd=HERE, stdout=write, stderr=subprocess.PIPE, check=False, timeout=10)
        finally:
            os.close(write)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))


class TestRpmEpoch(unittest.TestCase):
    """Trivy reports installed epoch:version, while the PURL keeps the epoch in a qualifier."""

    def imported(self, installed: str, purl: str) -> bool:
        row = {"VulnerabilityID": "DEMO-1", "PkgName": "openssl-libs", "InstalledVersion": installed,
               "Severity": "HIGH", "PkgIdentifier": {"PURL": purl}}
        report = trivy(target([row], Class="os-pkgs", Type="centos"))
        result = compare(report, report)
        self.assertEqual(result["base"]["issues"], {} if result["status_counts"]["unchanged"] else
                         {"missing_finding_identity_or_version": 1})
        return result["status_counts"]["unchanged"] == 1

    def test_epoch_qualifier_agrees_with_installed_prefix(self) -> None:
        rpm = "pkg:rpm/centos/openssl-libs@1.0.2k-16.el7?arch=x86_64"
        for installed, purl in (("1:1.0.2k-16.el7", rpm + "&distro=centos-7&epoch=1"),
                                ("1:1.0.2k-16.el7", rpm + "&epoch=1&distro=centos-7"),
                                ("0:1.0.2k-16.el7", rpm), ("0:1.0.2k-16.el7", rpm + "&epoch=0"),
                                ("1.0.2k-16.el7", rpm), ("1.0.2k-16.el7", rpm + "&epoch=1")):
            with self.subTest(installed=installed, purl=purl):
                self.assertTrue(self.imported(installed, purl))

    def test_contradictory_or_unsupported_epoch_is_still_rejected(self) -> None:
        rpm = "pkg:rpm/centos/openssl-libs@1.0.2k-16.el7?arch=x86_64"
        for installed, purl in (("1:1.0.2k-16.el7", rpm), ("2:1.0.2k-16.el7", rpm + "&epoch=1"),
                                ("0:1.0.2k-16.el7", rpm + "&epoch=1"), ("1:1.0.2k-17.el7", rpm + "&epoch=1"),
                                ("1:1.0.2k-16.el7", rpm + "&epoch=1&epoch=2"),
                                ("1:1.0.2k-16.el7", rpm + "&xepoch=1"),
                                ("1:1:2", "pkg:rpm/centos/openssl-libs@1:2?epoch=1"),
                                ("0:1:2", "pkg:rpm/centos/openssl-libs@1%3A2"),
                                ("1:10.0p1", "pkg:deb/ubuntu/openssh-client@10.0p1?epoch=1"),
                                ("0:1.0", "pkg:npm/sample@1.0")):
            with self.subTest(installed=installed, purl=purl):
                self.assertFalse(self.imported(installed, purl))


if __name__ == "__main__":
    unittest.main()
