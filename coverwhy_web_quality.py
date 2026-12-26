"""Offline accessibility and web-experience observations from saved reports."""
from __future__ import annotations

import argparse
import contextlib
import errno
import collections
import dataclasses
from decimal import Decimal, InvalidOperation, localcontext
import json
import heapq
import os
import re
import stat
import sys
import unicodedata
from typing import Any, NoReturn, Optional

MAX_BYTES = 16 * 1024 * 1024
MAX_TOKENS = 750_000
MAX_DEPTH = 64
MAX_RULES = 10_000
MAX_NODES = 50_000
MAX_AUDITS = 20_000
MAX_REFS = 50_000
MAX_TEXT = 4096
MAX_ROWS = 1000
OUTCOMES = ("violations", "passes", "incomplete", "inapplicable")
IMPACTS = ("critical", "serious", "moderate", "minor", "unspecified")
WCAG_TAGS = frozenset({
    "wcag2a", "wcag2aa", "wcag2aaa", "wcag21a", "wcag21aa", "wcag21aaa",
    "wcag22a", "wcag22aa", "wcag22aaa", "wcag2a-obsolete", "best-practice",
})
AXE_CATEGORIES = frozenset({
    "cat.aria", "cat.color", "cat.forms", "cat.keyboard", "cat.language",
    "cat.name-role-value", "cat.parsing", "cat.semantics",
    "cat.sensory-and-visual-cues", "cat.structure", "cat.tables",
    "cat.text-alternatives", "cat.time-and-media",
})
AUDIT_MODES = frozenset({"binary", "numeric", "metricSavings", "notApplicable", "manual", "informative", "error"})
PUBLIC_CATEGORIES = ("performance", "accessibility", "best-practices", "seo", "pwa")
METRICS = {
    "largest-contentful-paint": ("lcp", "millisecond"),
    "cumulative-layout-shift": ("cls", "unitless"),
    "total-blocking-time": ("tbt", "millisecond"),
}
PRIVACY = ("No page URLs, HTML, DOM snippets, messages, raw settings or check data are rendered. "
           "Report-local slots identify records. Opt-in rule/audit IDs and selectors are untrusted "
           "private text; review locally before sharing. No recorded URL or selector is opened.")
AXE_NOTE = ("Automated observations of particular rendered states, not verified DOM identity. "
            "Missing observations are not fixes; incomplete means manual review. "
            "Nonexclusive WCAG tags are rule metadata, not conformance coverage or legal compliance.")
LH_NOTE = ("Reported single-run lab measurements can include modeled timings, not field Core Web "
           "Vitals, statistical significance, or causes. Manual, informative, not-applicable, "
           "errored and absent audits are not passes. No compliance claim follows from a score.")


class WebQualityError(ValueError):
    """Curated error without input content."""


