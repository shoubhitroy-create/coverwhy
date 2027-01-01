"""Source-only advisory JUnit windows, with a separately retained manifest pin.

Input coverwhy-run-window-v1 has project, branch, expected_shards and runs.
Each run has id, at (UTC second), commit (full lower-case SHA) and shards
mapping expected names to {path, sha256}. Use paths beneath the manifest.
Omit a missing shard to record a gap. Exact inclusive endpoints must match.
Output coverwhy-run-window-result-v1 embeds W28 grouped analytics unchanged.
Exit 0 means readable observed groups, never a test verdict. Partial groups
exit 2 with evidence. Invalid pins, scope or ordering exit 2 without a report.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import tempfile

import coverwhy_test_analytics as analytics
from coverwhy_evidence_io import EvidenceArgumentParser, read_selected_bytes, emit_stdout
from coverwhy_workspace.safeio import relative


def _need(ok):
    if not ok:
        raise ValueError("invalid run window")


def _distinct(items):
    result = {}
    for k, v in items:
        _need(k not in result)
        result[k] = v
    return result


def _label(value):
    _need(isinstance(value, str) and 0 < len(value) <= analytics.DISPLAY_CHARS
          and value.strip() == value and value.isprintable() and "##[" not in value)


def _stamp(value):
    _need(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value))
    datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _select(doc, branch, since, until, base_commit, head_commit):
    _need(type(doc) is dict and set(doc) == {"schema", "project", "branch", "expected_shards", "runs"})
    _need(doc["schema"] == "coverwhy-run-window-v1" and doc["branch"] == branch)
    _label(doc["project"])
    _label(branch)
    _stamp(since)
    _stamp(until)
    names, runs = doc["expected_shards"], doc["runs"]
    _need(type(names) is list and type(runs) is list and names and len(runs)*len(names) <= analytics.MAX_RUNS)
    for name in names:
        _label(name)
    _need(len(set(names)) == len(names))
    ids, prior, selected, earlier = set(), "", [], set()
    for run in runs:
        _need(type(run) is dict and set(run) == {"id", "at", "commit", "shards"})
        _label(run["id"])
        _stamp(run["at"])
        _need(run["id"] not in ids and run["at"] > prior)
        ids.add(run["id"])
        prior = run["at"]
        _need(type(run["commit"]) is str and re.fullmatch("[0-9a-f]{40}", run["commit"]))
        _need(type(run["shards"]) is dict and set(run["shards"]) <= set(names))
        for item in run["shards"].values():
            _need(type(item) is dict and set(item) == {"path", "sha256"})
            _need(type(item["path"]) is str and type(item["sha256"]) is str
                  and re.fullmatch("[0-9a-f]{64}", item["sha256"]))
            relative(item["path"])
            if prior < since:
                earlier.add(item["sha256"])
            elif prior <= until:
                # An earlier declaration cannot silently become a fresh sample.
                _need(item["sha256"] not in earlier)
        if since <= prior <= until:
            selected.append(run)
    _need(len(selected) >= 2 and selected[0]["commit"] == base_commit
          and selected[-1]["commit"] == head_commit)
    return selected


def _drilldown(groups, analysis, project):
    # Resolve W28 slots against full identities, never the truncated labels.
    # Reuse the same bounded reader on the private immutable input copies.
    parts, _ = analytics._read_runs([p for group in groups for p in group.values()])
    iterator = iter(parts)
    owners, keys = [], set()
    for group, summary in zip(groups, analysis["runs"]):
        owner = {}
        owners.append(owner)
        for name in group:
            part = next(iterator)
            if summary["state"] == "observed":
                for key, obs in part.observations.items():
                    owner[key] = name
                    if obs.state != "ambiguous":
                        keys.add(key)
    ordered = sorted(keys)
    _need(len(ordered) == analysis["summary"]["test_identities"])
    result = []
    for row in analysis["tests"]:
        key = ordered[row["identity_slot"]-1]
        _need(analytics._test_label(key) == row["display_identity"])
        token = _sha(json.dumps([project, key], separators=(",", ":"), ensure_ascii=True).encode())
        result.append(dict(identity_sha256=token, identity_slot=row["identity_slot"],
                           name=row["display_identity"]["name"], shards=[o.get(key) for o in owners],
                           sequence=row["states_in_supplied_run_order"],
                           adverse=row["recorded_adverse_observations"],
                           known=row["known_pass_or_adverse_observations"],
                           positive_times=row["duration_distribution"]["positive_samples"],
                           timing=row["duration_trend"]["status"],
                           alternation=row["alternation_candidate"], recurrent=row["recurrent_adverse_candidate"]))
    return result


def analyze_window(path, expected_sha256, *, branch, since, until, base_commit, head_commit,
                   same_scope=False, limit=20):
    """Read pinned selected bytes once. Metadata and execution identity are operator assertions."""
    path = Path(path)
    raw = read_selected_bytes(path, analytics.MAX_GROUP_MANIFEST_BYTES)
    _need(same_scope is True and _sha(raw) == expected_sha256)
    doc = json.loads(raw.decode("utf8"), object_pairs_hook=_distinct)
    runs = _select(doc, branch, since, until, base_commit, head_commit)
    groups = []
    remaining = analytics.MAX_INPUT_BYTES
    with tempfile.TemporaryDirectory(prefix="cw-window-") as folder:
        for i, run in enumerate(runs):
            group = {}
            groups.append(group)
            for j, (name, item) in enumerate(sorted(run["shards"].items())):
                data = read_selected_bytes(path.parent.joinpath(*relative(item["path"])),
                                           min(remaining, analytics.MAX_REPORT_BYTES))
                _need(_sha(data) == item["sha256"])
                remaining -= len(data)
                group[name] = Path(folder) / f"{i}-{j}.xml"
                group[name].write_bytes(data)
        analysis = analytics.analyze_shards(groups, expected_shards=doc["expected_shards"],
                                            same_scope=True, limit=limit)
        drilldown = _drilldown(groups, analysis, doc["project"])
    return dict(schema="coverwhy-run-window-result-v1", project=doc["project"], branch=branch,
                since=since, until=until, manifest_sha256=expected_sha256,
                metadata_authenticated=False, ci_outcome="unknown", analysis=analysis,
                selected_runs=[dict(id=r["id"], at=r["at"], commit=r["commit"],
                                    report_pins={k: v["sha256"] for k, v in r["shards"].items()}) for r in runs],
                drilldown=drilldown)


def render(report):
    lines = [f"Local observations for {report['project']} on {report['branch']}",
             "Run labels and times are caller assertions. CI outcome unknown. No causal flakiness claim."]
    for run, group in zip(report["selected_runs"], report["analysis"]["runs"]):
        lines.append(f"{run['at']} {run['id']} {run['commit']} {group['state']} " + ", ".join(group["issues"]))
    for row in report["drilldown"]:
        name = json.dumps(row["name"], ensure_ascii=True)
        lines.append(f"{row['identity_sha256']} {name}  {row['adverse']}/{row['known']} adverse/known  "
                     + " -> ".join(row["sequence"]) + f"  positive timings {row['positive_times']} ({row['timing']})")
    lines.append(f"Other identities omitted: {report['analysis']['omitted_test_rows']}")
    return "\n".join(lines).replace("##[", "# [") + "\n"


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    for flag in ("sha256", "branch", "since", "until", "base-commit", "head-commit"):
        parser.add_argument("--" + flag, action="append", required=True)
    parser.add_argument("--same-scope", action="store_true", required=True)
    parser.add_argument("--json", action="store_true")
    args = vars(parser.parse_args(argv))
    path = args.pop("manifest")
    machine = args.pop("json")
    scope = args.pop("same_scope")
    try:
        _need(all(len(values) == 1 for values in args.values()))
        result = analyze_window(path, args.pop("sha256")[0], same_scope=scope,
                                **{k: v[0] for k, v in args.items()})
    except (ValueError, RecursionError, OSError):
        parser.error("unable to verify selected run window")
    text = json.dumps(result, sort_keys=True, ensure_ascii=True).replace("##[", "#\\u0023[") if machine else render(result)
    return 2 if emit_stdout(text) or result["analysis"]["run_counts"]["partial"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
