"""Advisory offline compatibility observations for two OpenAPI 3.x JSON contracts.

Only direct, simple schemas are compared. No full OpenAPI validator, JSON Schema
solver, server requests, or execution of contract content.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, NoReturn, Optional, Sequence
from urllib.parse import unquote

MAX_BYTES = 4 * 1024 * 1024
MAX_NODES = 100_000
MAX_DEPTH = 64
MAX_REF_DEPTH = 24
MAX_SCHEMA_VISITS = 20_000
MAX_CONTAINER = 1024
MAX_OPERATIONS = 1500
MAX_FINDINGS = 1500
_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
_TYPES = {"null", "boolean", "integer", "number", "string", "object", "array"}
_ANNOTATIONS = {"title", "description", "example", "examples", "externalDocs", "deprecated", "$comment"}
_SUPPORTED = {"type", "properties", "required", "additionalProperties", "items", "enum", "const", "nullable"}
_VERSION = re.compile(r"3\.(0|1)\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?\Z", re.ASCII)
_STATUS = re.compile(r"(?:[1-5][0-9]{2}|[1-5]XX|default)\Z", re.ASCII)
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_TEMPLATE = re.compile(r"\{[^{}]+\}")
_SCOPE = "Comparison covers the supplied documented contracts, not deployed server behavior or actual client compatibility."
_LIMITS = [
    _SCOPE,
    "Breaking candidates are potential compatibility risks, not proven breaks. Additive means a simple documented direction only.",
    "Unresolved references, complex/conditional schemas and unsupported constraints are inconclusive, not compatible.",
    "Server scope, request/response negotiation, authentication and strict-client behavior require review.",
    "This is not a full OpenAPI/JSON Schema validator, a network scanner, or a merge gate.",
    "Default identifiers are anonymous report-local slots. Counts and findings may still be sensitive.",
]


class ApiError(ValueError):
    """Curated diagnostic with no input data or filenames."""


class _Unknown(Exception):
    """Internal reason that a particular contract location is not comparable."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ApiError("duplicate JSON object key")
        result[key] = value
    return result


def _number(token: str) -> Decimal:
    if len(token) > 128:
        raise ApiError("JSON number is too large")
    try:
        result = Decimal(token)
        if not result.is_finite() or abs(result.adjusted()) > 10_000:
            raise ApiError("unsupported JSON number")
        return result
    except InvalidOperation:
        raise ApiError("invalid JSON number") from None


def _constant(_: str) -> NoReturn:
    raise ApiError("non-finite JSON number is not supported")


