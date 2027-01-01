"""Local source-checkout example for an explicitly retained job inventory."""
import argparse
import json
from pathlib import Path
import sys

# The example runs from the reviewed source checkout, not an installed entry point.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coverwhy_line_aggregate import aggregate_jobs, MAX_FLAGS, MAX_REPORT_BYTES


def review(manifest_path, source_root):
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (not isinstance(document, dict) or document.get("schema_version") != 1
            or set(document) - {"schema_version", "expected_jobs", "jobs", "path_fixes"}):
        raise ValueError("expected selected-job manifest schema version 1")
    expected = document.get("expected_jobs")
    jobs = document.get("jobs")
    if (not isinstance(expected, list) or not 0 < len(expected) <= MAX_FLAGS
            or not all(isinstance(name, str) and name for name in expected)
            or len(set(expected)) != len(expected) or not isinstance(jobs, dict)):
        raise ValueError("expected_jobs must be a nonempty distinct explicit job list")
    absent = set(expected) - set(jobs)
    extra = set(jobs) - set(expected)
    if absent or extra:
        raise ValueError(f"job inventory differs: missing {sorted(absent)}, unexpected {sorted(extra)}")
    reports, manifest = {}, {}
    total = 0
    for name in expected:
        job = jobs[name]
        if (not isinstance(job, dict) or set(job) !=
                {"report", "format", "sha256", "configuration", "sources"}
                or not isinstance(job["report"], str) or not job["report"]):
            raise ValueError(f"job {name}: expected report, format, sha256, configuration, sources")
        path = manifest_path.parent / job["report"]
        if not path.is_file():
            raise ValueError(f"job {name}: selected report is missing or not a regular file")
        total += path.stat().st_size
        if total > MAX_REPORT_BYTES:
            raise ValueError("selected report inventory exceeds preview byte limit")
        reports[name] = path.read_bytes()
        manifest[name] = {k: v for k, v in job.items() if k != "report"}
    return aggregate_jobs(reports, manifest, source_root, path_fixes=document.get("path_fixes"))


def ratio(row):
    if row is None or row["percent"] is None:
        return "not available"
    return f"{row['covered']}/{row['measured']} ({row['percent']}%)"


def summary(result):
    lines = ["Selected local jobs: observed coverage, not a gate or execution proof"]
    coverage = result["coverage"]
    for fmt, row in sorted(coverage["by_format"].items()):
        lines.append(f"{fmt}: {row['unit']} {ratio(row)}")
        for metric, evidence in sorted(result["metrics"][fmt].items()):
            label = "function entries" if metric == "functions" else metric
            lines.append(f"  {label}: {ratio(evidence)}")
    lines.append("Combined line-only subset: " + ratio(coverage["line_subset"]["native"]))
    excluded = coverage["line_subset"]["excluded_statement_flags"]
    if excluded:
        lines.append("Statement-only jobs excluded from line subset: " + ", ".join(excluded))
    lines.append("Compatible overlapping source paths: " + (", ".join(result["overlap"]) or "none"))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--json", action="store_true", help="emit original API observation")
    args = parser.parse_args(argv)
    try:
        result = review(args.manifest, args.source_root)
    except (ValueError, OSError, RuntimeError, TypeError, KeyError, OverflowError) as error:
        print(f"selected-job aggregation unavailable: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
