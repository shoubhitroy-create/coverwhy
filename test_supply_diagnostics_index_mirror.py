from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, index_mirror

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/index-mirror.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class IndexMirrorTests(unittest.TestCase):
    def test_ten_distinct_mirror_questions(self):
        controls = {
            "file_inventory_asymmetric": lambda d: d["mirror"]["files"].__setitem__(
                2, d["primary"]["files"][2]
            ),
            "same_filename_recorded_sha256_differs": lambda d: d["mirror"]["files"][0][
                "hashes"
            ].update(sha256="a" * 64),
            "same_filename_requires_python_declaration_differs": lambda d: d["mirror"][
                "files"
            ][0].update({"requires-python": ">=3.9"}),
            "same_filename_recorded_size_differs": lambda d: d["mirror"]["files"][
                0
            ].update(size=100),
            "same_filename_provenance_pointer_presence_differs": lambda d: d["mirror"][
                "files"
            ][0].update(provenance="https://example.invalid/other"),
            "same_filename_yanked_state_differs": lambda d: d["mirror"]["files"][
                0
            ].update(yanked=False),
            "same_filename_sidecar_availability_differs": lambda d: d["mirror"][
                "files"
            ][1].update({"core-metadata": True}),
            "same_filename_sidecar_digest_differs": lambda d: d["mirror"]["files"][
                0
            ].update({"core-metadata": {"sha256": "a" * 64}}),
            "recorded_project_version_sets_differ": lambda d: d["mirror"].update(
                versions=d["primary"]["versions"]
            ),
            "recorded_project_status_markers_differ": lambda d: d["mirror"][
                "project-status"
            ].update(status="active"),
        }
        old = index_mirror.analyze(fixture())["counts"]
        self.assertEqual(set(old), set(controls))
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertNotIn(code, index_mirror.analyze(d)["counts"])

    def test_scope_and_missing_digests_or_sidecars(self):
        d = fixture()
        d["mirror_complete"] = False
        for code in (
            "file_inventory_asymmetric",
            "recorded_project_version_sets_differ",
        ):
            self.assertNotIn(code, index_mirror.analyze(d)["counts"])
        d = fixture()
        row = d["mirror"]["files"][0]
        row["hashes"] = {}
        row.pop("provenance")
        row["dist-info-metadata"] = False
        out = index_mirror.analyze(d)
        for code in (
            "same_filename_recorded_sha256_differs",
            "same_filename_provenance_pointer_presence_differs",
            "same_filename_sidecar_digest_differs",
        ):
            self.assertNotIn(code, out["counts"])
        self.assertIn("index_sidecar_alias_evidence_conflicts", out["counts"])

    def test_duplicate_unsupported_version_and_redaction(self):
        d = fixture()
        d["primary"]["files"].append(d["primary"]["files"][0])
        with self.assertRaises(common.EvidenceError):
            index_mirror.analyze(d)
        d = fixture()
        d["mirror"]["meta"]["api-version"] = "2.0"
        with self.assertRaises(common.EvidenceError):
            index_mirror.analyze(d)
        out = json.dumps(index_mirror.analyze(fixture()))
        self.assertNotIn("privatepkg", out)
        self.assertNotIn("example.invalid", out)
