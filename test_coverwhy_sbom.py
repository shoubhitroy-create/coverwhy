"""Offline SBOM comparison contract: documented shapes, adversarial local inputs."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import coverwhy_sbom as sbom

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "examples" / "sbom-changes"
CLI = [sys.executable, "-m", "coverwhy_sbom"]


def component(name: str = "sample", version: str = "1.0", ref: str = "r1", purl: Any = True,
              **extra: Any) -> dict[str, Any]:
    out = {"name": name, "version": version, "type": "library", "bom-ref": ref}
    if purl is True:
        out["purl"] = f"pkg:npm/{name}@{version}"
    elif purl is not None:
        out["purl"] = purl
    out.update(extra)
    return out


def cdx(*components: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": list(components), **extra}


def spdx_package(name: str = "sample", version: str = "1.0", ref: str = "SPDXRef-One",
                 purl: Any = True, **extra: Any) -> dict[str, Any]:
    item = {"name": name, "versionInfo": version, "SPDXID": ref, **extra}
    if purl is not None:
        value = f"pkg:npm/{name}@{version}" if purl is True else purl
        item["externalRefs"] = [{"referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl",
                                 "referenceLocator": value}]
    return item


def spdx(*packages: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"spdxVersion": "SPDX-2.3", "SPDXID": "SPDXRef-DOCUMENT", "packages": list(packages), **extra}


def relationship(a: str, b: str, kind: str = "DEPENDS_ON") -> dict[str, str]:
    return {"spdxElementId": a, "relatedSpdxElement": b, "relationshipType": kind}


def dependency(ref: str, links: list[str]) -> dict[str, Any]:
    return {"ref": ref, "dependsOn": links}


def compare(a: Any, b: Any, policy: Any = None, show: bool = False) -> dict[str, Any]:
    return sbom.compare_sboms(sbom.parse_sbom(a), sbom.parse_sbom(b),
                              sbom.parse_policy(policy) if policy is not None else None, show)


def run(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(CLI + args, cwd=HERE, input=data, capture_output=True, check=False, timeout=25)


class TestSBOM(unittest.TestCase):
    def test_01_cyclonedx_actual_example(self) -> None:
        proc = run([str(EXAMPLES / "cyclonedx-before.json"), str(EXAMPLES / "cyclonedx-after.json"), "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        r = json.loads(proc.stdout)
        self.assertEqual(r["status_counts"], {"added_observation": 1, "removed_observation": 1, "same_version": 1,
                                              "updated_version": 1, "version_unknown": 0, "ambiguous_identity": 0,
                                              "unmatched_incomplete_inventory": 0, "unidentified_record": 0})
        self.assertEqual(r["base"]["component_records"], 3)
        self.assertEqual(r["base"]["subject_records"], 1)
        self.assertEqual(r["matched_exact_license_id_changes"], {"reported": 1})
        self.assertEqual(r["graph_changes"]["edges_only_in_base"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_candidate"], 1)
        self.assertEqual(r["component_scope_changes"]["changed_explicit_scope"], 1)
        self.assertNotIn(b"sample-lib", proc.stdout)
        self.assertNotIn(b"root-before", proc.stdout)

    def test_02_spdx_actual_example_and_license_roles(self) -> None:
        proc = run([str(EXAMPLES / "spdx-before.json"), str(EXAMPLES / "spdx-after.json"), "--json",
                    "--license-policy", str(EXAMPLES / "license-policy.json")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        r = json.loads(proc.stdout)
        self.assertEqual(r["status_counts"]["updated_version"], 1)
        self.assertEqual(r["matched_exact_license_id_changes"], {"concluded": 1})
        self.assertEqual(r["base"]["license_inventory"]["concluded"]["policy_advisory"]["listed_deny"], 1)
        self.assertEqual(r["candidate"]["license_inventory"]["declared"]["policy_advisory"]["inconclusive"], 2)
        self.assertEqual(r["graph_changes"]["edges_unchanged"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_base"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_candidate"], 1)
        self.assertNotIn(b"SPDXRef-RootBefore", proc.stdout)
        self.assertNotIn(b"example.invalid", proc.stdout)

    def test_03_cross_format_only_purl_pairs_and_distinct_roles(self) -> None:
        a = cdx(component(licenses=[{"license": {"id": "MIT"}}]))
        b = spdx(spdx_package(version="1.1", licenseDeclared="MIT", licenseConcluded="MIT"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["updated_version"], 1)
        self.assertFalse(r["same_format"])
        self.assertEqual(r["license_observation_changes"]["status"], "cross_format_roles_not_comparable")
        self.assertEqual(r["graph_changes"], {"cross_format_graph_not_compared": 1})
        self.assertEqual(r["details"][0]["license_fields"]["status"], "cross_format_roles_not_comparable")

    def test_04_local_refs_never_cross_document_join(self) -> None:
        a = cdx(component("one", purl=None))
        b = cdx(component("two", purl=None))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unidentified_record"], 2)
        self.assertEqual(r["status_counts"]["same_version"], 0)
        a = spdx(spdx_package("one", purl=None))
        b = spdx(spdx_package("two", purl=None))
        self.assertEqual(compare(a, b)["status_counts"]["unidentified_record"], 2)

    def test_05_duplicate_purl_identity_is_ambiguous_not_update(self) -> None:
        a = cdx(component(ref="a"), component(version="1.1", ref="b"))
        b = cdx(component(version="2.0"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["ambiguous_identity"], 1)
        self.assertEqual(r["status_counts"]["updated_version"], 0)
        self.assertEqual(r["details"][0]["base"]["record_count"], 2)

    def test_06_duplicate_bom_ref_invalidates_both_identities(self) -> None:
        a = cdx(component("one"), component("two"))
        b = cdx(component("one", ref="a"), component("two", ref="b"))
        r = compare(a, b)
        self.assertEqual(r["base"]["import_limitations"], {"duplicate_local_reference": 2})
        self.assertEqual(r["status_counts"]["unidentified_record"], 2)
        self.assertEqual(r["status_counts"]["unmatched_incomplete_inventory"], 2)
        self.assertEqual(r["status_counts"]["added_observation"], 0)

    def test_07_duplicate_spdx_id_collisions_with_document_or_files(self) -> None:
        a = spdx(spdx_package(ref="SPDXRef-DOCUMENT"),
                 spdx_package("other", ref="SPDXRef-File"), files=[{"SPDXID": "SPDXRef-File"}])
        r = compare(a, a)
        self.assertEqual(r["base"]["unidentified_component_records"], 2)
        self.assertEqual(r["base"]["import_limitations"]["duplicate_local_reference"], 2)

    def test_08_missing_spdx_id_does_not_pair_even_with_purl(self) -> None:
        package = spdx_package()
        del package["SPDXID"]
        r = compare(spdx(package), spdx(spdx_package()))
        self.assertEqual(r["base"]["import_limitations"]["missing_or_invalid_spdx_id"], 1)
        self.assertEqual(r["status_counts"]["unmatched_incomplete_inventory"], 1)

    def test_09_missing_cdx_bom_ref_inventory_pair_graph_unknown(self) -> None:
        item = component()
        del item["bom-ref"]
        r = compare(cdx(item), cdx(item))
        self.assertEqual(r["status_counts"]["same_version"], 1)
        self.assertEqual(r["graph_changes"], {"outgoing_evidence_unavailable": 1})

    def test_10_one_missing_purl_suppresses_false_added_removed(self) -> None:
        a = cdx(component("unidentified", purl=None), component("shared", ref="shared"))
        b = cdx(component("different", ref="new"), component("shared", ref="shared"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["same_version"], 1)
        self.assertEqual(r["status_counts"]["unmatched_incomplete_inventory"], 1)
        self.assertEqual(r["status_counts"]["added_observation"], 0)

    def test_11_empty_document_vs_explicit_empty_inventory(self) -> None:
        a = cdx(component())
        b = {"bomFormat": "CycloneDX", "specVersion": "1.6"}
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["unmatched_incomplete_inventory"], 1)
        explicit = compare(a, cdx())
        self.assertEqual(explicit["status_counts"]["removed_observation"], 1)
        self.assertIn("not proof", sbom.render_text(explicit))

    def test_12_multiple_external_purls_ambiguous_even_if_identical(self) -> None:
        item = spdx_package()
        item["externalRefs"].append(item["externalRefs"][0])
        r = compare(spdx(item), spdx(spdx_package()))
        self.assertEqual(r["base"]["import_limitations"], {"ambiguous_purl_references": 1})
        self.assertEqual(r["status_counts"]["unidentified_record"], 1)

    def test_13_wrong_purl_category_never_joins(self) -> None:
        item = spdx_package()
        item["externalRefs"][0]["referenceCategory"] = "SECURITY"
        r = compare(spdx(item), spdx(spdx_package()))
        self.assertEqual(r["base"]["import_limitations"], {"invalid_purl_reference_category": 1})

    def test_14_version_from_purl_and_missing_version_unknown(self) -> None:
        a = component()
        del a["version"]
        r = compare(cdx(a), cdx(component(version="2.0")))
        self.assertEqual(r["status_counts"]["updated_version"], 1)
        unknown = component(purl="pkg:npm/sample")
        del unknown["version"]
        r = compare(cdx(unknown), cdx(component()))
        self.assertEqual(r["status_counts"]["version_unknown"], 1)

    def test_15_purl_version_contradiction_withholds_identity(self) -> None:
        a = cdx(component(purl="pkg:npm/sample@2.0"))
        b = cdx(component())
        r = compare(a, b)
        self.assertEqual(r["base"]["import_limitations"], {"unsupported_or_contradictory_purl": 1})
        self.assertEqual(r["status_counts"]["unmatched_incomplete_inventory"], 1)

    def test_16_canonical_purl_qualifiers_and_subpath_never_removed(self) -> None:
        a = cdx(component(purl="pkg:npm/sample@1.0?arch=x&feature=a#lib/file"))
        b = cdx(component(purl="pkg:npm/sample@1.0?arch=y&feature=a#lib/file"))
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["added_observation"], 1)
        self.assertEqual(r["status_counts"]["removed_observation"], 1)
        c = cdx(component(purl="pkg:npm/sample@1.0?arch=x&feature=a#lib/other"))
        self.assertEqual(compare(a, c)["status_counts"]["added_observation"], 1)

    def test_17_version_free_purl_same_qualifiers_pair(self) -> None:
        a = cdx(component(purl="pkg:npm/sample@1.0?arch=x"))
        b = spdx(spdx_package(version="1.1", purl="pkg:npm/sample@1.1?arch=x"))
        self.assertEqual(compare(a, b)["status_counts"]["updated_version"], 1)

    def test_18_malformed_or_noncanonical_purls_inconclusive(self) -> None:
        for bad in ("https://example.invalid/pkg", "pkg://npm/sample@1.0", "pkg:NPM/sample@1.0",
                    "pkg:npm/sample@1.0?z=b&a=a", "pkg:npm/sample@1.0?a=b&a=c",
                    "pkg:npm/s%61mple@1.0", "pkg:npm/sample@1.0#a/../b", "pkg:npm/sample@1.0?arch=",
                    "pkg:npm/sample@1.0?ARCH=x", "pkg:npm/%40scope/sample@1.0#",
                    "pkg:npm/%00@1.0", "pkg:npm/sample@1.0?path=x%2f"):
            with self.subTest(bad=bad), self.assertRaises(sbom.IdentityError):
                sbom.parse_purl(bad)

    def test_19_encoded_scope_and_version_supported_exactly(self) -> None:
        p = sbom.parse_purl("pkg:npm/%40scope/library@1.0.0%2Bbuild", "1.0.0+build")
        self.assertEqual(p.coordinate, "@scope/library")
        self.assertEqual(p.identity, "pkg:npm/%40scope/library")
        self.assertEqual(p.version, "1.0.0+build")

    def test_20_pypi_separator_normalization_not_guessed(self) -> None:
        self.assertEqual(sbom.parse_purl("pkg:pypi/sample-lib@1.0").coordinate, "sample-lib")
        with self.assertRaises(sbom.IdentityError):
            sbom.parse_purl("pkg:pypi/Sample_lib@1.0")

    def test_21_exact_license_id_policy_and_names_not_ids(self) -> None:
        a = cdx(component(licenses=[{"license": {"name": "MIT"}}]))
        b = cdx(component(licenses=[{"license": {"id": "MIT"}}]))
        r = compare(a, b, {"allow": ["MIT"], "deny": []})
        self.assertEqual(r["base"]["license_inventory"]["reported"]["policy_advisory"], {"inconclusive": 1})
        self.assertEqual(r["candidate"]["license_inventory"]["reported"]["policy_advisory"], {"listed_allow": 1})

    def test_22_compound_multiple_deprecated_custom_policy_inconclusive(self) -> None:
        choices = [
            {"expression": "MIT OR Apache-2.0"},
            {"license": {"id": "GPL-2.0"}},
            {"license": {"id": "LicenseRef-Custom"}},
            {"license": {"id": "NOASSERTION"}},
        ]
        rows = [component(f"x{i}", ref=f"id{i}", licenses=[choice]) for i, choice in enumerate(choices)]
        rows.append(component("multi", ref="multi", licenses=[{"license": {"id": "MIT"}}, {"license": {"id": "BSD-3-Clause"}}]))
        r = compare(cdx(*rows), cdx(*rows), {"allow": ["MIT"], "deny": ["BSD-3-Clause"]})
        self.assertEqual(r["candidate"]["license_inventory"]["reported"]["policy_advisory"], {"inconclusive": 5})

    def test_23_policy_strict_known_active_id_fields(self) -> None:
        for value in ({"allow": ["mit"], "deny": []}, {"allow": ["MIT OR Apache-2.0"], "deny": []},
                      {"allow": ["GPL-2.0"], "deny": []}, {"allow": ["LicenseRef-X"], "deny": []},
                      {"allow": ["MIT"], "deny": ["MIT"]}, {"allow": ["MIT", "MIT"], "deny": []},
                      {"allow": [1], "deny": []}, {"allow": [], "deny": [], "risk": 1}):
            with self.assertRaises(sbom.SBOMError):
                sbom.parse_policy(value)

    def test_24_spdx_declared_concluded_separate_exact_evidence(self) -> None:
        a = spdx(spdx_package(licenseDeclared="MIT", licenseConcluded="NOASSERTION"))
        b = spdx(spdx_package(licenseDeclared="Apache-2.0", licenseConcluded="BSD-3-Clause"))
        r = compare(a, b, {"allow": ["MIT"], "deny": ["BSD-3-Clause"]}, True)
        roles = r["details"][0]["license_fields"]["roles"]
        self.assertTrue(roles["declared"]["exact_id_changed"])
        self.assertIsNone(roles["concluded"]["exact_id_changed"])
        self.assertTrue(roles["concluded"]["recorded_metadata_changed"])
        self.assertEqual(r["candidate"]["license_inventory"]["concluded"]["policy_advisory"], {"listed_deny": 1})

    def test_25_default_licenses_no_arbitrary_spdx_expression_text(self) -> None:
        private = "SECRET-CANARY"
        a = spdx(spdx_package(licenseDeclared=f"MIT AND LicenseRef-{private}", licenseConcluded="MIT"))
        for show in (False, True):
            r = compare(a, a, show=show)
            self.assertNotIn(private, json.dumps(r))
            self.assertNotIn(private, sbom.render_text(r))
            self.assertEqual(r["base"]["license_inventory"]["declared"]["states"], {"compound_or_expression": 1})
        self.assertNotIn('"MIT"', json.dumps(compare(a, a)))
        self.assertIn('"MIT"', json.dumps(compare(a, a, show=True)))

    def test_26_cdx_graph_explicit_empty_vs_missing(self) -> None:
        rows = [component("src", ref="a"), component("dest", ref="b")]
        a = cdx(*rows, dependencies=[dependency("a", ["b"]), dependency("b", [])])
        b = cdx(*rows, dependencies=[dependency("a", []), dependency("b", [])])
        self.assertEqual(compare(a, b)["graph_changes"]["edges_only_in_base"], 1)
        c = cdx(*rows, dependencies=[dependency("b", [])])
        r = compare(a, c)
        self.assertEqual(r["graph_changes"]["outgoing_evidence_unavailable"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_base"], 0)

    def test_27_cdx_unresolved_edge_or_duplicate_source_inconclusive(self) -> None:
        rows = [component("src", ref="a"), component("dest", ref="b")]
        a = cdx(*rows, dependencies=[dependency("a", ["missing"])])
        b = cdx(*rows, dependencies=[dependency("a", ["b"])])
        self.assertEqual(compare(a, b)["graph_changes"]["outgoing_evidence_unavailable"], 2)
        c = cdx(*rows, dependencies=[dependency("a", ["b"]), dependency("a", [])])
        self.assertEqual(compare(c, b)["base"]["import_limitations"]["duplicate_dependency_source"], 1)

    def test_28_graph_version_only_change_not_edge_change(self) -> None:
        a = cdx(component("src", ref="a"), component("dest", ref="b"),
                dependencies=[dependency("a", ["b"])])
        b = cdx(component("src", ref="root"), component("dest", version="2.0", ref="dep"),
                dependencies=[dependency("root", ["dep"])])
        r = compare(a, b)
        self.assertEqual(r["status_counts"]["updated_version"], 1)
        self.assertEqual(r["graph_changes"]["edges_unchanged"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_base"], 0)

    def test_29_spdx_inverted_and_typed_dependency_edges(self) -> None:
        a, b = spdx_package("src", ref="SPDXRef-A"), spdx_package("dest", ref="SPDXRef-B")
        first = spdx(a, b, relationships=[relationship("SPDXRef-A", "SPDXRef-B")])
        same = spdx(a, b, relationships=[relationship("SPDXRef-B", "SPDXRef-A", "DEPENDENCY_OF")])
        typed = spdx(a, b, relationships=[relationship("SPDXRef-B", "SPDXRef-A", "DEV_DEPENDENCY_OF")])
        self.assertEqual(compare(first, same)["graph_changes"]["edges_unchanged"], 1)
        r = compare(first, typed)
        self.assertEqual(r["graph_changes"]["edges_only_in_base"], 1)
        self.assertEqual(r["graph_changes"]["edges_only_in_candidate"], 1)

    def test_30_spdx_missing_relationships_are_unknown(self) -> None:
        a, b = spdx_package("src", ref="SPDXRef-A"), spdx_package("dest", ref="SPDXRef-B")
        first = spdx(a, b, relationships=[relationship("SPDXRef-A", "SPDXRef-B")])
        second = spdx(a, b, relationships=[])
        r = compare(first, second)
        self.assertEqual(r["graph_changes"], {"outgoing_evidence_unavailable": 2})

    def test_31_spdx_unknown_edge_targets_no_network_no_graph_claim(self) -> None:
        a = spdx(spdx_package("src", ref="SPDXRef-A"),
                 relationships=[relationship("SPDXRef-A", "DocumentRef-Other:SPDXRef-B")])
        r = compare(a, a)
        self.assertEqual(r["base"]["import_limitations"]["unresolved_dependency_target"], 1)
        self.assertEqual(r["graph_changes"], {"outgoing_evidence_unavailable": 1})

    def test_32_composition_nested_components_not_edges(self) -> None:
        a = cdx(component("root", ref="r", components=[component("nested", ref="n")]))
        r = compare(a, a)
        self.assertEqual(r["base"]["component_records"], 2)
        self.assertEqual(r["graph_changes"], {"outgoing_evidence_unavailable": 2})
        self.assertEqual(r["base"]["recorded_dependency_edges"], 0)

    def test_33_explicit_cdx_scope_changes_only(self) -> None:
        a = cdx(component(scope="required"), component("second", ref="s"))
        b = cdx(component(scope="optional"), component("second", ref="s", scope="required"))
        r = compare(a, b)
        self.assertEqual(r["component_scope_changes"], {"changed_explicit_scope": 1, "explicit_scope_unavailable": 1})
        self.assertIn("Explicit scope: required -> optional", sbom.render_text(r))

    def test_34_duplicate_destination_identity_makes_graph_unknown(self) -> None:
        a = cdx(component("root", ref="r"), component("dep", ref="d"),
                dependencies=[dependency("r", ["d"])])
        b = cdx(component("root", ref="r"), component("dep", ref="d"), component("dep", version="2.0", ref="d2"),
                dependencies=[dependency("r", [])])
        r = compare(a, b)
        self.assertEqual(r["graph_changes"], {"outgoing_evidence_unavailable": 1})

    def test_35_size_arbitrary_properties_ignored(self) -> None:
        a = cdx(component(size=100, properties=[{"name": "size", "value": "100"}]))
        b = cdx(component(size=200, properties=[{"name": "size", "value": "200"}]))
        r = compare(a, b)
        self.assertEqual(r["size_evidence"], "unavailable_no_compatible_standard_byte_size_field")
        self.assertEqual(r["status_counts"]["same_version"], 1)

    def test_36_privacy_secure_private_optin_and_safe_slots(self) -> None:
        secret = "PRIVATE-CANARY"
        a = cdx(component(ref=secret, purl="pkg:npm/sample@1.0?repository_url=https%3A%2F%2F" + secret,
                          properties=[{"name": secret, "value": secret}],
                          licenses=[{"license": {"name": secret, "url": "https://example.invalid/" + secret}}]),
                serialNumber=secret)
        for show in (False, True):
            r = compare(a, a, show=show)
            self.assertNotIn(secret, json.dumps(r))
            self.assertNotIn(secret, sbom.render_text(r))
            self.assertNotIn("repository_url", json.dumps(r))
        self.assertIn("sample", json.dumps(compare(a, a, show=True)))
        self.assertNotIn("sample", json.dumps(compare(a, a)))

    def test_37_identifiers_with_suspicious_tokens_withheld(self) -> None:
        a = cdx(component(name="github_pat_private", purl="pkg:generic/github_pat_private@1.0"))
        r = compare(a, a, show=True)
        self.assertNotIn("github_pat", json.dumps(r))
        self.assertIn("[withheld]", json.dumps(r))

    def test_38_input_file_preserved_and_stdin(self) -> None:
        file = EXAMPLES / "cyclonedx-before.json"
        content = file.read_bytes()
        proc = run([str(file), "-", "--json"], (EXAMPLES / "cyclonedx-after.json").read_bytes())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(file.read_bytes(), content)
        self.assertEqual(json.loads(proc.stdout)["status_counts"]["updated_version"], 1)
        self.assertEqual(run(["-", "-"], content).returncode, 2)

    def test_39_bad_json_and_local_file_errors_do_not_echo(self) -> None:
        target_file = str(EXAMPLES / "cyclonedx-before.json")
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "SECRET-CANARY")
            for path in (missing, "https://SECRET-CANARY.invalid/input", tmp):
                proc = run([path, target_file])
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn(b"SECRET-CANARY", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)
        for raw in (b"\xff", b'{"bomFormat":"CycloneDX","bomFormat":"SECRET-CANARY"}',
                    b"[" * 150 + b"0" + b"]" * 150, b'{"x":NaN}', b"[" + b"0," * sbom.MAX_STRUCTURE + b"0]"):
            proc = run(["-", target_file], raw)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(proc.stdout)
            self.assertNotIn(b"SECRET-CANARY", proc.stderr)
            self.assertNotIn(b"Traceback", proc.stderr)

    def test_40_size_and_symlink_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.json"
            with big.open("wb") as stream:
                stream.truncate(sbom.MAX_BYTES + 1)
            with self.assertRaises(sbom.SBOMError):
                sbom.read_sbom(str(big))
            if os.name == "posix":
                link = Path(tmp) / "link"
                link.symlink_to(EXAMPLES / "cyclonedx-before.json")
                with self.assertRaises(sbom.SBOMError):
                    sbom.read_sbom(str(link))

    def test_41_bounded_detail_does_not_change_aggregate_counts(self) -> None:
        n = sbom.MAX_DETAILS + 1
        a = cdx(*(component(f"sample{i}", ref=f"ref{i}") for i in range(n)))
        r = compare(a, a)
        self.assertEqual(r["status_counts"]["same_version"], n)
        self.assertEqual(len(r["details"]), sbom.MAX_DETAILS)
        self.assertEqual(r["omitted_details"], 1)

    def test_42_unsupported_versions_and_ambiguous_format(self) -> None:
        for obj in ({"bomFormat": "CycloneDX", "specVersion": "3.0"}, {"spdxVersion": "SPDX-3.0"},
                    {"bomFormat": "CycloneDX", "specVersion": "1.6", "spdxVersion": "SPDX-2.3"}):
            with self.assertRaises(sbom.SBOMError):
                sbom.parse_sbom(obj)

    def test_43_record_order_invariant_aggregate_counts(self) -> None:
        rng = random.Random(781)
        a = [component(f"pkg{i}", ref=f"ref{i}", licenses=[{"license": {"id": "MIT"}}]) for i in range(40)]
        b = [component(f"pkg{i}", version="2.0" if i % 2 else "1.0", ref=f"id{i}") for i in range(10, 50)]
        reference = compare(cdx(*a), cdx(*b))
        for _ in range(20):
            rng.shuffle(a)
            rng.shuffle(b)
            r = compare(cdx(*a), cdx(*b))
            for field in ("base", "candidate", "status_counts", "matched_exact_license_id_changes"):
                self.assertEqual(r[field], reference[field])

    def test_44_malformed_fields_fail_or_inconclusive(self) -> None:
        rng = random.Random(167)
        odd: list[Any] = [None, True, 3, [], {}, "bad\x00string"]
        for _ in range(120):
            row = component(scope="optional", licenses=[{"license": {"id": "MIT"}}])
            row[rng.choice(list(row))] = rng.choice(odd)
            try:
                result = compare(cdx(row), cdx(row))
            except sbom.SBOMError:
                continue
            self.assertTrue(result["advisory_only"])

    def test_45_policy_advisory_never_gate_exit(self) -> None:
        proc = run([str(EXAMPLES / "cyclonedx-before.json"), str(EXAMPLES / "cyclonedx-after.json"),
                    "--license-policy", str(EXAMPLES / "license-policy.json")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"listed_deny", proc.stdout)
        self.assertIn(b"not legal interpretation", proc.stdout)

    def test_47_ecosystem_disappearance_and_exact_deny_advisory(self) -> None:
        proc = run([str(EXAMPLES / "ecosystem-before.json"), str(EXAMPLES / "ecosystem-after.json"),
                    "--license-policy", str(EXAMPLES / "ecosystem-policy.json"), "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        r = json.loads(proc.stdout)
        eco = r["ecosystem_observation_changes"]
        self.assertEqual(eco["base_record_counts"], {"npm": 1, "pypi": 1})
        self.assertEqual(eco["candidate_record_counts"], {"pypi": 2})
        self.assertEqual(eco["types_observed_only_in_base"], ["npm"])
        self.assertIn("not proof", eco["interpretation"])
        self.assertEqual(r["candidate"]["license_inventory"]["reported"]["policy_advisory"],
                         {"listed_allow": 1, "listed_deny": 1})
        text = sbom.render_text(r)
        self.assertIn("Recorded PURL types only in base: npm", text)
        self.assertIn("generator scope or extraction differences", text)
        self.assertIn("not proof", text)

    def test_48_known_to_noassertion_is_evidence_loss_not_confirmed_license_change(self) -> None:
        a = spdx(spdx_package(licenseDeclared="MIT", licenseConcluded="MIT"))
        b = spdx(spdx_package(licenseDeclared="MIT", licenseConcluded="NOASSERTION"))
        r = compare(a, b, {"allow": ["MIT"], "deny": []})
        concluded = r["details"][0]["license_fields"]["roles"]["concluded"]
        self.assertEqual(concluded["evidence_transition"], "exact_to_unknown")
        self.assertIsNone(concluded["exact_id_changed"])
        self.assertEqual(r["matched_exact_license_id_changes"], {})
        self.assertEqual(r["matched_license_evidence_transitions"]["concluded"], {"exact_to_unknown": 1})
        self.assertEqual(r["candidate"]["license_inventory"]["concluded"]["policy_advisory"], {"inconclusive": 1})
        self.assertIn("not proof that the actual license changed", sbom.render_text(r))

    def test_49_unknown_purl_type_default_report_uses_safe_bucket(self) -> None:
        a = cdx(component(purl="pkg:secret-canary/sample@1.0"))
        r = compare(a, a)
        self.assertEqual(r["base"]["purl_type_observations"], {"other": 1})
        self.assertNotIn("secret-canary", json.dumps(r))

    @unittest.skipUnless(os.name == "posix", "POSIX pipe test")
    def test_46_broken_pipe(self) -> None:
        r, w = os.pipe()
        os.close(r)
        try:
            proc = subprocess.run(CLI + [str(EXAMPLES / "cyclonedx-before.json"),
                                         str(EXAMPLES / "cyclonedx-after.json"), "--json"],
                                  cwd=HERE, stdout=w, stderr=subprocess.PIPE, check=False, timeout=10)
        finally:
            os.close(w)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
