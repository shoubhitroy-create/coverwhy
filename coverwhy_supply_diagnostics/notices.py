"""Literal license-expression choice and explicitly required notice evidence."""

from __future__ import annotations

import re
from typing import Any

from . import common as c

TERM = re.compile(
    r"(?:DocumentRef-[A-Za-z0-9.-]+:LicenseRef-[A-Za-z0-9.-]+|[A-Za-z0-9][A-Za-z0-9.-]*)\Z"
)
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]*|[()]")
Choice = frozenset[str]
Choices = set[Choice]


def expression(value: Any) -> Choices | None:
    if value is None or value in ("", "NONE", "NOASSERTION"):
        return None
    if not isinstance(value, str) or len(value) > 2048:
        raise c.EvidenceError("unsupported license expression evidence")
    matches = list(TOKEN.finditer(value))
    if not matches or len(matches) > 256:
        return None
    cursor = 0
    for m in matches:
        if value[cursor : m.start()].strip():
            return None
        if (
            cursor == m.start()
            and cursor > 0
            and value[cursor - 1] != "("
            and m.group() != ")"
            and value[cursor - 1] != ")"
            and m.group() != "("
        ):
            return None
        cursor = m.end()
    if value[cursor:].strip():
        return None
    tokens = [m.group() for m in matches]
    pos = 0

    def atom(word: str) -> str:
        if not TERM.fullmatch(word) or word.upper() in (
            "AND",
            "OR",
            "WITH",
            "NONE",
            "NOASSERTION",
        ):
            raise c.EvidenceError("unsupported license term")
        return word.lower()

    def primary(depth: int) -> Choices:
        nonlocal pos
        if depth > 16 or pos >= len(tokens):
            raise c.EvidenceError("unsupported expression nesting or incomplete term")
        word = tokens[pos]
        pos += 1
        if word == "(":
            out = disjoin(depth + 1)
            if pos >= len(tokens) or tokens[pos] != ")":
                raise c.EvidenceError("unbalanced expression")
            pos += 1
            return out
        term = atom(word)
        if pos < len(tokens) and tokens[pos] == "WITH":
            pos += 1
            if pos >= len(tokens):
                raise c.EvidenceError("missing exception term")
            term += " with " + atom(tokens[pos])
            pos += 1
        return {frozenset((term,))}

    def conjoin(depth: int) -> Choices:
        nonlocal pos
        out = primary(depth)
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            right = primary(depth)
            if len(out) * len(right) > 128:
                raise c.EvidenceError("license choice work limit")
            out = {a | b for a in out for b in right}
            if any(len(x) > 64 for x in out):
                raise c.EvidenceError("license term work limit")
        return out

    def disjoin(depth: int) -> Choices:
        nonlocal pos
        out = conjoin(depth)
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            out |= conjoin(depth)
            if len(out) > 128:
                raise c.EvidenceError("license choice work limit")
        return out

    try:
        result = disjoin(0)
    except c.EvidenceError:
        return None
    return result if pos == len(tokens) else None


def term(value: Any) -> str:
    result = expression(value)
    if result is None or len(result) != 1 or len(next(iter(result))) != 1:
        raise c.EvidenceError(
            "policy requires explicit atomic license or license-with-exception term"
        )
    return next(iter(next(iter(result))))


