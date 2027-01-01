"""Render saved local test analytics JSON, not raw reports or coverage history."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from html import escape
import json
from pathlib import Path
import re
import sys

from coverwhy_evidence_io import EvidenceArgumentParser, read_selected_bytes

SCHEMA = "coverwhy-local-test-analytics-v1"
MAX_INPUT = 8 * 1024 * 1024
OUTCOMES = ("passed", "failure", "error", "skipped", "unknown")
STATES = OUTCOMES + ("retry", "ambiguous", "missing", "partial", "unavailable", "duplicate")
RUN_STATES = ("observed", "partial", "unavailable", "duplicate")
TREND = ("insufficient_samples", "inconclusive_evidence_gap", "no_separated_shift",
         "slower_candidate", "faster_candidate")
SUMMARY = ("test_identities", "suite_groups", "alternation_candidates",
           "recurrent_adverse_candidates", "slower_candidates", "faster_candidates",
           "identities_with_missing_or_uncertain_evidence")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def count(value, maximum=128000):
    need(type(value) is int and 0 <= value <= maximum, "invalid bounded count")
    return value


def counts(obj, keys):
    need(isinstance(obj, dict) and set(obj) == set(keys), "invalid count fields")
    return {k: count(obj[k]) for k in keys}


def unique(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, "duplicate JSON field")
        result[key] = value
    return result


def seconds(value):
    if value is None:
        return None
    need(isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,12})?", value),
         "invalid duration")
    need(Decimal(value) > 0, "nonpositive quantile")
    return Decimal(value)


def distribution(obj, passed):
    n = count(obj["positive_samples"])
    zero = count(obj["zero_duration_passing_records"])
    missing = count(obj["missing_duration_passing_records"])
    need(n + zero + missing == passed, "duration samples do not match passing observations")
    need(obj["p95_minimum_samples"] == 20 and
         obj["method"] == "nearest_rank_positive_passing_record_seconds", "unknown duration method")
    lo, p50, p95, hi = (seconds(obj[k + "_seconds"]) for k in ("minimum", "p50", "p95", "maximum"))
    need((n == 0 and lo is p50 is p95 is hi is None) or
         (n > 0 and lo is not None and p50 is not None and hi is not None and lo <= p50 <= hi
          and ((n < 20 and p95 is None) or (n >= 20 and p95 is not None and p50 <= p95 <= hi))),
         "inconsistent duration distribution")
    return n, zero, missing, p50, p95


def validate(report):
    need(isinstance(report, dict) and report.get("schema") == SCHEMA, "unsupported analytics schema")
    for key, val in (("advisory_only", True), ("caller_same_scope_asserted", True),
                     ("scope_verified", False), ("independent_executions_verified", False)):
        need(report[key] is val, "invalid scope or provenance declaration")
    need(report["whole_run_completeness"] == "unverified" and
         report["run_order"] == "caller_supplied_oldest_first_not_authenticated",
         "unsupported completeness or order declaration")
    runs = report["runs"]
    need(isinstance(runs, list) and 2 <= len(runs) <= 32, "invalid run inventory")
    rc = counts(report["run_counts"], RUN_STATES)
    observed = Counter()
    for i, row in enumerate(runs, 1):
        need(count(row["run"], 32) == i and row["state"] in RUN_STATES, "invalid run slot")
        state = row["state"]
        observed[state] += 1
        raw = row["recorded"]
        if state == "duplicate":
            ref = count(row["duplicate_of"], 32)
            need(1 <= ref < i and runs[ref-1]["state"] != "duplicate" and
                 raw == runs[ref-1]["recorded"], "invalid duplicate report reference")
        else:
            need(row["duplicate_of"] is None, "unexpected duplicate reference")
        if raw is None:
            need(state in ("duplicate", "unavailable"), "missing recorded counts")
        else:
            need(state != "unavailable", "unavailable report has recorded counts")
            n = count(raw["records"], 30000)
            need(sum(counts(raw["outcomes"], OUTCOMES).values()) == n, "record totals mismatch")
            for key in ("retry_marked_records", "unidentifiable_records", "duplicate_identity_groups"):
                count(raw[key], n)
    need(dict(observed) == {k: v for k, v in rc.items() if v}, "run count mismatch")
    summary = counts(report["summary"], SUMMARY)
    need(summary["suite_groups"] <= summary["test_identities"] <= 4000 and
         all(summary[k] <= summary["test_identities"] for k in SUMMARY[2:]), "invalid summary counts")
    limit = count(report["display_limit_per_table"], 100)
    need(limit >= 1, "invalid table limit")
    test_ids, suite_ids = set(), set()
    for family, total, omitted, id_key, seen in (
        ("tests", "test_identities", "omitted_test_rows", "identity_slot", test_ids),
        ("suites", "suite_groups", "omitted_suite_rows", "suite_slot", suite_ids),
    ):
        rows = report[family]
        need(isinstance(rows, list) and len(rows) == min(summary[total], limit) and
             count(report[omitted]) == summary[total] - len(rows), "omitted row count mismatch")
        for row in rows:
            ident = count(row[id_key], summary[total])
            need(ident > 0 and ident not in seen, "invalid or duplicate identity slot")
            seen.add(ident)
    visible_summary = Counter()
    for row in report["tests"]:
        need(1 <= count(row["suite_slot"], summary["suite_groups"]), "invalid suite slot")
        sc = counts(row["state_counts"], STATES)
        seq = row["states_in_supplied_run_order"]
        need(isinstance(seq, list) and len(seq) == len(runs) and
             all(s in STATES or s in tuple("retry:" + k for k in OUTCOMES) for s in seq),
             "invalid identity states")
        normalized = ["retry" if s.startswith("retry:") else s for s in seq]
        need(dict(Counter(normalized)) == {k: v for k, v in sc.items() if v}, "invalid identity state totals")
        for state, run in zip(normalized, runs):
            need((run["state"] == "observed" and state not in ("duplicate", "partial", "unavailable"))
                 or run["state"] == state, "identity state contradicts report slot")
        adverse = sc["failure"] + sc["error"]
        known = adverse + sc["passed"]
        need(count(row["recorded_adverse_observations"]) == adverse and
             count(row["known_pass_or_adverse_observations"]) == known, "invalid adverse denominator")
        retry = counts(row["retry_marked_outcomes"], OUTCOMES)
        need(sum(retry.values()) == sc["retry"] and
             all(seq.count("retry:" + k) == v for k, v in retry.items()), "retry count mismatch")
        flips = current = longest = 0
        previous = None
        for state in normalized:
            if state == "duplicate":
                continue
            polarity = "pass" if state == "passed" else "adverse" if state in ("failure", "error") else None
            if polarity is None:
                current = 0
            elif previous is not None and previous != polarity:
                flips += 1
                current += 1
                longest = max(longest, current)
            previous = polarity
        need(count(row["adjacent_pass_adverse_changes"]) == flips and
             count(row["maximum_changes_in_uninterrupted_known_segment"]) == longest and
             row["alternation_candidate"] is (longest >= 2) and
             row["recurrent_adverse_candidate"] is (adverse >= 2), "invalid candidate counts")
        n, *_ = distribution(row["duration_distribution"], sc["passed"])
        tr = row["duration_trend"]
        early, late = count(tr["early_samples"], 32), count(tr["late_samples"], 32)
        a, b = seconds(tr["early_p50_seconds"]), seconds(tr["late_p50_seconds"])
        status = tr["status"]
        need(status in TREND and early + late == n and tr["minimum_samples_per_half"] == 3,
             "invalid timing trend")
        complete = n == len(runs) - rc["duplicate"]
        if not complete:
            need(status == "inconclusive_evidence_gap" and a is b is None, "trend bridges evidence gap")
        elif min(early, late) < 3:
            need(status == "insufficient_samples" and a is b is None, "insufficient timing samples")
        else:
            need(status in TREND[2:] and a is not None and b is not None, "invalid timing shift")
            if status == "slower_candidate":
                need(b-a >= Decimal("0.1") and b*2 >= a*3, "invalid slower shift")
            if status == "faster_candidate":
                need(a-b >= Decimal("0.1") and a*2 >= b*3, "invalid faster shift")
        visible_summary["alternation_candidates"] += int(row["alternation_candidate"])
        visible_summary["recurrent_adverse_candidates"] += int(row["recurrent_adverse_candidate"])
        visible_summary["slower_candidates"] += int(status == "slower_candidate")
        visible_summary["faster_candidates"] += int(status == "faster_candidate")
        visible_summary["identities_with_missing_or_uncertain_evidence"] += int(any(
            sc[k] for k in ("missing", "unknown", "ambiguous", "retry", "partial", "unavailable")))
    for key in SUMMARY[2:]:
        need(visible_summary[key] <= summary[key] <= visible_summary[key] + report["omitted_test_rows"],
             "summary contradicts visible identities")
    for row in report["suites"]:
        identities = count(row["distinct_test_identities"], summary["test_identities"])
        need(identities > 0, "empty suite")
        sc = counts(row["test_identity_run_slot_counts"], STATES)
        need(sum(sc.values()) == identities * len(runs), "suite identity slot count mismatch")
        need(sum(counts(row["retry_marked_outcomes"], OUTCOMES).values()) == sc["retry"], "suite retry mismatch")
        for key in SUMMARY[2:6]:
            count(row[key], identities)
        distribution(row["pooled_passing_test_record_duration_distribution"], sc["passed"])
    need(report["status"] in ("observations", "evidence_incomplete", "insufficient_distinct_observed_reports")
         and (report["status"] == "insufficient_distinct_observed_reports") == (rc["observed"] < 2),
         "invalid export status")
    # Never render free-form labels, issues, paths, or supplied limitation text.
    return report


def td(value):
    return "<td>" + escape(str(value)) + "</td>"


def table(caption, headers, rows):
    return ('<div class="scroll" tabindex="0" role="region" aria-label="' + escape(caption) +
            '"><table><caption>' + escape(caption) + '</caption><thead><tr>' +
            "".join('<th scope="col">' + escape(h) + '</th>' for h in headers) +
            '</tr></thead><tbody>' + "".join('<tr><th scope="row">' + escape(str(row[0])) +
            '</th>' + "".join(td(x) for x in row[1:]) + '</tr>' for row in rows) + '</tbody></table></div>')


def dist_cells(obj):
    return [obj["positive_samples"], obj["zero_duration_passing_records"],
            obj["missing_duration_passing_records"], obj["p50_seconds"] or "Not available",
            obj["p95_seconds"] or "Not available (minimum 20 positive samples)"]


def state_text(sc):
    return "; ".join(f"{k}: {sc[k]}" for k in STATES if sc[k]) or "No identity slots"


def render(report):
    rc, s = report["run_counts"], report["summary"]
    run_rows, test_rows, suite_rows = [], [], []
    for row in report["runs"]:
        raw = row["recorded"]
        run_rows.append([row["run"], row["state"] + (f" (copy of {row['duplicate_of']}; not sampled)" if row["duplicate_of"] else ""),
                         raw["records"] if raw is not None else "Unavailable",
                         *([raw["outcomes"][k] for k in OUTCOMES] if raw is not None else ["Unavailable"]*5),
                         raw["retry_marked_records"] if raw is not None else "Unavailable"])
    for row in report["tests"]:
        tr = row["duration_trend"]
        candidate = "; ".join(x for x, yes in (("Alternation candidate", row["alternation_candidate"]),
                    ("Recurrent adverse candidate", row["recurrent_adverse_candidate"])) if yes) or "No candidate recorded"
        test_rows.append([f"Test {row['identity_slot']}", f"Suite {row['suite_slot']}",
                          f"{row['recorded_adverse_observations']} / {row['known_pass_or_adverse_observations']}",
                          state_text(row["state_counts"]), " → ".join(row["states_in_supplied_run_order"]),
                          candidate, *dist_cells(row["duration_distribution"]),
                          tr["status"].replace("_", " ") + f" ({tr['early_samples']} early / {tr['late_samples']} late positive samples)"])
    for row in report["suites"]:
        suite_rows.append([f"Suite {row['suite_slot']}", row["distinct_test_identities"],
                           state_text(row["test_identity_run_slot_counts"]),
                           row["alternation_candidates"], row["recurrent_adverse_candidates"],
                           row["slower_candidates"], row["faster_candidates"],
                           *dist_cells(row["pooled_passing_test_record_duration_distribution"])])
    cards = [("Observed report slots", rc["observed"]), ("Partial / unavailable / duplicate",
             f"{rc['partial']} / {rc['unavailable']} / {rc['duplicate']}"),
             ("Exact test identities", s["test_identities"]), ("Missing or uncertain identities", s["identities_with_missing_or_uncertain_evidence"]),
             ("Alternation / recurrent adverse candidates", f"{s['alternation_candidates']} / {s['recurrent_adverse_candidates']}"),
             ("Slower / faster candidates", f"{s['slower_candidates']} / {s['faster_candidates']}")]
    no_identities = ('<p class="notice">No eligible longitudinal test identities. '
                     'Zero candidate counts do not establish absence of failures; inspect the saved report slots.</p>'
                     if s["test_identities"] == 0 else "")
    dh = ["Positive samples", "Zero-duration passes", "Missing-duration passes", "p50 (seconds)", "p95 (seconds)"]
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Local test analytics dashboard</title><style>
*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f6f8fc;color:#14253d}main{max-width:1120px;margin:auto;padding:1rem}h1{line-height:1.15}nav a{display:inline-block;padding:.5rem;color:#124b8b}a:focus-visible,[tabindex]:focus-visible{outline:3px solid #124b8b;outline-offset:3px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,175px),1fr));gap:.6rem}.card,section,.notice{background:white;border:1px solid #b8c7db;border-radius:.6rem;padding:1rem;margin:.6rem 0}.card strong{display:block;font-size:1.3rem}.notice{border-left:5px solid #9b5c0b}.scroll{overflow:auto;max-width:100%;padding:.2rem}table{border-collapse:collapse;min-width:100%;background:white}th,td{border-bottom:1px solid #ccd6e3;text-align:left;padding:.6rem;min-width:100px;vertical-align:top}thead th{background:#e1eaf6}caption{font-weight:bold;text-align:left;padding:.5rem}td{overflow-wrap:anywhere}section{min-width:0}.skip{position:absolute;left:-999px}.skip:focus{left:1rem;background:white}p{max-width:76ch}
</style></head><body><a class="skip" href="#main">Skip to report</a><main id="main"><h1>Local test analytics dashboard</h1>
<p>Saved JUnit analytics only. Coverage history is a separate view. Advisory evidence, not a CI verdict.</p>
<nav aria-label="Report sections"><a href="#runs">Report slots</a><a href="#tests">Tests and timing</a><a href="#suites">Suite observations</a></nav>
<div class="notice"><strong>Export status: """ + escape(report["status"].replace("_", " ")) + """</strong>
<p>Scope, supplied order, whole-run completeness, timestamps and independent executions are not verified. Distinct bytes are not proof of independent runs. An alternation candidate is not causal flakiness or future failure probability. Unknown, omitted and unavailable evidence is not passing evidence.</p></div><div class="cards">""" + "".join('<div class="card">' + escape(k) + '<strong>' + escape(str(v)) + '</strong></div>' for k,v in cards) + "</div>" + no_identities + """
<section id="runs"><h2>Report slots</h2><p>Raw recorded counts, not authenticated executions. Copies may repeat counts but are not sampled.</p>""" + table("Saved report slot records", ["Slot","State","Recorded tests",*OUTCOMES,"Retry marked"], run_rows) + """</section>
<section id="tests"><h2>Test outcomes and timing</h2><p>Adverse / known counts use only definite pass, failure or error observations. Positive passing record durations alone contribute timing samples. Candidate timing shifts are advisory; gaps prevent a continuous trend. Early and late are caller-ordered segments.</p><p>Omitted test rows: """ + str(report["omitted_test_rows"]) + """. Zero omitted rows does not establish whole-run completeness.</p>""" + table("Test identity observations", ["Identity","Suite","Adverse / known","Identity slot states","States in supplied order","Outcome candidates",*dh,"Timing candidate"], test_rows) + """</section>
<section id="suites"><h2>Suite observations</h2><p>Suite durations pool passing test-record observations, not suite wall-clock time. Omitted suite rows: """ + str(report["omitted_suite_rows"]) + """.</p>""" + table("Suite identity observations", ["Suite","Test identities","Identity slot states","Alternation candidates","Recurrent adverse candidates","Slower candidates","Faster candidates",*dh], suite_rows) + """</section><p>Numeric identity slots are local to this export. Raw report names, file paths and diagnostic strings are omitted. Counts and timings may still be sensitive; review before sharing. No server, account, upload or authentication.</p></main></body></html>"""


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("analytics_json", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        data = read_selected_bytes(args.analytics_json, MAX_INPUT)
        report = validate(json.loads(data, object_pairs_hook=unique))
        html = render(report)
        with args.output.open("x", encoding="utf-8") as out:
            out.write(html)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, ArithmeticError, AttributeError):
        # Do not echo input paths or report contents.
        print("Unable to render selected analytics export; verify schema, counts and new output path.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
