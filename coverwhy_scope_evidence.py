"""Source-only current-job analysis. No upload, policy verdict or execution proof.

Extend the selected-job review v1 document with commit, native_exits (each
job's observed exit integer or null), flags (label to distinct job names),
components (label to distinct exact normalized source paths). No implicit
prefix matching. Components may overlap. Use explicit relative report paths
under the manifest directory. Pin JSON bytes independently of the reports.
Exit 0 means a valid observation even if a test job failed. Exit 2 withholds
the entire observation. Do not sum scope rows.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile

import coverwhy_line_aggregate as agg
import coverwhy_policy as policy
import coverwhy_policy_metrics as metrics
from coverwhy_evidence_io import EvidenceArgumentParser, _fixed_error, emit_stdout, read_selected_bytes
from coverwhy_workspace import safeio


def _require(ok):
    if not ok:
        raise ValueError("Invalid current job scope or inventory.")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _distinct(values, limit):
    _require(type(values) is list and 0 < len(values) <= limit
             and all(type(s) is str and s for s in values) and len(set(values)) == len(values))
    return set(values)


def _groups(mapping, allowed):
    _require(type(mapping) is dict and len(mapping) <= 16)
    for name, members in mapping.items():
        _require(type(name) is str and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                 and _distinct(members, len(allowed)) <= allowed)


def _raw_flags(reports, jobs, fixes, source):
    # aggregate_jobs checks the complete inventory, but deliberately does
    # not export cell identities. Reuse W28's bounded collector on those
    # same immutable bytes for file filtering, never apportion a percentage.
    with tempfile.TemporaryDirectory(prefix="cw-scope-") as tmp:
        base = Path(tmp)
        selected = {}
        for i, name in enumerate(sorted(jobs)):
            path = base / f"{i}.report"
            path.write_bytes(reports[name])
            selected[name] = dict(format=jobs[name]["format"], reports=[path.name], expected_reports=1)
        config = base / "scope.json"
        config.write_text(json.dumps(dict(schema_version=1, flags=selected, path_fixes=fixes)), encoding="utf8")
        parsed, _, _ = agg._load(config)
        for flag in parsed["flags"].values():
            flag["gates"] = {metric: {"project": {"min": "0"}}
                             for metric, (_, formats) in metrics.METRICS.items() if flag["format"] in formats}
        result = agg._collect(parsed, base, source)
    for name, flag in result.items():
        spec = jobs[name]
        _require(not flag["problems"] and flag["files"].keys() == spec["sources"].keys()
                 and len(flag["reports"]) == 1 and flag["reports"][0]["sha256"] == spec["sha256"])
        for path, digest in spec["sources"].items():
            raw = source.read(path)
            _require(raw is not None and _sha(raw) == digest)
    return result


def _scope(flags, exits, source, selected):
    groups = {}
    for name, row in flags.items():
        if selected.intersection(row["files"]):
            groups.setdefault(row["format"], {})[name] = row
    observed, details = {}, {}
    for fmt, group in sorted(groups.items()):
        files, problems = policy.union(group)
        _require(not problems)
        paths = {p: None for p in sorted(files) if p in selected}
        hits, total, unit = policy.project_counts(files, selected.__contains__)
        observed[fmt] = dict(agg._ratio(hits, total, True), unit=unit, jobs=sorted(group), files=len(paths))
        details[fmt] = {}
        for metric in metrics.METRICS:
            evidence = metrics.union(group, metric)
            hits, total, problems = metrics.count(metric, evidence, paths, source.read)
            details[fmt][metric] = None if problems or not total else agg._ratio(hits, total, True)
    measured = [bool(row["measured"]) for row in observed.values()]
    return dict(by_format=observed, metrics=details,
                status="unmeasured" if not any(measured) else "observed" if all(measured) else "partial",
                native_exits={name: exits[name] for group in groups.values() for name in group})


def observe(reports, manifest, source_root, *, expected_commit):
    """Use aggregate_jobs bytes and job descriptors (omit the CLI report key)."""
    fields = set("schema_version commit expected_jobs jobs flags components native_exits".split())
    _require(type(manifest) is dict and set(manifest) in (fields, fields | {"path_fixes"})
             and type(manifest["schema_version"]) is int and manifest["schema_version"] == 1)
    commit = policy._commit_sha(manifest["commit"], "commit")
    _require(commit == expected_commit and commit != "0" * len(commit))
    jobs, exits = manifest["jobs"], manifest["native_exits"]
    expected = _distinct(manifest["expected_jobs"], agg.MAX_FLAGS)
    _require(type(jobs) is dict and type(exits) is dict and set(jobs) == expected == set(exits)
             and all(v is None or type(v) is int and 0 <= v <= 255 for v in exits.values()))
    fixes = manifest.get("path_fixes", [])
    _require(type(fixes) is list)
    root = Path(source_root)
    verified = agg.aggregate_jobs(reports, jobs, root, path_fixes=fixes)
    paths = {p for spec in jobs.values() for p in spec["sources"]}
    # Resolved path equality alone misses hard links with distinct labels.
    physical = {}
    for path in sorted(paths):
        stat = (root / path).stat()
        if stat.st_ino:
            _require(physical.setdefault((stat.st_dev, stat.st_ino), path) == path)
    _groups(manifest["flags"], expected)
    _groups(manifest["components"], paths)
    source = agg._BoundedSource(root.resolve(strict=True))
    flags = _raw_flags(reports, jobs, fixes, source)

    def group(names):
        return _scope({k: flags[k] for k in sorted(names)}, exits, source, paths)

    return dict(schema="coverwhy-scope-evidence-preview-v1", commit=commit,
                jobs={k: jobs[k] for k in sorted(jobs)}, project=group(expected),
                flags={k: group(v) for k, v in sorted(manifest["flags"].items())},
                components={k: _scope(flags, exits, source, set(v))
                            for k, v in sorted(manifest["components"].items())},
                component_paths={k: sorted(v) for k, v in sorted(manifest["components"].items())},
                overlap=verified["overlap"], line_subset=verified["coverage"]["line_subset"],
                limits=["Current local selection only. Commit, configuration and native exits are caller assertions.",
                        "No gate or CI outcome. Overlapping scopes are not additive. Null metrics are unavailable."])


def _unique(items):
    data = dict(items)
    _require(len(data) == len(items))
    return data


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    for name in ("--source-root", "--manifest", "--expect-commit", "--expect-sha256"):
        parser.add_argument(name, required=True, action="append")
    args = parser.parse_args(argv)
    try:
        _require(all(len(v) == 1 for v in vars(args).values()))
        path = Path(args.manifest[0])
        data = read_selected_bytes(path, 1024 * 1024)
        digest = _sha(data)
        _require(digest == args.expect_sha256[0])
        doc = json.loads(data.decode("utf8"), object_pairs_hook=_unique)
        _require(type(doc) is dict and type(doc["jobs"]) is dict and len(doc["jobs"]) <= agg.MAX_FLAGS)
        reports, remaining = {}, agg.MAX_REPORT_BYTES
        for name, spec in doc["jobs"].items():
            _require(type(spec) is dict and type(spec["report"]) is str)
            report = path.parent.joinpath(*safeio.relative(spec.pop("report")))
            reports[name] = read_selected_bytes(report, remaining)
            remaining -= len(reports[name])
        result = observe(reports, doc, safeio.validate_root(args.source_root[0]), expected_commit=args.expect_commit[0])
        result["manifest_sha256"] = digest
        return emit_stdout(json.dumps(result, sort_keys=True, ensure_ascii=True).replace("##[", "#\\u0023["))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, OverflowError, IndexError):
        _fixed_error("Scope evidence unavailable. Check inventory, pins, source paths and job reports.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