def _obj(value: Any, role: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WebQualityError(role + " must be an object")
    return value


def _list(value: Any, role: str, cap: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > cap:
        raise WebQualityError(role + " must be a bounded array")
    return value


def _text(value: Any, role: str, cap: int = MAX_TEXT) -> str:
    if (not isinstance(value, str) or not value or len(value) > cap or
            any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value)):
        raise WebQualityError(role + " must be bounded text without controls")
    return value


def _number(value: Any, role: str, minimum: Optional[Decimal] = None,
            maximum: Optional[Decimal] = None) -> Decimal:
    if type(value) is int:
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite():
        raise WebQualityError(role + " must be a finite number")
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        raise WebQualityError(role + " is outside the supported range")
    return value


def _decimal(text: str) -> Decimal:
    if len(text) > 80:
        raise WebQualityError("JSON number exceeds supported literal length")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise WebQualityError("invalid number") from None
    if not value.is_finite() or abs(int(value.as_tuple().exponent)) > 100:
        raise WebQualityError("number is outside the supported finite range")
    return value


def _delta(before: Decimal, after: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 400  # exact for bounded literal digits/exponents
        return after - before


def _constant(text: str) -> NoReturn:
    raise WebQualityError("JSON number must be finite")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise WebQualityError("duplicate JSON member")
        out[key] = value
    return out


def _preflight(raw: bytes) -> None:
    depth = tokens = 0
    quoted = escaped = False
    for ch in raw:
        if quoted:
            if escaped:
                escaped = False
            elif ch == 92:
                escaped = True
            elif ch == 34:
                quoted = False
        elif ch == 34:
            quoted = True
        elif ch in b"[{":
            depth += 1
            tokens += 1
            if depth > MAX_DEPTH:
                raise WebQualityError("JSON depth limit exceeded")
        elif ch in b"]}":
            depth -= 1
            if depth < 0:
                raise WebQualityError("invalid JSON structure")
        elif ch == 44:
            tokens += 1
        if tokens > MAX_TOKENS:
            raise WebQualityError("JSON structure limit exceeded before decoding")


def _json(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_BYTES:
        raise WebQualityError("report exceeds 16 MiB")
    _preflight(data)
    try:
        obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique,
                         parse_int=_decimal, parse_float=_decimal, parse_constant=_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise WebQualityError("invalid bounded UTF-8 JSON report") from None
    return _obj(obj, "web report")


def _typed(value: Any) -> Any:
    if isinstance(value, dict):
        return ("object", tuple((k, _typed(value[k])) for k in sorted(value)))
    if isinstance(value, list):
        return ("array", tuple(_typed(v) for v in value))
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, Decimal):
        return ("number", value)
    if value is None:
        return ("null",)
    return ("string", value)


def _read(path: str) -> bytes:
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise WebQualityError("'-' requires redirected or piped JSON")
            data = getattr(sys.stdin, "buffer", sys.stdin).read(MAX_BYTES + 1)
            return data.encode("utf-8") if isinstance(data, str) else data
        if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
            raise WebQualityError("select a local regular report or '-'")
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise WebQualityError("report must be a regular file, not a link or device")
        if before.st_size > MAX_BYTES:
            raise WebQualityError("report exceeds 16 MiB")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise WebQualityError("report changed while opening")
            data = handle.read(MAX_BYTES + 1)
            final = os.fstat(handle.fileno())
            if (before.st_size != opened.st_size or before.st_mtime_ns != opened.st_mtime_ns
                    or final.st_size != opened.st_size or final.st_mtime_ns != opened.st_mtime_ns
                    or len(data) != opened.st_size):
                raise WebQualityError("report changed while reading")
            return data
    except WebQualityError:
        raise
    except (OSError, ValueError, UnicodeError):
        raise WebQualityError("cannot read selected local report") from None


def _impact(value: Any) -> str:
    if value is None:
        return "unspecified"
    if value not in IMPACTS[:-1]:
        raise WebQualityError("unsupported axe impact")
    return str(value)


def _target(value: Any) -> tuple[Any, ...]:
    out: list[Any] = []
    for part in _list(value, "axe target", 32):
        if isinstance(part, str):
            out.append(_text(part, "axe selector"))
        elif isinstance(part, list) and part:
            out.append(tuple(_text(p, "axe shadow selector") for p in _list(part, "shadow target", 32)))
        else:
            raise WebQualityError("unsupported axe target shape")
    if not out:
        raise WebQualityError("empty axe node target")
    return tuple(out)


@dataclasses.dataclass(frozen=True)
class AxeNode:
    rule: str
    target: tuple[Any, ...]
    outcome: str
    impact: str
    tags: frozenset[str]
    rule_pos: int
    node_pos: int


@dataclasses.dataclass(frozen=True)
class AxeReport:
    version: str
    page: str
    runner: Optional[str]
    environment: Any
    environment_kind: str
    settings: Any
    rules: dict[str, frozenset[str]]
    nodes: tuple[AxeNode, ...]
    rule_counts: dict[str, int]
    notes: tuple[str, ...]


def parse_axe(data: bytes) -> AxeReport:
    root = _json(data)
    engine = _obj(root.get("testEngine"), "axe engine")
    if engine.get("name") != "axe-core":
        raise WebQualityError("unsupported axe engine")
    version = _text(engine.get("version"), "axe version", 128)
    if not re.fullmatch(r"4\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise WebQualityError("supported axe reporter shape is axe-core 4.x")
    page = _text(root.get("url"), "axe recorded page")
    notes = set()
    runner = None
    if "testRunner" in root:
        runner = _text(_obj(root["testRunner"], "axe runner").get("name"), "axe runner name")
    else:
        notes.add("runner_metadata_missing")
    env = root.get("testEnvironment")
    environment_kind = "unavailable"
    if env is None:
        notes.add("environment_metadata_missing")
    else:
        environment = _obj(env, "axe environment")
        agent = _text(environment.get("userAgent"), "axe user agent")
        environment_kind = "dom_only_jsdom" if "jsdom/" in agent.casefold() else "reported_browser_or_other"
        for key in ("windowWidth", "windowHeight"):
            _number(environment.get(key), "axe viewport", Decimal(1), Decimal(100000))
    options = root.get("toolOptions")
    if options is None:
        notes.add("tool_options_missing")
    else:
        settings = _obj(options, "axe options")
        if settings.get("reporter", "v1") not in ("v1", "v2"):
            raise WebQualityError("only structured axe v1/v2 reporter shapes are supported")
        if "resultTypes" in settings:
            types = [_text(t, "axe result type") for t in _list(settings["resultTypes"], "axe result types", 4)]
            if len(set(types)) != len(types) or any(t not in OUTCOMES for t in types):
                raise WebQualityError("invalid axe resultTypes")
            if set(types) != set(OUTCOMES):
                notes.add("axe_result_types_may_limit_node_details")
    if root.get("error"):
        notes.add("axe_reported_error")
    nodes: list[AxeNode] = []
    rules: dict[str, frozenset[str]] = {}
    counts = dict.fromkeys(OUTCOMES, 0)
    for outcome in OUTCOMES:
        seen = set()
        for pos, raw in enumerate(_list(root.get(outcome), "axe outcome rules", MAX_RULES), 1):
            row = _obj(raw, "axe rule")
            rule = _text(row.get("id"), "axe rule identifier")
            if rule in seen:
                raise WebQualityError("duplicate axe rule in one outcome group")
            seen.add(rule)
            tags = [_text(t, "axe rule tag", 128) for t in _list(row.get("tags"), "axe tags", 128)]
            if len(set(tags)) != len(tags):
                raise WebQualityError("duplicate axe tags")
            tagset = frozenset(tags)
            if rule in rules and rules[rule] != tagset:
                raise WebQualityError("axe rule tags disagree between outcome groups")
            rules[rule] = tagset
            if len(rules) > MAX_RULES:
                raise WebQualityError("axe rule limit exceeded")
            counts[outcome] += 1
            _impact(row.get("impact"))
            if row.get("error"):
                notes.add("axe_rule_reported_error")
            records = _list(row.get("nodes"), "axe nodes", MAX_NODES)
            if outcome == "inapplicable" and records:
                raise WebQualityError("inapplicable axe rule has node records")
            if outcome != "inapplicable" and not records:
                notes.add("axe_outcome_without_nodes")
            if len(nodes) + len(records) > MAX_NODES:
                raise WebQualityError("axe node limit exceeded")
            for n, record in enumerate(records, 1):
                item = _obj(record, "axe node")
                nodes.append(AxeNode(rule, _target(item.get("target")), outcome, _impact(item.get("impact")),
                                     tagset, pos, n))
    if not rules:
        notes.add("axe_no_recorded_rules")
    if counts["incomplete"]:
        notes.add("axe_manual_review_observations")
    return AxeReport(version, page, runner, _typed(env), environment_kind, _typed(options), rules, tuple(nodes), counts,
                     tuple(sorted(notes)))


def _axe_summary(report: AxeReport) -> dict[str, Any]:
    counts = collections.Counter(n.outcome for n in report.nodes)
    violations = [n for n in report.nodes if n.outcome == "violations"]
    impacts = collections.Counter(n.impact for n in violations)
    tags: collections.Counter[str] = collections.Counter()
    categories: collections.Counter[str] = collections.Counter()
    for n in violations:
        tags.update(n.tags & WCAG_TAGS)
        categories.update(n.tags & AXE_CATEGORIES)
    return {
        "rule_outcome_counts": report.rule_counts, "distinct_reported_rules": len(report.rules),
        "recorded_environment_kind": report.environment_kind,
        "node_outcome_counts": {o: counts[o] for o in OUTCOMES},
        "violation_impacts": {i: impacts[i] for i in IMPACTS},
        "violation_wcag_tag_counts_nonexclusive": dict(sorted(tags.items())),
        "violation_axe_category_counts_nonexclusive": dict(sorted(categories.items())),
        "notes": list(report.notes),
    }


def _mismatches(a: Any, b: Any, fields: tuple[tuple[str, str], ...]) -> list[str]:
    return [code for field, code in fields if getattr(a, field) != getattr(b, field)]


def _int_budget(limit: Optional[int], observed: int, reasons: list[str]) -> dict[str, Any]:
    if limit is None:
        return {"status": "not_requested", "limit": None, "observed": None}
    if type(limit) is not int or not 0 <= limit <= MAX_NODES:
        raise WebQualityError("finding budget must be a bounded nonnegative integer")
    return {"status": "inconclusive" if reasons else
            "exceeds_budget" if observed > limit else "within_reported_budget",
            "limit": limit, "observed": None if reasons else observed}


def compare_axe(
    base: AxeReport, candidate: AxeReport, *, show_identifiers: bool = False,
    confirm_comparable: bool = False, max_new_violations: Optional[int] = None,
) -> dict[str, Any]:
    mismatch = _mismatches(base, candidate, (
        ("version", "axe_version_changed"), ("page", "recorded_page_changed"),
        ("runner", "runner_changed"), ("environment", "environment_changed"),
        ("settings", "tool_options_changed"),
    ))
    limits = list(mismatch)
    if not confirm_comparable:
        limits.append("same_scan_scope_not_attested")
    if base.rules != candidate.rules:
        limits.append("reported_rule_set_or_tags_changed")
    if base.notes or candidate.notes:
        limits.append("manual_review_or_incomplete_scan_evidence")
    counts = dict.fromkeys((
        "same_at_target", "changed_at_target", "new_violation_at_matched_target",
        "no_longer_violation_at_matched_target", "repeated_violation_at_target",
        "only_in_base", "only_in_candidate", "only_in_candidate_violations",
        "ambiguous_groups", "ambiguous_base_nodes", "ambiguous_candidate_nodes",
    ), 0)
    details: list[tuple[int, int, dict[str, Any]]] = []
    aliases = {r: f"rule-{i}" for i, r in enumerate(sorted(set(base.rules) | set(candidate.rules)), 1)}
    serial = 0
    performed = not mismatch and not any(
        "axe_reported_error" in report.notes for report in (base, candidate)
    )
    if performed:
        a_map: dict[tuple[Any, ...], list[AxeNode]] = collections.defaultdict(list)
        b_map: dict[tuple[Any, ...], list[AxeNode]] = collections.defaultdict(list)
        for n in base.nodes:
            a_map[(n.rule, n.target)].append(n)
        for n in candidate.nodes:
            b_map[(n.rule, n.target)].append(n)
        a_unmatched: dict[str, list[AxeNode]] = collections.defaultdict(list)
        b_unmatched: dict[str, list[AxeNode]] = collections.defaultdict(list)

        def retain(a: list[AxeNode], b: list[AxeNode], status: str, rank: int) -> None:
            nonlocal serial
            serial += 1
            node = (a or b)[0]
            row: dict[str, Any] = {
                "rule_id": aliases[node.rule], "target_id": f"target-{serial}",
                "status": status, "base_records": len(a), "candidate_records": len(b),
            }
            for label, records in (("base", a), ("candidate", b)):
                row[label + "_refs"] = [
                    {"outcome": n.outcome, "impact": n.impact,
                     "rule_position": n.rule_pos, "node_position": n.node_pos}
                    for n in records[:8]
                ]
                if show_identifiers:
                    row["private_" + label + "_targets"] = [n.target for n in records[:8]]
            if show_identifiers:
                row["rule"] = node.rule
            retained = (rank, -serial, row)
            if len(details) < MAX_ROWS:
                heapq.heappush(details, retained)
            elif retained[:2] > details[0][:2]:
                heapq.heapreplace(details, retained)

        def ambiguous(a: list[AxeNode], b: list[AxeNode], status: str) -> None:
            counts["ambiguous_groups"] += 1
            counts["ambiguous_base_nodes"] += len(a)
            counts["ambiguous_candidate_nodes"] += len(b)
            retain(a, b, status, 3)

        for key in sorted(a_map.keys() | b_map.keys(),
                          key=lambda k: (k[0], json.dumps(k[1], ensure_ascii=True))):
            a, b = a_map.get(key, []), b_map.get(key, [])
            if len(a) > 1 or len(b) > 1:
                ambiguous(a, b, "ambiguous_duplicate_target")
            elif a and b:
                af, bf = a[0], b[0]
                old_v, new_v = af.outcome == "violations", bf.outcome == "violations"
                changed = (af.outcome, af.impact, af.tags) != (bf.outcome, bf.impact, bf.tags)
                counts["changed_at_target" if changed else "same_at_target"] += 1
                if old_v and new_v:
                    counts["repeated_violation_at_target"] += 1
                    retain(a, b, "changed_repeated_violation" if changed else "repeated_violation", 2)
                elif new_v:
                    counts["new_violation_at_matched_target"] += 1
                    retain(a, b, "new_violation_at_matched_target", 5)
                elif old_v:
                    counts["no_longer_violation_at_matched_target"] += 1
                    retain(a, b, "no_longer_violation_at_matched_target", 3)
                elif changed:
                    retain(a, b, "changed_at_target", 1)
            else:
                a_unmatched[key[0]].extend(a)
                b_unmatched[key[0]].extend(b)
        for rule in sorted(a_unmatched.keys() | b_unmatched.keys()):
            a, b = a_unmatched.get(rule, []), b_unmatched.get(rule, [])
            if a and b:
                ambiguous(a, b, "ambiguous_unmatched_targets_same_rule")
            elif a:
                for n in a:
                    counts["only_in_base"] += 1
                    retain([n], [], "only_in_base", 1)
            else:
                for n in b:
                    counts["only_in_candidate"] += 1
                    counts["only_in_candidate_violations"] += n.outcome == "violations"
                    retain([], [n], "only_in_candidate", 4 if n.outcome == "violations" else 1)
        if counts["ambiguous_groups"]:
            limits.append("ambiguous_rule_node_identity")
    details.sort(key=lambda entry: entry[:2], reverse=True)
    observed = counts["new_violation_at_matched_target"] + counts["only_in_candidate_violations"]
    return {
        "schema_version": 1, "mode": "axe", "advisory_only": True, "scope_verified": False,
        "scope_attested_by_user": confirm_comparable, "identity_comparison_performed": performed,
        "base": _axe_summary(base), "candidate": _axe_summary(candidate),
        "counts": counts if performed else None,
        "rule_ids_only_in_base": len(set(base.rules) - set(candidate.rules)),
        "rule_ids_only_in_candidate": len(set(candidate.rules) - set(base.rules)),
        "comparability_limits": limits, "changes": [row for _, _, row in details[:MAX_ROWS]],
        "omitted_detail_rows": max(0, serial - len(details)),
        "budget": _int_budget(max_new_violations, observed, limits),
        "interpretation": AXE_NOTE, "privacy": PRIVACY,
    }


@dataclasses.dataclass(frozen=True)
class Audit:
    mode: str
    score: Optional[Decimal]
    value: Optional[Decimal]
    unit: Optional[str]
    position: int

    @property
    def state(self) -> str:
        if self.mode == "binary":
            return "passed" if self.score == 1 else "failed"
        return {"numeric": "scored_numeric", "metricSavings": "scored_metric_savings",
                "notApplicable": "not_applicable", "manual": "manual",
                "informative": "informative", "error": "error"}[self.mode]


@dataclasses.dataclass(frozen=True)
class LighthouseReport:
    version: str
    urls: tuple[Optional[str], ...]
    device: Optional[str]
    gather_mode: Optional[str]
    throttling: Optional[str]
    settings: Any
    environment: Any
    calibration: Optional[Decimal]
    audits: dict[str, Audit]
    categories: dict[str, tuple[Optional[Decimal], dict[str, Decimal]]]
    notes: tuple[str, ...]


def _score(value: Any) -> Optional[Decimal]:
    return None if value is None else _number(value, "Lighthouse score", Decimal(0), Decimal(1))


def parse_lighthouse(data: bytes) -> LighthouseReport:
    root = _json(data)
    version = _text(root.get("lighthouseVersion"), "Lighthouse version", 128)
    match = re.fullmatch(r"([0-9]{1,2})\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", version)
    if match is None or not 6 <= int(match[1]) <= 13:
        raise WebQualityError("supported LHR major versions are 6–13 with compatible fields")
    urls = tuple(_text(root[name], "Lighthouse page URL") if root.get(name) is not None else None
                 for name in ("requestedUrl", "finalUrl", "mainDocumentUrl", "finalDisplayedUrl"))
    notes = set()
    if urls[0] is None or not any(urls[1:]):
        notes.add("page_metadata_incomplete")
    config = _obj(root.get("configSettings"), "Lighthouse settings")
    device = config.get("formFactor", config.get("emulatedFormFactor"))
    if device not in ("mobile", "desktop"):
        notes.add("device_unavailable")
        device = None
    if "formFactor" in config and "emulatedFormFactor" in config and config["formFactor"] != config["emulatedFormFactor"]:
        raise WebQualityError("contradictory Lighthouse device metadata")
    throttle = config.get("throttlingMethod")
    if throttle not in ("simulate", "devtools", "provided"):
        notes.add("throttling_unavailable")
        throttle = None
    elif throttle != "provided" and not isinstance(config.get("throttling"), dict):
        notes.add("throttling_parameters_missing")
    mode = root.get("gatherMode")
    if mode not in ("navigation", "timespan", "snapshot"):
        notes.add("navigation_mode_not_recorded")
        mode = None
    elif mode != "navigation":
        notes.add("non_navigation_mode")
    env = root.get("environment")
    calibration = None
    if env is None:
        notes.add("environment_missing")
        env = {}
    else:
        env = _obj(env, "Lighthouse environment")
        if env.get("benchmarkIndex") is not None:
            calibration = _number(env["benchmarkIndex"], "Lighthouse environment calibration", Decimal(0))
    # benchmarkIndex is a run observation, not a fixed setting.
    private_env = {k: v for k, v in env.items() if k != "benchmarkIndex"}
    agents = [env.get("networkUserAgent"), env.get("hostUserAgent"), root.get("userAgent")]
    if not any(value is not None for value in agents):
        notes.add("browser_user_agent_unavailable")
    for value in agents:
        if value is not None:
            _text(value, "Lighthouse user agent")
    if root.get("runtimeError") is not None:
        _obj(root["runtimeError"], "Lighthouse runtime error")
        notes.add("runtime_error")
    if "runWarnings" not in root:
        notes.add("run_warning_availability_unknown")
    if _list(root.get("runWarnings", []), "Lighthouse warnings", 1024):
        notes.add("run_warnings_present")
    audits: dict[str, Audit] = {}
    for pos, (key, raw) in enumerate(_obj(root.get("audits"), "Lighthouse audits").items(), 1):
        if pos > MAX_AUDITS:
            raise WebQualityError("Lighthouse audit limit exceeded")
        ident = _text(key, "Lighthouse audit identifier")
        row = _obj(raw, "Lighthouse audit")
        if row.get("id") != ident:
            raise WebQualityError("Lighthouse audit key and id disagree")
        display = row.get("scoreDisplayMode")
        if not isinstance(display, str) or display not in AUDIT_MODES or "score" not in row:
            raise WebQualityError("unsupported Lighthouse scoring shape")
        score = _score(row["score"])
        if display == "binary" and score not in (Decimal(0), Decimal(1)):
            raise WebQualityError("binary audit score must be zero or one")
        if display == "numeric" and score is None:
            raise WebQualityError("numeric audit has no score")
        if display == "metricSavings" and score not in (Decimal(0), Decimal("0.5"), Decimal(1)):
            raise WebQualityError("unsupported metricSavings score")
        if display in ("manual", "informative", "notApplicable", "error") and score is not None:
            raise WebQualityError("unscored audit has a contradictory score")
        if display == "error":
            notes.add("errored_audits_present")
        value = None if row.get("numericValue") is None else _number(row["numericValue"], "audit numeric value")
        unit = None if row.get("numericUnit") is None else _text(row["numericUnit"], "audit numeric unit", 128)
        audits[ident] = Audit(display, score, value, unit, pos)
    categories: dict[str, tuple[Optional[Decimal], dict[str, Decimal]]] = {}
    total_refs = 0
    for key, raw in _obj(root.get("categories"), "Lighthouse categories").items():
        ident = _text(key, "Lighthouse category identifier")
        category = _obj(raw, "Lighthouse category")
        if category.get("id", ident) != ident or "score" not in category:
            raise WebQualityError("invalid Lighthouse category identity or score")
        refs: dict[str, Decimal] = {}
        for raw_ref in _list(category.get("auditRefs"), "Lighthouse audit references", MAX_AUDITS):
            item = _obj(raw_ref, "Lighthouse audit reference")
            audit = _text(item.get("id"), "referenced audit identifier")
            if audit in refs:
                raise WebQualityError("duplicate Lighthouse category audit reference")
            refs[audit] = _number(item.get("weight"), "audit weight", Decimal(0))
            if audit not in audits:
                notes.add("referenced_audit_missing")
            total_refs += 1
            if total_refs > MAX_REFS:
                raise WebQualityError("Lighthouse audit reference limit exceeded")
        categories[ident] = (_score(category["score"]), refs)
    if not audits:
        notes.add("no_recorded_audits")
    return LighthouseReport(version, urls, device, mode, throttle, _typed(config),
                            (_typed(private_env), _typed(root.get("userAgent"))), calibration,
                            audits, categories, tuple(sorted(notes)))


def _dtext(number: Optional[Decimal]) -> Optional[str]:
    return None if number is None else str(number)


def _metric(report: LighthouseReport, key: str) -> Optional[Decimal]:
    audit = report.audits.get(key)
    if audit is None or audit.mode != "numeric" or audit.unit != METRICS[key][1]:
        return None
    return audit.value if audit.value is not None and audit.value >= 0 else None


def _lh_summary(report: LighthouseReport) -> dict[str, Any]:
    access = report.categories.get("accessibility")
    states: collections.Counter[str] = collections.Counter()
    if access:
        for key in access[1]:
            states[report.audits[key].state if key in report.audits else "absent"] += 1
    return {
        "device": report.device, "throttling_method": report.throttling, "gather_mode": report.gather_mode,
        "audit_count": len(report.audits),
        "audit_states": dict(sorted(collections.Counter(a.state for a in report.audits.values()).items())),
        "category_scores": {k: _dtext(report.categories[k][0]) for k in PUBLIC_CATEGORIES if k in report.categories},
        "other_category_count": len(set(report.categories) - set(PUBLIC_CATEGORIES)),
        "accessibility_audit_states": dict(sorted(states.items())),
        "metrics": {metric: {"value": _dtext(_metric(report, key)), "unit": unit}
                    for key, (metric, unit) in METRICS.items()},
        "notes": list(report.notes),
    }


def _metric_budget(limit: Optional[Decimal], delta: Optional[Decimal], limits: list[str]) -> dict[str, Any]:
    if limit is None:
        return {"status": "not_requested", "limit": None, "observed_delta": None}
    number = _number(limit, "metric budget", Decimal(0), Decimal("1000000000"))
    return {"status": "inconclusive" if limits or delta is None else
            "exceeds_budget" if delta > number else "within_reported_budget",
            "limit": _dtext(number), "observed_delta": None if limits else _dtext(delta)}


def compare_lighthouse(
    base: LighthouseReport, candidate: LighthouseReport, *, confirm_comparable: bool = False,
    show_identifiers: bool = False, metric_budgets: Optional[dict[str, Decimal]] = None,
    max_new_a11y_failures: Optional[int] = None,
) -> dict[str, Any]:
    mismatch = _mismatches(base, candidate, (
        ("version", "lighthouse_version_changed"), ("urls", "recorded_page_changed"),
        ("device", "device_changed"), ("gather_mode", "gather_mode_changed"),
        ("throttling", "throttling_method_changed"), ("settings", "config_settings_changed"),
        ("environment", "environment_metadata_changed"),
    ))
    limits = list(mismatch)
    if not confirm_comparable:
        limits.append("same_run_scope_not_attested")
    if base.notes or candidate.notes:
        limits.append("lighthouse_run_or_metadata_incomplete")
    performed = not mismatch and "runtime_error" not in base.notes and "runtime_error" not in candidate.notes
    if base.categories.keys() != candidate.categories.keys() or any(
        base.categories[k][1] != candidate.categories[k][1] for k in base.categories.keys() & candidate.categories.keys()
    ):
        limits.append("category_audit_scope_or_weights_changed")
    metrics = {}
    budgets = metric_budgets or {}
    if set(budgets) - {metric for metric, _ in METRICS.values()}:
        raise WebQualityError("unsupported metric budget")
    for key, (metric, unit) in METRICS.items():
        a, b = _metric(base, key), _metric(candidate, key)
        delta = _delta(a, b) if performed and a is not None and b is not None else None
        metrics[metric] = {
            "unit": unit, "base": _dtext(a), "candidate": _dtext(b), "delta": _dtext(delta),
            "status": "unavailable_or_incomparable" if delta is None else
                      "reported_increase" if delta > 0 else "reported_decrease" if delta < 0 else "same_reported_value",
            "budget": _metric_budget(budgets.get(metric), delta, limits),
        }
    rows: list[tuple[int, int, dict[str, Any]]] = []
    total_changes = 0
    counts: collections.Counter[str] = collections.Counter()
    categories = []
    a11y_limits = list(limits)
    aa, bb = base.categories.get("accessibility"), candidate.categories.get("accessibility")
    keys = set(aa[1]) if aa else set()
    if aa is None or bb is None or keys != set(bb[1]):
        a11y_limits.append("accessibility_audit_scope_unavailable_or_changed")
    new_fails = 0
    if performed:
        for key in PUBLIC_CATEGORIES:
            if key in base.categories and key in candidate.categories:
                a_score, a_refs = base.categories[key]
                b_score, b_refs = candidate.categories[key]
                delta = _delta(a_score, b_score) if a_score is not None and b_score is not None and a_refs == b_refs else None
                categories.append({"category": key, "base": _dtext(a_score), "candidate": _dtext(b_score),
                                   "delta": _dtext(delta), "same_audit_weights": a_refs == b_refs})
        for i, key in enumerate(sorted(base.audits.keys() | candidate.audits.keys()), 1):
            audit_a, audit_b = base.audits.get(key), candidate.audits.get(key)
            ast, bst = (audit_a.state if audit_a else "absent"), (audit_b.state if audit_b else "absent")
            is_a11y = key in keys and bb is not None and key in bb[1]
            if is_a11y:
                if ast == "passed" and bst == "failed":
                    new_fails += 1
                if ast in ("absent", "error") or bst in ("absent", "error") or (
                    (ast in ("passed", "failed")) != (bst in ("passed", "failed"))
                ):
                    if "accessibility_binary_audit_availability_changed" not in a11y_limits:
                        a11y_limits.append("accessibility_binary_audit_availability_changed")
            asc, bsc = audit_a.score if audit_a else None, audit_b.score if audit_b else None
            if ast == bst and asc == bsc:
                continue
            status = "binary_outcome_changed" if ast in ("passed", "failed") and bst in ("passed", "failed") else (
                "availability_changed" if ast != bst else "reported_score_changed")
            counts[status] += 1
            total_changes += 1
            row: dict[str, Any] = {
                "audit_id": f"audit-{i}", "base_position": audit_a.position if audit_a else None,
                "candidate_position": audit_b.position if audit_b else None, "status": status,
                "base_state": ast, "candidate_state": bst, "accessibility_member_both": is_a11y,
                "base_score": _dtext(asc), "candidate_score": _dtext(bsc),
            }
            if show_identifiers:
                row["audit"] = key
            rank = 4 if is_a11y and bst == "failed" else 3 if status == "availability_changed" else 1
            retained = (rank, -i, row)
            if len(rows) < MAX_ROWS:
                heapq.heappush(rows, retained)
            elif retained[:2] > rows[0][:2]:
                heapq.heapreplace(rows, retained)
        if not keys:
            a11y_limits.append("no_accessibility_audit_inventory")
    else:
        a11y_limits.append("audit_identity_comparison_unavailable")
    rows.sort(key=lambda row: row[:2], reverse=True)
    return {
        "schema_version": 1, "mode": "lighthouse", "advisory_only": True, "scope_verified": False,
        "scope_attested_by_user": confirm_comparable, "identity_comparison_performed": performed,
        "base": _lh_summary(base), "candidate": _lh_summary(candidate),
        "comparability_limits": limits, "category_changes": categories,
        "calibration_observation_changed": base.calibration != candidate.calibration,
        "audit_change_counts": dict(sorted(counts.items())) if performed else None,
        "audit_changes": [row for _, _, row in rows[:MAX_ROWS]],
        "omitted_audit_change_rows": max(0, total_changes - len(rows)),
        "metrics": metrics, "new_reported_binary_a11y_failures": new_fails if performed else None,
        "accessibility_budget_limits": a11y_limits,
        "accessibility_budget": _int_budget(max_new_a11y_failures, new_fails, a11y_limits),
        "interpretation": LH_NOTE, "privacy": PRIVACY,
    }


def _render(report: dict[str, Any]) -> str:
    lines = []
    if report["mode"] == "axe":
        a, b = report["base"]["node_outcome_counts"], report["candidate"]["node_outcome_counts"]
        lines.append(f"Observed violation nodes: {a['violations']} -> {b['violations']}; "
                     f"manual-review nodes: {a['incomplete']} -> {b['incomplete']}.")
        if report["identity_comparison_performed"]:
            c = report["counts"]
            lines.append(f"New violation at matched target: {c['new_violation_at_matched_target']}; "
                         f"candidate-only violations: {c['only_in_candidate_violations']}; "
                         f"ambiguous groups: {c['ambiguous_groups']}.")
            for row in report["changes"][:8]:
                label = json.dumps(row["rule"], ensure_ascii=True) if "rule" in row else row["rule_id"]
                lines.append(f"- {row['status']}: {label}, {row['target_id']}.")
        if report["budget"]["status"] != "not_requested":
            lines.append("Advisory violation budget: " + report["budget"]["status"] + ".")
    else:
        for name, metric in report["metrics"].items():
            lines.append(f"{name.upper()} ({metric['unit']}): {metric['base']} -> {metric['candidate']}; {metric['status']}.")
            if metric["budget"]["status"] != "not_requested":
                lines.append(f"  Advisory budget: {metric['budget']['status']}.")
        for row in report["category_changes"]:
            lines.append(f"{row['category']} recorded score: {row['base']} -> {row['candidate']}.")
        lines.append(f"New reported accessibility binary failures: {report['new_reported_binary_a11y_failures']}.")
        for row in report["audit_changes"][:8]:
            label = json.dumps(row["audit"], ensure_ascii=True) if "audit" in row else row["audit_id"]
            lines.append(f"- {label}: {row['base_state']} -> {row['candidate_state']}.")
        if report["accessibility_budget"]["status"] != "not_requested":
            lines.append("Advisory binary-audit budget: " + report["accessibility_budget"]["status"] + ".")
        if report["calibration_observation_changed"]:
            lines.append("Reported environment calibration changed; review measurement variability.")
    if not report["identity_comparison_performed"]:
        lines.append("Comparable identity changes withheld.")
    if report["comparability_limits"]:
        lines.append("Comparison limits: " + ", ".join(report["comparability_limits"]) + ".")
    lines.extend(["Use --json for retained detail.", report["interpretation"], report["privacy"]])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-web-quality: invalid arguments; see --help\n")


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine the failed buffered stream before shutdown (including Windows)."""
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # replace failed original stream intentionally
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-web-quality", description="Compare saved axe-core or Lighthouse reports.")
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("axe", "lighthouse"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("base")
        cmd.add_argument("candidate")
        cmd.add_argument("--confirm-comparable", action="store_true")
        cmd.add_argument("--show-identifiers", action="store_true")
        cmd.add_argument("--json", action="store_true")
        if mode == "axe":
            cmd.add_argument("--max-new-violations", type=int)
        else:
            cmd.add_argument("--max-lcp-increase-ms")
            cmd.add_argument("--max-cls-increase")
            cmd.add_argument("--max-tbt-increase-ms")
            cmd.add_argument("--max-new-a11y-failures", type=int)
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise WebQualityError("only one input may come from stdin")
        if args.mode == "axe":
            result = compare_axe(parse_axe(_read(args.base)), parse_axe(_read(args.candidate)),
                                 confirm_comparable=args.confirm_comparable, show_identifiers=args.show_identifiers,
                                 max_new_violations=args.max_new_violations)
        else:
            budgets = {k: _decimal(v) for k, v in (
                ("lcp", args.max_lcp_increase_ms), ("cls", args.max_cls_increase),
                ("tbt", args.max_tbt_increase_ms),
            ) if v is not None}
            result = compare_lighthouse(parse_lighthouse(_read(args.base)), parse_lighthouse(_read(args.candidate)),
                                        confirm_comparable=args.confirm_comparable, show_identifiers=args.show_identifiers,
                                        metric_budgets=budgets, max_new_a11y_failures=args.max_new_a11y_failures)
    except WebQualityError as exc:
        print("coverwhy-web-quality: " + str(exc), file=sys.stderr)
        return 2
    output = json.dumps(result, ensure_ascii=True, indent=2) if args.json else _render(result)
    pipe = _stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as exc:
        _discard_failed_stdout()
        if not _broken_stdout_error(exc, pipe):
            print("coverwhy-web-quality: cannot write report output", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