def terms(values: Any) -> set[str]:
    items = [term(x) for x in c.array(values, 128)]
    if len(set(items)) != len(items):
        raise c.EvidenceError("duplicate literal policy term")
    return set(items)


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data,
        {
            "schema",
            "notices_complete",
            "allowed_terms",
            "blocked_terms",
            "components",
            "notices",
        },
    )
    if d["schema"] != "coverwhy-license-notice-review-v1":
        raise c.EvidenceError("unsupported notice evidence schema")
    report = c.Report("notices")
    complete = c.boolean(d["notices_complete"])
    allowed, blocked = terms(d["allowed_terms"]), terms(d["blocked_terms"])
    if allowed & blocked:
        raise c.EvidenceError("contradictory explicit license policy")
    components = c.index(c.array(d["components"], 512))
    notice_records = c.index(c.array(d["notices"], 2000))
    for _, raw in notice_records.values():
        notice = c.obj(raw, {"id", "component", "sha256"})
        c.ident(notice["component"])
        if notice["sha256"] is not None:
            c.digest(notice["sha256"])
    for identity, (ci, raw) in components.items():
        item = c.obj(
            raw,
            {
                "id",
                "declared",
                "concluded",
                "selected_terms",
                "required_notices",
                "source_offer_required",
                "source_offer_observed",
                "artifact_sha256",
                "reviewed_artifact_sha256",
            },
        )
        declared, concluded = (
            expression(item["declared"]),
            expression(item["concluded"]),
        )
        selected = (
            None
            if item["selected_terms"] is None
            else frozenset(terms(item["selected_terms"]))
        )
        # Independent of the declared field, which is often NOASSERTION.
        if concluded and all(branch & blocked for branch in concluded):
            report.add("all_concluded_license_choices_include_blocked_policy_term", ci)
        if declared is None:
            report.add(
                "declared_license_expression_unknown_or_unsupported", ci, unknown=True
            )
        else:
            if all(branch & blocked for branch in declared):
                report.add(
                    "all_recorded_license_choices_include_blocked_policy_term", ci
                )
            elif not any(branch <= allowed for branch in declared):
                report.add(
                    "no_fully_allowed_recorded_choice_established", ci, unknown=True
                )
            if concluded is None:
                report.add(
                    "concluded_license_expression_unknown_or_unsupported",
                    ci,
                    unknown=True,
                )
            elif not declared & concluded:
                report.add(
                    "declared_and_concluded_have_no_identical_recorded_choice", ci
                )
            if selected is not None:
                if selected not in declared:
                    report.add("selected_license_terms_not_a_recorded_choice", ci)
                elif selected & blocked:
                    report.add(
                        "selected_recorded_choice_contains_blocked_policy_term", ci
                    )
        notice_ids = set()
        for ni, raw_expected in enumerate(c.array(item["required_notices"], 128), 1):
            expected = c.obj(raw_expected, {"id", "sha256"})
            key = c.ident(expected["id"])
            h = None if expected["sha256"] is None else c.digest(expected["sha256"])
            if key in notice_ids:
                raise c.EvidenceError("duplicate required notice identity")
            notice_ids.add(key)
            if key not in notice_records:
                report.add(
                    "required_notice_not_in_complete_saved_inventory"
                    if complete
                    else "required_notice_inventory_unknown",
                    ci,
                    ni,
                    unknown=not complete,
                )
                continue
            oi, record = notice_records[key]
            if record["component"] != identity:
                report.add("required_notice_mapped_to_different_component", ci, ni, oi)
            if h is not None:
                if record["sha256"] is None:
                    report.add(
                        "required_notice_digest_unknown", ci, ni, oi, unknown=True
                    )
                elif record["sha256"] != h:
                    report.add(
                        "required_notice_digest_differs_from_explicit_reference",
                        ci,
                        ni,
                        oi,
                    )
        required = c.boolean(item["source_offer_required"])
        observed = (
            None
            if item["source_offer_observed"] is None
            else c.boolean(item["source_offer_observed"])
        )
        if required and observed is False:
            report.add("explicitly_required_source_offer_record_absent", ci)
        elif required and observed is None:
            report.add("source_offer_observation_unknown", ci, unknown=True)
        current = (
            None
            if item["artifact_sha256"] is None
            else c.digest(item["artifact_sha256"])
        )
        reviewed = (
            None
            if item["reviewed_artifact_sha256"] is None
            else c.digest(item["reviewed_artifact_sha256"])
        )
        if current is None or reviewed is None:
            report.add("artifact_license_review_binding_unknown", ci, unknown=True)
        elif current != reviewed:
            report.add("recorded_license_review_bound_to_different_artifact_digest", ci)
    return report.output()
