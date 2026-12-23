"""Explain a Go statement-coverage delta without checking out either source tree."""
import argparse
import fnmatch
import html
import json
import os
import re
import sys
from fractions import Fraction
from pathlib import Path

__version__ = "0.3.0"

BLOCK = re.compile(r"(.+):([0-9]+)\.([0-9]+),([0-9]+)\.([0-9]+) ([0-9]+) ([0-9]+)")
PROFILE_SUFFIXES = {".out", ".cov"}


def parse(lines):
    lines = iter(lines)
    if next(lines, "").strip() not in {"mode: set", "mode: count", "mode: atomic"}:
        raise ValueError("missing or invalid profile mode")
    blocks = {}
    for number, line in enumerate(lines, 2):
        match = BLOCK.fullmatch(line.rstrip("\r\n"))
        if not match:
            raise ValueError(f"invalid block on line {number}")
        name, *fields = match.groups()
        a, b, c, d, size, hits = map(int, fields)
        if min(a, b, c, d) < 1 or (a, b) > (c, d) or not name.isprintable():
            raise ValueError(f"invalid location on line {number}")
        key = (name, a, b, c, d)
        old_size, seen = blocks.get(key, (size, False))
        if old_size != size:
            raise ValueError(f"conflicting statement counts on line {number}")
        blocks[key] = size, seen or hits > 0
    files = {}
    for (name, *_), (size, seen) in blocks.items():
        covered, total = files.get(name, (0, 0))
        files[name] = covered + size * seen, total + size
    if not any(n for _, n in files.values()):
        raise ValueError("no measurable statements")
    return files


def read(path):
    try:
        with Path(path).open(encoding="utf-8-sig") as stream:
            return parse(stream)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def totals(files):
    if not files:
        raise ValueError("no measurable statements")
    covered = sum(c for c, _ in files.values())
    total = sum(n for _, n in files.values())
    if total <= 0:
        raise ValueError("no measurable statements")
    return covered, total


def _normalize_paths(files, side):
    normalized = {}
    original_names = {}
    for name, counts in files.items():
        path = name.replace(chr(92), "/")
        if path in normalized:
            raise ValueError(
                f"{side} profile separator normalization collision: "
                f"{original_names[path]!r} and {name!r} both map to {path!r}"
            )
        normalized[path] = counts
        original_names[path] = name
    return normalized


def package_of(path):
    normalized = path.replace(chr(92), "/")
    if "/" not in normalized:
        return "."
    return normalized.rsplit("/", 1)[0] or "/"


def _matches_any(name, patterns):
    normalized = name.replace(chr(92), "/")
    for pattern in patterns:
        norm_pattern = pattern.replace(chr(92), "/")
        if fnmatch.fnmatchcase(name, pattern) or fnmatch.fnmatchcase(normalized, norm_pattern):
            return True
    return False


def filter_files(files, exclude=()):
    patterns = [p for p in exclude if p]
    if not patterns:
        return dict(files)
    kept = {name: counts for name, counts in files.items() if not _matches_any(name, patterns)}
    if not kept:
        raise ValueError("no measurable statements after exclusions")
    return kept


def aggregate_packages(files):
    packages = {}
    for name, (covered, total) in files.items():
        pkg = package_of(name)
        old_cov, old_tot = packages.get(pkg, (0, 0))
        packages[pkg] = old_cov + covered, old_tot + total
    return packages


def _diff_entries(base, head, rate, total_head, key_name):
    rows = []
    for name in sorted(base.keys() | head.keys()):
        a, b = base.get(name, (0, 0))
        c, d = head.get(name, (0, 0))
        status = "head-only" if name not in base else "base-only" if name not in head else "both"
        if status == "both" and (a, b) == (c, d):
            continue
        impact = 100 * ((c - a) - rate * (d - b)) / total_head
        rows.append({
            key_name: name,
            "scope": status,
            "before": [a, b],
            "after": [c, d],
            "impact_pp": float(impact),
        })
    rows.sort(key=lambda row: -abs(row["impact_pp"]))
    return rows


def compare(base, head, *, normalize_separators=False, exclude=(), by_package=False):
    if normalize_separators:
        base = _normalize_paths(base, "base")
        head = _normalize_paths(head, "head")
    if exclude:
        base = filter_files(base, exclude)
        head = filter_files(head, exclude)
    x, n = totals(base)
    y, m = totals(head)
    rate = Fraction(x, n)
    rows = _diff_entries(base, head, rate, m, "file")
    report = {
        "before": [x, n],
        "after": [y, m],
        "delta_pp": float(100 * (Fraction(y, m) - rate)),
        "scope_changed": base.keys() != head.keys(),
        "files": rows,
    }
    if by_package:
        base_pkgs = aggregate_packages(base)
        head_pkgs = aggregate_packages(head)
        report["packages"] = _diff_entries(base_pkgs, head_pkgs, rate, m, "package")
    return report


