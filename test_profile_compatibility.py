"""Public v0.8.0 tuple API compatibility, independent of new file metadata."""
import copy
import json
from pathlib import Path
import pickle
import unittest

import coverwhy

ROOT = Path(__file__).resolve().parent
NATIVE = ROOT / "tests" / "fixtures" / "cobertura-relative-scope"
FIELDS = ("files", "format", "unit", "excluded", "branch_data_present", "notes", "incomplete")


class ProfileCompatibility(unittest.TestCase):
    def test_authentic_seven_field_tuple_surface(self):
        for profile in (
            coverwhy.parse_profile("mode: set\npkg/main.go:1.1,2.1 2 1\n", "go"),
            coverwhy.parse_profile("TN:\nSF:a.js\nDA:1,1\nLF:1\nLH:1\nend_of_record\n", "lcov"),
            coverwhy.read_profile(NATIVE / "alpha.json"),
            coverwhy.read_profile(NATIVE / "alpha.xml"),
        ):
            with self.subTest(format=profile.format):
                # The old positional caller works exactly as before.
                files, fmt, unit, excluded, branches, notes, incomplete = profile
                self.assertEqual(len(profile), 7)
                self.assertEqual(profile._fields, FIELDS)
                self.assertEqual(profile._field_defaults,
                                 {"branch_data_present": False, "notes": (), "incomplete": ()})
                self.assertIsInstance(files, dict)
                previous_tuple = dict(files), fmt, unit, dict(excluded), branches, notes, incomplete
                self.assertEqual(profile, previous_tuple)
                self.assertEqual(profile, coverwhy.Profile(*previous_tuple))
                self.assertEqual(profile, coverwhy.Profile._make(previous_tuple))
                self.assertEqual(profile._asdict(), dict(zip(FIELDS, previous_tuple)))
                self.assertEqual(list(profile._asdict()), list(FIELDS))
                # Serializing the public mapping never leaks an eighth field
                # or private root under the ordinary source filename keys.
                self.assertEqual(json.loads(json.dumps(profile._asdict())),
                                 json.loads(json.dumps(dict(zip(FIELDS, previous_tuple)))))
                self.assertEqual(profile._replace(notes=("example",)),
                                 coverwhy.Profile(*previous_tuple)._replace(notes=("example",)))
                self.assertEqual(profile._replace(files=dict(files)), profile)
        # Historical minimum positional constructor and trailing defaults.
        self.assertEqual(coverwhy.Profile({}, "go", "statements", {}), ({}, "go", "statements", {}, False, (), ()))

    def test_native_relative_root_survives_standard_in_memory_reconstruction(self):
        alpha = coverwhy.read_profile(NATIVE / "alpha.xml")
        beta = coverwhy.read_profile(NATIVE / "beta.xml")
        for retained in (
            alpha, copy.copy(alpha), copy.deepcopy(alpha), pickle.loads(pickle.dumps(alpha)),
            coverwhy.Profile(*alpha), coverwhy.Profile(**alpha._asdict()),
            alpha._replace(), alpha._replace(files=alpha.files.copy()),
        ):
            with self.subTest(type=type(retained.files)):
                self.assertEqual(retained, alpha)
                result = coverwhy.compare(retained, beta)
                self.assertTrue(result["scope_changed"])
                self.assertEqual(set(result["incomplete"]), {"base", "head"})
                self.assertTrue(coverwhy.evaluate_thresholds(result, max_drop_pp=0))
                self.assertEqual(result["files"][0]["file"], "calcs.py")
        # Metadata is consulted before separator normalization, after deciding
        # what names survive the normal comparison/exclusion rules.
        result = coverwhy.compare(alpha, beta, normalize_separators=True)
        self.assertTrue(result["scope_changed"])
        self.assertIn("incomplete", result)

    def test_identical_relative_and_relocated_absolute_roots_remain_compatible(self):
        base, head = [(NATIVE / name).read_text(encoding="utf-8") for name in ("alpha.xml", "beta.xml")]
        scenarios = (
            (base, head.replace(">beta</source>", ">alpha</source>")),
            (base.replace(">alpha</source>", ">./alpha</source>"),
             head.replace(">beta</source>", ">alpha/</source>")),
            (base.replace(">alpha</source>", ">/ci/run1</source>"),
             head.replace(">beta</source>", ">/ci/run2</source>")),
        )
        for first, second in scenarios:
            profiles = [coverwhy.parse_profile(value, "cobertura") for value in (first, second)]
            self.assertTrue(all(len(p) == 7 for p in profiles))
            result = coverwhy.compare(*profiles)
            self.assertFalse(result["scope_changed"])
            self.assertNotIn("incomplete", result)
            self.assertEqual(coverwhy.evaluate_thresholds(result, max_drop_pp=0), [])


if __name__ == "__main__":
    unittest.main()
