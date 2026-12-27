import json
import unittest

from coverwhy_native_interop.openapi_auth import analyze

WIDER = "declared_auth_alternatives_widened_in_literal_presence_model"
NARROWER = "declared_auth_alternatives_narrowed_in_literal_presence_model"
CHANGED = "shared_security_scheme_definition_changed_comparability_unknown"
KEY, ANYONE = {"key": []}, {}


def document(description, security):
    scheme = {"type": "apiKey", "name": "X", "in": "header", "description": description}
    return json.dumps({"openapi": "3.0.3", "info": {"title": "t", "version": "1"},
                       "components": {"securitySchemes": {"key": scheme}},
                       "paths": {"/pay": {"post": {"security": security}}}}).encode()


def counts(old, new, description="edited"):
    return analyze(document("old", old), document(description, new), True)["counts"]


class AnonymousAlternative(unittest.TestCase):
    def test_scheme_edit_does_not_hide_anonymous_access(self):
        self.assertEqual(counts([KEY], [KEY, ANYONE]), {CHANGED: 1, WIDER: 1})
        self.assertEqual(counts([KEY, ANYONE], [KEY]), {CHANGED: 1, NARROWER: 1})

    def test_unresolved_scheme_does_not_hide_anonymous_access(self):
        self.assertEqual(counts([KEY], [{"missing": []}, ANYONE])[WIDER], 1)

    def test_other_comparisons_are_unchanged(self):
        self.assertEqual(counts([KEY], [KEY]), {CHANGED: 1})
        self.assertEqual(counts([KEY, ANYONE], [KEY, ANYONE]), {CHANGED: 1})
        self.assertEqual(counts([KEY], [KEY, ANYONE], "old"), {WIDER: 1})
        self.assertEqual(counts([KEY], [KEY], "old"), {})


if __name__ == "__main__":
    unittest.main()