def inspect_profile(files, *, normalize_separators=False, exclude=()):
    if normalize_separators:
        files = _normalize_paths(files, "head")
    if exclude:
        files = filter_files(files, exclude)
    covered, total = totals(files)

    def ranked_rows(counts, key):
        rows = []
        for name, (cov, tot) in counts.items():
            row = {
                key: name,
                "covered": cov,
                "total": tot,
                "pct": float(100 * Fraction(cov, tot)) if tot else None,
            }
            if key == "file":
                row["package"] = package_of(name)
            rows.append(row)
        # Unmeasurable rows are not failures: list them after measured rows.
        rows.sort(key=lambda r: (not r["total"],
                                 Fraction(r["covered"], r["total"]) if r["total"] else 0,
                                 r["covered"] - r["total"], r[key]))
        return rows

    return {
        "mode": "single",
        "total": [covered, total],
        "pct": float(100 * Fraction(covered, total)),
        "packages": ranked_rows(aggregate_packages(files), "package"),
        "files": ranked_rows(files, "file"),
    }


def _scan_profiles(directory):
    root = Path(directory)
    found = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            if full.suffix.lower() in PROFILE_SUFFIXES:
                rel = full.relative_to(root).as_posix()
                found[rel] = full
    return found


def compare_dirs(base_dir, head_dir, *, normalize_separators=False, exclude=(), by_package=False):
    base_profiles = _scan_profiles(base_dir)
    head_profiles = _scan_profiles(head_dir)
    if not base_profiles and not head_profiles:
        raise ValueError("no coverage profiles (*.out, *.cov) found in either directory")
    missing_in_head = sorted(base_profiles.keys() - head_profiles.keys())
    missing_in_base = sorted(head_profiles.keys() - base_profiles.keys())
    matched = sorted(base_profiles.keys() & head_profiles.keys())
    profiles = {}
    for rel in matched:
        profiles[rel] = compare(
            read(base_profiles[rel]),
            read(head_profiles[rel]),
            normalize_separators=normalize_separators,
            exclude=exclude,
            by_package=by_package,
        )
    # Added modules have no delta, but their absolute coverage is measurable.
    head_only_totals = {}
    for rel in missing_in_base:
        files = read(head_profiles[rel])
        try:
            if normalize_separators:
                files = _normalize_paths(files, "head")
            if exclude:
                files = filter_files(files, exclude)
            head_only_totals[rel] = list(totals(files))
        except ValueError as error:
            raise ValueError(f"{head_profiles[rel]}: {error}") from error
    scope_changed = bool(missing_in_head or missing_in_base or any(
        r["scope_changed"] for r in profiles.values()
    ))
    return {
        "mode": "directory",
        "scope_changed": scope_changed,
        "missing_in_head": missing_in_head,
        "missing_in_base": missing_in_base,
        "head_only_totals": head_only_totals,
        "profiles": profiles,
    }


def parse_threshold(raw, *, name, maximum=None):
    text = str(raw).strip()
    if not text:
        raise ValueError(f"{name} must be a finite number")
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid {name} value: {raw!r}") from exc
    if value < 0:
        raise ValueError(f"{name} must be >= 0")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return value


def _check_single_thresholds(pair, min_coverage, label=""):
    prefix = f"{label}: " if label else ""
    failures = []
    if min_coverage is not None:
        cov, tot = pair
        pct = Fraction(cov, tot) * 100
        if pct < min_coverage:
            failures.append(
                f"{prefix}coverage {float(pct):.2f}% ({cov}/{tot}) is below minimum {float(min_coverage):.2f}%"
            )
    return failures


def _check_pair_thresholds(report, min_coverage, max_drop_pp, label=""):
    prefix = f"{label}: " if label else ""
    failures = _check_single_thresholds(report["after"], min_coverage, label)
    if max_drop_pp is not None:
        x, n = report["before"]
        y, m = report["after"]
        delta = (Fraction(y, m) - Fraction(x, n)) * 100
        if delta < -max_drop_pp:
            failures.append(
                f"{prefix}coverage delta {float(delta):+.3f} pp exceeds max drop {float(max_drop_pp):.3f} pp"
            )
    return failures


