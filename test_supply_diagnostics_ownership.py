from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, ownership

EXAMPLE = Path(__file__).resolve().parent / "examples/supply-diagnostics/ownership.json"


def fixture():
    return json.loads(EXAMPLE.read_text())


class OwnershipTests(unittest.TestCase):
    def test_ten_independent_questions(self):
        controls = {
            "multiple_distributions_claim_same_file": lambda d: d["distributions"][1][
                "files"
            ].clear(),
            "file_owner_digest_claims_disagree": lambda d: d["distributions"][1][
                "files"
            ][0].update(sha256="a" * 64),
            "declared_file_missing_from_complete_observation": lambda d: d[
                "distributions"
            ][0]["files"].pop(1),
            "observed_installed_byte_digest_differs": lambda d: d["observed_files"][
                1
            ].update(sha256="a" * 64),
            "observed_file_has_no_declared_owner": lambda d: d["observed_files"].pop(2),
            "import_provider_collision_in_same_root": lambda d: d["distributions"][1][
                "imports"
            ].clear(),
            "expected_import_provider_has_earlier_concrete_provider": lambda d: d[
                "expected_imports"
            ][0].update(provider="early"),
            "multiple_distributions_claim_same_script_name": lambda d: d[
                "distributions"
            ][1]["scripts"].clear(),
            "script_target_has_no_recorded_concrete_import": lambda d: d[
                "distributions"
            ][0]["scripts"][1].update(target="shadow"),
            "script_target_first_provider_differs_from_contract": lambda d: d[
                "distributions"
            ][0]["scripts"][0].update(expected_provider="early"),
        }
        old = ownership.analyze(fixture())["counts"]
        self.assertEqual(set(old), set(controls))
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertLess(ownership.analyze(d)["counts"].get(code, 0), old[code])

    def test_namespace_and_partial_scope(self):
        d = fixture()
        for dist in d["distributions"][:2]:
            dist["imports"][0]["kind"] = "namespace"
        for root in d["roots"]:
            root.update(files_complete=False, providers_complete=False)
        result = ownership.analyze(d)
        for code in (
            "declared_file_missing_from_complete_observation",
            "observed_file_has_no_declared_owner",
            "import_provider_collision_in_same_root",
            "expected_import_provider_has_earlier_concrete_provider",
            "script_target_has_no_recorded_concrete_import",
            "script_target_first_provider_differs_from_contract",
        ):
            self.assertNotIn(code, result["counts"])
        self.assertGreater(result["inconclusive_records"], 0)

    def test_bad_path_or_duplicate_observation(self):
        for mutate in (
            lambda d: d["distributions"][0]["files"][0].update(path="../outside"),
            lambda d: d["observed_files"].append(d["observed_files"][0]),
        ):
            d = fixture()
            mutate(d)
            with self.assertRaises(common.EvidenceError):
                ownership.analyze(d)

    def test_no_private_names_or_digests(self):
        text = json.dumps(ownership.analyze(fixture()))
        for token in ("shared/a.py", "changed.py", "missing-tool", "a" * 64):
            self.assertNotIn(token, text)
