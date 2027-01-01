"""Ordinary offline two-PR acceptance: a reviewed local producer, strict review and selected receipt."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from xml.etree import ElementTree

SOURCE = Path(__file__).resolve().parents[2]
PROJECT, REPOSITORY = "toy-pr-workflow", "example/two-pr"
CONFIG = {"schema_version": 1, "flags": {"unit": {
    "format": "coverage-py", "reports": ["head.report"], "expected_reports": 1}},
    "project": {"min": "100"}}
BASE = "def quote(quantity):\n    if quantity < 0:\n        return 0\n    return quantity + 1\n"
SPECIAL = BASE.replace("    return quantity + 1", "    if quantity == 99:\n        return 1\n    return quantity + 1")
CHANGED = BASE.replace("quantity + 1", "quantity + 2")
IDENTITY = "project repository branch head base pull_request workflow_id run_number run_attempt author_id".split()


def test_source(expected=2, special=False):
    text = ("import unittest\nfrom src.main import quote\n"
            "class QuoteTests(unittest.TestCase):\n"
            f"    def test_positive(self): self.assertEqual(quote(1), {expected})\n"
            "    def test_negative(self): self.assertEqual(quote(-1), 0)\n")
    if special:
        text += "    def test_special(self): self.assertEqual(quote(99), 1)\n"
    return text


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    with path.open("xb") as stream:
        stream.write(value if isinstance(value, bytes) else
                     (json.dumps(value, sort_keys=True, indent=2) + "\n").encode())
    return path


def member(root, name):
    path = root / name
    return {"path": name, "sha256": sha(path), "size": path.stat().st_size}


def ordinary_counts(coverage, junit):
    """Independent raw per-file line/count and XML row oracle, not a CoverWhy result."""
    files = json.loads(coverage.read_bytes())["files"]
    covered = sum(len(f["executed_lines"]) for f in files.values())
    measured = covered + sum(len(f["missing_lines"]) for f in files.values())
    records = list(ElementTree.parse(junit).getroot().iter("testcase"))
    failed = sum(r.find("failure") is not None or r.find("error") is not None for r in records)
    return [covered, measured, len(records), failed]


def demo(output, stable_bin):
    if sys.flags.optimize:
        raise RuntimeError("Run this acceptance example with assertions enabled.")
    git = shutil.which("git")
    bash = shutil.which("bash")
    stable_tests = stable_bin.with_name("coverwhy-tests")
    if (os.name != "posix" or not git or not bash or importlib.util.find_spec("coverage") is None
            or not os.access(stable_bin, os.X_OK) or not os.access(stable_tests, os.X_OK)):
        raise RuntimeError("Requires local POSIX Git, bash, coverage.py and explicit installed v0.8.0 CLI binaries; no downloads.")
    output.mkdir(mode=0o700)
    repo = output / "repo"
    repo.mkdir()
    logs = output / "commands"
    logs.mkdir()
    producer_dir = output / "native-runs"
    producer_dir.mkdir()
    home = output / "empty-home"
    home.mkdir()
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(home),
           "LANG": "C.UTF-8", "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "",
           "GIT_AUTHOR_NAME": "CoverWhy fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
           "GIT_COMMITTER_NAME": "CoverWhy fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
           "PIP_NO_INDEX": "1"}
    calls = []

    def run(label, command, expected=0, extra=None):
        argv = list(map(str, command))
        receipt = {"label": label, "argv": argv, "expected": expected, "cwd": str(repo)}
        p = subprocess.run(argv, cwd=repo, env={**env, **(extra or {})},
                           capture_output=True, timeout=120, check=False)
        receipt["actual"] = p.returncode
        calls.append(receipt)
        save(logs / (label + ".json"), receipt)
        save(logs / (label + ".stdout"), p.stdout)
        save(logs / (label + ".stderr"), p.stderr)
        if p.returncode != expected:
            raise RuntimeError(f"{label}: expected exit {expected}, got {p.returncode}; inspect saved logs")
        return p.stdout

    def py(label, module, *args, expected=0):
        return run(label, [sys.executable, "-B", "-m", module, *args], expected)

    def g(label, *args):
        return run(label, [git, "-c", "commit.gpgsign=false", *args]).decode().strip()

    if run("stable-version", [stable_bin, "--version"]).strip() != b"coverwhy 0.8.0":
        raise RuntimeError("The existing advisory envelope expects the published v0.8.0 CLI.")
    (repo / "src").mkdir()
    # Namespace package: avoid producer-version differences in empty __init__.py reports.
    (repo / "tests").mkdir()
    source = repo / "src/main.py"
    test = repo / "tests/test_main.py"
    cfg = save(repo / "coverwhy.json", CONFIG)
    source.write_text(BASE)
    test.write_text(test_source())
    g("git-init", "init", "-q", "-b", "main")
    g("git-base-add", "add", "--all")
    g("git-ancestor", "commit", "-qm", "reviewed ancestor")
    ancestor = g("git-ancestor-id", "rev-parse", "HEAD")
    source.write_text(BASE + "# Reviewed baseline\n")
    g("git-baseline-add", "add", "-u")
    g("git-baseline", "commit", "-qm", "reviewed baseline")
    base = g("git-baseline-id", "rev-parse", "HEAD")
    cfg_pin = sha(cfg)
    producer = json.loads(py("identify", "coverwhy_local_run_proof", "identify"))
    db = output / "history.sqlite"
    py("service-init", "coverwhy_service", "init", "--db", db)

    def native(label, folder, head, reviewed, branch, pr, number, expected):
        nonce = secrets.token_hex(32)
        req = {"schema": "coverwhy-local-run-request-v1", "nonce": nonce,
               "reviewed_config_sha256": cfg_pin, "producer": producer,
               "project": PROJECT, "repository": REPOSITORY, "branch": branch,
               "head": head, "base": reviewed, "pull_request": pr,
               "workflow_id": 11, "run_number": number, "run_attempt": 1, "author_id": 1}
        request = save(folder / "request.json", req)
        proof = save(folder / "run-receipt.json", py(label + "-native", "coverwhy_local_run_proof",
                     "run", "--request", request, "--expect-request-sha256", sha(request),
                     "--expect-nonce", nonce, "--source-repo", repo, "--output-parent", producer_dir,
                     expected=expected))
        assert json.loads(proof.read_bytes())["native_exit"] == expected
        return req, request, proof, producer_dir / ("run-" + nonce)

    baseline = output / "baseline"
    baseline.mkdir()
    _, _, _, produced = native("base", baseline, base, ancestor, "main", 1, 1, 0)
    shutil.copyfile(produced / "head.report", baseline / "head.report")
    shutil.copyfile(produced / "head.xml", baseline / "head.xml")
    assert ordinary_counts(baseline / "head.report", baseline / "head.xml") == [4, 4, 2, 0]
    snapshot = output / "baseline-snapshot.json"
    common = ["--config", "coverwhy.json", "--expect-policy-sha256", cfg_pin, "--json"]
    shutil.copyfile(baseline / "head.report", repo / "head.report")
    py("baseline-snapshot", "coverwhy_policy", *common, "--expect-tested-commit", base,
       "--save-snapshot", snapshot)
    (repo / "head.report").unlink()

    def inventory(spool, head, branch, run_id):
        return {"schema": "coverwhy-ingest-manifest-v1", "project": PROJECT, "repository": REPOSITORY,
                "branch": branch, "commit": head, "run_id": run_id, "scope": "local",
                "expected_flags": 1, "flags": {"unit": {"format": "coverage-py",
                "expected_reports": 1, "reports": {"native": member(spool, "head.report")}}}}

    results = []
    cases = [
        ("coverage-fail", "pr-coverage", 10, 2, SPECIAL, test_source(), 0, 1, [5, 6, 2, 0], "policy_failed"),
        ("coverage-fixed", "pr-coverage", 10, 3, SPECIAL, test_source(special=True), 0, 0, [6, 6, 3, 0], "passed"),
        ("tests-fail", "pr-native", 11, 4, CHANGED, test_source(), 1, 0, [4, 4, 2, 1], "native_failed"),
        ("tests-fixed", "pr-native", 11, 5, CHANGED, test_source(expected=3), 0, 0, [4, 4, 2, 0], "passed"),
    ]
    previous_branch = None
    for label, branch, pr, number, code, tests, native_exit, policy_exit, counts, gate in cases:
        if branch != previous_branch:
            g(label + "-branch", "checkout", "-qb", branch, base)
            previous_branch = branch
        source.write_text(code)
        test.write_text(tests)
        g(label + "-add", "add", "-u")
        g(label + "-commit", "commit", "-qm", label)
        head = g(label + "-head", "rev-parse", "HEAD")
        folder = output / label
        folder.mkdir()
        req, request, proof, native_files = native(label, folder, head, base, branch, pr, number, native_exit)
        for name in ("head.report", "head.xml"):
            shutil.copyfile(native_files / name, folder / name)
        assert ordinary_counts(folder / "head.report", folder / "head.xml") == counts, label
        shutil.copyfile(cfg, folder / "coverwhy.json")
        shutil.copyfile(folder / "head.report", repo / "head.report")
        policy = save(folder / "policy.json", py(label + "-policy", "coverwhy_policy", *common,
                      "--policy-commit", base, "--expect-tested-commit", head, "--baseline", snapshot,
                      "--expect-baseline-commit", base, expected=policy_exit))
        (repo / "head.report").unlink()
        cov = save(folder / "coverage-pair.json", py(label + "-coverage-pair", "coverwhy",
                   baseline / "head.report", folder / "head.report", "--format", "coverage-py", "--json"))
        tests_pair = save(folder / "tests-pair.json", py(label + "-tests-pair", "testhealth",
                          baseline / "head.xml", folder / "head.xml", "--json", "--comparable",
                          "--base-revision", base, "--head-revision", head))
        cov_doc, tests_doc = json.loads(cov.read_bytes()), json.loads(tests_pair.read_bytes())
        assert cov_doc["before"] == [4, 4] and cov_doc["after"] == counts[:2]
        assert tests_doc["candidate"]["records"] == counts[2]
        assert tests_doc["candidate"]["outcomes"]["failure"] == counts[3]
        wanted = native_exit or policy_exit
        review = save(folder / "review.md", py(label + "-review", "coverwhy_pr_local_summary",
                      "--base", base, "--head", head, "--native-exit", native_exit, "--policy-exit", policy_exit,
                      "--policy-report", policy, "--policy-sha256", sha(policy), "--coverage", cov,
                      "--coverage-sha256", sha(cov), "--tests", tests_pair, "--tests-sha256", sha(tests_pair),
                      expected=wanted))
        check = save(folder / "check.json", py(label + "-check", "coverwhy_pr_check_preview",
                     "--head", head, "--native-exit", native_exit, "--policy-exit", policy_exit,
                     "--report", policy, "--report-sha256", sha(policy), "--format", "github-check-run", expected=wanted))
        conclusion = "failure" if wanted else "success"
        assert json.loads(check.read_bytes())["conclusion"] == conclusion
        # Use one existing local provider-format envelope (not a hosted job).
        # No provider-specific implementation or downloaded CLI is required.
        wrapper = folder / "local-envelope"
        run(label + "-envelope", [bash, SOURCE / "integrations/gitlab/scripts/run-coverwhy.sh"], native_exit,
            {"CW_REPORT_KIND": "both", "CW_MODE": "advisory", "CW_FORMAT": "coverage-py",
             "CW_BASE_REPORT": str(baseline / "head.report"), "CW_HEAD_REPORT": str(folder / "head.report"),
             "CW_JUNIT_BASE": str(baseline / "head.xml"), "CW_JUNIT_HEAD": str(folder / "head.xml"),
             "CW_BASELINE_REF": base, "CW_OUT_DIR": str(wrapper), "NATIVE_EXIT_CODE": str(native_exit),
             "COVERWHY_BIN": str(stable_bin), "COVERWHY_TESTS_BIN": str(stable_tests), "COVERWHY_PYTHON": sys.executable})
        shutil.copyfile(wrapper / "status.json", folder / "status.json")
        manifest = inventory(folder, head, branch, f"gh-11-{number}-1")
        hp = save(folder / "handoff.json", {"schema": "coverwhy-provider-service-handoff-v1", "inventory": manifest,
                  "provider": "gitlab-ci", "status": member(folder, "status.json"), "policy": member(folder, "policy.json"),
                  "config": member(folder, "coverwhy.json"), "policy_exit": policy_exit, "baseline_commit": base,
                  "native_exit": native_exit, "observed_at": f"2026-01-0{number}T00:00:00Z",
                  "junit": {"expected": 1, "reports": {"native": member(folder, "head.xml")}}})
        received = json.loads(py(label + "-handoff", "coverwhy_provider_handoff", hp, "--root", folder,
                                 "--expect-sha256", sha(hp)))
        assert received["hosted_provider_verified"] is False and received["service_gate"] == gate
        evidence = save(folder / "evidence.json", received["evidence"])
        py(label + "-ingest", "coverwhy_service", "ingest", "--db", db, evidence)
        query_args = ["query", "run", "--db", db, "--project", PROJECT, "--repository", REPOSITORY, "--run-id", manifest["run_id"]]
        query = save(folder / "query.json", py(label + "-query", "coverwhy_service", *query_args))
        intent = save(folder / "intent.json", {"schema": "coverwhy-pr-service-preflight-v1",
                      **{key: req[key] for key in IDENTITY}, "native_exit": native_exit, "handoff_sha256": sha(hp),
                      "query_sha256": sha(query), "evidence_sha256": received["service_evidence_sha256"],
                      "check_sha256": sha(check), "comment_sha256": None})
        replay = save(folder / "replay.json", {"schema": "coverwhy-pr-semantic-replay-v1", "intent_sha256": sha(intent),
                      "baseline_inventory": inventory(baseline, base, branch, "baseline"), "diff_mode": "none"})
        args = ["--native-exit", native_exit, "--intent", intent, "--root", folder, "--handoff", hp,
                "--query", query, "--check", check]
        sem = save(folder / "semantic.json", py(label + "-replay", "coverwhy_pr_semantic_replay", replay,
                   "--expect-sha256", sha(replay), *args, "--source-repo", repo, "--baseline-root", baseline, expected=wanted))
        guard = save(folder / "guard.json", py(label + "-guard", "coverwhy_pr_semantic_intent", replay,
                     "--expect-replay-sha256", sha(replay), "--semantic-receipt", sem,
                     "--expect-semantic-receipt-sha256", sha(sem), *args, expected=wanted))
        verified = save(folder / "verified.json", py(label + "-verify-native", "coverwhy_local_run_proof", "verify",
                        "--request", request, "--expect-request-sha256", sha(request), "--expect-nonce", req["nonce"],
                        "--proof", proof, "--expect-proof-sha256", sha(proof), "--replay-manifest", replay,
                        "--expect-replay-sha256", sha(replay), "--semantic-receipt", sem, "--expect-semantic-sha256", sha(sem),
                        *args, expected=wanted))
        selection = save(folder / "selection.json", {"schema": "coverwhy-pr-selected-delivery-v1", "state": "open",
                         "observed_at": f"2026-01-0{number}T01:00:00Z",
                         **{key: req[key] for key in IDENTITY}, "intent_sha256": sha(intent),
                         "query_sha256": sha(query), "evidence_sha256": received["service_evidence_sha256"]})
        selected = save(folder / "selected.json", py(label + "-select", "coverwhy_pr_selected_delivery",
                        "--selection", selection, "--expect-selection-sha256", sha(selection), "--guard", guard,
                        "--expect-guard-sha256", sha(guard), "--intent", intent, "--query", query, "--check", check,
                        expected=wanted))
        composed = save(folder / "composed.json", py(label + "-compose", "coverwhy_pr_composed_delivery",
                        "--verified-local-proof", verified, "--expect-verified-local-proof-sha256", sha(verified),
                        "--selected-receipt", selected, "--expect-selected-receipt-sha256", sha(selected),
                        "--expect-nonce", req["nonce"], "--request", request, "--proof", proof,
                        "--replay-manifest", replay, "--semantic-receipt", sem, "--selection", selection,
                        "--guard", guard, *args, expected=wanted))
        combined = json.loads(composed.read_bytes())
        assert combined["check_conclusion"] == conclusion and combined["service_gate"] == gate
        assert combined["native_exit"] == native_exit and combined["policy_exit"] == policy_exit
        assert combined["publisher_authorized"] is False and combined["network_used"] is False
        assert combined["local_proof_receipt_reverified"] and combined["selected_delivery_receipt_reverified"]
        results.append({"label": label, "branch": branch, "pr": pr, "head": head, "counts": counts,
                        "native_exit": native_exit, "policy_exit": policy_exit, "selected_exit": wanted,
                        "gate": gate, "conclusion": conclusion, "query_args": list(map(str, query_args)),
                        "query_sha256": sha(query), "review": str(review.relative_to(output)),
                        "composed": str(composed.relative_to(output))})
    # Four distinct ordinary stored run identities coexist, even after both PRs recover.
    for item in results:
        retained = py(item["label"] + "-retained-query", "coverwhy_service", *item.pop("query_args"))
        assert hashlib.sha256(retained).hexdigest() == item["query_sha256"]
    assert len({r["head"] for r in results}) == 4
    assert g("git-final-clean", "status", "--porcelain") == ""
    save(output / "summary.json", {"base": base, "results": results, "commands": len(calls),
                                 "hosted_provider_verified": False, "publisher_authorized": False,
                                 "fixture_owns_inputs": True})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--stable-bin", required=True, type=Path, help="explicit local published 0.8.0 coverwhy executable")
    args = parser.parse_args()
    result = demo(args.output.absolute(), args.stable_bin.absolute())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
