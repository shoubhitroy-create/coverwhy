"""Offline review policy for explicit saved Trivy/OSV comparison observations.

Review selection, reported fix-reference filtering and expiring local
exceptions are advisory. No scan, remediation, actual risk determination,
automated suppression edits or gate. All reports remain local and withhold
private identities, manifest reasons and raw records.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any, NoReturn, Optional, Sequence

import coverwhy_security_changes as observations

MAX_MANIFEST_BYTES = 512 * 1024
MAX_ENTRIES = 1_000
MAX_DETAILS = 2_000
MAX_POSITIONS = 8
_SEVERITIES = frozenset(("HIGH", "CRITICAL"))
_STATES = ("newly_reported", "preexisting", "absent_observation", "inconclusive")
_ACTIONS = ("review_requested", "provisional_match_inconclusive_scope", "inconclusive_severity",
            "inconclusive_scope", "suppressed_by_local_manifest", "preexisting_outside_selection",
            "severity_filter_excluded", "fix_reference_filter_excluded", "not_candidate_observation")
_SCOPE_NOTE = ("Eligibility requires explicit caller attestation of comparable target, scanner settings, "
               "filters, database policy and complete saved reports, plus no known import/scope limitations. "
               "The tool cannot independently prove these claims.")
_FIX_NOTE = ("'Only fixable' means a fixed-version reference was recorded by the scanner/advisory, "
             "not that a fix is available, installable, tested or applicable. Missing references do not mean no fix exists.")
_SEVERITY_NOTE = ("Only explicit reported HIGH or CRITICAL labels can match the severity policy. "
                  "Numeric scores are shown separately and never converted into a label or risk estimate.")
_SUPPRESSION_NOTE = ("A local exception selects an exact observed scanner, target, package identity, installed-version "
                     "string and advisory ID/explicit alias. It is never a proof of remediation, approval or reduced risk.")
_PRIVACY_NOTE = ("Private target names, package names, versions, advisory identifiers, URLs, original records and "
                 "manifest reasons are withheld. Source positions and counts can still be sensitive; review before sharing.")


class PolicyError(ValueError):
    """Fixed diagnostic; never include manifest contents or private identifiers."""


def _object(value: Any, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise PolicyError("Unexpected suppression manifest field set.")
    return value


def _date(value: Any) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise PolicyError("Use an explicit YYYY-MM-DD date.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise PolicyError("Invalid calendar date.") from None


def _required(value: Any, limit: int = 1024) -> str:
    try:
        return observations._identity(value, limit)
    except observations.MissingIdentity:
        raise PolicyError("Missing or invalid exact suppression identity or reason.") from None


def _optional(value: Any) -> str:
    # Empty string is an explicit assertion the scanner field was not present.
    if not isinstance(value, str):
        raise PolicyError("Optional suppression identity fields must be strings, empty when absent.")
    return "" if value == "" else _required(value)


@dataclass(frozen=True)
class Suppression:
    scanner: str
    target: tuple[str, ...]
    package: tuple[str, ...]
    version: str
    advisory_id: str
    expires_on: date
    # Reason is validated but intentionally not retained; it never appears
    # in reports or matching. Exact identity and expiry are sufficient.
    position: int

    @property
    def key(self) -> tuple[Any, ...]:
        return self.scanner, self.target, self.package, self.version, self.advisory_id


@dataclass(frozen=True)
class Selection:
    observations: str = "new"
    severities: frozenset[str] = _SEVERITIES
    fix_reference: str = "any"

    def __post_init__(self) -> None:
        if (self.observations not in ("new", "all") or not self.severities or
                not self.severities <= _SEVERITIES or self.fix_reference not in ("any", "present", "not-reported")):
            raise PolicyError("Unsupported review selection.")


def parse_suppressions(data: Any) -> tuple[Suppression, ...]:
    """Validate exact manifest identity fields. No wildcard or fuzzy matching."""
    root = _object(data, {"schema_version", "entries"})
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise PolicyError("Unsupported suppression manifest version.")
    rows = root["entries"]
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise PolicyError("Expected a suppression entry array with at most 1,000 entries.")
    result = []
    seen = set()
    for index, raw in enumerate(rows, 1):
        row = _object(raw, {"scanner", "target", "package", "installed_version",
                            "advisory_id", "expires_on", "reason"})
        scanner = row["scanner"]
        version = _required(row["installed_version"], 240)
        _required(row["reason"], 2048)
        try:
            vid = observations._id(row["advisory_id"])
        except observations.MissingIdentity:
            raise PolicyError("Invalid exact advisory identifier in suppression.") from None
        expiry = _date(row["expires_on"])
        target_key: tuple[str, ...]
        if scanner == "trivy":
            scope = _object(row["target"], {"artifact_type", "class", "type", "target"})
            kind = _required(scope["class"], 128)
            if kind not in ("os-pkgs", "lang-pkgs"):
                raise PolicyError("Unsupported Trivy suppression target class.")
            package = _object(row["package"], {"ecosystem", "name", "package_path", "purl"})
            ecosystem = _required(package["ecosystem"], 128)
            target_type = _required(scope["type"], 128)
            if ecosystem != target_type:
                raise PolicyError("Trivy package ecosystem and target type must agree.")
            target_key = (_required(scope["artifact_type"], 128), kind, target_type, _required(scope["target"], 2048))
            location = _optional(package["package_path"])
        elif scanner == "osv":
            scope = _object(row["target"], {"source_type", "source_path"})
            kind = _required(scope["source_type"], 128)
            if kind not in observations._KINDS:
                raise PolicyError("Unsupported OSV suppression source type.")
            target_key = (kind, _required(scope["source_path"], 2048))
            package = _object(row["package"], {"ecosystem", "name", "os_package_name", "purl"})
            ecosystem = _required(package["ecosystem"], 240)
            location = _optional(package["os_package_name"])
        else:
            raise PolicyError("Unsupported suppression scanner.")
        try:
            purl = observations._purl(_optional(package["purl"]), version)
        except observations.MissingIdentity:
            raise PolicyError("Invalid or contradictory suppression PURL.") from None
        package_key = (ecosystem, _required(package["name"]), location, purl)
        entry = Suppression(scanner, target_key, package_key, version, vid, expiry, index)
        if entry.key in seen:
            raise PolicyError("Duplicate exact suppression identity.")
        seen.add(entry.key)
        result.append(entry)
    return tuple(result)


@dataclass
class _Group:
    scope_index: int
    group_index: int
    state: str
    scope_key: Optional[tuple[str, ...]]
    before: list[observations.Finding]
    candidate: list[observations.Finding]

    @property
    def key(self) -> tuple[int, int]:
        return self.scope_index, self.group_index


def _groups(base: observations.ScanReport, candidate: observations.ScanReport) -> list[_Group]:
    # Use the frozen comparator's exact scope pairing and alias components;
    # the public bounded detail rows alone cannot drive whole-report policies.
    result = []
    for scope_index, (left, right, reason) in enumerate(observations._scope_pairs(base, candidate), 1):
        before = left.findings if left is not None else []
        after = right.findings if right is not None else []
        for group_index, (old, new) in enumerate(observations._clusters(before, after), 1):
            state = ("inconclusive" if reason != "matching" else "preexisting" if old and new else
                     "newly_reported" if new else "absent_observation")
            result.append(_Group(scope_index, group_index, state, right.key if right is not None else None, old, new))
    return result


def _eligibility(base: observations.ScanReport, candidate: observations.ScanReport,
                 comparison: dict[str, Any], attested: bool) -> tuple[bool, list[str]]:
    reasons = []
    if not attested:
        reasons.append("caller_attestation_missing")
    scopes = comparison["recorded_scope_counts"]
    if not comparison["scope_rows"]:
        reasons.append("no_recorded_targets")
    if scopes.get("unavailable", 0):
        reasons.append("recorded_scope_unavailable")
    if base.issues or candidate.issues:
        reasons.append("import_limitations_present")
    if any(report.input_findings != sum(len(t.findings) for t in report.targets)
           for report in (base, candidate)):
        reasons.append("not_all_supported_records_imported")
    return not reasons, reasons


def _matches(scanner: str, groups: list[_Group], entries: tuple[Suppression, ...]) -> tuple[
        dict[int, set[tuple[int, int]]], dict[tuple[int, int], set[int]]]:
    # Match against the candidate's explicit IDs/aliases for the exact version
    # and package, not the baseline's aliases or a text search across records.
    wanted = {entry.key: entry.position for entry in entries}
    entry_groups: dict[int, set[tuple[int, int]]] = defaultdict(set)
    group_entries: dict[tuple[int, int], set[int]] = defaultdict(set)
    if not wanted:
        return entry_groups, group_entries
    for group in groups:
        if group.scope_key is None:
            continue
        for row in group.candidate:
            for advisory_id in row.identities:
                key = (scanner, group.scope_key, row.package, row.version, advisory_id)
                index = wanted.get(key)
                if index is not None:
                    entry_groups[index].add(group.key)
                    group_entries[group.key].add(index)
    return entry_groups, group_entries


def _manifest_state(groups: list[_Group], entries: tuple[Suppression, ...], as_of: Optional[date],
                    scanner: str) -> tuple[dict[int, dict[str, Any]], dict[tuple[int, int], int]]:
    matches, reverse = _matches(scanner, groups, entries)
    by_key = {group.key: group for group in groups}
    manifest = {}
    active = {}
    for entry in entries:
        assert as_of is not None  # explicit date required before calling
        matched_groups = matches.get(entry.position, set())
        expired = as_of > entry.expires_on
        match_status = "unmatched"
        if len(matched_groups) > 1:
            match_status = "ambiguous"
        elif len(matched_groups) == 1:
            key = next(iter(matched_groups))
            group = by_key[key]
            # One exception must not silently suppress a multi-version group
            # or conflict with a second exception that matches via alias.
            # Groups join aliases from both reports, so the candidate's own records must
            # also form one alias group: a baseline alias alone links nothing here.
            ambiguous = (len(reverse[key]) > 1 or len({row.version for row in group.candidate}) != 1
                         or len(observations._clusters([], group.candidate)) != 1)  # Slowest check last.
            match_status = "ambiguous" if ambiguous else "matched"
            if not expired and not ambiguous:
                active[key] = entry.position
        manifest[entry.position] = {
            "entry_position": entry.position, "expiry_status": "expired" if expired else "active",
            "expires_on": entry.expires_on.isoformat(), "match_status": match_status,
            "matching_groups": [{"scope_index": scope, "group_index": group}
                                for scope, group in sorted(matched_groups)[:MAX_POSITIONS]],
            "omitted_matching_groups": max(0, len(matched_groups) - MAX_POSITIONS),
            "application_status": ("not_applied_expired" if expired else f"not_applied_{match_status}"),
        }
    return manifest, active


def _candidate_facts(group: _Group) -> dict[str, Any]:
    # Same safe projection as base comparator. No identifiers/paths or raw
    # fixed-version values are included.
    return observations._facts(group.candidate, False)


def _decision(group: _Group, facts: dict[str, Any], selection: Selection,
              eligible: bool, active_entry: Optional[int]) -> tuple[str, str, Optional[bool], list[str]]:
    if not group.candidate:
        return "not_candidate_observation", "not_applicable", None, []
    labels = set(facts["severity_labels"])
    matching = sorted(labels & selection.severities)
    severity = "matches" if matching else "unknown" if "UNKNOWN" in labels else "not_selected"
    recorded = facts["fixed_reference_recorded"]
    fix_matches = (selection.fix_reference == "any" or
                   selection.fix_reference == "present" and recorded or
                   selection.fix_reference == "not-reported" and not recorded)
    if group.state == "inconclusive":
        return "inconclusive_scope", severity, fix_matches, matching
    if group.state == "preexisting" and selection.observations == "new":
        return "preexisting_outside_selection", severity, fix_matches, matching
    if not fix_matches:
        return "fix_reference_filter_excluded", severity, fix_matches, matching
    if severity == "unknown":
        return "inconclusive_severity", severity, fix_matches, matching
    if severity != "matches":
        return "severity_filter_excluded", severity, fix_matches, matching
    if not eligible:
        return "provisional_match_inconclusive_scope", severity, fix_matches, matching
    if active_entry is not None:
        return "suppressed_by_local_manifest", severity, fix_matches, matching
    return "review_requested", severity, fix_matches, matching


def review_policy(base: observations.ScanReport, candidate: observations.ScanReport,
                  selection: Selection = Selection(), suppressions: tuple[Suppression, ...] = (),
                  as_of: Optional[date] = None, attest_scope: bool = False) -> dict[str, Any]:
    """Review recorded vulnerability groups using explicit filters and exceptions.

    The caller's attestation and absence of known limitations are eligibility
    conditions, not independent proof that scanner coverage is complete.
    """
    if suppressions and type(as_of) is not date:
        raise PolicyError("An explicit as-of date is required for a suppression manifest.")
    if as_of is not None and type(as_of) is not date:
        raise PolicyError("An explicit calendar as-of date is required.")
    if type(attest_scope) is not bool:
        raise PolicyError("Scope attestation must be explicit.")
    comparison = observations.compare_reports(base, candidate)
    eligible, scope_reasons = _eligibility(base, candidate, comparison, attest_scope)
    groups = _groups(base, candidate)
    manifest, active = _manifest_state(groups, suppressions, as_of, candidate.scanner)
    states = Counter({k: 0 for k in _STATES})
    decisions = Counter({k: 0 for k in _ACTIONS})
    fact_counts: Counter[str] = Counter()
    # Bounded detail retention by review attention, not inferred risk.
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    retained = 0
    rank = {action: i for i, action in enumerate(_ACTIONS)}
    for group in groups:
        facts = _candidate_facts(group)
        entry = active.get(group.key)
        action, severity, fix_matches, selected = _decision(group, facts, selection, eligible, entry)
        states[group.state] += 1
        decisions[action] += 1
        if group.candidate:
            fact_counts["candidate_groups"] += 1
            fact_counts["candidate_groups_with_reported_fix_reference" if facts["fixed_reference_recorded"]
                        else "candidate_groups_without_reported_fix_reference"] += 1
            fact_counts[f"candidate_label_{severity}"] += 1
        if entry is not None:
            if action == "suppressed_by_local_manifest":
                application = "applied_to_review_selection"
            elif not eligible or group.state == "inconclusive":
                application = "not_applied_inconclusive_scope"
            else:
                application = "matched_not_selected"
            manifest[entry]["application_status"] = application
        detail = {
            "scope_index": group.scope_index, "group_index": group.group_index,
            "observation_state": group.state, "review_status": action,
            "candidate": facts, "base_source_positions": [list(row.pointer) for row in group.before[:MAX_POSITIONS]],
            "base_record_count": len(group.before), "severity_filter": severity,
            "matched_explicit_labels": selected, "fix_reference_filter_matches": fix_matches,
            "applied_suppression_position": entry if action == "suppressed_by_local_manifest" else None,
        }
        if retained < MAX_DETAILS:
            buckets[action].append(detail)
            retained += 1
        else:
            # Keep at most MAX_DETAILS across all attention categories. A later
            # more relevant observation can displace the last lowest-ranked row.
            lowest = next(kind for kind in reversed(_ACTIONS) if buckets[kind])
            if rank[action] < rank[lowest]:
                buckets[lowest].pop()
                buckets[action].append(detail)
    # Prove the policy enumeration uses the complete frozen comparison semantics,
    # even when the comparator's public detail list was truncated.
    ground = comparison["status_counts"]
    expected = {"newly_reported": ground["new"], "preexisting": ground["unchanged"] + ground["version_changed"] +
                ground["metadata_changed"], "absent_observation": ground["absent"], "inconclusive": ground["scope_unavailable"]}
    if dict(states) != expected:
        raise PolicyError("Comparator and review policy observation accounting disagree.")
    if not eligible or decisions["inconclusive_severity"]:
        result = "inconclusive"
    elif decisions["review_requested"]:
        result = "matching_observations_to_review"
    else:
        result = "no_unsuppressed_matching_observations"
    # Ensure no raw suppression matching identity or reason ever appears.
    manifest_rows = [manifest[index] for index in sorted(manifest)]
    details = [row for action in _ACTIONS for row in buckets[action]][:MAX_DETAILS]
    return {
        "schema_version": 1, "advisory_only": True, "scanner": candidate.scanner,
        "review_result": result, "selection": {"observations": selection.observations,
                                               "severity_labels": sorted(selection.severities),
                                               "fix_reference": selection.fix_reference},
        "scope_attested_by_caller": attest_scope, "comparison_eligible_for_advisory": eligible,
        "scope_eligibility_limits": scope_reasons, "recorded_scope_counts": comparison["recorded_scope_counts"],
        "base_import_limitations": comparison["base"]["issues"], "candidate_import_limitations": comparison["candidate"]["issues"],
        "observation_counts": dict(states), "review_counts": dict(decisions), "candidate_evidence_counts": dict(sorted(fact_counts.items())),
        "suppression_as_of": as_of.isoformat() if as_of is not None else None,
        "suppression_counts": {"expiry": dict(sorted(Counter(row["expiry_status"] for row in manifest_rows).items())),
                               "match": dict(sorted(Counter(row["match_status"] for row in manifest_rows).items())),
                               "application": dict(sorted(Counter(row["application_status"] for row in manifest_rows).items()))},
        "suppression_entries": manifest_rows, "details": details, "omitted_details": len(groups) - len(details),
        "interpretation": [_SCOPE_NOTE, _FIX_NOTE, _SEVERITY_NOTE, _SUPPRESSION_NOTE, _PRIVACY_NOTE,
                           "New and absent are scanner-observation changes, never proof of introduced or fixed vulnerabilities. "
                           "A review result is not a CI gate, security assurance or legal conclusion."],
    }


def render_text(report: dict[str, Any]) -> str:
    lines = ["Security observation review (advisory only; not a security gate).",
             f"Review result: {report['review_result']}.",
             f"Comparable scope attested: {str(report['scope_attested_by_caller']).lower()}; "
             f"eligible for advisory: {str(report['comparison_eligible_for_advisory']).lower()}.",
             "Observed groups: " + ", ".join(f"{k}={v}" for k, v in report["observation_counts"].items()),
             "Review counts: " + ", ".join(f"{k}={v}" for k, v in report["review_counts"].items()),
             "Review selection: " + report["selection"]["observations"] + "; labels " +
             ", ".join(report["selection"]["severity_labels"]) + "; fixed-version reference " +
             report["selection"]["fix_reference"] + "."]
    if report["scope_eligibility_limits"]:
        lines.append("Eligibility limitations: " + ", ".join(report["scope_eligibility_limits"]))
    if report["suppression_as_of"] is not None:
        lines.append("Suppression review as of " + report["suppression_as_of"] + ".")
    for kind, values in report["suppression_counts"].items():
        if values:
            lines.append(f"Suppression {kind}: " + ", ".join(f"{k}={v}" for k, v in values.items()))
    attention = sorted(report["suppression_entries"],
                       key=lambda row: (row["expiry_status"] != "expired",
                                        row["match_status"] == "matched", row["entry_position"]))
    for row in attention[:10]:
        lines.append(f"  Manifest entry {row['entry_position']}: {row['expiry_status']}, "
                     f"{row['match_status']}, {row['application_status']}.")
    if len(report["suppression_entries"]) > 10:
        lines.append("  Additional manifest entries in JSON.")
    lines.append("First review observations (source positions in saved reports):")
    for row in report["details"][:10]:
        facts = row["candidate"]
        lines.append(f"  scope {row['scope_index']} group {row['group_index']}: "
                     f"{row['observation_state']}, {row['review_status']}; "
                     f"candidate positions {facts['source_positions']}, "
                     f"reported labels {', '.join(facts['severity_labels']) or 'none recorded'}, "
                     f"fixed-version reference {'recorded' if facts['fixed_reference_recorded'] else 'not recorded'}.")
        if facts["reported_max_score"] is not None:
            lines.append(f"    Explicit numeric score: {facts['reported_max_score']} (not a severity label).")
    lines.extend(report["interpretation"])
    return "\n".join(lines)


def read_suppressions(path: str) -> tuple[Suppression, ...]:
    # Reuse the audited bounded local file path handling from the frozen
    # analyzer. Enforce the smaller manifest cap and strict JSON key handling.
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise PolicyError("Pipe a local suppression JSON manifest or specify its filename.")
            raw = sys.stdin.buffer.read(MAX_MANIFEST_BYTES + 1)
        else:
            # The existing analyzer performs regular-file, URL/device and
            # open-race checks. A smaller cap applies to accepted manifests.
            raw = observations._read(path)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise PolicyError("Suppression manifest exceeds 512 KiB.")
        observations._preflight(raw)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=observations._pairs,
                          parse_int=observations._number, parse_constant=observations._no_constant)
    except PolicyError:
        raise
    except (observations.ReportError, OSError, ValueError, RecursionError, ArithmeticError):
        raise PolicyError("Cannot read a valid bounded local suppression JSON manifest.") from None
    return parse_suppressions(data)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-security-policy: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-security-policy", description=__doc__)
    parser.add_argument("base", help="saved baseline scanner JSON")
    parser.add_argument("candidate", help="saved candidate scanner JSON")
    parser.add_argument("--observations", choices=("new", "all"), default="new", help="include candidate preexisting groups with all")
    parser.add_argument("--severity", choices=("HIGH", "CRITICAL"), action="append", help="exact reported label (default HIGH and CRITICAL)")
    parser.add_argument("--fix-reference", choices=("any", "present", "not-reported"), default="any")
    parser.add_argument("--only-fixable", action="store_true", help="alias for present: recorded fix reference only, not assured fixability")
    parser.add_argument("--suppressions", help="explicit local exact-identity suppression manifest")
    parser.add_argument("--as-of", help="explicit YYYY-MM-DD, required with a suppression manifest")
    parser.add_argument("--attest-comparable-scope", action="store_true",
                        help="caller confirms same scope/settings/database policy and complete saved reports")
    parser.add_argument("--json", action="store_true", help="emit bounded versioned advisory JSON")
    args = parser.parse_args(argv)
    try:
        if [args.base, args.candidate, args.suppressions].count("-") > 1:
            raise PolicyError("At most one input may use standard input.")
        if args.suppressions is not None and args.as_of is None:
            raise PolicyError("Provide an explicit --as-of YYYY-MM-DD with a suppression manifest.")
        as_of = _date(args.as_of) if args.as_of is not None else None
        if args.only_fixable and args.fix_reference == "not-reported":
            raise PolicyError("Conflicting fixed-version reference filters.")
        selection = Selection(args.observations, frozenset(args.severity) if args.severity else _SEVERITIES,
                              "present" if args.only_fixable else args.fix_reference)
        entries = read_suppressions(args.suppressions) if args.suppressions is not None else ()
        base = observations.read_report(args.base)
        candidate = observations.read_report(args.candidate)
        report = review_policy(base, candidate, selection, entries, as_of, args.attest_comparable_scope)
        print(json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2)
              if args.json else render_text(report))
        sys.stdout.flush()
    except (PolicyError, observations.ReportError) as exc:
        print(f"coverwhy-security-policy: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
