import unittest
from test_coverwhy_api import compare, doc


class HeaderEvidence(unittest.TestCase):
    def test_changed_and_missing_target(self):
        def document(kind):
            headers = {"X-Limit": {"$ref": "#/components/headers/Limit"}}
            operation = {"responses": {"200": {"description": "ok", "headers": headers}}}
            entries = {"Limit": {"schema": {"type": kind}}} if kind else {}
            return doc({"/": {"get": operation}}, components={"headers": entries})

        base = document("integer")
        self.assertFalse(compare(base, base)["findings"])
        for kind in ("string", None):
            result = compare(base, document(kind))
            self.assertTrue(result["finding_counts"]["inconclusive"])
            self.assertNotIn("X-Limit", str(result))

    def test_reference_chains_and_unresolved_targets_are_bounded(self):
        from copy import deepcopy
        from test_coverwhy_api import codes
        headers = {"X-Private": {"$ref": "#/components/headers/A"}}
        base = doc({"/": {"get": {"responses": {"200": {"description": "ok", "headers": headers}}}}},
                   components={"headers": {"A": {"$ref": "#/components/headers/B"},
                                           "B": {"schema": {"type": "integer"}}}})
        self.assertFalse(compare(base, base)["findings"])
        changed = deepcopy(base)
        changed["components"]["headers"]["B"]["schema"]["type"] = "string"
        self.assertIn(("response_header_target_changed", "inconclusive"), codes(compare(base, changed)))
        for ref in ("#/components/headers/Missing", "#/components/headers/A",
                    "#/components/schemas/WrongKind", "https://private.example/header"):
            with self.subTest(ref=ref):
                broken = deepcopy(base)
                broken["components"]["headers"]["A"] = {"$ref": ref}
                result = compare(base, broken)
                self.assertIn(("response_header_unknown", "inconclusive"), codes(result))
                self.assertNotIn("private.example", str(result))

    def test_nested_schema_reference_changes_in_inline_and_content_headers(self):
        from copy import deepcopy
        from test_coverwhy_api import codes
        schema = {"type": "array", "items": {"$ref": "#/components/schemas/Item"}}
        for declaration in ({"schema": schema}, {"content": {"application/json": {"schema": schema}}}):
            with self.subTest(declaration=declaration):
                base = doc({"/": {"get": {"responses": {"200": {"description": "ok",
                            "headers": {"X-List": declaration}}}}}},
                           components={"schemas": {"Item": {"type": "object", "properties": {
                               "id": {"$ref": "#/components/schemas/ID"}}}, "ID": {"type": "integer"}}})
                self.assertFalse(compare(base, base)["findings"])
                changed = deepcopy(base)
                changed["components"]["schemas"]["ID"]["type"] = "string"
                self.assertIn(("response_header_target_changed", "inconclusive"), codes(compare(base, changed)))
                del changed["components"]["schemas"]["ID"]
                self.assertIn(("response_header_unknown", "inconclusive"), codes(compare(base, changed)))

    def test_unknown_headers_do_not_hide_response_body_break(self):
        from test_coverwhy_api import codes, obj, media
        headers = {"X-Broken": {"$ref": "#/components/headers/Missing"}}
        base = doc({"/": {"get": {"responses": {"200": {"description": "ok", "headers": headers,
                   "content": media(obj({"id": {"type":"integer"}}, ["id"]))}}}}})
        changed = doc({"/": {"get": {"responses": {"200": {"description": "ok", "headers": headers,
                      "content": media(obj({}))}}}}})
        found = codes(compare(base, changed))
        self.assertIn(("response_header_unknown", "inconclusive"), found)
        self.assertIn(("response_field_removed", "breaking_candidate"), found)

    def test_link_changes_do_not_mask_header_target_change(self):
        from copy import deepcopy
        from test_coverwhy_api import codes
        response = {"description":"ok","headers":{"X": {"$ref":"#/components/headers/H"}}}
        base = doc({"/":{"get":{"responses":{"200":response}}}},
                   components={"headers":{"H":{"schema":{"type":"integer"}}}})
        changed = deepcopy(base)
        changed["paths"]["/"]["get"]["responses"]["200"]["links"] = {"Other":{"operationId":"other"}}
        changed["components"]["headers"]["H"]["schema"]["type"]="string"
        result=codes(compare(base,changed))
        self.assertIn(("response_metadata_changed","inconclusive"),result)
        self.assertIn(("response_header_target_changed","inconclusive"),result)

    def test_ignored_content_type_and_malformed_header_maps(self):
        from test_coverwhy_api import codes
        def with_headers(headers):
            return doc({"/":{"get":{"responses":{"200":{"description":"ok","headers":headers}}}}})
        ignored=with_headers({"Content-Type":{"$ref":"#/components/headers/Missing"}})
        self.assertFalse(compare(ignored,ignored)["findings"])
        header={"schema":{"type":"string"}}
        for headers in ({"X":header,"x":header}, {"X":{"schema":{},"content":{}}},
                        {"X":{"required":1,"schema":{"type":"string"}}}, {"X":None}, None):
            with self.subTest(headers=headers):
                malformed=with_headers(headers)
                self.assertIn(("response_header_unknown","inconclusive"),codes(compare(malformed,malformed)))

    def test_nested_header_budget_is_conservative(self):
        from unittest.mock import patch
        nested = {"type":"object","properties": {"x":{"type":"object","properties":{"y":{"type":"string"}}}}}
        base=doc({"/":{"get":{"responses":{"200":{"description":"ok","headers":{"X":{"schema":nested}}}}}}})
        with patch("coverwhy_api.MAX_SCHEMA_VISITS", 2):
            result=compare(base,base)
        self.assertTrue(result["partial"])
        self.assertGreater(result["finding_counts"]["inconclusive"],0)
