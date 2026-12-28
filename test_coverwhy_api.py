"""Offline API contract comparison tests with generated, versioned fixtures."""
from __future__ import annotations

import copy
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_api as api


def obj(fields=None, required=(), *, closed=False):
    return {"type": "object", "properties": dict(fields or {}), "required": list(required),
            "additionalProperties": not closed}


def media(schema):
    return {"application/json": {"schema": schema}}


def response(schema=None):
    return {"description": "success", **({"content": media(schema)} if schema is not None else {})}


def operation(*, body=None, out=None, params=(), statuses=None, body_required=False):
    result = {"parameters": list(params), "responses": statuses or {"200": response(out)}}
    if body is not None:
        result["requestBody"] = {"required": body_required, "content": media(body)}
    return result


def doc(paths=None, *, version="3.1.0", components=None, **values):
    return {"openapi": version, "info": {"title": "fixture", "version": "1"},
            "paths": paths if paths is not None else {}, "components": components or {}, **values}


def param(name, *, required=False, where="query", schema=None):
    return dict(name=name, **{"in": where}, required=required, schema=schema or {"type": "string"})


def compare(a, b, *, show=False):
    return api.compare_documents(api.parse_document(json.dumps(a).encode()),
                                 api.parse_document(json.dumps(b).encode()), show_identifiers=show)


def codes(result):
    return {(r["code"], r["status"]) for r in result["findings"]}


