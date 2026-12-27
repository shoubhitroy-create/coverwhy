"""Compare existing Trivy or OSV-Scanner vulnerability reports, offline.

This observes scanner records. It is not a scanner, package resolver, risk
assessment, or security gate. Package names, versions and advisory IDs are
withheld by default; paths, URLs and advisory prose are never rendered.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, NoReturn, Optional, Sequence
from urllib.parse import unquote

MAX_BYTES = 16 * 1024 * 1024
MAX_TARGETS = 512
MAX_RECORDS = 10_000
MAX_PACKAGES = 30_000
MAX_LIST = 256
MAX_ALIASES = 64
MAX_REFS = 8
MAX_DETAIL_ROWS = 2_000
MAX_PRIVATE_VALUES = 20
MAX_STRUCTURE = 600_000
MAX_DEPTH = 128

_LABELS = ("UNKNOWN", "NONE", "LOW", "MEDIUM", "MODERATE", "HIGH", "CRITICAL")
_RANK = {name: rank for rank, name in enumerate(_LABELS)}
_RANK["MODERATE"] = _RANK["MEDIUM"]  # same review tier; preserve the actual reported labels
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_PRIVATE = re.compile(r"[A-Za-z0-9@._:/+,~%=-]{1,240}\Z")
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_KINDS = {"lockfile", "sbom", "git", "docker", "os", "artifact"}
_SCOPE_NOTE = ("Scope matching uses exact scanner-reported target/source and package identity. "
               "Scanner configuration, database date, filters, completeness, and actual affectedness are unverified.")
_LIMIT_NOTE = ("New/absent means observed in the supplied records only; absence is never proof of a fix. "
               "Version changes are string comparisons, not upgrade recommendations.")
_FIX_NOTE = ("Fixed-version references are scanner/advisory metadata, not a tested or necessarily "
             "available or applicable remediation. Severity labels/scores are copied evidence, not risk.")
_PRIVACY = ("Paths, URLs, advisory details and raw scan contents are omitted. Counts, categories, "
            "and source positions can still be sensitive. Review before sharing.")


class ReportError(ValueError):
    """Safe diagnostic with no user-provided contents or filename."""


class MissingIdentity(ValueError):
    """An identity field needed for reliable matching was not available."""


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReportError("Expected scanner report object.")
    return value


def _items(value: Any, limit: int) -> list[Any]:
    if not isinstance(value, list):
        raise ReportError("Expected scanner report array.")
    if len(value) > limit:
        raise ReportError("Scanner report collection exceeds the supported bound.")
    return value


def _optional_items(value: Any, limit: int) -> list[Any]:
    return [] if value is None else _items(value, limit)


def _identity(value: Any, limit: int = 1024) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or value.strip() != value:
        raise MissingIdentity()
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value):
        raise MissingIdentity()
    return value


def _optional_identity(value: Any) -> str:
    return "" if value is None or value == "" else _identity(value)


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise MissingIdentity()
    return value


def _rpm_epoch(stem: str, qualifiers: str) -> str:
    """Epoch prefix that a scanner may show before the version of an rpm PURL.

    The PURL rpm type keeps the epoch out of the version, in an optional qualifier.
    A missing epoch means 0 in RPM. Repeated or non-numeric epochs give no evidence.
    """
    if not stem.startswith("pkg:rpm/"):
        return ""
    epochs = [item[6:] for item in qualifiers.split("&") if item.startswith("epoch=")] or ["0"]
    return epochs[0] + ":" if len(epochs) == 1 and re.fullmatch(r"[0-9]{1,10}", epochs[0]) else ""


def _purl(value: Any, installed_version: str) -> str:
    """Exact version-free PURL identity including qualifiers/subpath.

    No URL decoding or reinterpretation. Reject unsupported shapes, rather than
    misidentify a package or silently remove architecture/distribution qualifiers.
    """
    value = _optional_identity(value)
    if not value:
        return ""
    if not value.startswith("pkg:") or "/" not in value[4:] or value.count("#") > 1 or value.count("?") > 1:
        raise MissingIdentity()
    core, hashmark, subpath = value.partition("#")
    core, question, qualifiers = core.partition("?")
    stem, at, version = core.rpartition("@")
    if at and version and "/" not in version and stem.startswith("pkg:"):
        # Version-bearing PURLs may percent-encode epochs or other characters.
        # The explicit version must agree; never combine contradictory identity.
        recorded = unquote(version)
        if recorded != installed_version and (
                ":" in recorded or installed_version != _rpm_epoch(stem, qualifiers) + recorded):
            raise MissingIdentity()
        core = stem
    if not core or not core.split("/")[-1]:
        raise MissingIdentity()
    return core + question + qualifiers + hashmark + subpath


def _label(value: Any) -> str:
    if isinstance(value, str) and value.upper() in _RANK:
        return value.upper()
    return "UNKNOWN"


def _score(value: Any) -> Optional[str]:
    # Explicit numeric scanner-reported maximum only. Do not decode CVSS vectors
    # or map scores into scanner severity labels.
    if isinstance(value, (str, Decimal, int)) and type(value) is not bool:
        token = str(value)
        if re.fullmatch(r"(?:[0-9]|10)(?:\.[0-9]{1,4})?", token):
            number = Decimal(token)
            if 0 <= number <= 10:
                return format(number.normalize(), "f")
    return None


def _fixed(value: Any) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if not isinstance(value, str):
        raise ReportError("Invalid fixed-version metadata.")
    # Trivy FixedVersion is a string and can contain comma-separated values.
    values = value.split(",")
    if len(values) > MAX_LIST:
        raise ReportError("Too many reported fixed versions.")
    out = []
    for item in values:
        try:
            token = _identity(item.strip(), 240)
        except MissingIdentity:
            continue
        if token != "--":
            out.append(token)
    return tuple(sorted(set(out)))


# All row pointers are one-based source positions. Trivy: result,vulnerability.
# OSV: source,package,vulnerability. Pointers do not disclose a raw path.
@dataclass(frozen=True)
class Finding:
    package: tuple[str, ...]
    version: str
    identities: frozenset[str]
    severity: str
    reported_score: Optional[str]
    fixed: tuple[str, ...]
    pointer: tuple[int, ...]


@dataclass
class Target:
    key: tuple[str, ...]
    index: int
    findings: list[Finding] = field(default_factory=list)
    incomplete: bool = False


@dataclass
class ScanReport:
    scanner: str
    targets: list[Target] = field(default_factory=list)
    issues: Counter[str] = field(default_factory=Counter)
    input_findings: int = 0
    packages: int = 0

    def issue(self, kind: str, target: Optional[Target] = None) -> None:
        self.issues[kind] += 1
        if target is not None:
            target.incomplete = True

    def add(self, target: Target, finding: Finding) -> None:
        target.findings.append(finding)

    def count_records(self, amount: int) -> None:
        self.input_findings += amount
        if self.input_findings > MAX_RECORDS:
            raise ReportError("Too many vulnerability records; select smaller saved reports.")

    def count_packages(self, amount: int) -> None:
        self.packages += amount
        if self.packages > MAX_PACKAGES:
            raise ReportError("Too many package records; select smaller saved reports.")


def _trivy(data: dict[str, Any]) -> ScanReport:
    if type(data.get("SchemaVersion")) is not int or data["SchemaVersion"] != 2 or "Results" not in data:
        raise ReportError("Expected a Trivy JSON report with SchemaVersion 2 and Results.")
    report = ScanReport("trivy")
    try:
        artifact_type = _identity(data.get("ArtifactType"), 128)
    except MissingIdentity:
        artifact_type = ""
        report.issue("missing_artifact_type")
    for idx, raw_target in enumerate(_optional_items(data["Results"], MAX_TARGETS), 1):
        row = _object(raw_target)
        kind = row.get("Class")
        if kind not in ("os-pkgs", "lang-pkgs"):
            report.issue("unsupported_target_class")
            continue
        key: tuple[str, ...]
        try:
            key = (artifact_type, _identity(kind), _identity(row.get("Type"), 128),
                   _identity(row.get("Target"), 2048))
        except MissingIdentity:
            # Retain source position but do not merge/match targets with missing
            # identity. An explicitly unavailable key has a separate sentinel shape.
            key = ("", "", "", "", str(idx))
        target = Target(key, idx, incomplete=len(key) != 4 or not artifact_type)
        report.targets.append(target)
        if target.incomplete:
            report.issue("missing_target_identity", target)
        if row.get("Vulnerabilities") is None:
            report.issue("vulnerability_array_not_reported", target)
            continue
        vulnerabilities = _items(row["Vulnerabilities"], MAX_RECORDS)
        report.count_records(len(vulnerabilities))
        for i, raw_vuln in enumerate(vulnerabilities, 1):
            vuln = _object(raw_vuln)
            try:
                identifier = _id(vuln.get("VulnerabilityID"))
                name = _identity(vuln.get("PkgName"))
                version = _identity(vuln.get("InstalledVersion"), 240)
                path = _optional_identity(vuln.get("PkgPath"))
                purl_obj = {} if vuln.get("PkgIdentifier") is None else _object(vuln["PkgIdentifier"])
                # Preserve explicit instance qualifiers. Do not use PkgID or UID,
                # which can change when the installed version changes.
                purl = _purl(purl_obj.get("PURL"), version)
                package = (key[2], name, path, purl)
            except MissingIdentity:
                report.issue("missing_finding_identity_or_version", target)
                continue
            report.add(target, Finding(package, version, frozenset((identifier,)), _label(vuln.get("Severity")),
                                       None, _fixed(vuln.get("FixedVersion")), (idx, i)))
    if not report.targets:
        report.issue("no_supported_targets_reported")
    return report


def _osv_fixes(vuln: dict[str, Any], ecosystem: str, name: str) -> tuple[str, ...]:
    """Only fixed events explicitly tied to the matching named ecosystem package.

    Does not test installed versions against ranges, assume branch applicability
    or treat a Git commit as a package version.
    """
    result = set()
    for item in _optional_items(vuln.get("affected"), MAX_LIST):
        affected = _object(item)
        package = affected.get("package")
        if not isinstance(package, dict) or package.get("ecosystem") != ecosystem or package.get("name") != name:
            continue
        for raw_range in _optional_items(affected.get("ranges"), MAX_LIST):
            interval = _object(raw_range)
            if interval.get("type") not in ("SEMVER", "ECOSYSTEM"):
                continue
            for raw_event in _optional_items(interval.get("events"), MAX_LIST):
                event = _object(raw_event)
                if "fixed" in event:
                    try:
                        token = _identity(event["fixed"], 240)
                        if token != "--":
                            result.add(token)
                    except MissingIdentity:
                        continue
                    if len(result) > MAX_LIST:
                        raise ReportError("Too many reported fixed versions.")
    return tuple(sorted(result))


def _group_metadata(package: dict[str, Any], ids: set[str]) -> dict[str, tuple[frozenset[str], Optional[str]]]:
    """Use explicit OSV groups (IDs and aliases), never 'related' or text similarity."""
    result: dict[str, tuple[frozenset[str], Optional[str]]] = {}
    for raw in _optional_items(package.get("groups"), MAX_RECORDS):
        row = _object(raw)
        try:
            primary = {_id(value) for value in _items(row.get("ids"), MAX_ALIASES)}
            aliases = {_id(value) for value in _optional_items(row.get("aliases"), MAX_ALIASES)}
        except MissingIdentity:
            raise ReportError("Invalid advisory identifier in OSV group.") from None
        if not primary or not primary <= ids or primary & result.keys():
            raise ReportError("OSV group IDs do not uniquely identify provided vulnerability records.")
        group = (frozenset(primary | aliases), _score(row.get("max_severity")))
        for identifier in primary:
            result[identifier] = group
    return result


def _osv(data: dict[str, Any]) -> ScanReport:
    if "results" not in data:
        raise ReportError("Expected OSV-Scanner JSON with a results array.")
    report = ScanReport("osv")
    for idx, outer in enumerate(_optional_items(data["results"], MAX_TARGETS), 1):
        row = _object(outer)
        source = row.get("source")
        key: tuple[str, ...]
        try:
            source = _object(source) if source is not None else {}
            kind = _identity(source.get("type"), 128)
            if kind not in _KINDS:
                raise MissingIdentity()
            key = (kind, _identity(source.get("path"), 2048))
        except MissingIdentity:
            key = ("", "", str(idx))
        target = Target(key, idx, incomplete=len(key) != 2)
        report.targets.append(target)
        if target.incomplete:
            report.issue("missing_or_unsupported_source_identity", target)
        if row.get("packages") is None:
            report.issue("package_array_not_reported", target)
            continue
        packages = _items(row["packages"], MAX_PACKAGES)
        report.count_packages(len(packages))
        for package_index, entry in enumerate(packages, 1):
            pkg = _object(entry)
            vulns = _optional_items(pkg.get("vulnerabilities"), MAX_RECORDS)
            report.count_records(len(vulns))
            raw_package = pkg.get("package")
            try:
                source_pkg = _object(raw_package) if raw_package is not None else {}
                ecosystem = _identity(source_pkg.get("ecosystem"), 240)
                name = _identity(source_pkg.get("name"))
                version = _identity(source_pkg.get("version"), 240)
                package_key = (ecosystem, name, _optional_identity(source_pkg.get("os_package_name")),
                               _purl(source_pkg.get("purl"), version))
            except MissingIdentity:
                report.issue("missing_package_identity_or_version", target)
                continue
            # Omitting the vulnerabilities array is normal for OSV's all-packages
            # output. A package with no array contributes no observed findings;
            # scan completeness is never established.
            valid = []
            all_ids = set()
            malformed = False
            for i, raw in enumerate(vulns, 1):
                vuln = _object(raw)
                try:
                    identifier = _id(vuln.get("id"))
                    aliases = frozenset([identifier, *(_id(token) for token in
                                                     _optional_items(vuln.get("aliases"), MAX_ALIASES))])
                except MissingIdentity:
                    report.issue("missing_finding_identity", target)
                    malformed = True
                    continue
                all_ids.add(identifier)
                valid.append((i, vuln, identifier, aliases))
            # Explicit group information can refer to an omitted malformed row.
            # In that case keep direct alias evidence but mark incomplete, do not
            # invent or partially interpret a group.
            groups = {} if malformed else _group_metadata(pkg, all_ids)
            for i, vuln, identifier, aliases in valid:
                group_ids, score = groups.get(identifier, (frozenset(), None))
                db = vuln.get("database_specific")
                severity = _label(db.get("severity")) if isinstance(db, dict) else "UNKNOWN"
                report.add(target, Finding(package_key, version, aliases | group_ids, severity,
                                           score, _osv_fixes(vuln, ecosystem, name), (idx, package_index, i)))
    if not report.targets:
        report.issue("no_supported_sources_reported")
    return report


def parse_report(data: Any, format: str = "auto") -> ScanReport:
    """Import a saved parsed JSON object; explicit scanner comparison only."""
    root = _object(data)
    trivy = "SchemaVersion" in root or "Results" in root
    osv = "results" in root
    if trivy and osv:
        raise ReportError("Ambiguous scanner report format.")
    if format == "auto":
        format = "trivy" if trivy else "osv" if osv else ""
    if format == "trivy" and not osv:
        return _trivy(root)
    if format == "osv" and not trivy:
        return _osv(root)
    raise ReportError("Unsupported scanner report format.")


class _Union:
    def __init__(self, n: int):
        self.links = list(range(n))
        self.sizes = [1] * n

    def root(self, n: int) -> int:
        while n != self.links[n]:
            self.links[n] = self.links[self.links[n]]
            n = self.links[n]
        return n

    def join(self, a: int, b: int) -> None:
        a, b = self.root(a), self.root(b)
        if a == b:
            return
        if self.sizes[a] < self.sizes[b]:
            a, b = b, a
        self.links[b] = a
        self.sizes[a] += self.sizes[b]


def _clusters(before: list[Finding], after: list[Finding]) -> list[tuple[list[Finding], list[Finding]]]:
    # Alias connections are strictly inside a matched scope + exact package
    # identity; same CVE in different packages/targets must never be coalesced.
    rows = before + after
    aliases: dict[tuple[tuple[str, ...], str], int] = {}
    union = _Union(len(rows))
    for i, row in enumerate(rows):
        for identity in row.identities:
            key = row.package, identity
            previous = aliases.setdefault(key, i)
            union.join(i, previous)
    groups: dict[int, tuple[list[Finding], list[Finding]]] = {}
    for i, row in enumerate(rows):
        bucket = groups.setdefault(union.root(i), ([], []))
        bucket[0 if i < len(before) else 1].append(row)
    return sorted(groups.values(), key=lambda b: (b[0][0].pointer if b[0] else (MAX_TARGETS + 1,),
                                                    b[1][0].pointer if b[1] else (MAX_TARGETS + 1,)))


def _private(value: str) -> str:
    # Local explicit opt-in. Still omit suspicious or non-printable tokens,
    # URLs, raw filesystem paths and workflow command delimiters.
    if (not _PRIVATE.fullmatch(value) or "://" in value or "::" in value or value.startswith(("/", "~", "."))
            or re.match(r"(?i)(?:[a-z]:/|(?:https?|ftp|file|mailto|ssh|data|s3|blob|pkg):)", value)
            or re.search(r"(?i)(?:gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA[A-Z0-9]{16})", value)):
        return "[withheld]"
    return value


def _private_values(values: set[str]) -> list[str]:
    return [_private(value) for value in sorted(values)[:MAX_PRIVATE_VALUES]]


def _facts(rows: list[Finding], show_packages: bool) -> dict[str, Any]:
    if not rows:
        return {"observed": False, "record_count": 0, "source_positions": [], "unique_versions": 0,
                "severity_labels": [], "highest_reported_label": None, "reported_max_score": None,
                "fixed_reference_recorded": False, "fixed_reference_count": 0}
    labels = sorted({row.severity for row in rows}, key=lambda label: (_RANK[label], label))
    versions = {row.version for row in rows}
    fixes = {version for row in rows for version in row.fixed}
    scores = [Decimal(row.reported_score) for row in rows if row.reported_score is not None]
    result = {"observed": True, "record_count": len(rows),
              "source_positions": [list(r.pointer) for r in rows[:MAX_REFS]],
              "omitted_source_positions": max(0, len(rows) - MAX_REFS),
              "unique_versions": len(versions), "severity_labels": labels,
              "highest_reported_label": labels[-1],
              "reported_max_score": format(max(scores).normalize(), "f") if scores else None,
              "fixed_reference_recorded": bool(fixes), "fixed_reference_count": len(fixes)}
    if show_packages:
        package = rows[0].package
        ids = {identifier for row in rows for identifier in row.identities}
        result.update(package=_private(package[1]), ecosystem=_private(package[0]),
                      advisory_ids=_private_values(ids), omitted_advisory_ids=max(0, len(ids) - MAX_PRIVATE_VALUES),
                      installed_versions=_private_values(versions),
                      omitted_installed_versions=max(0, len(versions) - MAX_PRIVATE_VALUES),
                      fixed_version_references=_private_values(fixes),
                      omitted_fixed_versions=max(0, len(fixes) - MAX_PRIVATE_VALUES))
    return result


def _scope_pairs(base: ScanReport, candidate: ScanReport) -> list[tuple[Optional[Target], Optional[Target], str]]:
    a: dict[tuple[str, ...], list[Target]] = defaultdict(list)
    b: dict[tuple[str, ...], list[Target]] = defaultdict(list)
    for row in base.targets:
        a[row.key].append(row)
    for row in candidate.targets:
        b[row.key].append(row)
    result: list[tuple[Optional[Target], Optional[Target], str]] = []
    for key in sorted(a.keys() | b.keys()):
        left, right = a.get(key, []), b.get(key, [])
        expected_key_length = 4 if base.scanner == "trivy" else 2
        if len(left) == len(right) == 1 and len(key) == expected_key_length and key[0]:
            reason = "incomplete_records" if left[0].incomplete or right[0].incomplete else "matching"
            result.append((left[0], right[0], reason))
        else:
            # Duplicate/missing target identities are ambiguous. Never merge
            # targets or pretend a finding disappeared across scope drift.
            reason = ("identity_unavailable" if len(key) != expected_key_length or not key[0] else
                      "duplicate_identity" if len(left) > 1 or len(right) > 1 else "not_recorded_other_side")
            result.extend((row, None, reason) for row in left)
            result.extend((None, row, reason) for row in right)
    return result


def _metadata(rows: list[Finding]) -> tuple[set[str], set[str], set[str], set[str]]:
    return ({row.version for row in rows},
            {row.severity for row in rows},
            {row.reported_score for row in rows if row.reported_score is not None},
            {v for row in rows for v in row.fixed})


def _priority(row: dict[str, Any]) -> tuple[Any, ...]:
    observed, candidate = row["candidate"]["observed"], row["candidate"]
    label = candidate["highest_reported_label"] or "UNKNOWN"
    reported_score = candidate["reported_max_score"]
    return (not observed, -_RANK[label], -(Decimal(reported_score) if reported_score is not None else Decimal(-1)),
            row["status"] == "unchanged", row["scope_index"], row["group_index"])


def compare_reports(base: ScanReport, candidate: ScanReport, show_packages: bool = False) -> dict[str, Any]:
    """Compare exact scope/identity, with explicit OSV alias connected components.

    Unmatched observations are conditional on an exact target pair and complete
    supported records; otherwise reported as scope unavailable. Even a matched
    source is not proof of equal scanner configuration or coverage.
    """
    if base.scanner != candidate.scanner:
        raise ReportError("Compare reports from the same scanner format.")
    scopes, details = [], []
    totals: Counter[str] = Counter({k: 0 for k in ("new", "absent", "unchanged", "version_changed",
                                                   "metadata_changed", "scope_unavailable")})
    severity_base: Counter[str] = Counter({k: 0 for k in _LABELS})
    severity_head: Counter[str] = Counter({k: 0 for k in _LABELS})
    score_changes = label_changes = fixed_changes = record_changes = 0
    base_fixed = cand_fixed = 0
    base_scores: list[Decimal] = []
    candidate_scores: list[Decimal] = []
    for idx, (left, right, reason) in enumerate(_scope_pairs(base, candidate), 1):
        comparable = reason == "matching"
        scopes.append({"scope_index": idx, "base_target_position": left.index if left else None,
                       "candidate_target_position": right.index if right else None,
                       "recorded_scope": "matching" if comparable else "unavailable", "reason": reason})
        before = left.findings if left else []
        after = right.findings if right else []
        for group_idx, (old, new) in enumerate(_clusters(before, after), 1):
            bmeta, cmeta = _metadata(old), _metadata(new)
            bf, cf = _facts(old, show_packages), _facts(new, show_packages)
            version_change = labels_change = score_change = fixed_change = multiplicity_change = None
            if not comparable:
                status = "scope_unavailable"
            elif old and new:
                version_change = bmeta[0] != cmeta[0]
                labels_change = bmeta[1] != cmeta[1]
                score_change = bmeta[2] != cmeta[2]
                fixed_change = bmeta[3] != cmeta[3]
                multiplicity_change = len(old) != len(new)
                status = ("version_changed" if version_change else
                          "metadata_changed" if labels_change or score_change or fixed_change or multiplicity_change
                          else "unchanged")
                label_changes += int(labels_change)
                score_changes += int(score_change)
                fixed_changes += int(fixed_change)
                record_changes += int(multiplicity_change)
            else:
                status = "new" if new else "absent"
            totals[status] += 1
            if old:
                severity_base[bf["highest_reported_label"]] += 1
                base_fixed += int(bf["fixed_reference_recorded"])
                if bf["reported_max_score"] is not None:
                    base_scores.append(Decimal(bf["reported_max_score"]))
            if new:
                severity_head[cf["highest_reported_label"]] += 1
                cand_fixed += int(cf["fixed_reference_recorded"])
                if cf["reported_max_score"] is not None:
                    candidate_scores.append(Decimal(cf["reported_max_score"]))
            details.append({"scope_index": idx, "group_index": group_idx, "status": status,
                            "recorded_scope": "matching" if comparable else "unavailable",
                            "base": bf, "candidate": cf, "version_strings_changed": version_change,
                            "severity_labels_changed": labels_change, "reported_scores_changed": score_change,
                            "fixed_references_changed": fixed_change, "record_count_changed": multiplicity_change})
    ordered = sorted(details, key=_priority)
    return {
        "schema_version": 1, "scanner": base.scanner, "advisory_only": True,
        "base": {"observed_records": sum(len(t.findings) for t in base.targets),
                 "input_records": base.input_findings, "issues": dict(sorted(base.issues.items())),
                 "observed_alias_groups": sum(severity_base.values()),
                 "severity_highest_reported_label": dict(severity_base), "groups_with_fix_reference": base_fixed,
                 "groups_with_reported_score": len(base_scores),
                 "highest_reported_score": format(max(base_scores).normalize(), "f") if base_scores else None},
        "candidate": {"observed_records": sum(len(t.findings) for t in candidate.targets),
                      "input_records": candidate.input_findings, "issues": dict(sorted(candidate.issues.items())),
                      "observed_alias_groups": sum(severity_head.values()),
                      "severity_highest_reported_label": dict(severity_head), "groups_with_fix_reference": cand_fixed,
                      "groups_with_reported_score": len(candidate_scores),
                      "highest_reported_score": format(max(candidate_scores).normalize(), "f") if candidate_scores else None},
        "recorded_scope_counts": dict(Counter(s["recorded_scope"] for s in scopes)),
        "scope_rows": scopes, "scope_reasons": dict(Counter(s["reason"] for s in scopes)),
        "status_counts": dict(totals),
        "matched_metadata_changes": {"severity_labels": label_changes, "reported_scores": score_changes,
                                     "fixed_version_references": fixed_changes, "record_multiplicity": record_changes},
        "details": ordered[:MAX_DETAIL_ROWS], "omitted_details": max(0, len(ordered) - MAX_DETAIL_ROWS),
        "interpretation": [_SCOPE_NOTE, _LIMIT_NOTE, _FIX_NOTE,
                           "Alias groups use explicit ID/alias overlap across both reports within a package and scope. "
                           "Reported metadata can change without source changes. " + _PRIVACY],
        "local_package_display": show_packages,
        "private_display_warning": ("Includes opt-in package identifiers and version/advisory strings. Keep local."
                                    if show_packages else "Package identifiers and raw version strings withheld."),
    }


def render_text(report: dict[str, Any]) -> str:
    lines = ["Scanner observations (advisory only; not a security or merge gate).",
             f"Recorded groups: {report['base']['observed_alias_groups']} -> "
             f"{report['candidate']['observed_alias_groups']}.",
             "Observed status counts: " + ", ".join(f"{k}={v}" for k, v in report["status_counts"].items()),
             "Recorded scope pairs: " + (", ".join(f"{k}={v}" for k, v in report["recorded_scope_counts"].items())
                                          or "none; comparison inconclusive"),
             "Reported severity group totals (base -> candidate):"]
    for level in reversed(_LABELS):
        lines.append(f"  {level}: {report['base']['severity_highest_reported_label'][level]} -> "
                     f"{report['candidate']['severity_highest_reported_label'][level]}")
    if report["scope_reasons"]:
        lines.append("Scope reasons: " + ", ".join(f"{k}={v}" for k, v in report["scope_reasons"].items()))
    for role in ("base", "candidate"):
        score = report[role]["highest_reported_score"]
        if score is not None:
            lines.append(f"{role} explicit numeric max: {score} across {report[role]['groups_with_reported_score']} groups with scores.")
    lines.append(f"Groups with a recorded fixed-version reference: {report['base']['groups_with_fix_reference']} -> "
                 f"{report['candidate']['groups_with_fix_reference']}.")
    lines.append("Matched metadata changes: " + ", ".join(f"{k}={v}" for k, v in report["matched_metadata_changes"].items()))
    for role in ("base", "candidate"):
        issues = report[role]["issues"]
        if issues:
            lines.append(f"{role} import limitations: " + ", ".join(f"{k}={v}" for k, v in issues.items()))
    lines.append("Review list (candidate observations first, then reported severity; not estimated risk):")
    for row in report["details"][:10]:
        candidate = row["candidate"]
        ref = candidate if candidate["observed"] else row["base"]
        slot = "candidate" if candidate["observed"] else "base"
        lines.append(f"  scope {row['scope_index']} / group {row['group_index']}: {row['status']} "
                     f"({slot} reported label {ref['highest_reported_label']}, "
                     f"source positions {ref['source_positions']})")
        if ref["reported_max_score"] is not None:
            lines.append(f"    Reported numeric maximum: {ref['reported_max_score']}.")
        if candidate["observed"]:
            lines.append("    Check the recorded advisory and package identity in the original report; "
                         + ("verify the applicability and availability of the cited fix reference."
                            if ref["fixed_reference_recorded"] else
                            "no fix reference was recorded; check current vendor guidance separately."))
        if report["local_package_display"]:
            lines.append("    " + json.dumps({key: ref[key] for key in ("package", "ecosystem", "advisory_ids",
                                                                        "installed_versions", "fixed_version_references")},
                                             ensure_ascii=True, sort_keys=True))
    total_details = len(report["details"]) + report["omitted_details"]
    if total_details > 10:
        lines.append(f"Showing 10 of {total_details} groups; bounded JSON view contains more detail.")
    lines.extend(report["interpretation"])
    lines.append(report["private_display_warning"])
    return "\n".join(lines)


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in items:
        if key in value:
            raise ReportError("Duplicate JSON object key.")
        value[key] = item
    return value


def _number(value: str) -> int:
    if len(value.lstrip("-")) > 32:
        raise ReportError("Unsupported integer length in JSON.")
    return int(value)


def _no_constant(value: str) -> Any:
    raise ReportError("Nonfinite JSON number.")


def _read(path: str) -> bytes:
    if path == "-":
        if sys.stdin.isatty():
            raise ReportError("Supply a saved JSON file or pipe JSON into stdin.")
        return sys.stdin.buffer.read(MAX_BYTES + 1)
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise ReportError("Select a local regular saved JSON file.")
    before = os.lstat(path)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & reparse:
        raise ReportError("Select a regular file, not a link, directory or device.")
    if before.st_size > MAX_BYTES:
        raise ReportError("Saved scanner report exceeds the 16 MiB limit.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before, actual):
            raise ReportError("Saved report changed while opening.")
        return stream.read(MAX_BYTES + 1)


def _preflight(raw: bytes) -> None:
    # Bound JSON parser object/array allocations and recursion even for an input
    # that fits the on-disk byte limit. Ignore structural bytes inside strings.
    quoted = escaped = False
    depth = count = 0
    for ch in raw:
        if quoted:
            if escaped:
                escaped = False
            elif ch == 92:  # backslash
                escaped = True
            elif ch == 34:
                quoted = False
        elif ch == 34:
            quoted = True
        elif ch in (91, 123):  # '[' or '{'
            depth += 1
            count += 1
            if depth > MAX_DEPTH:
                raise ReportError("Report JSON nesting exceeds the supported limit.")
        elif ch in (93, 125):
            depth -= 1
            if depth < 0:
                raise ReportError("Invalid scanner JSON structure.")
        elif ch in (44, 58):  # comma or colon
            count += 1
        if count > MAX_STRUCTURE:
            raise ReportError("Report JSON structure exceeds the supported limit.")


def read_report(path: str, format: str = "auto") -> ScanReport:
    """Read a bounded UTF-8 JSON report from an explicit local file or stdin."""
    try:
        raw = _read(path)
        if len(raw) > MAX_BYTES:
            raise ReportError("Saved scanner report exceeds the 16 MiB limit.")
        _preflight(raw)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_int=_number, parse_float=Decimal, parse_constant=_no_constant)
    except ReportError:
        raise
    except (OSError, ValueError, RecursionError, ArithmeticError):
        raise ReportError("Cannot read a valid UTF-8 saved scanner JSON report.") from None
    return parse_report(data, format)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-security-changes: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-security-changes", description=__doc__)
    parser.add_argument("base", help="saved baseline scanner JSON (or '-' for stdin)")
    parser.add_argument("candidate", help="saved candidate scanner JSON (or '-' for stdin)")
    parser.add_argument("--format", choices=("auto", "trivy", "osv"), default="auto")
    parser.add_argument("--json", action="store_true", help="emit bounded schema-v1 JSON instead of text")
    parser.add_argument("--show-packages", action="store_true",
                        help="private local display of package/advisory/version tokens; review before sharing")
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise ReportError("Only one side can use stdin.")
        base = read_report(args.base, args.format)
        candidate = read_report(args.candidate, args.format)
        result = compare_reports(base, candidate, args.show_packages)
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) if args.json
              else render_text(result))
        sys.stdout.flush()
    except ReportError as exc:
        print(f"coverwhy-security-changes: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
