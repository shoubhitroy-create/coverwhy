"""Read an example output; independently reconcile recorded counts and lifecycle decisions."""
import argparse
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree

EXPECTED = [
    ("coverage-fail", "pr-coverage", 10, [5, 6, 2, 0], 0, 1, "policy_failed"),
    ("coverage-fixed", "pr-coverage", 10, [6, 6, 3, 0], 0, 0, "passed"),
    ("tests-fail", "pr-native", 11, [4, 4, 2, 1], 1, 0, "native_failed"),
    ("tests-fixed", "pr-native", 11, [4, 4, 2, 0], 0, 0, "passed"),
]


def read(path):
    return json.loads(path.read_bytes())


def verify(root):
    summary = read(root / "summary.json")
    assert len(summary["results"]) == 4
    assert len({row["head"] for row in summary["results"]}) == 4
    for row, (label, branch, pr, counts, native, policy, gate) in zip(summary["results"], EXPECTED):
        folder = root / label
        totals = read(folder / "head.report")["totals"]
        assert [totals["covered_lines"], totals["num_statements"]] == counts[:2]
        cases = list(ElementTree.parse(folder / "head.xml").getroot().iter("testcase"))
        failed = sum(c.find("failure") is not None or c.find("error") is not None for c in cases)
        assert [len(cases), failed] == counts[2:]
        query = folder / "query.json"
        saved = query.read_bytes()
        assert saved == (root / "commands" / (label + "-retained-query.stdout")).read_bytes()
        assert hashlib.sha256(saved).hexdigest() == row["query_sha256"]
        observation, = json.loads(saved)["items"]
        total, = [r for r in observation["scopes"] if r["name"] == "total"]
        assert [total["covered"], total["measured"]] == counts[:2]
        tests = observation["tests"]
        assert [tests["records"], tests["failed"] + tests["error"]] == counts[2:]
        assert observation["branch"] == row["branch"] == branch and row["pr"] == pr
        assert observation["commit"] == row["head"] and observation["gate"] == gate
        assert observation["native"]["exit_code"] == native and observation["policy"]["exit_code"] == policy
        conclusion = "failure" if native or policy else "success"
        assert read(folder / "check.json")["conclusion"] == conclusion
        for filename in ("selected.json", "composed.json"):
            result = read(folder / filename)
            assert result["check_conclusion"] == conclusion and result["service_gate"] == gate
            assert not result["publisher_authorized"] and not result["network_used"]
            assert result["exit_code"] == (native or policy)
        print(f"{label}: raw totals, JUnit, saved service query and both receipts agree ({gate}).")
    print("All four local lifecycle records reconcile.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    verify(parser.parse_args().output)