def evaluate_thresholds(report, *, min_coverage=None, max_drop_pp=None):
    min_cov = parse_threshold(min_coverage, name="--min-coverage", maximum=Fraction(100)) if min_coverage is not None else None
    max_drop = parse_threshold(max_drop_pp, name="--max-drop-pp") if max_drop_pp is not None else None
    mode = report.get("mode")
    if mode == "single":
        if max_drop is not None:
            raise ValueError("--max-drop-pp requires both base and head profiles")
        return _check_single_thresholds(report["total"], min_cov)
    if mode == "directory":
        failures = []
        matched = report["profiles"]
        if max_drop is not None and not matched:
            raise ValueError("--max-drop-pp needs at least one matched profile across the directories")
        if min_cov is not None:
            added = report["missing_in_base"]
            if not matched and not added:
                raise ValueError("--min-coverage needs at least one candidate profile")
            for name in added:
                pair = report.get("head_only_totals", {}).get(name)
                if pair is None:
                    raise ValueError(f"{name}: no candidate totals; regenerate the directory report")
                failures.extend(_check_single_thresholds(pair, min_cov, name))
        for name, sub in matched.items():
            failures.extend(_check_pair_thresholds(sub, min_cov, max_drop, label=name))
        return failures
    return _check_pair_thresholds(report, min_cov, max_drop)


def _format_score(pair):
    a, b = pair
    return f"{a}/{b} ({100 * a / b:.2f}%)"


def format_pct(pct):
    return "N/A" if pct is None else f"{pct:.2f}%"


def render_single(report):
    print(f"Total: {_format_score(report['total'])}")
    print("\nPackages:")
    for row in report["packages"]:
        print(f"{format_pct(row['pct']):>7}  {row['covered']}/{row['total']}  {row['package']}")
    print("\nFiles:")
    for row in report["files"]:
        print(f"{format_pct(row['pct']):>7}  {row['covered']}/{row['total']}  {row['file']}")


def render_pair(report, *, by_package=False):
    print(f"{_format_score(report['before'])} -> {_format_score(report['after'])}  {report['delta_pp']:+.3f} pp")
    if report["scope_changed"]:
        print("File lists differ. Check build tags, package filters, renames and deletions.")
    if by_package and "packages" in report:
        print("\nBy package:")
        for row in report["packages"]:
            a, b = row["before"]
            c, d = row["after"]
            print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9} {a}/{b} -> {c}/{d}  {row['package']}")
        print("\nBy file:")
    for row in report["files"]:
        a, b = row["before"]
        c, d = row["after"]
        print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9} {a}/{b} -> {c}/{d}  {row['file']}")


def render_directory(report, *, by_package=False):
    if report["missing_in_head"]:
        print("Missing in head:")
        for name in report["missing_in_head"]:
            print(f"  - {name}")
    if report["missing_in_base"]:
        print("Missing in base:")
        for name in report["missing_in_base"]:
            print(f"  - {name}")
    for name, sub in report["profiles"].items():
        print(f"\n[{name}]")
        render_pair(sub, by_package=by_package)


def render(report, *, by_package=False):
    mode = report.get("mode")
    if mode == "single":
        render_single(report)
    elif mode == "directory":
        render_directory(report, by_package=by_package)
    else:
        render_pair(report, by_package=by_package)


def _html_escape(value):
    return html.escape(str(value), quote=True)


def _html_shell(title, body):
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">\n"
        f"<title>{_html_escape(title)}</title>\n"
        "<style>\n"
        "*{box-sizing:border-box}body{margin:0;background:#f4f6f2;color:#173a36;font:15px/1.5 system-ui,sans-serif}"
        "main{max-width:960px;margin:auto;padding:20px}h1{font-size:28px;margin:0 0 8px;letter-spacing:-.03em}"
        "h2{font-size:19px;margin:20px 0 10px}section{background:#fff;border:1px solid #d6e0d9;border-radius:14px;"
        "padding:18px;margin-top:16px}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));"
        "gap:10px;margin:14px 0}.kpi{background:#f4f6f2;border:1px solid #d6e0d9;border-radius:10px;padding:12px}"
        ".kpi small{display:block;font:600 11px monospace;letter-spacing:.06em;color:#41635f;text-transform:uppercase}"
        ".kpi strong{font-size:22px}.notice{background:#fff2d9;color:#764210;padding:12px;border-radius:8px;margin:12px 0}"
        "table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px 6px;"
        "border-bottom:1px solid #dae6de;overflow-wrap:anywhere}th{font-size:12px;color:#41635f}"
        ".num{font-variant-numeric:tabular-nums;white-space:nowrap}.pos{color:#0f6f5e}.neg{color:#b34b33}"
        ".track{background:#e6ece7;height:10px;border-radius:4px;overflow:hidden;min-width:60px}"
        ".fill{height:100%;background:#13836f}.fill.neg{background:#b34b33}.wrap{overflow-x:auto}"
        "footer{margin:20px 0;font-size:12px;color:#41635f}\n"
        "</style>\n"
        "</head>\n"
        f"<body><main>{body}<footer>Generated by CoverWhy v{_html_escape(__version__)} · "
        "Static offline report.</footer></main></body>\n"
        "</html>\n"
    )


