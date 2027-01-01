"""Reproduce a successful and an ordinary failed native Go proof on local toy code."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[2]
MODULE = "example.test/coverwhy-demo"
PACKAGES = [MODULE + "/alpha", MODULE + "/beta"]
PROOF = "coverwhy_local_go_packages_proof"
REQUEST = "coverwhy-local-go-packages-request-v1"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: dict) -> Path:
    # A demonstration always starts with an empty new directory; don't replace
    # even an unexpected artifact created by a previous step.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write("\n")
    return path


def create_source(repo: Path) -> None:
    repo.mkdir()
    (repo / "go.mod").write_text(f"module {MODULE}\n\ngo 1.20\n", encoding="utf-8")
    for name in ("alpha", "beta", "gamma"):
        package = repo / name
        package.mkdir()
        (package / "main.go").write_text(f"package {name}\nfunc Covered() int {{ return 1 }}\nfunc Uncovered() int {{ return 2 }}\n", encoding="utf-8")
        body = 'if Covered() != 1 { t.Fatal("unexpected value") }'
        if name == "gamma":
            body = 't.Fatal("gamma is not in the selected package list")'
        (package / "main_test.go").write_text(f'package {name}\nimport "testing"\nfunc TestNative(t *testing.T) {{ {body} }}\n', encoding="utf-8")


def demo(output: Path, binary: Path) -> dict:
    if os.name != "posix":
        raise ValueError("The source-only proof preview requires POSIX.")
    git_binary = shutil.which("git")
    if git_binary is None:
        raise ValueError("Git is unavailable.")
    # The operator chooses the installed local executable; this is not a
    # bootstrap/downloader or automatic remote trust decision.
    if not binary.is_absolute():
        raise ValueError("Choose the absolute path to your reviewed local Go executable.")
    output.mkdir(mode=0o700)
    repo = output / "fixture"
    runs = output / "runs"
    runs.mkdir()
    create_source(repo)
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="", GIT_AUTHOR_NAME="CoverWhy local demo", GIT_AUTHOR_EMAIL="demo@example.invalid",
               GIT_COMMITTER_NAME="CoverWhy local demo", GIT_COMMITTER_EMAIL="demo@example.invalid",
               PYTHONDONTWRITEBYTECODE="1")
    env["PYTHONPATH"] = os.pathsep.join([str(SOURCE)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

    def git(*args: str) -> str:
        p = subprocess.run([git_binary, "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgsign=false", *args],
                           cwd=repo, env=env, capture_output=True, timeout=30, check=False)
        if p.returncode:
            raise RuntimeError(f"Local Git step failed ({p.returncode}).")
        return p.stdout.decode("utf-8").strip()

    def invoke(label: str, *args, expected: int) -> bytes:
        command = [sys.executable, "-B", "-m", PROOF, *map(str, args)]
        # Exact stdout/stderr/actual process exit remain separate from the
        # demonstration's final success indicator.
        p = subprocess.run(command, cwd=output, env=env, capture_output=True, timeout=300, check=False)
        for suffix, raw in (("stdout", p.stdout), ("stderr", p.stderr), ("exit", (str(p.returncode)+"\n").encode())):
            with (output / f"{label}.{suffix}").open("xb") as stream:
                stream.write(raw)
        if p.returncode != expected or not p.stdout:
            raise RuntimeError(f"{label}: expected exit {expected} with a usable receipt; got {p.returncode}. Check its saved stderr/stdout.")
        return p.stdout

    git("init", "-q")
    git("add", "--all")
    git("commit", "-qm", "reviewed local successful package tests")
    producer = json.loads(invoke("identify", "identify", "--go-executable", binary, expected=0))
    cases = []
    for label, wanted in (("pass", 0), ("expected-failure", 1)):
        if wanted:
            path = repo / "beta" / "main_test.go"
            path.write_text('package beta\nimport "testing"\nfunc TestNative(t *testing.T) { if Covered() != 2 { t.Fatal("controlled failing expectation") } }\n', encoding="utf-8")
            git("add", "-u")
            git("commit", "-qm", "ordinary failing beta test demonstration")
        head = git("rev-parse", "HEAD")
        nonce = secrets.token_hex(32)
        request = write_json(output / f"{label}.request.json", {"schema":REQUEST, "nonce":nonce,
            "head":head, "module_path":MODULE, "module_sha256":sha(repo / "go.mod"), "producer":producer, "packages":PACKAGES})
        # Select the request bytes and nonce before the observed native run.
        # The example owns these controlled fixtures; this is not independent
        # third-party verification or a reference completeness assertion.
        request_sha = sha(request)
        write_json(output / f"{label}.selected-request.json", {"request_sha256":request_sha, "nonce":nonce})
        shared = ["--request", request, "--expect-request-sha256", request_sha, "--expect-nonce", nonce, "--output-parent", runs]
        raw = invoke(label+".run", "run", *shared, "--source-repo", repo, "--go-executable", binary, expected=wanted)
        receipt = output / f"{label}.receipt.json"
        with receipt.open("xb") as stream:
            stream.write(raw)
        result = json.loads(raw)
        actual_native = result["native_exit"]
        if actual_native != wanted:
            raise RuntimeError("Native receipt disagrees with observed demonstration exit.")
        receipt_sha = sha(receipt)
        write_json(output / f"{label}.selected-receipt.json", {"receipt_sha256":receipt_sha, "native_exit":actual_native})
        checked = json.loads(invoke(label+".verify", "verify", *shared, "--receipt", receipt,
                                    "--expect-receipt-sha256", receipt_sha, "--expect-native-exit", actual_native, expected=actual_native))
        if not checked["trusted_local_receipt_pin_matched"] or checked["native_exit"] != actual_native:
            raise RuntimeError("Saved proof verification did not match.")
        coverage, events = checked["facts"]["coverage"], checked["facts"]["events"]
        if set(events["packages"]) != set(PACKAGES) or set(coverage["packages"]) != set(PACKAGES):
            raise RuntimeError("Native package scope differed from explicit selection.")
        if coverage["measured"] != 4 or coverage["covered"] != 2 or events["failed_packages"] != wanted:
            raise RuntimeError("Native results differed from this controlled fixture's expectations.")
        packages = {name: {"covered":coverage["packages"][name]["covered"], "measured":coverage["packages"][name]["measured"],
                           "native_terminal":events["packages"][name]["package_terminal"]} for name in PACKAGES}
        if packages[PACKAGES[0]]["native_terminal"] != "pass" or packages[PACKAGES[1]]["native_terminal"] != ("fail" if wanted else "pass"):
            raise RuntimeError("Unexpected native package terminal.")
        cases.append({"case":label,"tested_commit":head,"native_exit":actual_native,"verification_exit":actual_native,
                      "observed_statements":{"covered":coverage["covered"],"measured":coverage["measured"]},"packages":packages,
                      "request":request.name,"request_selection":f"{label}.selected-request.json","receipt":receipt.name,
                      "receipt_selection":f"{label}.selected-receipt.json","verified_receipt":f"{label}.verify.stdout",
                      "raw_artifacts":str((runs/("run-"+nonce)).relative_to(output)),"native_profile_completeness_proven":checked["native_profile_completeness_proven"],
                      "all_module_packages_selected_proven":checked["all_module_packages_selected_proven"]})
    summary={"demo_expected_outcomes_matched":True,"scope":"controlled local fixture, not an independent adoption or production run",
             "selected_packages":PACKAGES,"excluded_package":MODULE+"/gamma","cases":cases,
             "meaning":"The demo exits 0 only because both expected outcomes were observed; the ordinary failing test and verified failure keep exit 1."}
    write_json(output / "summary.json", summary)
    return summary


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go-executable",required=True,type=Path,help="absolute path to reviewed local .../bin/go")
    parser.add_argument("--output",required=True,type=Path,help="new directory for fixture and receipts; existing parent required")
    args=parser.parse_args(argv)
    try:
        result=demo(args.output.absolute(),args.go_executable)
        print(json.dumps(result,indent=2,sort_keys=True))
        return 0
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(f"Demo stopped: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
