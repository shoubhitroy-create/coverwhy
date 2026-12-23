"""Write only bounded, escaped data to the GitHub Actions job summary."""
import html
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverwhy import compare, read


def main():
    strict = os.environ["COVER_STRICT"].lower()
    if strict not in ("true", "false"):
        raise SystemExit("strict-scope must be true or false")
    try:
        r = compare(read(Path(os.environ["COVER_BASE"])), read(Path(os.environ["COVER_HEAD"])))
    except (ValueError, OSError) as exc:
        raise SystemExit(f"Cannot compare coverage: {exc}") from exc
    delta = r["delta_pp"]
    changed = str(r["scope_changed"]).lower()
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print(f"delta={delta}\nchanged={changed}", file=out)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        print(f"## CoverWhy · {delta:+.3f} percentage points\n", file=out)
        for label, key in [("Base", "before"), ("Head", "after")]:
            a, b = r[key]
            print(f"- {label} {a}/{b} statements ({100*a/b:.2f}%)", file=out)
        if r["scope_changed"]:
            print("\n**File lists differ.** Check build tags, filters and renames.", file=out)
        print("\nLargest changes by file (up to 30)\n\n<pre>", file=out)
        for row in r["files"][:30]:
            name = html.escape(row["file"][:200])
            print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9}  {name}", file=out)
        if not r["files"]:
            print("No changes in file totals.", file=out)
        print("</pre>", file=out)
    return int(strict == "true" and r["scope_changed"])


if __name__ == "__main__":
    raise SystemExit(main())
