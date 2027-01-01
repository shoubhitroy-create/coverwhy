"""Record an explicit current local job selection as a new review manifest."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coverwhy_line_aggregate import (aggregate_jobs, MAX_CONFIG_BYTES, MAX_FLAGS,
                                     MAX_REPORT_BYTES, MAX_SOURCE_BYTES, MAX_SOURCE_FILES)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, limit, label):
    if not path.is_file():
        raise ValueError(f"{label}: selected file is missing")
    if path.stat().st_size > limit:
        raise ValueError(f"{label}: selected file exceeds capture limit")
    return path.read_bytes()


def relative_report(path, parent):
    try:
        return os.path.relpath(path.resolve(), parent.resolve())
    except ValueError:  # Windows: separate drive.
        return str(path.resolve())


def capture(plan_path, source_root, output):
    if output.exists():
        raise ValueError("output already exists; select a new manifest path")
    plan = json.loads(read_file(plan_path, MAX_CONFIG_BYTES, "collection plan").decode("utf-8"))
    if (not isinstance(plan, dict) or plan.get("schema_version") != 1
            or set(plan) - {"schema_version", "expected_jobs", "jobs", "path_fixes"}):
        raise ValueError("expected collection plan schema version 1")
    expected, jobs = plan.get("expected_jobs"), plan.get("jobs")
    if (not isinstance(expected, list) or not 0 < len(expected) <= MAX_FLAGS
            or not all(isinstance(name, str) and name for name in expected)
            or len(set(expected)) != len(expected) or not isinstance(jobs, dict)):
        raise ValueError("expected_jobs must be a nonempty distinct explicit list")
    missing, extra = set(expected) - set(jobs), set(jobs) - set(expected)
    if missing or extra:
        raise ValueError(f"job inventory differs: missing {sorted(missing)}, unexpected {sorted(extra)}")
    reports, inventory, output_jobs, known_sources = {}, {}, {}, {}
    report_bytes = source_bytes = 0
    for name in expected:
        job = jobs[name]
        if (not isinstance(job, dict) or set(job) != {"format", "report", "configuration_file", "sources"}
                or not all(isinstance(job[k], str) and job[k] for k in ("format", "report", "configuration_file"))
                or not isinstance(job["sources"], list) or not job["sources"]
                or not all(isinstance(p, str) and p and not Path(p).is_absolute()
                           and Path(p).as_posix() == p and ".." not in Path(p).parts
                           for p in job["sources"])
                or len(set(job["sources"])) != len(job["sources"])):
            raise ValueError(f"job {name}: expected report, format, configuration_file and distinct normalized relative sources")
        path = plan_path.parent / job["report"]
        raw = read_file(path, MAX_REPORT_BYTES - report_bytes, f"job {name} report")
        report_bytes += len(raw)
        config = read_file(plan_path.parent / job["configuration_file"],
                           MAX_CONFIG_BYTES, f"job {name} measurement settings")
        sources = {}
        for source in job["sources"]:
            if source not in known_sources:
                if len(known_sources) >= MAX_SOURCE_FILES:
                    raise ValueError("selected source inventory exceeds capture limit")
                data = read_file(source_root / source, MAX_SOURCE_BYTES - source_bytes,
                                 f"job {name} source {source}")
                source_bytes += len(data)
                known_sources[source] = digest(data)
            sources[source] = known_sources[source]
        reports[name] = raw
        inventory[name] = {"format": job["format"], "sha256": digest(raw),
                           "configuration": digest(config), "sources": sources}
        output_jobs[name] = {"report": relative_report(path, output.parent), **inventory[name]}
    # Reuse the normal report collector. A capture is not useful if the known
    # selected files/settings cannot produce a compatible observation.
    aggregate_jobs(reports, inventory, source_root, path_fixes=plan.get("path_fixes"))
    document = {"schema_version": 1, "expected_jobs": expected, "jobs": output_jobs}
    if "path_fixes" in plan:
        document["path_fixes"] = plan["path_fixes"]
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new manifest path (never overwritten)")
    args = parser.parse_args(argv)
    try:
        data = capture(args.plan, args.source_root, args.output)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, OverflowError) as error:
        print(f"selected-job capture unavailable: {error}", file=sys.stderr)
        return 2
    print(f"Recorded {len(data['expected_jobs'])} explicitly selected local jobs: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
