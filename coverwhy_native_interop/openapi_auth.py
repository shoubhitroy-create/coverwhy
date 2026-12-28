"""Compare monotone declared OpenAPI authentication alternatives, not enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .common import EvidenceError, Report, identity, json_object, obj
from .openapi_ids import METHODS, VERSION

Atom = tuple[str, str, str]
Term = frozenset[Atom]
MAX_ALTERNATIVES = 64
MAX_TERMS = 256
MAX_OPERATIONS = 5000
MAX_WORK = 2_000_000


@dataclass(frozen=True)
class Auth:
    terms: tuple[Term, ...]
    schemes: frozenset[str]
    unknown: bool


def _scheme(raw: Any) -> tuple[str, set[str] | None] | None:
    if not isinstance(raw, dict) or "$ref" in raw:
        return None
    kind = raw.get("type")
    if kind == "http":
        if not isinstance(raw.get("scheme"), str) or not raw["scheme"]:
            return None
    elif kind == "apiKey":
        if (
            raw.get("in") not in ("header", "query", "cookie")
            or not isinstance(raw.get("name"), str)
            or not raw["name"]
        ):
            return None
    elif kind == "openIdConnect":
        if (
            not isinstance(raw.get("openIdConnectUrl"), str)
            or not raw["openIdConnectUrl"]
        ):
            return None
    elif kind == "oauth2":
        flows = raw.get("flows")
        if not isinstance(flows, dict) or not flows or len(flows) > 4:
            return None
        names: set[str] = set()
        for flow, descriptor in flows.items():
            if flow not in (
                "implicit",
                "password",
                "clientCredentials",
                "authorizationCode",
            ) or not isinstance(descriptor, dict):
                return None
            if flow in ("implicit", "authorizationCode") and not isinstance(
                descriptor.get("authorizationUrl"), str
            ):
                return None
            if flow in (
                "password",
                "clientCredentials",
                "authorizationCode",
            ) and not isinstance(descriptor.get("tokenUrl"), str):
                return None
            scopes = descriptor.get("scopes")
            if (
                not isinstance(scopes, dict)
                or len(scopes) > 512
                or any(not isinstance(v, str) for v in scopes.values())
            ):
                return None
            for key in scopes:
                names.add(identity(key, 256))
        return kind, names
    else:
        return None
    return kind, None


def _auth(raw: Any, schemes: dict[str, tuple[str, set[str] | None] | None]) -> Auth:
    if not isinstance(raw, list) or len(raw) > MAX_ALTERNATIVES:
        raise EvidenceError("invalid security requirement alternatives")
    if not raw:
        return Auth((frozenset(),), frozenset(), False)
    terms: list[Term] = []
    references: set[str] = set()
    unknown = False
    for item in raw:
        if not isinstance(item, dict) or len(item) > 32:
            raise EvidenceError("invalid security requirement")
        atoms: set[Atom] = set()
        for name, scopes in item.items():
            name = identity(name, 256)
            references.add(name)
            if not isinstance(scopes, list) or len(scopes) > 128:
                raise EvidenceError("invalid requested scope list")
            requested = [identity(value, 256) for value in scopes]
            if len(set(requested)) != len(requested):
                raise EvidenceError("duplicate requested scope")
            scheme = schemes.get(name)
            if scheme is None:
                unknown = True
            else:
                kind, known_scopes = scheme
                if (kind not in ("oauth2", "openIdConnect") and requested) or (
                    known_scopes is not None and not set(requested) <= known_scopes
                ):
                    unknown = True
            atoms.add(("scheme", name, ""))
            atoms.update(("scope", name, scope) for scope in requested)
            if len(atoms) > MAX_TERMS:
                raise EvidenceError("security conjunction bound")
        terms.append(frozenset(atoms))
    # The empty object is an explicitly anonymous alternative. Do not assume a
    # malformed alternative is harmless; the unknown bit remains independent.
    return Auth(tuple(terms), frozenset(references), unknown)


def parse(
    raw: bytes,
) -> tuple[dict[tuple[str, str], tuple[int, Auth]], dict[str, Any], int]:
    doc = json_object(raw)
    if not isinstance(doc.get("openapi"), str) or not VERSION.fullmatch(doc["openapi"]):
        raise EvidenceError("unsupported OpenAPI version")
    info = obj(doc.get("info"))
    identity(info.get("title"))
    identity(info.get("version"))
    paths = obj(doc.get("paths"))
    components = obj(doc.get("components", {}))
    schemes = obj(components.get("securitySchemes", {}))
    if len(schemes) > 512:
        raise EvidenceError("security scheme count")
    definitions = {name: _scheme(value) for name, value in schemes.items()}
    inherited = _auth(doc.get("security", []), definitions)
    result: dict[tuple[str, str], tuple[int, Auth]] = {}
    unreviewed = (
        int(bool(doc.get("webhooks")))
        + int(bool(components.get("pathItems")))
        + int(bool(components.get("callbacks")))
    )
    auth_work = 0
    for path, path_item in paths.items():
        if path.startswith("x-"):
            continue
        if not identity(path).startswith("/"):
            raise EvidenceError("invalid inline path identity")
        item = obj(path_item)
        if "$ref" in item or "security" in item:
            # There is no Path Item security declaration in this subset.
            # Do not silently inherit across unresolved or nonstandard scope.
            unreviewed += 1
            continue
        for method, operation in item.items():
            if method not in METHODS:
                if method not in (
                    "summary",
                    "description",
                    "servers",
                    "parameters",
                ) and not method.startswith("x-"):
                    raise EvidenceError("unsupported path item field")
                continue
            op = obj(operation)
            if op.get("callbacks"):
                unreviewed += 1
            value = (
                _auth(op["security"], definitions) if "security" in op else inherited
            )
            auth_work += sum(len(term) + 1 for term in value.terms)
            if len(result) >= MAX_OPERATIONS or auth_work > MAX_WORK:
                raise EvidenceError("security operation work budget")
            result[path, method] = len(result) + 1, value
    return result, schemes, unreviewed


def allowed_implies(a: Auth, b: Auth) -> bool:
    # In this deliberately narrow declaration model, an alternative is the
    # conjunction of present scheme/scope atoms. Each old conjunction implies
    # the new disjunction exactly iff it contains at least one new conjunction.
    return all(any(other <= term for other in b.terms) for term in a.terms)


def _anonymous_change(r: Report, a: Auth, b: Auth, oi: int, ni: int) -> None:
    # An alternative with no requirement always succeeds, so gaining or losing
    # it decides the direction whatever the named schemes mean.
    before, after = (any(not term for term in auth.terms) for auth in (a, b))
    if before != after:
        r.add(
            "declared_auth_alternatives_widened_in_literal_presence_model"
            if after
            else "declared_auth_alternatives_narrowed_in_literal_presence_model",
            oi,
            ni,
        )


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, old_schemes, old_unknown = parse(old_raw)
    new, new_schemes, new_unknown = parse(new_raw)
    r = Report("openapi-auth")
    for side, operations, skipped in ((1, old, old_unknown), (2, new, new_unknown)):
        for _, (slot, auth) in operations.items():
            if auth.unknown:
                r.add(
                    "declared_security_scheme_or_requested_scope_unreviewed",
                    side,
                    slot,
                    uncertain=True,
                )
        for _ in range(skipped):
            r.add(
                "non_inline_or_non_path_security_scope_unreviewed", side, uncertain=True
            )
    changed_schemes = {
        name
        for name in old_schemes.keys() & new_schemes.keys()
        if old_schemes[name] != new_schemes[name]
    }
    work = compared = 0
    if not same:
        r.add("declared_auth_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        for key, (oi, a) in old.items():
            if key not in new:
                r.add(
                    "prior_inline_operation_not_observed_for_auth_comparison",
                    oi,
                    uncertain=True,
                )
                continue
            ni, b = new[key]
            if a.unknown or b.unknown:
                _anonymous_change(r, a, b, oi, ni)
                r.add(
                    "paired_operation_declared_auth_unreviewed", oi, ni, uncertain=True
                )
                continue
            if a.schemes & b.schemes & changed_schemes:
                _anonymous_change(r, a, b, oi, ni)
                r.add(
                    "shared_security_scheme_definition_changed_comparability_unknown",
                    oi,
                    ni,
                    uncertain=True,
                )
                continue
            atom_bound = (
                max((len(term) for term in (*a.terms, *b.terms)), default=0) + 1
            )
            work += 2 * len(a.terms) * len(b.terms) * atom_bound
            if work > MAX_WORK:
                raise EvidenceError("auth comparison work budget")
            old_new = allowed_implies(a, b)
            new_old = allowed_implies(b, a)
            compared += 1
            if old_new and not new_old:
                r.add(
                    "declared_auth_alternatives_widened_in_literal_presence_model",
                    oi,
                    ni,
                )
            elif new_old and not old_new:
                r.add(
                    "declared_auth_alternatives_narrowed_in_literal_presence_model",
                    oi,
                    ni,
                )
            elif not (old_new or new_old):
                r.add("declared_auth_alternatives_changed_incomparable", oi, ni)
        for key, (ni, _) in new.items():
            if key not in old:
                r.add(
                    "candidate_inline_operation_not_observed_for_auth_comparison",
                    ni,
                    uncertain=True,
                )
    return r.result(
        inline_operation_counts=[len(old), len(new)],
        compared_operations=compared,
        scope_attested_by_caller=same,
        actual_authentication_or_authorization_verified=False,
    )