def _validate_tree(value: Any) -> None:
    pending = [(value, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise ApiError("JSON structure exceeds node or depth limit")
        if isinstance(node, (dict, list)) and len(node) > MAX_CONTAINER:
            raise ApiError("JSON container exceeds item limit")
        if isinstance(node, dict):
            pending.extend((item, depth + 1) for item in node.values())
            if any(len(k) > 1024 or any(0xD800 <= ord(c) <= 0xDFFF for c in k) for k in node):
                raise ApiError("invalid or oversized JSON object key")
        elif isinstance(node, list):
            pending.extend((item, depth + 1) for item in node)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _Unknown("expected object")
    return value


def _strings(value: Any) -> frozenset[str]:
    if (not isinstance(value, list) or any(not isinstance(v, str) for v in value)
            or len(set(value)) != len(value)):
        raise _Unknown("expected unique string list")
    return frozenset(value)


def _safe_file(path: str) -> bytes:
    if not path or path == "-" or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise ApiError("select an explicit local regular JSON file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise ApiError("select a regular file, not a link, directory or device")
        if before.st_size > MAX_BYTES:
            raise ApiError("JSON file exceeds byte limit")
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise ApiError("input changed while opening")
            data = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (opened.st_size != after.st_size or opened.st_mtime_ns != after.st_mtime_ns
                    or opened.st_ctime_ns != after.st_ctime_ns):
                raise ApiError("input changed during reading")
        if len(data) > MAX_BYTES:
            raise ApiError("JSON file exceeds byte limit")
        return data
    except (OSError, ValueError) as exc:
        if isinstance(exc, ApiError):
            raise
        raise ApiError("cannot read selected file") from None


@dataclass
class Document:
    root: dict[str, Any]
    minor: str

    def resolve(self, obj: Any, kind: str, trail: tuple[str, ...] = ()) -> tuple[dict[str, Any], tuple[str, ...]]:
        node = _object(obj)
        while "$ref" in node:
            ref = node["$ref"]
            if not isinstance(ref, str) or len(ref) > 2048 or not ref.startswith("#/components/"):
                raise _Unknown("reference is not a supported local component pointer")
            if set(node) - {"$ref", "description", "summary", "title", "$comment"}:
                raise _Unknown("reference with significant sibling keywords")
            if re.search(r"%(?![0-9A-Fa-f]{2})", ref):
                raise _Unknown("invalid component pointer")
            try:
                decoded = unquote(ref, errors="strict")
            except UnicodeError:
                raise _Unknown("invalid component pointer") from None
            pieces = decoded[2:].split("/")
            if len(pieces) != 3 or pieces[:2] != ["components", kind]:
                raise _Unknown("unsupported component pointer target")
            if re.search(r"~(?![01])", pieces[2]):
                raise _Unknown("invalid component pointer")
            name = pieces[2].replace("~1", "/").replace("~0", "~")
            # Canonical key catches percent-encoded aliases of the same ref.
            key = kind + "\0" + name
            if key in trail or len(trail) >= MAX_REF_DEPTH:
                raise _Unknown("component reference cycle or depth limit")
            trail = (*trail, key)
            node = _object(_object(_object(self.root.get("components")).get(kind)).get(name))
        return node, trail


def parse_document(data: bytes) -> Document:
    """Parse only bounded UTF-8 JSON OpenAPI 3.0/3.1 documents."""
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ApiError("expected a bounded UTF-8 JSON document")
    try:
        root = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs,
                          parse_float=_number, parse_int=_number, parse_constant=_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ApiError("malformed UTF-8 JSON or excessively deep structure") from None
    _validate_tree(root)
    if not isinstance(root, dict) or not isinstance(root.get("openapi"), str):
        raise ApiError("expected an OpenAPI JSON object with a version")
    version = _VERSION.fullmatch(root["openapi"])
    if not version:
        raise ApiError("only OpenAPI 3.0.x and 3.1.x JSON are supported")
    if not isinstance(root.get("paths"), dict):
        raise ApiError("expected a paths object (webhook-only contracts are not supported)")
    seen = set()
    operation_count = 0
    for path, item in root["paths"].items():
        if path.startswith("x-"):  # Paths Object extensions, not HTTP paths.
            continue
        if not path.startswith("/") or len(path) > 1024:
            raise ApiError("invalid path key")
        shape = _TEMPLATE.sub("{}", path)
        if shape in seen:
            raise ApiError("ambiguous equivalent templated paths")
        seen.add(shape)
        if len(seen) > MAX_OPERATIONS:
            raise ApiError("path count exceeds limit")
        if isinstance(item, dict):
            operation_count += len(_METHODS & item.keys())
        if operation_count > MAX_OPERATIONS:
            raise ApiError("operation count exceeds limit")
    return Document(root, version.group(1))


Scalar = tuple[str, Any]


def _enum(value: Any) -> frozenset[Scalar]:
    if not isinstance(value, list) or not value:
        raise _Unknown("empty or invalid enum")
    tokens: list[Scalar] = []
    for item in value:
        if item is None:
            tokens.append(("null", None))
        elif type(item) is bool:
            tokens.append(("boolean", item))
        elif isinstance(item, Decimal):
            tokens.append(("number", item))
        elif isinstance(item, str):
            tokens.append(("string", item))
        else:
            raise _Unknown("compound enum values are not supported")
    if len(set(tokens)) != len(tokens):
        raise _Unknown("duplicate enum value")
    return frozenset(tokens)


@dataclass
class Shape:
    types: frozenset[str]
    enum: Optional[frozenset[Scalar]]
    fields: dict[str, Any]
    required: frozenset[str]
    open_object: bool
    items: Any
    trail: tuple[str, ...]
    deprecated: bool


def _shape(doc: Document, raw: Any, trail: tuple[str, ...]) -> Shape:
    if doc.minor == "1" and doc.root.get("jsonSchemaDialect") not in (
        None, "https://spec.openapis.org/oas/3.1/dialect/base", "https://json-schema.org/draft/2020-12/schema"
    ):
        raise _Unknown("custom JSON Schema dialect")
    node, refs = doc.resolve(raw, "schemas", trail)
    # JSON Schema dialect overrides, allOf/anyOf, conditionals, discriminator,
    # additionalProperties schemas, format/pattern, numeric constraints,
    # readOnly/writeOnly and other semantics are intentionally inconclusive.
    if set(node) - _SUPPORTED - _ANNOTATIONS:
        raise _Unknown("schema has constraints or semantics outside the supported subset")
    typ = node.get("type")
    if isinstance(typ, str):
        types = frozenset([typ])
    elif doc.minor == "1" and isinstance(typ, list):
        types = _strings(typ)
    else:
        raise _Unknown("schema does not declare a supported explicit type")
    if not types or types - _TYPES or doc.minor == "0" and "null" in types:
        raise _Unknown("unsupported schema type")
    if "nullable" in node:
        if doc.minor != "0" or type(node["nullable"]) is not bool:
            raise _Unknown("unsupported nullable declaration")
        if node["nullable"]:
            types = types | {"null"}
    if "number" in types:
        types = (types - {"number"}) | {"integer", "noninteger"}
    fields = _object(node.get("properties", {}))
    req = _strings(node.get("required", []))
    additional = node.get("additionalProperties", True)
    if type(additional) is not bool:
        raise _Unknown("schema-valued additionalProperties is not supported")
    # With a union containing non-object alternatives, object constraints still
    # only affect object instances; avoid pretending those constraints apply
    # to all instances. Simple nullable objects are fine.
    if (set(node) & {"properties", "required", "additionalProperties"}) and (
        "object" not in types or types - {"object", "null"}
    ):
        raise _Unknown("object constraints on a mixed or non-object schema")
    if req - fields.keys():
        raise _Unknown("required field not declared in properties")
    if "items" in node and ("array" not in types or types - {"array", "null"}):
        raise _Unknown("array constraints on a mixed or non-array schema")
    if "array" in types and "items" not in node:
        raise _Unknown("array items are not explicitly described")
    values = _enum(node["enum"]) if "enum" in node else None
    if "const" in node:
        if doc.minor != "1":
            raise _Unknown("const is not supported in OpenAPI 3.0")
        singleton = _enum([node["const"]])
        if values is not None and not singleton <= values:
            raise _Unknown("inconsistent enum and const declarations")
        values = singleton
    if values is not None:
        for tag, value in values:
            atom = ("integer" if value == value.to_integral_value() else "noninteger") if tag == "number" else tag
            if atom not in types:
                raise _Unknown("enum and explicit type constraints overlap ambiguously")
        # An enum covering the complete finite boolean/null type domain
        # adds no effective restriction. Do not claim a false narrowing.
        if types <= {"boolean", "null"}:
            domain: set[Scalar] = set()
            if "boolean" in types:
                domain.update({("boolean", False), ("boolean", True)})
            if "null" in types:
                domain.add(("null", None))
            if values == domain:
                values = None
        elif types & {"object", "array"}:
            # Scalar-only enum values render structural alternatives unreachable.
            # Do not infer field/item semantics from an impossible branch.
            raise _Unknown("enum interacting with structural types")
    deprecated = node.get("deprecated", False)
    if type(deprecated) is not bool:
        raise _Unknown("invalid schema deprecation annotation")
    return Shape(types, values, fields, req, additional, node.get("items"), refs, deprecated)


class _Report:
    def __init__(self, show: bool) -> None:
        self.show = show
        self.findings: list[dict[str, Any]] = []
        self.operations: dict[tuple[str, str], int] = {}
        self.locations: dict[tuple[Any, ...], int] = {}
        self.counts = dict(breaking_candidate=0, additive=0, inconclusive=0)
        self.omitted = 0
        self.visits = 0
        self.budget_exhausted = False

    def emit(self, status: str, code: str, message: str, op: Optional[tuple[str, str]] = None,
             location: tuple[str, ...] = ()) -> None:
        self.counts[status] += 1
        if len(self.findings) >= MAX_FINDINGS:
            self.omitted += 1
            return
        loc = (op, location)
        slot = self.locations.setdefault(loc, len(self.locations) + 1)
        scope = "api" if op is None else f"operation-{self.operations.setdefault(op, len(self.operations) + 1)}"
        item: dict[str, Any] = dict(status=status, code=code, explanation=message,
                                    scope=scope, location=f"location-{slot}")
        if self.show:
            item["identifiers"] = dict(path=None if op is None else op[0], method=None if op is None else op[1],
                                       location=list(location))
        self.findings.append(item)

    def consume(self, op: Optional[tuple[str, str]] = None) -> bool:
        self.visits += 1
        if self.visits <= MAX_SCHEMA_VISITS:
            return True
        if not self.budget_exhausted:
            self.budget_exhausted = True
            self.emit("inconclusive", "comparison_budget", "Contract comparison work limit reached.", op)
        return False

    def result(self) -> dict[str, Any]:
        return dict(schema_version=1, advisory_only=True, identifiers_included=self.show,
                    finding_counts=self.counts, findings=self.findings, omitted_findings=self.omitted,
                    partial=bool(self.omitted or self.budget_exhausted), scope_verified=False,
                    evidence_limits=_LIMITS + (["Explicit path and field identifiers included by request. Review before sharing."]
                                               if self.show else []))


def _compare_schema(report: _Report, left: Document, right: Document, old: Any, new: Any,
                    direction: str, op: tuple[str, str], loc: tuple[str, ...],
                    a_trail: tuple[str, ...] = (), b_trail: tuple[str, ...] = (), depth: int = 0) -> None:
    if not report.consume(op):
        return
    try:
        if depth > MAX_REF_DEPTH:
            raise _Unknown("schema traversal depth limit")
        a, b = _shape(left, old, a_trail), _shape(right, new, b_trail)
    except _Unknown as exc:
        report.emit("inconclusive", "schema_unknown", str(exc) + "; schema compatibility unverified.", op, loc)
        return
    if a.deprecated != b.deprecated:
        report.emit("inconclusive", "schema_deprecation_changed",
                    "Schema deprecation declaration changed; lifecycle policy is not evaluated.", op, loc)
    request = direction == "request"
    risk = "breaking_candidate"
    if a.types != b.types:
        bad = bool(a.types - b.types) if request else bool(b.types - a.types)
        report.emit("inconclusive" if a.enum is not None or b.enum is not None else risk if bad else "additive",
                    direction + "_types_changed",
                    ("Types changed with enum constraints; effective value acceptance is unverified."
                     if a.enum is not None or b.enum is not None else
                     "Request schema no longer allows at least one previously documented type." if bad and request
                     else "Response schema allows a type that was not previously documented." if bad
                     else "Request type declarations broadened." if request
                     else "Response type declarations narrowed."), op, loc)
    if a.enum != b.enum:
        if a.enum is None:
            bad = request
        elif b.enum is None:
            bad = not request
        else:
            bad = bool(a.enum - b.enum) if request else bool(b.enum - a.enum)
        # If the types themselves changed, enum set direction alone can be
        # misleading (they interact); mark the enum change inconclusive.
        status = "inconclusive" if a.types != b.types else risk if bad else "additive"
        report.emit(status, direction + "_enum_changed",
                    ("Enum declaration changed alongside types; combined acceptance is unverified."
                     if status == "inconclusive" else
                     "Request enum excludes a formerly documented value." if bad and request else
                     "Response enum permits a previously undocumented value." if bad else
                     "Request enum permits additional values." if request else
                     "Response enum permits fewer values."), op, loc)
    if "object" in a.types & b.types:
        if a.open_object != b.open_object:
            bad = (not b.open_object) if request else b.open_object
            report.emit(risk if bad else "additive", direction + "_additional_properties_changed",
                        "Additional-property declaration changed; input acceptance and output guarantees differ.",
                        op, loc)
        for name in sorted(a.fields.keys() | b.fields.keys()):
            if not report.consume(op):
                return
            field = (*loc, "property", name)
            # readOnly/writeOnly and composition affect whether a property's
            # required declaration applies to input or output. Do not assume.
            try:
                for doc, shape in ((left, a), (right, b)):
                    if name in shape.fields:
                        node, _ = doc.resolve(shape.fields[name], "schemas", shape.trail)
                        if set(node) & {"readOnly", "writeOnly", "allOf", "anyOf", "oneOf", "not", "if", "then", "else"}:
                            raise _Unknown("field direction or composition is not supported")
            except _Unknown as exc:
                report.emit("inconclusive", "field_unknown", str(exc) + "; field compatibility unverified.", op, field)
                continue
            if name not in a.fields:
                if request:
                    status = risk if name in b.required else ("inconclusive" if a.open_object else "additive")
                    code = "request_required_field_added" if name in b.required else "request_optional_field_added"
                    message = ("New required input field." if name in b.required else
                               "New optional input field; old open objects may already have accepted its name.")
                else:
                    status = risk if not a.open_object else "additive"
                    code = "response_required_field_added" if name in b.required else "response_optional_field_added"
                    message = ("New documented response field; old closed schemas may reject it."
                               if not a.open_object else "New documented response field; strict clients may need review.")
                report.emit(status, code, message, op, field)
            elif name not in b.fields:
                status = (risk if not b.open_object else "inconclusive") if request else risk
                report.emit(status, direction + "_field_removed",
                            "Previously documented input field is no longer declared." if request else
                            "Previously documented response field is no longer declared; consumers may rely on it.",
                            op, field)
            else:
                if (name in a.required) != (name in b.required):
                    bad = (name in b.required) if request else (name not in b.required)
                    report.emit(risk if bad else "additive", direction + "_field_required_changed",
                                "Input field became required." if bad and request else
                                "Response field is no longer guaranteed required." if bad else
                                "Input field became optional." if request else "Response field became required.", op, field)
                _compare_schema(report, left, right, a.fields[name], b.fields[name], direction, op, field,
                                a.trail, b.trail, depth + 1)
    if "array" in a.types & b.types:
        _compare_schema(report, left, right, a.items, b.items, direction, op, (*loc, "items"),
                        a.trail, b.trail, depth + 1)


def _parameters(report: _Report, doc: Document, path: dict[str, Any], operation: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    merged = {}
    for source in (path, operation):
        entries = source.get("parameters", [])
        if not isinstance(entries, list):
            raise _Unknown("invalid parameter list")
        local = {}
        for raw in entries:
            if not report.consume():
                raise _Unknown("parameter comparison work limit")
            node, _ = doc.resolve(raw, "parameters")
            name, where = node.get("name"), node.get("in")
            if not isinstance(name, str) or not name or where not in ("path", "query", "header", "cookie"):
                raise _Unknown("parameter identity is invalid")
            required = node.get("required", False)
            if type(required) is not bool or where == "path" and not required:
                raise _Unknown("parameter requiredness is invalid")
            if where == "header" and name.lower() in {"accept", "content-type", "authorization"}:
                raise _Unknown("reserved HTTP header parameter declaration")
            key = (where, name.lower() if where == "header" else name)
            if key in local:
                raise _Unknown("duplicate parameter identity at one scope")
            local[key] = node
        merged.update(local)
    return merged


def _lifecycle(report: _Report, old: dict[str, Any], new: dict[str, Any],
               op: tuple[str, str], loc: tuple[str, ...] = ()) -> None:
    a, b = old.get("deprecated", False), new.get("deprecated", False)
    if (type(a) is not bool or type(b) is not bool or a != b
            or "x-sunset" in old or "x-sunset" in new):
        report.emit("inconclusive", "lifecycle_metadata_unverified",
                    "Deprecation or sunset declaration changed or is not verified; review lifecycle policy.", op, loc)


def _compare_params(report: _Report, left: Document, right: Document, a_path: dict[str, Any],
                    b_path: dict[str, Any], a_op: dict[str, Any], b_op: dict[str, Any], op: tuple[str, str],
                    renamed: dict[str, str]) -> None:
    try:
        a, b = _parameters(report, left, a_path, a_op), _parameters(report, right, b_path, b_op)
        # A placeholder is identified by its position, so follow a template rename.
        mapped = {(where, renamed.get(name, name) if where == "path" else name): node for (where, name), node in a.items()}
        if len(mapped) != len(a):
            raise _Unknown("path parameter identity collides after template rename")
        a = mapped
    except _Unknown as exc:
        report.emit("inconclusive", "parameters_unknown", str(exc) + "; parameter compatibility unverified.", op)
        return
    for key in sorted(a.keys() | b.keys()):
        if not report.consume(op):
            return
        loc = ("parameter", *key)
        if key not in a:
            required = b[key].get("required", False)
            report.emit("breaking_candidate" if required else "additive", "request_parameter_added",
                        "New required parameter." if required else "New optional documented parameter.", op, loc)
        elif key not in b:
            report.emit("inconclusive", "request_parameter_removed", "Previously documented parameter removed; server handling unknown.",
                        op, loc)
        else:
            x, y = a[key], b[key]
            _lifecycle(report, x, y, op, loc)
            if x.get("required", False) != y.get("required", False):
                required = y.get("required", False)
                report.emit("breaking_candidate" if required else "additive", "request_parameter_required_changed",
                            "Parameter became required." if required else "Parameter became optional.", op, loc)
            for k in ("style", "explode", "allowReserved", "allowEmptyValue", "content"):
                if x.get(k) != y.get(k):
                    report.emit("inconclusive", "parameter_serialization_changed",
                                "Parameter serialization declaration changed; review encoding.", op, loc)
                    break
            if "content" in x or "content" in y:
                report.emit("inconclusive", "parameter_content_unknown", "Content-based parameters are not compared.", op, loc)
            else:
                _compare_schema(report, left, right, x.get("schema"), y.get("schema"), "request", op, loc)


def _validate_optional_media_schema(report: _Report, doc: Document, media: dict[str, Any],
                                    op: tuple[str, str]) -> None:
    """Withhold simple additive classification for unresolved schema evidence.

    Schema is optional on an OpenAPI Media Type Object. If present, traverse
    only the supported simple-schema positions, within the existing budget.
    A missing schema is not malformed content and does not turn an explicitly
    optional request body into a requirement.
    """
    def validate(raw: Any, trail: tuple[str, ...], depth: int) -> None:
        if depth > MAX_REF_DEPTH or not report.consume(op):
            raise _Unknown("media schema traversal limit")
        shape = _shape(doc, raw, trail)
        for child in shape.fields.values():
            validate(child, shape.trail, depth + 1)
        if "array" in shape.types:
            validate(shape.items, shape.trail, depth + 1)
    if "schema" in media:
        validate(media["schema"], (), 0)


def _content(report: _Report, left: Document, right: Document, a: Any, b: Any, direction: str,
             op: tuple[str, str], loc: tuple[str, ...]) -> None:
    try:
        x, y = _object(a), _object(b)
    except _Unknown:
        report.emit("inconclusive", "content_unknown", "Malformed content declaration.", op, loc)
        return
    wildcard = any("*" in value for value in x.keys() | y.keys())
    for media in sorted(x.keys() | y.keys()):
        if not report.consume(op):
            return
        target = (*loc, "media", media)
        if media not in x:
            if direction == "request":
                try:
                    _validate_optional_media_schema(report, right, _object(y[media]), op)
                except _Unknown as exc:
                    report.emit("inconclusive", "request_media_unknown",
                                str(exc) + "; new media declaration unverified.", op, target)
                    continue
            report.emit("additive" if direction == "request" else "inconclusive",
                        direction + "_media_added", "New documented media type; negotiation behavior is not verified.", op, target)
        elif media not in y:
            report.emit("inconclusive" if wildcard else "breaking_candidate", direction + "_media_removed",
                        "Media declaration removed; a wildcard may still cover it." if wildcard else
                        "Previously documented media type removed.", op, target)
        else:
            try:
                p, q = _object(x[media]), _object(y[media])
                if p.get("encoding") != q.get("encoding"):
                    report.emit("inconclusive", "media_encoding_changed", "Media encoding declaration changed.", op, target)
                if "schema" not in p and "schema" not in q:
                    report.emit("inconclusive", "media_schema_unknown", "Media schemas are not declared.", op, target)
                    continue
                _compare_schema(report, left, right, p.get("schema"), q.get("schema"), direction, op, target)
            except _Unknown:
                report.emit("inconclusive", "media_unknown", "Malformed media object.", op, target)


def _request_body(report: _Report, left: Document, right: Document, a: dict[str, Any], b: dict[str, Any],
                  op: tuple[str, str]) -> None:
    loc = ("request_body",)
    try:
        x = left.resolve(a["requestBody"], "requestBodies")[0] if "requestBody" in a else None
        y = right.resolve(b["requestBody"], "requestBodies")[0] if "requestBody" in b else None
        for node in (x, y):
            if node is not None and type(node.get("required", False)) is not bool:
                raise _Unknown("invalid request-body requiredness")
            if node is not None:
                content = _object(node.get("content"))
                if (not content or any(not isinstance(item, dict) or "$ref" in item
                                       for item in content.values())
                        or any(not re.fullmatch(r"[!#$%&'\*+.^_`|~0-9A-Za-z-]+/[!#$%&'\*+.^_`|~0-9A-Za-z-]+",
                                                name.partition(";")[0].strip()) for name in content)):
                    raise _Unknown("invalid or empty request-body content")
    except _Unknown as exc:
        report.emit("inconclusive", "request_body_unknown", str(exc) + "; request body unverified.", op, loc)
        return
    if x is None and y is None:
        return
    if x is None:
        assert y is not None
        required = y.get("required", False)
        if not required:
            try:
                for media in y["content"].values():
                    if not report.consume(op):
                        raise _Unknown("request-body media work limit")
                    _validate_optional_media_schema(report, right, media, op)
            except _Unknown as exc:
                report.emit("inconclusive", "request_body_unknown",
                            str(exc) + "; new optional request body unverified.", op, loc)
                return
        report.emit("breaking_candidate" if required else "additive", "request_body_added",
                    "New required request body." if required else
                    "New optional documented request body; negotiation behavior unverified.", op, loc)
    elif y is None:
        report.emit("inconclusive", "request_body_removed", "Documented request body removed; handling unverified.", op, loc)
    else:
        if x.get("required", False) != y.get("required", False):
            required = y.get("required", False)
            report.emit("breaking_candidate" if required else "additive", "request_body_required_changed",
                        "Request body became required." if required else "Request body became optional.", op, loc)
        _content(report, left, right, x.get("content"), y.get("content"), "request", op, loc)


def _header_schema_changed(report: _Report, left: Document, right: Document, old: Any, new: Any,
                           op: tuple[str, str], a_trail: tuple[str, ...] = (),
                           b_trail: tuple[str, ...] = (), depth: int = 0) -> bool:
    """Compare supported simple effective schema evidence without declaring
    compatibility of HTTP header serialization or arbitrary JSON Schema.
    """
    if depth > MAX_REF_DEPTH or not report.consume(op):
        raise _Unknown("header schema traversal limit")
    a, b = _shape(left, old, a_trail), _shape(right, new, b_trail)
    if (a.types, a.enum, a.required, a.open_object, a.deprecated, a.fields.keys()) != (
        b.types, b.enum, b.required, b.open_object, b.deprecated, b.fields.keys()
    ):
        return True
    for name in sorted(a.fields):
        if _header_schema_changed(report, left, right, a.fields[name], b.fields[name], op,
                                  a.trail, b.trail, depth + 1):
            return True
    return "array" in a.types and _header_schema_changed(
        report, left, right, a.items, b.items, op, a.trail, b.trail, depth + 1)


def _shared_response_headers_changed(report: _Report, left: Document, right: Document,
                                     raw: Any, op: tuple[str, str]) -> bool:
    """Same saved header map can reference diverging component declarations."""
    headers = _object(raw)
    if len({name.lower() for name in headers}) != len(headers):
        raise _Unknown("ambiguous response header names")
    for name, header in headers.items():
        if name.lower() == "content-type":
            continue  # OpenAPI Response Object explicitly ignores this header.
        if not report.consume(op):
            raise _Unknown("response header work limit")
        old, new = left.resolve(header, "headers")[0], right.resolve(header, "headers")[0]
        if old != new:
            return True
        # Identical Header Objects may themselves contain schema references.
        # Compare only simple effective schemas, using one shared global
        # work budget and the established fail-closed local reference resolver.
        if (("schema" in old) == ("content" in old) or "name" in old or "in" in old
                or type(old.get("required", False)) is not bool
                or type(new.get("required", False)) is not bool):
            raise _Unknown("invalid or unsupported header representation")
        if "schema" in old:
            old_schema, new_schema = old["schema"], new["schema"]
        else:
            old_media, new_media = _object(old["content"]), _object(new["content"])
            if len(old_media) != 1 or len(new_media) != 1:
                raise _Unknown("invalid header content declaration")
            old_schema = _object(next(iter(old_media.values()))).get("schema")
            new_schema = _object(next(iter(new_media.values()))).get("schema")
        if _header_schema_changed(report, left, right, old_schema, new_schema, op):
            return True
    return False


def _responses(report: _Report, left: Document, right: Document, a: dict[str, Any], b: dict[str, Any],
               op: tuple[str, str]) -> None:
    try:
        x, y = _object(a.get("responses")), _object(b.get("responses"))
        x, y = ({k: p for k, p in node.items() if not k.startswith("x-")} for node in (x, y))
        if not x or not y or any(not _STATUS.fullmatch(k) for k in x.keys() | y.keys()):
            raise _Unknown("invalid or empty response status map")
    except _Unknown as exc:
        report.emit("inconclusive", "responses_unknown", str(exc) + "; response compatibility unverified.", op)
        return
    fallback = any(k == "default" or k.endswith("XX") for k in x.keys() | y.keys())
    for code in sorted(x.keys() | y.keys()):
        if not report.consume(op):
            return
        loc = ("response", code)
        if code not in y:
            report.emit("inconclusive" if fallback else "breaking_candidate", "response_status_removed",
                        "Documented status removed; default/range fallback may affect the result." if fallback else
                        "Previously documented exact response status removed.", op, loc)
        elif code not in x:
            report.emit("inconclusive", "response_status_added", "New documented response status; clients may need review.", op, loc)
        else:
            try:
                p, q = left.resolve(x[code], "responses")[0], right.resolve(y[code], "responses")[0]
                if p.get("headers") != q.get("headers") or p.get("links") != q.get("links"):
                    report.emit("inconclusive", "response_metadata_changed", "Response headers or links changed; review.", op, loc)
                # Even when links changed, an otherwise identical header map
                # must not hide changed effective component declarations.
                if "headers" in p and p.get("headers") == q.get("headers"):
                    try:
                        if _shared_response_headers_changed(report, left, right, p["headers"], op):
                            report.emit("inconclusive", "response_header_target_changed",
                                        "Referenced header declaration changed; review consumers.", op, loc)
                    except _Unknown as exc:
                        report.emit("inconclusive", "response_header_unknown",
                                    str(exc) + "; response header unverified.", op, loc)
                # Header uncertainty must not hide independent response body
                # findings (e.g. a removed required response field).
                _content(report, left, right, p.get("content", {}), q.get("content", {}), "response", op, loc)
            except _Unknown as exc:
                report.emit("inconclusive", "response_unknown", str(exc) + "; response unverified.", op, loc)


def _paths(doc: Document) -> dict[str, Any]:
    return {k: v for k, v in doc.root["paths"].items() if not k.startswith("x-")}


def _scope_changes(report: _Report, a: dict[str, Any], b: dict[str, Any], op: Optional[tuple[str, str]]) -> None:
    for key, message in (("servers", "Server scope declaration changed; review URL templates and configuration."),
                         ("security", "Security declaration changed; review credentials and permissions.")):
        if a.get(key) != b.get(key):
            report.emit("inconclusive", key + "_scope_changed", message, op, (key,))


def compare_documents(left: Document, right: Document, *, show_identifiers: bool = False) -> dict[str, Any]:
    """Compare supported observations without claiming runtime compatibility."""
    if type(show_identifiers) is not bool:
        raise ApiError("show_identifiers must be a boolean")
    report = _Report(show_identifiers)
    if left.root["openapi"] != right.root["openapi"]:
        report.emit("inconclusive", "openapi_version_changed", "OpenAPI version changed; schema dialect semantics may differ.")
    for key in ("jsonSchemaDialect", "webhooks", "callbacks"):
        if key in left.root or key in right.root:
            report.emit("inconclusive", "outside_scope", "Document-level feature outside supported HTTP contract scope.",
                        location=(key,))
    _scope_changes(report, left.root, right.root, None)
    def schemes(doc: Document) -> Any:
        components = doc.root.get("components", {})
        return components.get("securitySchemes", {}) if isinstance(components, dict) else None
    if schemes(left) != schemes(right):
        report.emit("inconclusive", "security_schemes_changed", "Security scheme definitions changed; review authentication.")
    x, y = _paths(left), _paths(right)
    missing = x.keys() - y.keys()
    added = y.keys() - x.keys()
    templates = {_TEMPLATE.sub("{}", k): k for k in added}
    paired: dict[str, str] = {}
    for path in sorted(missing):
        rename = templates.get(_TEMPLATE.sub("{}", path))
        if rename is not None:
            paired[path] = rename
            report.emit("inconclusive", "path_template_changed", "Equivalent path template key changed; identity and client impact unverified.",
                        (path, "*"), ("path",))
        else:
            report.emit("breaking_candidate", "path_removed", "Previously documented HTTP path key removed.", (path, "*"), ("path",))
    for path in sorted(added - set(paired.values())):
        report.emit("additive", "path_added", "New documented HTTP path key.", (path, "*"), ("path",))
    operations = 0
    for path in sorted((x.keys() & y.keys()) | paired.keys()):
        names = [[name[1:-1] for name in _TEMPLATE.findall(key)] for key in (path, paired.get(path, path))]
        if path in paired and any(len(set(side)) != len(side) for side in names):
            continue  # Repeated placeholders cannot be followed by position.
        renamed = dict(zip(*names))
        if report.budget_exhausted:
            break
        try:
            p, q = left.resolve(x[path], "pathItems")[0], right.resolve(y[paired.get(path, path)], "pathItems")[0]
        except _Unknown as exc:
            report.emit("inconclusive", "path_item_unknown", str(exc) + "; operations at this path unverified.", (path, "*"))
            continue
        methods_a, methods_b = _METHODS & p.keys(), _METHODS & q.keys()
        operations += len(methods_a | methods_b)
        if operations > MAX_OPERATIONS:
            report.budget_exhausted = True
            report.emit("inconclusive", "operation_budget", "Resolved operation count exceeds comparison limit.")
            break
        for method in sorted(methods_a | methods_b):
            op = (path, method)
            if not report.consume(op):
                break
            if method not in methods_b:
                report.emit("breaking_candidate", "operation_removed", "Previously documented HTTP method removed from this path.", op)
            elif method not in methods_a:
                report.emit("additive", "operation_added", "New documented HTTP method at this path.", op)
            elif not isinstance(p[method], dict) or not isinstance(q[method], dict):
                report.emit("inconclusive", "operation_unknown", "Malformed HTTP operation.", op)
            else:
                a, b = p[method], q[method]
                _lifecycle(report, a, b, op)
                effective_a = {key: a.get(key, p.get(key, left.root.get(key))) for key in ("servers", "security")}
                effective_b = {key: b.get(key, q.get(key, right.root.get(key))) for key in ("servers", "security")}
                if any(key in scope for scope in (a, b, p, q) for key in ("servers", "security")):
                    _scope_changes(report, effective_a, effective_b, op)
                if "callbacks" in a or "callbacks" in b:
                    report.emit("inconclusive", "callbacks_unknown", "Callbacks are outside the compared HTTP scope.", op)
                _compare_params(report, left, right, p, q, a, b, op, renamed)
                _request_body(report, left, right, a, b, op)
                _responses(report, left, right, a, b, op)
    return report.result()


def compare_files(base: str, candidate: str, *, show_identifiers: bool = False) -> dict[str, Any]:
    return compare_documents(parse_document(_safe_file(base)), parse_document(_safe_file(candidate)),
                             show_identifiers=show_identifiers)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input values withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-api", description=__doc__, allow_abbrev=False)
    parser.add_argument("base", help="earlier local OpenAPI JSON file")
    parser.add_argument("candidate", help="later local OpenAPI JSON file")
    parser.add_argument("--json", action="store_true", help="versioned structured report")
    parser.add_argument("--show-identifiers", action="store_true", help="include explicit path, method and field labels")
    args = parser.parse_args(argv)
    try:
        result = compare_files(args.base, args.candidate, show_identifiers=args.show_identifiers)
    except ApiError as exc:
        print(f"coverwhy-api: {exc}", file=sys.stderr)
        return 2
    if args.json:
        output = json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False)
    else:
        counts = result["finding_counts"]
        lines = ["Advisory OpenAPI contract comparison.",
                 f"{counts['breaking_candidate']} breaking candidates; {counts['additive']} additive observations; "
                 f"{counts['inconclusive']} inconclusive observations."]
        for item in result["findings"][:20]:
            line = f"- {item['status']} / {item['scope']} / {item['location']}: {item['explanation']}"
            if "identifiers" in item:
                line += " " + json.dumps(item["identifiers"], ensure_ascii=True, separators=(",", ":"))
            lines.append(line)
        if len(result["findings"]) > 20 or result["omitted_findings"]:
            lines.append("Output limited; use --json for retained findings.")
        lines.extend(result["evidence_limits"])
        output = "\n".join(lines)
    try:
        print(output)
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
