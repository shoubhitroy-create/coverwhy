"""Source-only comparison of equal measurement populations, never a CI gate.

Each side is (report_bytes_by_job, aggregate_jobs_manifest, source_root).
Callers independently select these objects and their common path mapping.
A drop is expressed as an exact signed fraction in percentage points.
Only raw native lines and weighted Go statements are compared. No claim
about a runner, branch coverage, executable source changes or causation.
"""
from __future__ import annotations

import coverwhy_line_aggregate as aggregate
import coverwhy_policy as policy


def _population(raw, fmt):
    # Keep native paths as well as checking normalized source pins. A
    # relocation is intentionally inconclusive even if it maps identically.
    files, problems = policy._parse_report(raw, fmt)
    if problems:
        raise ValueError("ambiguous measured population")
    if fmt == "go":
        mode = raw.partition(b"\n")[0].strip()
        return mode, {p: {block: value[0] for block, value in cells.items()}
                      for p, cells in files.items()}
    return {p: set(cells) for p, cells in files.items()}


def compare(base, head, *, expected_jobs, path_fixes=None):
    """Compare saved jobs with independently selected names and raw byte pins."""
    if (type(expected_jobs) not in (list, tuple) or not expected_jobs
            or not all(type(n) is str for n in expected_jobs)
            or len(set(expected_jobs)) != len(expected_jobs)):
        raise ValueError("distinct expected job names required")
    observations = []
    for reports, manifest, root in (base, head):
        if set(expected_jobs) != set(reports):
            raise ValueError("job inventory differs from expected jobs")
        result = aggregate.aggregate_jobs(reports, manifest, root, path_fixes=path_fixes)
        observations.append(result["coverage"]["by_format"])
    before, after = observations
    issues = {fmt: set() for fmt in set(before) | set(after)}
    repeated = []
    seen = {spec["sha256"] for spec in base[1].values()}
    for name in sorted(expected_jobs):
        old, new = base[1][name], head[1][name]
        fmt = new["format"]
        if new["sha256"] in seen:
            repeated.append(name)
            issues[fmt].add("repeated_report_bytes")
        if old["format"] != fmt:
            for key in (old["format"], fmt):
                issues[key].add("format_changed")
            continue
        if old["sources"] != new["sources"]:
            issues[fmt].add("source_or_scope_changed")
        if old["configuration"] != new["configuration"]:
            issues[fmt].add("configuration_changed")
        if _population(base[0][name], fmt) != _population(head[0][name], fmt):
            issues[fmt].add("measured_population_changed")
    rows = {}
    for fmt, reasons in sorted(issues.items()):
        a, b = before.get(fmt), after.get(fmt)
        change = drop = None
        if not reasons:
            if not a["measured"] or a["measured"] != b["measured"]:
                raise ValueError("unexpected denominator")
            change = b["covered"] - a["covered"]
            drop = {"numerator": -100 * change, "denominator": a["measured"]}
        rows[fmt] = dict(base=a, head=b, withheld=sorted(reasons),
                         covered_change=change, drop_pp=drop)
    return {"schema": "coverwhy-job-cohort-preview-v1", "advisory_only": True,
            "formats": rows, "repeated_jobs": repeated}