def _html_delta_table(rows, key_name, heading):
    if not rows:
        return f"<h2>{_html_escape(heading)}</h2><p>No changes.</p>"
    max_abs = max((abs(r["impact_pp"]) for r in rows), default=1.0) or 1.0
    out = [
        f"<h2>{_html_escape(heading)}</h2>",
        '<div class="wrap"><table><thead><tr>'
        f"<th>{_html_escape(key_name.title())}</th><th>Scope</th>"
        "<th>Before</th><th>After</th><th>Impact</th><th>Bar</th>"
        "</tr></thead><tbody>",
    ]
    for row in rows:
        impact = row["impact_pp"]
        cls = "neg" if impact < 0 else "pos"
        width = min(100.0, 100.0 * abs(impact) / max_abs)
        a, b = row["before"]
        c, d = row["after"]
        out.append(
            "<tr>"
            f"<td><code>{_html_escape(row[key_name])}</code></td>"
            f"<td>{_html_escape(row['scope'])}</td>"
            f'<td class="num">{a}/{b}</td>'
            f'<td class="num">{c}/{d}</td>'
            f'<td class="num {cls}">{impact:+.3f} pp</td>'
            f'<td><div class="track"><div class="fill {cls}" style="width:{width:.1f}%"></div></div></td>'
            "</tr>"
        )
    out.append("</tbody></table></div>")
    return "".join(out)


def _html_single_coverage(pct):
    bar = (f'<div class="track"><div class="fill" style="width:{pct:.1f}%"></div></div>'
           if pct is not None else "")
    return f'<td class="num">{format_pct(pct)}</td><td>{bar}</td>'


def _html_single_section(report):
    cov, tot = report["total"]
    parts = [
        "<h1>CoverWhy · Coverage Report</h1>",
        '<section><div class="kpis">'
        f'<div class="kpi"><small>Total</small><strong>{report["pct"]:.2f}%</strong></div>'
        f'<div class="kpi"><small>Statements</small><strong>{cov}/{tot}</strong></div>'
        f'<div class="kpi"><small>Packages</small><strong>{len(report["packages"])}</strong></div>'
        f'<div class="kpi"><small>Files</small><strong>{len(report["files"])}</strong></div>'
        "</div>",
        "<h2>By package</h2><div class=\"wrap\"><table><thead><tr>"
        "<th>Package</th><th>Statements</th><th>Coverage</th><th>Bar</th>"
        "</tr></thead><tbody>",
    ]
    for row in report["packages"]:
        parts.append(
            "<tr>"
            f"<td><code>{_html_escape(row['package'])}</code></td>"
            f'<td class="num">{row["covered"]}/{row["total"]}</td>'
            f'{_html_single_coverage(row["pct"])}'
            "</tr>"
        )
    parts.append("</tbody></table></div>")
    parts.append(
        "<h2>By file</h2><div class=\"wrap\"><table><thead><tr>"
        "<th>File</th><th>Statements</th><th>Coverage</th><th>Bar</th>"
        "</tr></thead><tbody>"
    )
    for row in report["files"]:
        parts.append(
            "<tr>"
            f"<td><code>{_html_escape(row['file'])}</code></td>"
            f'<td class="num">{row["covered"]}/{row["total"]}</td>'
            f'{_html_single_coverage(row["pct"])}'
            "</tr>"
        )
    parts.append("</tbody></table></div></section>")
    return "".join(parts)