class ApiTest(unittest.TestCase):
    def test_paths_methods_servers_and_template_changes(self):
        a = doc({"/gone": {"get": operation()}, "/keep": {"get": operation(), "delete": operation()},
                 "/private/{id}": {"get": operation()}}, servers=[{"url": "https://old.private.example"}])
        b = doc({"/new": {"get": operation()}, "/keep": {"get": operation(), "patch": operation()},
                 "/private/{key}": {"get": operation()}}, servers=[{"url": "https://new.private.example"}])
        result = compare(a, b)
        self.assertEqual(codes(result), {
            ("path_removed", "breaking_candidate"), ("path_added", "additive"),
            ("operation_removed", "breaking_candidate"), ("operation_added", "additive"),
            ("servers_scope_changed", "inconclusive"), ("path_template_changed", "inconclusive"),
        })
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("/gone", json.dumps(result))
        shown = json.dumps(compare(a, b, show=True))
        self.assertIn("/gone", shown)
        self.assertNotIn("https://old.private.example", shown)

    def test_operations_are_compared_across_a_placeholder_rename(self):
        def item(names, *, methods=("get", "delete"), **kwargs):
            path = [param(n, required=True, where="path", schema={"type": t}) for n, t in names]
            return {"parameters": path, **{m: operation(**kwargs) for m in methods}}
        old = {"/o/{org}/u/{id}": item([("org", "string"), ("id", "integer")])}
        renamed = ("path_template_changed", "inconclusive")
        fallback = codes(compare(doc(old), doc(old)))
        same = {"/o/{id}/u/{user}": item([("id", "string"), ("user", "integer")])}
        self.assertEqual(codes(compare(doc(old), doc(same))), {renamed} | fallback)
        less = {"/o/{id}/u/{user}": item([("id", "string"), ("user", "integer")], methods=("get", "patch"))}
        result = compare(doc(old), doc(less), show=True)
        self.assertEqual(codes(result), {renamed, ("operation_removed", "breaking_candidate"),
                                         ("operation_added", "additive")} | fallback)
        removed = next(r for r in result["findings"] if r["code"] == "operation_removed")
        self.assertEqual(removed["identifiers"]["path"], "/o/{org}/u/{id}")
        # Same names in swapped positions carry swapped types: a real change at both positions.
        swapped = {"/o/{id}/u/{org}": item([("org", "string"), ("id", "integer")])}
        self.assertGreater(compare(doc(old), doc(swapped))["finding_counts"]["breaking_candidate"], 0)
        required = {"/o/{id}/u/{user}": item([("id", "string"), ("user", "integer")], params=[param("q", required=True)])}
        self.assertIn(("request_parameter_added", "breaking_candidate"), codes(compare(doc(old), doc(required))))
        # A repeated placeholder has no position to follow; keep only the inconclusive rename.
        self.assertEqual(codes(compare(doc({"/a/{x}/{x}": {"get": operation()}}), doc({"/a/{y}/{z}": {}}))), {renamed})

    def test_ambiguous_template_rename_does_not_pair_arbitrary_operations(self):
        old = doc({"/a/{x}": {"get": operation()}, "/a/{y}": {"delete": operation()}})
        new = doc({"/a/{z}": {"get": operation()}})
        with self.assertRaisesRegex(api.ApiError, "ambiguous equivalent templated paths"):
            compare(old, new)

    def test_template_rename_cannot_silently_collapse_parameter_identity(self):
        old = doc({"/a/{x}": {"get": operation(params=[
            param("x", required=True, where="path"),
            param("z", required=True, where="path")])}})
        new = doc({"/a/{z}": {"get": operation(params=[param("z", required=True, where="path")])}})
        self.assertIn(("parameters_unknown", "inconclusive"), codes(compare(old, new)))

    def test_path_operation_override_and_removed_query(self):
        old = doc({"/a": {"parameters": [param("override"), param("gone")],
                          "get": operation(params=[param("override", required=True)])}})
        new = doc({"/a": {"parameters": [param("override", required=True), param("new", required=True)],
                          "get": operation(params=[param("override", required=True)])}})
        result = compare(old, new)
        self.assertEqual(codes(result), {("request_parameter_added", "breaking_candidate"),
                                         ("request_parameter_removed", "inconclusive")})

    def test_request_required_body_type_enum_and_properties(self):
        before = obj({"name": {"type": "string"}, "number": {"type": "number"},
                      "choice": {"type": "string", "enum": ["a", "b"]}}, closed=True)
        after = obj({"name": {"type": "string"}, "number": {"type": "integer"},
                     "choice": {"type": "string", "enum": ["a"]}, "count": {"type": "integer"}},
                    ["name", "count"], closed=True)
        result = compare(doc({"/a": {"post": operation(body=before)}}),
                         doc({"/a": {"post": operation(body=after, body_required=True)}}))
        self.assertEqual(codes(result), {
            ("request_required_field_added", "breaking_candidate"),
            ("request_body_required_changed", "breaking_candidate"),
            ("request_field_required_changed", "breaking_candidate"),
            ("request_types_changed", "breaking_candidate"),
            ("request_enum_changed", "breaking_candidate"),
        })

    def test_response_direction_enum_type_and_required_guarantees(self):
        a = obj({"id": {"type": "integer"}, "code": {"type": "string", "enum": ["a"]},
                 "gone": {"type": "string"}, "existing": {"type": "string"}}, ["id", "existing"])
        b = obj({"id": {"type": "number"}, "code": {"type": "string", "enum": ["a", "b"]},
                 "existing": {"type": "string"}, "new": {"type": "string"}}, ["id", "new"])
        result = compare(doc({"/a": {"get": operation(out=a)}}), doc({"/a": {"get": operation(out=b)}}))
        self.assertEqual(codes(result), {
            ("response_types_changed", "breaking_candidate"), ("response_enum_changed", "breaking_candidate"),
            ("response_field_removed", "breaking_candidate"), ("response_field_required_changed", "breaking_candidate"),
            ("response_required_field_added", "additive"),
        })

    def test_response_closed_schema_added_field_risk_input_open_optional_unknown(self):
        a = operation(body=obj(), out=obj(closed=True))
        b = operation(body=obj({"maybe": {"type": "integer"}}),
                      out=obj({"id": {"type": "integer"}}, ["id"], closed=True))
        result = compare(doc({"/a": {"post": a}}), doc({"/a": {"post": b}}))
        self.assertEqual(codes(result), {("request_optional_field_added", "inconclusive"),
                                         ("response_required_field_added", "breaking_candidate")})

    def test_type_direction_and_additional_property_changes(self):
        old = operation(body={"type": "integer"}, out={"type": "number"})
        new = operation(body={"type": "number"}, out={"type": "integer"})
        result = compare(doc({"/a": {"post": old}}), doc({"/a": {"post": new}}))
        self.assertEqual(codes(result), {("request_types_changed", "additive"), ("response_types_changed", "additive")})
        old = operation(body=obj(), out=obj(closed=True))
        new = operation(body=obj(closed=True), out=obj())
        result = compare(doc({"/a": {"post": old}}), doc({"/a": {"post": new}}))
        self.assertEqual(codes(result), {("request_additional_properties_changed", "breaking_candidate"),
                                         ("response_additional_properties_changed", "breaking_candidate")})

    def test_enum_exact_numeric_and_boolean_identity(self):
        a = {"type": ["boolean", "integer"], "enum": [True, 1]}
        b = {"type": ["boolean", "integer"], "enum": [1.0]}
        result = compare(doc({"/a": {"post": operation(body=a)}}), doc({"/a": {"post": operation(body=b)}}))
        self.assertEqual(codes(result), {("request_enum_changed", "breaking_candidate")})
        a = {"type": "number", "enum": [1]}
        b = {"type": "integer", "enum": [1.0]}
        result = compare(doc({"/a": {"post": operation(body=a)}}), doc({"/a": {"post": operation(body=b)}}))
        self.assertEqual(codes(result), {("request_types_changed", "inconclusive")})

    def test_complete_finite_enum_domain_is_not_narrowing_or_widening(self):
        for typ, enum in (("boolean", [True, False]), ("null", [None]),
                          (["boolean", "null"], [True, False, None])):
            a, b = {"type": typ}, {"type": typ, "enum": enum}
            for x, y in ((a, b), (b, a)):
                result = compare(doc({"/a": {"post": operation(body=x, out=x)}}),
                                 doc({"/a": {"post": operation(body=y, out=y)}}))
                self.assertEqual(result["findings"], [])
        a = {"type": "boolean", "nullable": True}
        b = {"type": "boolean", "nullable": True, "enum": [True, False]}
        result = compare(doc({"/a": {"post": operation(body=a)}}, version="3.0.3"),
                         doc({"/a": {"post": operation(body=b)}}, version="3.0.3"))
        self.assertEqual(codes(result), {("request_enum_changed", "breaking_candidate")})

    def test_scalar_enum_on_structural_union_is_inconclusive(self):
        a = {"type": ["object", "null"], "enum": [None], "properties": {}}
        b = {"type": ["object", "null"], "enum": [None], "properties": {"x": {"type": "string"}}, "required": ["x"]}
        result = compare(doc({"/a": {"post": operation(body=a)}}), doc({"/a": {"post": operation(body=b)}}))
        self.assertEqual(codes(result), {("schema_unknown", "inconclusive")})

    def test_lifecycle_changes_and_ref_siblings_not_silently_ignored(self):
        a = operation(out={"type": "string", "deprecated": False})
        b = operation(out={"type": "string", "deprecated": True})
        b["deprecated"] = True
        result = compare(doc({"/a": {"get": a}}), doc({"/a": {"get": b}}))
        self.assertEqual(codes(result), {("schema_deprecation_changed", "inconclusive"),
                                         ("lifecycle_metadata_unverified", "inconclusive")})
        a = doc({"/a": {"get": operation(out={"$ref": "#/components/schemas/F", "deprecated": True,
                                             "x-sunset": "2030-01-01"})}},
                components={"schemas": {"F": {"type": "string"}}})
        self.assertEqual(codes(compare(a, a)), {("schema_unknown", "inconclusive")})

    def test_openapi31_const_as_singleton_enum(self):
        a = {"type": "string", "enum": ["a", "b"]}
        b = {"type": "string", "const": "a"}
        r = compare(doc({"/a": {"post": operation(body=a, out=b)}}),
                    doc({"/a": {"post": operation(body=b, out=a)}}))
        self.assertEqual(codes(r), {("request_enum_changed", "breaking_candidate"),
                                    ("response_enum_changed", "breaking_candidate")})
        self.assertEqual(compare(doc({"/a": {"get": operation(out=b)}}),
                                 doc({"/a": {"get": operation(out={"type": "string", "enum": ["a"]})}}))["findings"], [])

    def test_ref_resolution_pointer_escape_and_request_response_components(self):
        components = {"schemas": {"name/tilde~": {"type": "string"}},
                      "parameters": {"P": param("search", schema={"$ref": "#/components/schemas/name~1tilde~0"})},
                      "responses": {"R": response({"$ref": "#/components/schemas/name%7E1tilde~0"})},
                      "requestBodies": {"B": {"content": media({"$ref": "#/components/schemas/name~1tilde~0"})}}}
        paths = {"/a": {"post": {"parameters": [{"$ref": "#/components/parameters/P"}],
                                "requestBody": {"$ref": "#/components/requestBodies/B"},
                                "responses": {"200": {"$ref": "#/components/responses/R"}}}}}
        a = doc(paths, components=components)
        b = copy.deepcopy(a)
        b["components"]["schemas"]["name/tilde~"] = {"type": "integer"}
        result = compare(a, b, show=True)
        self.assertEqual(result["finding_counts"]["breaking_candidate"], 3)
        self.assertEqual({r["code"] for r in result["findings"]}, {"request_types_changed", "response_types_changed"})

    def test_recursive_refs_and_unresolved_external_never_fetch(self):
        recursive = obj({"child": {"$ref": "#/components/schemas/Node"}})
        components = {"schemas": {"Node": recursive}}
        paths = {"/a": {"get": operation(out={"$ref": "#/components/schemas/Node"})},
                 "/b": {"get": operation(out={"$ref": "https://private.example/a"})}}
        result = compare(doc(paths, components=components), doc(paths, components=components))
        self.assertEqual(result["finding_counts"]["inconclusive"], 2)
        self.assertEqual(result["finding_counts"]["breaking_candidate"], 0)
        self.assertNotIn("private.example", json.dumps(result))
        self.assertIn("cycle", json.dumps(result))

    def test_ref_unknown_siblings_wrong_kind_and_path_item(self):
        a = doc({"/a": {"get": operation(out={"$ref": "#/components/schemas/S", "maxLength": 2})}},
                components={"schemas": {"S": {"type": "string"}}})
        b = doc({"/a": {"get": operation(out={"type": "string"})}})
        self.assertEqual(codes(compare(a, b)), {("schema_unknown", "inconclusive")})
        a = doc({"/a": {"$ref": "#/components/pathItems/P"}}, components={"pathItems": {"P": {"get": operation()}}})
        b = doc({"/a": {"$ref": "#/components/pathItems/P"}}, components={"pathItems": {"P": {"post": operation()}}})
        self.assertEqual(codes(compare(a, b)), {("operation_removed", "breaking_candidate"), ("operation_added", "additive")})
        b = doc({"/a": {"$ref": "https://private.example/path.json"}})
        self.assertEqual(codes(compare(a, b)), {("path_item_unknown", "inconclusive")})

    def test_readonly_writeonly_and_combinators_not_false_breaking(self):
        a = operation(body=obj(), out=obj({"password": {"type": "string", "writeOnly": True}}, ["password"]))
        b = operation(body=obj({"id": {"type": "integer", "readOnly": True}}, ["id"]), out=obj())
        result = compare(doc({"/a": {"post": a}}), doc({"/a": {"post": b}}))
        self.assertEqual(result["finding_counts"]["breaking_candidate"], 0)
        self.assertEqual(codes(result), {("field_unknown", "inconclusive")})
        schema = {"allOf": [{"type": "number"}, {"minimum": 5}]}
        result = compare(doc({"/a": {"get": operation(out=schema)}}),
                         doc({"/a": {"get": operation(out={"type": "integer"})}}))
        self.assertEqual(codes(result), {("schema_unknown", "inconclusive")})

    def test_nullable_30_31_and_arrays(self):
        a = {"type": "array", "items": {"type": "string", "nullable": True}}
        b = {"type": "array", "items": {"type": "string"}}
        result = compare(doc({"/a": {"post": operation(body=a)}}, version="3.0.3"),
                         doc({"/a": {"post": operation(body=b)}}, version="3.0.3"))
        self.assertEqual(codes(result), {("request_types_changed", "breaking_candidate")})
        a = {"type": ["string", "null"]}
        b = {"type": "string"}
        result = compare(doc({"/a": {"get": operation(out=a)}}), doc({"/a": {"get": operation(out=b)}}))
        self.assertEqual(codes(result), {("response_types_changed", "additive")})

    def test_default_status_and_exact_status_removal(self):
        a = operation(statuses={"200": response(), "404": response()})
        b = operation(statuses={"200": response()})
        result = compare(doc({"/a": {"get": a}}), doc({"/a": {"get": b}}))
        self.assertEqual(codes(result), {("response_status_removed", "breaking_candidate")})
        b = operation(statuses={"200": response(), "4XX": response()})
        result = compare(doc({"/a": {"get": a}}), doc({"/a": {"get": b}}))
        self.assertEqual(codes(result), {("response_status_removed", "inconclusive"), ("response_status_added", "inconclusive")})

    def test_complex_or_custom_dialect_inconclusive_even_when_unchanged(self):
        a = doc({"/a": {"get": operation(out={"type": "string", "pattern": "^abc"})}})
        self.assertEqual(codes(compare(a, a)), {("schema_unknown", "inconclusive")})
        a = doc({"/a": {"get": operation(out={"type": "string"})}}, jsonSchemaDialect="https://example.com/dialect")
        self.assertIn(("schema_unknown", "inconclusive"), codes(compare(a, a)))

    def test_parameter_duplicates_and_header_case(self):
        a = doc({"/a": {"get": operation(params=[param("X-Test", where="header")])}})
        b = doc({"/a": {"get": operation(params=[param("x-test", where="header")])}})
        self.assertEqual(compare(a, b)["findings"], [])
        b = doc({"/a": {"get": operation(params=[param("X-Test", where="header"), param("x-test", where="header")])}})
        self.assertEqual(codes(compare(a, b)), {("parameters_unknown", "inconclusive")})

    def test_stability_reordered_documents_and_no_mutation(self):
        a = doc({"/z": {"get": operation(out={"type": "string"})}, "/a": {"get": operation(out={"type": "integer"})}})
        b = doc({"/z": {"get": operation(out={"type": "number"})}, "/a": {"get": operation(out={"type": "string"})}})
        snapshot = copy.deepcopy(a)
        result = compare(a, b)
        a["paths"] = dict(reversed(list(a["paths"].items())))
        b["paths"] = dict(reversed(list(b["paths"].items())))
        self.assertEqual(result, compare(a, b))
        self.assertEqual(a, snapshot)

    def test_malformed_json_and_document_caps(self):
        samples = [b'{"openapi":"3.1.0","openapi":"3.0.3","paths":{}}',
                   b'{"openapi":"3.1.0","paths":{},"bad":NaN}', b"\xff", b"{", b"[]",
                   b'{"openapi":"2.0","paths":{}}',
                   b'{"openapi":"3.1.0","paths":{"/a/{id}":{},"/a/{key}":{}}}',
                   b'{"openapi":"3.1.0","paths":{},"bad":1e99999999999999}',
                   b'{"openapi":"3.1.0","paths":{},"nested":' + b"[" * 300 + b"0" + b"]" * 300 + b"}"]
        for blob in samples:
            with self.subTest(blob=blob[:80]), self.assertRaises(api.ApiError):
                api.parse_document(blob)
        with patch.object(api, "MAX_BYTES", 10), self.assertRaises(api.ApiError):
            api.parse_document(json.dumps(doc()).encode())
        with patch.object(api, "MAX_CONTAINER", 1), self.assertRaises(api.ApiError):
            api.parse_document(json.dumps(doc()).encode())

    def test_comparison_budget_and_finding_cap_report_partial(self):
        a = doc({"/a": {"get": operation(out=obj({str(n): {"type": "string"} for n in range(30)}))}})
        b = doc({"/a": {"get": operation(out=obj({str(n): {"type": "integer"} for n in range(30)}))}})
        with patch.object(api, "MAX_SCHEMA_VISITS", 5):
            r = compare(a, b)
            self.assertTrue(r["partial"])
            self.assertIn(("comparison_budget", "inconclusive"), codes(r))
        with patch.object(api, "MAX_FINDINGS", 3):
            r = compare(a, b)
            self.assertEqual(len(r["findings"]), 3)
            self.assertEqual(r["omitted_findings"], 27)
            self.assertTrue(r["partial"])

    def test_random_enum_direction_reference(self):
        rng = random.Random(42)
        for _ in range(50):
            x = rng.sample(list("abcde"), rng.randint(1, 5))
            y = rng.sample(list("abcde"), rng.randint(1, 5))
            a = {"type": "string", "enum": x}
            b = {"type": "string", "enum": y}
            result = compare(doc({"/a": {"post": operation(body=a, out=a)}}),
                             doc({"/a": {"post": operation(body=b, out=b)}}))
            values = codes(result)
            self.assertEqual(("request_enum_changed", "breaking_candidate") in values, bool(set(x) - set(y)))
            self.assertEqual(("response_enum_changed", "breaking_candidate") in values, bool(set(y) - set(x)))

    def test_entrypoint_file_safety_and_identifier_privacy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, b = root / "private-before.json", root / "private-after.json"
            a.write_text(json.dumps(doc({"/secret": {"get": operation()}})))
            b.write_text(json.dumps(doc()))
            for more in ([], ["--json"]):
                result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_api", str(a), str(b), *more],
                                        text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("/secret", result.stdout)
                self.assertNotIn(str(a), result.stdout)
                shown = subprocess.run([sys.executable, "-B", "-m", "coverwhy_api", str(a), str(b), "--show-identifiers", *more],
                                       text=True, capture_output=True, timeout=10)
                self.assertIn("/secret", shown.stdout)
            bad = subprocess.run([sys.executable, "-B", "-m", "coverwhy_api", "https://private.example/a", str(b)],
                                 text=True, capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn("private.example", bad.stderr)
            try:
                link = root / "link.json"
                os.symlink(a, link)
            except OSError:
                return
            with self.assertRaises(api.ApiError):
                api.compare_files(str(link), str(b))


if __name__ == "__main__":
    unittest.main()
