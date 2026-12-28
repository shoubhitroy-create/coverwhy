import unittest
from test_coverwhy_api import compare, doc, operation


class BodyEvidence(unittest.TestCase):
    def test_new_body_needs_content(self):
        base = doc({"/": {"post": operation()}})
        for body in ({}, {"content": {}}, {"content": None}, {"content": {"application/json": 1}}):
            new = doc({"/": {"post": dict(operation(), requestBody=body)}})
            result = compare(base, new)["finding_counts"]
            self.assertEqual(result["additive"], 0)
            self.assertEqual(result["inconclusive"], 1)

    def test_legitimate_optional_and_required_request_body_additions(self):
        from test_coverwhy_api import codes
        base = doc({"/": {"post": operation()}})
        # Schema is optional on a Media Type Object, so a declared content
        # type without a schema is not the same as a missing content map.
        for content in ({"application/json":{"schema":{"type":"string"}}},
                        {"text/plain":{}}, {"application/json; charset=utf-8":{}}, {"*/*":{}}):
            for required in (False, True):
                with self.subTest(content=content, required=required):
                    new = doc({"/":{"post":dict(operation(), requestBody={"required":required,"content":content})}})
                    self.assertEqual(codes(compare(base,new)),
                                     {("request_body_added","breaking_candidate" if required else "additive")})

    def test_new_body_component_reference_and_nested_missing_schema(self):
        from copy import deepcopy
        from test_coverwhy_api import codes
        base = doc({"/": {"post": operation()}})
        new = doc({"/":{"post":dict(operation(),requestBody={"$ref":"#/components/requestBodies/Body"})}},
                  components={"requestBodies":{"Body":{"content":{"application/json":{
                      "schema":{"type":"object","properties":{"item":{"$ref":"#/components/schemas/Item"}}}}}}},
                              "schemas":{"Item":{"type":"string"}}})
        self.assertEqual(codes(compare(base,new)),{("request_body_added","additive")})
        for update in ({"requestBodies":{}},{"schemas":{}},
                       {"schemas":{"Item":{"$ref":"https://private.example/schema"}}}):
            malformed=deepcopy(new)
            malformed["components"].update(update)
            result=compare(base,malformed)
            self.assertEqual(codes(result),{("request_body_unknown","inconclusive")})
            self.assertNotIn("private.example",str(result))

    def test_invalid_media_key_or_media_reference_not_additive(self):
        base=doc({"/":{"post":operation()}})
        for content in ({"":{}}, {"invalid":{}}, {"application/":{}}, {"application/json":None},
                        {"application/json":{"$ref":"#/components/schemas/Unknown"}}):
            with self.subTest(content=content):
                changed=doc({"/":{"post":dict(operation(),requestBody={"content":content})}})
                result=compare(base,changed)
                self.assertEqual(result["finding_counts"]["additive"],0)
                self.assertEqual(result["finding_counts"]["inconclusive"],1)

    def test_new_media_with_missing_schema_is_uncertain(self):
        from test_coverwhy_api import codes
        base=doc({"/":{"post":dict(operation(),requestBody={"content":{"application/json":{"schema":{"type":"string"}}}})}})
        changed=doc({"/":{"post":dict(operation(),requestBody={"content":{"application/json":{"schema":{"type":"string"}},
                    "application/xml":{"schema":{"$ref":"#/components/schemas/Missing"}}}})}})
        self.assertEqual(codes(compare(base,changed)),{("request_media_unknown","inconclusive")})