def _html_pair_section(report, heading=None):
    x, n = report["before"]
    y, m = report["after"]
    delta = report["delta_pp"]
    cls = "neg" if delta < 0 else "pos"
    parts = ["<section>"]
    if heading:
        parts.append(f"<h2>{_html_escape(heading)}</h2>")
    parts.append(
        '<div class="kpis">'
        f'<div class="kpi"><small>Baseline</small><strong>{100 * x / n:.2f}%</strong></div>'
        f'<div class="kpi"><small>Head</small><strong>{100 * y / m:.2f}%</strong></div>'
        f'<div class="kpi"><small>Delta</small><strong class="{cls}">{delta:+.3f} pp</strong></div>'
        f'<div class="kpi"><small>Scope</small><strong>{"Changed" if report["scope_changed"] else "Unchanged"}</strong></div>'
        "</div>"
    )
    if report["scope_changed"]:
        parts.append(
            '<p class="notice">File lists differ. Check build tags, package filters, renames and deletions.</p>'
        )
    if "packages" in report:
        parts.append(_html_delta_table(report["packages"], "package", "Impact by package"))
    parts.append(_html_delta_table(report["files"], "file", "Impact by file"))
    parts.append("</section>")
    return "".join(parts)


def render_html(report):
    mode = report.get("mode")
    if mode == "single":
        return _html_shell("CoverWhy · Coverage Report", _html_single_section(report))
    if mode == "directory":
        parts = ["<h1>CoverWhy · Multi-Module Report</h1>"]
        if report["missing_in_head"]:
            items = "".join(f"<li><code>{_html_escape(p)}</code></li>" for p in report["missing_in_head"])
            parts.append(f'<div class="notice"><strong>Missing in head:</strong><ul>{items}</ul></div>')
        if report["missing_in_base"]:
            items = "".join(f"<li><code>{_html_escape(p)}</code></li>" for p in report["missing_in_base"])
            parts.append(f'<div class="notice"><strong>Missing in base:</strong><ul>{items}</ul></div>')
        for name, sub in report["profiles"].items():
            parts.append(_html_pair_section(sub, heading=name))
        return _html_shell("CoverWhy · Multi-Module Report", "".join(parts))
    return _html_shell("CoverWhy · Coverage Diff", "<h1>CoverWhy · Coverage Diff</h1>" + _html_pair_section(report))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="baseline profile/directory, or single profile to inspect")
    parser.add_argument("head", type=Path, nargs="?", help="candidate profile or directory")
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    parser.add_argument("--strict-scope", action="store_true", help="exit 1 when file or profile lists differ")
    parser.add_argument("--normalize-separators", action="store_true",
                        help="compare backslashes and forward slashes as equivalent")
    parser.add_argument("--by-package", action="store_true",
                        help="include statement-weighted per-package deltas")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help="exclude files matching glob pattern (repeatable)")
    parser.add_argument("--min-coverage", metavar="PCT",
                        help="exit 1 if coverage percent is below PCT (exact Fraction, 0..100)")
    parser.add_argument("--max-drop-pp", metavar="PP",
                        help="exit 1 if coverage drops by more than PP percentage points (exact Fraction, >=0)")
    parser.add_argument("--html", type=Path, metavar="FILE",
                        help="write a standalone escaped, CSP-locked HTML report")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    try:
        if args.head is None:
            if args.strict_scope:
                raise ValueError("--strict-scope requires both base and head profiles")
            if args.max_drop_pp is not None:
                raise ValueError("--max-drop-pp requires both base and head profiles")
            if args.base.is_dir():
                raise ValueError("single-profile mode expects a file, not a directory")
            report = inspect_profile(
                read(args.base),
                normalize_separators=args.normalize_separators,
                exclude=args.exclude,
            )
        elif args.base.is_dir() or args.head.is_dir():
            if not (args.base.is_dir() and args.head.is_dir()):
                raise ValueError("both arguments must be directories when comparing directories")
            report = compare_dirs(
                args.base,
                args.head,
                normalize_separators=args.normalize_separators,
                exclude=args.exclude,
                by_package=args.by_package,
            )
        else:
            report = compare(
                read(args.base),
                read(args.head),
                normalize_separators=args.normalize_separators,
                exclude=args.exclude,
                by_package=args.by_package,
            )
        failures = evaluate_thresholds(
            report,
            min_coverage=args.min_coverage,
            max_drop_pp=args.max_drop_pp,
        )
        if args.html is not None:
            args.html.write_text(render_html(report), encoding="utf-8")
    except (ValueError, OSError) as error:
        parser.error(str(error))

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        render(report, by_package=args.by_package)

    for message in failures:
        print(f"Threshold failed: {message}", file=sys.stderr)

    scope_fail = bool(args.strict_scope and report.get("scope_changed", False))
    return int(bool(failures) or scope_fail)


if __name__ == "__main__":
    raise SystemExit(main())
