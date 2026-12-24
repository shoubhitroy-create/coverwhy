"""Reproducible local parse/compare benchmark (not a CI performance gate)."""
import json
from pathlib import Path
import resource
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import testhealth as th  # noqa: E402


def main():
    n = int(sys.argv[1])
    if not 1 <= n <= th.MAX_CASES:
        raise SystemExit("choose 1..100000 cases")
    with tempfile.TemporaryDirectory() as tmp:
        base, head = Path(tmp) / "base.xml", Path(tmp) / "head.xml"
        for p in (base, head):
            with p.open("w", encoding="utf-8") as f:
                f.write(f'<testsuite name="benchmark" tests="{n}">')
                for i in range(n):
                    element = "<failure/>" if p == head and i == 0 else ""
                    f.write(f'<testcase classname="demo" name="test_{i:06d}" time="0.1">{element}</testcase>')
                f.write("</testsuite>")
        start = time.perf_counter()
        before, after = th.read_report(base), th.read_report(head)
        parsed = time.perf_counter()
        result = th.compare_reports(before, after)
        end = time.perf_counter()
        assert result["change_counts"]["regression"] == 1
        assert result["change_counts"]["unchanged"] == n - 1
        print(json.dumps({"cases_per_report": n, "bytes_total": base.stat().st_size + head.stat().st_size,
                          "parse_seconds": parsed-start, "compare_seconds": end-parsed,
                          "total_seconds": end-start, "peak_rss_raw": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          "peak_rss_unit": "KiB" if sys.platform.startswith("linux") else "platform-dependent"}))


if __name__ == "__main__":
    main()
