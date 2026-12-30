"""Source-only, non-publishing acceptance checks for a reviewed release candidate."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import subprocess
import sys
import tempfile
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent
SHA = re.compile(r"[0-9a-f]{40}\Z")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:rc[1-9][0-9]*)?\Z")
SCRIPTS = {"coverwhy": "coverwhy:main", "coverwhy-baseline": "baseline:main",
           "coverwhy-tests": "testhealth:main", "coverwhy-platform": "coverwhy_platform:main",
           "coverwhy-merge-lines": "coverwhy_multi_report:main",
           "coverwhy-diff": "coverwhy_candidate_diff:main",
           "coverwhy-quality-union": "coverwhy_quality_union_cli:main",
           "coverwhy-check": "coverwhy_policy:main"}
# Exact planned matrix, not proof of general operating-system compatibility.
CELLS = {
    **{f"linux-py{minor}": ("Linux", "x86_64", f"3.{minor}") for minor in range(9, 15)},
    "windows-py9": ("Windows", "x86_64", "3.9"),
    "windows-py12": ("Windows", "x86_64", "3.12"),
    "windows-py13": ("Windows", "x86_64", "3.13"),
    "mac-intel-py12": ("Darwin", "x86_64", "3.12"),
    "mac-intel-py13": ("Darwin", "x86_64", "3.13"),
    "mac-arm-py12": ("Darwin", "arm64", "3.12"),
}
JOB_PREFIX = "release-cell/"
STEPS = (
    "Verify exact candidate and native runtime",
    "Run full source suite",
    "Check local artifact builds and offline installs",
    "Recheck exact candidate and public pins",
)
WORKFLOW_PATH = ".github/workflows/release-preflight.yml"
REPOSITORY = "shoubhitroy-create/coverwhy"
MAX_RECEIPT_BYTES = 16 * 1024 * 1024
MAX_TREE_FILES = 20_000
MAX_TREE_BYTES = 256 * 1024 * 1024


class PreflightError(ValueError):
    """A bounded local verification failure (not a release approval)."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise PreflightError("duplicate JSON field")
        result[key] = value
    return result


def _constant(_: str) -> Any:
    raise PreflightError("non-finite JSON value")


def _small_int(value: str) -> int:
    if len(value) > 24:
        raise PreflightError("receipt integer exceeds supported size")
    return int(value)


def _finite(value: str) -> float:
    if len(value) > 100:
        raise PreflightError("receipt number exceeds supported size")
    number = float(value)
    if not math.isfinite(number):
        raise PreflightError("non-finite JSON value")
    return number


def read_receipt(path: Path) -> dict[str, Any]:
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RECEIPT_BYTES:
            raise PreflightError("saved receipt is not a bounded regular file")
        with path.open("rb") as stream:
            raw = stream.read(MAX_RECEIPT_BYTES + 1)
        if len(raw) > MAX_RECEIPT_BYTES:
            raise PreflightError("saved receipt exceeds byte limit")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant,
                          parse_int=_small_int, parse_float=_finite)
    except (OSError, UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise PreflightError("unreadable or invalid saved JSON receipt") from exc
    if not isinstance(data, dict):
        raise PreflightError("expected a JSON object receipt")
    return data


def _validate_candidate_args(commit: str, tree: str, version: str,
                             production_commit: str, production_version: str) -> None:
    if not all(SHA.fullmatch(value) for value in (commit, tree, production_commit)):
        raise PreflightError("require full lowercase candidate commit/tree and production commit SHA")
    if not all(VERSION.fullmatch(value) for value in (version, production_version)):
        raise PreflightError("expected explicit X.Y.Z or X.Y.ZrcN version")
    if version == production_version or commit == production_commit:
        raise PreflightError("candidate must be distinct from the currently published version and commit")


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", errors="strict", timeout=60, check=False)
    if result.returncode:
        raise PreflightError("cannot verify requested local Git identity")
    return result.stdout.strip()


def check_tree_bytes(root: Path) -> int:
    # Git status can be clean despite checkout line-ending filters. Verify
    # actual bytes of every tracked blob against the exact Git SHA-1 object
    # identity, not just the normalized working-tree status. No untracked
    # files, nested repositories or symlinked/nonregular blobs are read.
    result = subprocess.run(["git", "ls-tree", "-r", "-z", "--full-tree", "HEAD"], cwd=root,
                            capture_output=True, timeout=60, check=False)
    if result.returncode or len(result.stdout) > MAX_RECEIPT_BYTES or not result.stdout.endswith(b"\0"):
        raise PreflightError("cannot verify exact tracked blob inventory")
    entries = result.stdout[:-1].split(b"\0")
    if not entries or len(entries) > MAX_TREE_FILES:
        raise PreflightError("tracked blob inventory is empty or exceeds verification limit")
    total = 0
    seen: set[str] = set()
    for entry in entries:
        metadata, sep, encoded = entry.partition(b"\t")
        fields = metadata.decode("ascii").split()
        name = encoded.decode("utf-8")
        path = PurePosixPath(name)
        if (not sep or len(fields) != 3 or fields[0] not in ("100644", "100755") or fields[1] != "blob"
                or not SHA.fullmatch(fields[2]) or not name or path.is_absolute() or ".." in path.parts
                or "\\" in name or ":" in name or name in seen):
            raise PreflightError("unsupported tracked blob path or type")
        seen.add(name)
        local = root.joinpath(*path.parts)
        before = local.lstat()
        if (not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or before.st_size > MAX_TREE_BYTES - total):
            raise PreflightError("tracked candidate file is nonregular or exceeds byte verification limit")
        digest = hashlib.sha1(f"blob {before.st_size}\0".encode("ascii"), usedforsecurity=False)
        read = 0
        with local.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened)
                    or opened.st_size != before.st_size):
                raise PreflightError("tracked candidate file changed while opening")
            while block := stream.read(min(65536, before.st_size + 1 - read)):
                digest.update(block)
                read += len(block)
                if read > before.st_size:
                    raise PreflightError("tracked candidate file changed while reading")
        if read != before.st_size or digest.hexdigest() != fields[2]:
            raise PreflightError("checked-out tracked bytes differ from the exact Git blob")
        total += read
    return len(entries)


def _project_version(text: str) -> str:
    # The known pyproject uses a canonical [project] section. Do not guess
    # versions from other sections or a dynamic project field. Build metadata
    # and the independent wheel verifier subsequently check the actual result.
    sections = re.findall(r"(?ms)^\[project\][ \t]*\r?\n(.*?)(?=^\[|\Z)", text)
    if len(sections) != 1:
        raise PreflightError("expected one canonical pyproject [project] section")
    assignments = re.findall(r"(?m)^version[ \t]*=([^\r\n]*)$", sections[0])
    if len(assignments) != 1:
        raise PreflightError("expected one literal project version")
    match = re.fullmatch(r'\s*"([^"\r\n]+)"\s*', assignments[0])
    if not match:
        raise PreflightError("expected a canonical quoted project version")
    return match.group(1)


def _cli_version(text: str) -> str:
    found: list[str] = []
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                found.append(node.value.value)
            else:
                raise PreflightError("expected literal CLI version")
    if len(found) != 1:
        raise PreflightError("expected exactly one CLI version")
    return found[0]


_PREVIEW_BEGIN = "<!-- coverwhy-experimental-preview:begin -->"
_PREVIEW_END = "<!-- coverwhy-experimental-preview:end -->"
_PREVIEW_LABEL = "Experimental preview only (not a production pin)."
_VISIBLE_PREVIEW_LABELS = {_PREVIEW_LABEL, f"**{_PREVIEW_LABEL}**",
                           f"<p>{_PREVIEW_LABEL}</p>", f"<p><strong>{_PREVIEW_LABEL}</strong></p>"}
_ACTION_USE = re.compile(r"\buses:\s*['\"]?shoubhitroy-create/coverwhy@([^\s'\"<]+)", re.I)
_INSTALL_COMMAND = re.compile(r"\bpip(?:3(?:\.\d+)?)?\s+install\b|\bpipx\s+(?:run|install)\b", re.I)
_VERSION_PIN = re.compile(r"\bcoverwhy\s*==\s*([0-9A-Za-z][0-9A-Za-z.+!_-]*)", re.I)
_ARCHIVE_PIN = re.compile(r"https://github\.com/shoubhitroy-create/coverwhy/archive/refs/tags/v"
                          r"([0-9A-Za-z.+!_-]+)\.(?:zip|tar\.gz)\b", re.I)
_UVX_PIN = re.compile(r"\buvx\s+coverwhy@([0-9A-Za-z][0-9A-Za-z.+!_-]*)", re.I)


def _production_examples(body: str) -> str:
    # The three primary docs may include an explicitly delimited, visibly
    # labeled experimental sample. Do not infer scope from surrounding prose.
    # A malformed/nested block is an error, not permission to ignore a pin.
    production = []
    preview = False
    label = False
    for line in body.splitlines():
        token = line.strip()
        if token == _PREVIEW_BEGIN:
            if preview:
                raise PreflightError("nested experimental example marker in primary documentation")
            preview, label = True, False
        elif token == _PREVIEW_END:
            if not preview or not label:
                raise PreflightError("unlabeled or unmatched experimental example in primary documentation")
            preview = False
        elif preview:
            if token and not label:
                if token not in _VISIBLE_PREVIEW_LABELS:
                    raise PreflightError("experimental example requires its visible preview label first")
                label = True
        else:
            production.append(line)
    if preview:
        raise PreflightError("unclosed experimental example in primary documentation")
    return "\n".join(production)


def _check_primary_examples(body: str, version: str, commit: str) -> None:
    for line in body.splitlines():
        for match in _ACTION_USE.finditer(line):
            annotation = re.search(r"#\s*v([^\s<]+)", line[match.end():])
            if match.group(1) != commit or (annotation and annotation.group(1) != version):
                raise PreflightError("primary production Action example has an inconsistent release pin")
        pins = _UVX_PIN.findall(line)
        if _INSTALL_COMMAND.search(line):
            pins.extend(_VERSION_PIN.findall(line))
            pins.extend(_ARCHIVE_PIN.findall(line))
        if any(pin != version for pin in pins):
            raise PreflightError("primary production installation example has an inconsistent release pin")


def check_public_pins(root: Path, version: str, commit: str) -> None:
    # The named examples must still point to the existing confirmed release.
    # Historical version references elsewhere are intentional. This local tag
    # and pin check does not query PyPI or certify release provenance.
    tag = _git(root, "rev-parse", "--verify", f"refs/tags/v{version}^{{commit}}")
    if tag != commit:
        raise PreflightError("current public tag does not match the declared existing release commit")
    action = f"uses: shoubhitroy-create/coverwhy@{commit} # v{version}"
    readme = _production_examples((root / "README.md").read_text(encoding="utf-8"))
    quickstart = _production_examples((root / "docs/quickstart.md").read_text(encoding="utf-8"))
    full_page = (root / "docs/index.html").read_text(encoding="utf-8")
    page = _production_examples(full_page)
    # The executable browser version constant is not a preview example.
    marker = re.findall(r'const RELEASED_VERSION="([^"\r\n]+)";', full_page)
    if (marker != [version] or f"pip install coverwhy=={version}" not in readme
            or f"pip install coverwhy=={version}" not in page
            or any(action not in body for body in (readme, quickstart, page))):
        raise PreflightError("primary production pins were changed before a confirmed release")
    # Look for mixed explicit pins even when the correct sample is still
    # present and the conflicting command has no version comment.
    for body in (readme, quickstart, page):
        _check_primary_examples(body, version, commit)


def check_host(cell: str) -> dict[str, Any]:
    system, machine, version = CELLS[cell]
    actual_machine = platform.machine().lower()
    actual_machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(actual_machine, actual_machine)
    actual_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if (platform.system(), actual_machine, actual_version) != (system, machine, version) or sys.maxsize <= 2**32:
        raise PreflightError("actual operating system, interpreter version or architecture differs from required cell")
    if system == "Darwin":
        if os.uname().machine != machine:
            raise PreflightError("macOS kernel/interpreter architecture does not match required cell")
        # Reject Rosetta translation instead of inferring native Intel from
        # a runner label or from a translated Python executable alone.
        translated = subprocess.run(["/usr/sbin/sysctl", "-in", "sysctl.proc_translated"],
                                    capture_output=True, text=True, timeout=10, check=False)
        if translated.returncode or translated.stdout.strip() not in ("", "0"):
            raise PreflightError("native macOS runtime is translated or cannot be established")
    return {"cell": cell, "system": system, "machine": machine, "python": platform.python_version()}


def verify_candidate(root: Path, commit: str, tree: str, version: str,
                     production_commit: str, production_version: str,
                     cell: Optional[str] = None) -> dict[str, Any]:
    _validate_candidate_args(commit, tree, version, production_commit, production_version)
    if _git(root, "rev-parse", "--verify", "HEAD^{commit}") != commit or _git(root, "rev-parse", "HEAD^{tree}") != tree:
        raise PreflightError("checked-out commit/tree differs from the requested exact candidate")
    if os.environ.get("GITHUB_SHA", commit) != commit:
        raise PreflightError("workflow dispatch revision differs from requested candidate")
    if _git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise PreflightError("candidate checkout is not clean")
    tracked = check_tree_bytes(root)
    local_tag = subprocess.run(["git", "show-ref", "--verify", "--quiet", f"refs/tags/v{version}"],
                               cwd=root, capture_output=True, timeout=30, check=False)
    if local_tag.returncode != 1:
        raise PreflightError("candidate version tag already exists, or tag availability could not be checked")
    manifest_path = root / "tests/platform_package_manifest.json"
    manifest = read_receipt(manifest_path)
    if (_project_version((root / "pyproject.toml").read_text(encoding="utf-8")) != version
            or _cli_version((root / "coverwhy.py").read_text(encoding="utf-8")) != version
            or manifest.get("version") != version or manifest.get("name") != "coverwhy"
            or manifest.get("requires_python") != ">=3.9" or manifest.get("requires_dist") != []
            or manifest.get("scripts") != SCRIPTS or not isinstance(manifest.get("files"), dict)):
        raise PreflightError("project, CLI or exact package inventory metadata differ from the candidate contract")
    check_public_pins(root, production_version, production_commit)
    result: dict[str, Any] = {"commit": commit, "tree": tree, "version": version,
              "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
              "tracked_blobs_verified": tracked,
              "declared_current_public_version": production_version, "release_authorized": False}
    if cell is not None:
        result["runtime"] = check_host(cell)
    return result


def _offline_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_FIND_LINKS"):
        env.pop(key, None)
    env.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_CACHE_DIR="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def _command(args: list[str], cwd: Path, *, expected: int = 0, timeout: int = 180,
             capture: bool = True) -> str:
    result = subprocess.run(args, cwd=cwd, env=_offline_env(), capture_output=capture,
                            encoding="utf-8", errors="replace", timeout=timeout, check=False)
    if result.returncode != expected:
        raise PreflightError("an offline build, inventory or installed-command assertion failed")
    return result.stdout if capture else ""


def _only(directory: Path, pattern: str) -> Path:
    matches = list(directory.glob(pattern))
    if len(matches) != 1 or not matches[0].is_file():
        raise PreflightError("expected one exact local distribution artifact")
    return matches[0]


def _installed_smoke(root: Path, wheel: Path, version: str, neutral: Path, environment: Path) -> None:
    _command([sys.executable, "-m", "venv", str(environment)], neutral)
    binary = environment / ("Scripts" if os.name == "nt" else "bin")
    suffix = ".exe" if os.name == "nt" else ""
    python = str(binary / ("python" + suffix))
    _command([python, "-I", "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)], neutral)

    def invoke(name: str, *args: str, expected: int = 0) -> str:
        return _command([str(binary / (name + suffix)), *args], neutral, expected=expected)

    if invoke("coverwhy", "--version").strip() != f"coverwhy {version}":
        raise PreflightError("installed command version differs from candidate")
    base, head = str(root / "examples/base.out"), str(root / "examples/head.out")
    coverage = json.loads(invoke("coverwhy", base, head, "--json"))
    routed = json.loads(invoke("coverwhy-platform", "coverage", base, head, "--json"))
    if coverage != routed or coverage["delta_pp"] != 40:
        raise PreflightError("installed coverage and launcher do not preserve expected numeric evidence")
    invoke("coverwhy", base, head, "--min-coverage", "99", expected=1)
    invoke("coverwhy-platform", "coverage", base, head, "--strict-scope", expected=1)
    invoke("coverwhy", base, str(root / "examples/python-head.json"), expected=2)
    old, new = neutral / "strict-base.xml", neutral / "strict-head.xml"
    old.write_text('<testsuite name="x" tests="1" failures="0"><testcase classname="C" name="x"/></testsuite>', encoding="utf-8")
    new.write_text('<testsuite name="x" tests="1" failures="1"><testcase classname="C" name="x"><failure/></testcase></testsuite>', encoding="utf-8")
    invoke("coverwhy-tests", str(old), str(new), "--comparable", "--fail-on-regression", expected=1)
    diagnosis = json.loads(invoke("coverwhy-platform", "tests", "diagnose", str(new), "--json"))
    if diagnosis["counts"]["failed"] != 1:
        raise PreflightError("installed advisory diagnosis lost recorded failure")
    invoke("coverwhy-baseline", "--help")
    invoke("coverwhy-merge-lines", "--help")
    invoke("coverwhy-diff", "--help")
    invoke("coverwhy-quality-union", "--help")
    invoke("coverwhy-check", "--help")
    # Exercise the installed policy gate itself, not just its entry point.
    with tempfile.TemporaryDirectory(prefix="policy-smoke-", dir=neutral) as policy_dir:
        policy_root = Path(policy_dir).resolve()
        (policy_root / "x.py").write_text("x = 1\n", encoding="utf-8")
        report = policy_root / "unit.info"
        config = policy_root / "coverwhy.json"
        config.write_text(json.dumps({"schema_version": 1, "flags": {"unit": {
            "format": "lcov", "reports": ["unit.info"]}}, "project": {"min": "100"}}), encoding="utf-8")
        for hits, verdict, code, percentage, status in (
                (1, "pass", 0, "100.00", "observed"),
                (0, "fail", 1, "0.00", "observed"),
                (None, "inconclusive", 1, None, "inconclusive")):
            if hits is None:
                report.unlink()
            else:
                report.write_text(f"SF:x.py\nDA:1,{hits}\nLF:1\nLH:{hits}\nend_of_record\n", encoding="utf-8")
            result = json.loads(invoke("coverwhy-check", "--config", str(config), "--json", expected=code))
            row = result["scopes"]["total"]
            if (result["verdict"], result["exit_code"], row["percent"], row["status"]) != (
                    verdict, code, percentage, status):
                raise PreflightError("installed policy did not preserve fresh, failing or absent evidence")
            if hits is not None and (row["covered"], row["measured"], row["unit"]) != (hits, 1, "lines"):
                raise PreflightError("installed policy did not preserve LCOV line counts")
    catalog = json.loads(invoke("coverwhy-platform", "catalog", "--json"))
    if catalog.get("published_release_claim") is not False:
        raise PreflightError("local preview cannot claim publication")
    invoke("coverwhy-platform", "demo")
    if "product-diagnostics-workbench.html" not in invoke("coverwhy-platform", "workbench", "--path"):
        raise PreflightError("installed local workbench unavailable")
    invoke("coverwhy-platform", "editor", "--path", expected=2)
    _command([python, "-I", "-B", str(root / "test_platform_additional_workflows.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_overnight_workflows.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_second_wave.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_third_wave.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_fourth_wave.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_fifth_wave.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_first_use_guide.py"), "-q"], neutral)
    _command([python, "-I", "-B", str(root / "test_platform_first_use_guide.py"), "-q"], neutral)


def check_artifacts(root: Path, version: str) -> dict[str, Any]:
    # Both artifacts are built from this reviewed tree. Build tools must be
    # available in the current interpreter. Local installs and sdist rebuild
    # explicitly use no index, no dependencies, and separately created venvs.
    with tempfile.TemporaryDirectory(prefix="coverwhy-release-preflight-") as name:
        temp = Path(name).resolve()
        dist, rebuild, neutral = temp / "dist", temp / "sdist-wheel", temp / "neutral"
        neutral.mkdir()
        _command([sys.executable, "-m", "build", "--no-isolation", "--sdist", "--wheel",
                  "--outdir", str(dist)], root, timeout=300, capture=False)
        wheel, sdist = _only(dist, "*.whl"), _only(dist, "*.tar.gz")
        _command([sys.executable, "-m", "twine", "check", "--strict", str(wheel), str(sdist)], neutral, capture=False)
        _command([sys.executable, "-I", str(root / "tests/verify_platform_wheel.py"), str(wheel)], neutral, capture=False)
        _command([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps", "--no-build-isolation",
                  "--wheel-dir", str(rebuild), str(sdist)], neutral, timeout=300, capture=False)
        rebuilt = _only(rebuild, "*.whl")
        _command([sys.executable, "-I", str(root / "tests/verify_platform_wheel.py"), str(rebuilt)], neutral, capture=False)
        _installed_smoke(root, wheel, version, neutral, temp / "wheel-env")
        _installed_smoke(root, rebuilt, version, neutral, temp / "sdist-env")
        return {"wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "sdist_sha256": hashlib.sha256(sdist.read_bytes()).hexdigest(),
                "sdist_rebuilt_wheel_sha256": hashlib.sha256(rebuilt.read_bytes()).hexdigest(),
                "offline_wheel_and_sdist_install_smoke": True, "release_authorized": False}


def _integer_is(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def review_receipts(run: dict[str, Any], jobs_payload: dict[str, Any], commit: str, tree: str,
                    run_id: int, attempt: int) -> dict[str, Any]:
    # This reviews explicit GitHub workflow-dispatch receipt data, not just a
    # provider label. It does not authenticate a manually saved receipt or
    # certify human review, producer testing or authorization to publish.
    if not SHA.fullmatch(commit) or not SHA.fullmatch(tree) or run_id <= 0 or attempt <= 0:
        raise PreflightError("expected exact candidate commit/tree, run ID and attempt")
    head = run.get("head_commit")
    repository, head_repository = run.get("repository"), run.get("head_repository")
    path = run.get("path")
    if (not _integer_is(run.get("id"), run_id) or not _integer_is(run.get("run_attempt"), attempt)
            or run.get("head_sha") != commit or run.get("event") != "workflow_dispatch"
            or not isinstance(path, str) or path.partition("@")[0] != WORKFLOW_PATH
            or not isinstance(head, dict) or head.get("id") != commit or head.get("tree_id") != tree
            or not isinstance(repository, dict) or repository.get("full_name") != REPOSITORY
            or not isinstance(head_repository, dict) or head_repository.get("full_name") != REPOSITORY
            or run.get("status") not in ("in_progress", "completed")):
        raise PreflightError("wrong or unverified workflow run identity/attempt")
    jobs = jobs_payload.get("jobs")
    if not isinstance(jobs, list) or len(jobs) > 100 or not _integer_is(jobs_payload.get("total_count"), len(jobs)):
        raise PreflightError("job receipt list is missing, truncated or outside supported limit")
    selected: dict[str, list[dict[str, Any]]] = {name: [] for name in CELLS}
    job_ids: set[int] = set()
    for job in jobs:
        if not isinstance(job, dict) or not isinstance(job.get("name"), str):
            raise PreflightError("malformed job receipt")
        name = job["name"]
        if not name.startswith(JOB_PREFIX):
            continue  # aggregate review job itself, not a verification cell
        cell = name[len(JOB_PREFIX):]
        if cell not in CELLS:
            raise PreflightError("unexpected verification cell in receipt")
        # GitHub's attempt-specific jobs API does not require a run_attempt
        # field on individual job objects. The workflow fetches that exact
        # endpoint; cross-check the field when a producer supplies it.
        if (not _integer_is(job.get("run_id"), run_id)
                or ("run_attempt" in job and not _integer_is(job["run_attempt"], attempt))
                or job.get("head_sha") != commit or type(job.get("id")) is not int
                or job["id"] <= 0 or job["id"] in job_ids):
            raise PreflightError("wrong, duplicate or unverified verification job identity")
        job_ids.add(job["id"])
        selected[cell].append(job)
    rows = []
    for cell, matches in selected.items():
        status = "missing"
        if len(matches) > 1:
            status = "ambiguous"
        elif matches:
            job = matches[0]
            state, conclusion = job.get("status"), job.get("conclusion")
            if state != "completed":
                status = "pending" if state in ("queued", "in_progress", "waiting", "requested", "pending") else "unverified"
            elif conclusion != "success":
                status = "failed" if conclusion in ("failure", "timed_out", "action_required", "startup_failure") else "unverified"
            else:
                steps = job.get("steps")
                if isinstance(steps, list) and len(steps) <= 100:
                    required = {name: [s for s in steps if isinstance(s, dict) and s.get("name") == name] for name in STEPS}
                    if all(len(matches) == 1 and matches[0].get("status") == "completed"
                           and matches[0].get("conclusion") == "success" for matches in required.values()):
                        status = "verified_steps_reported_success"
                    else:
                        status = "unverified"
                else:
                    status = "unverified"
        rows.append({"cell": cell, "status": status})
    verified = sum(row["status"] == "verified_steps_reported_success" for row in rows)
    workflow_state_ok = run.get("status") == "in_progress" or run.get("conclusion") == "success"
    return {"schema": "coverwhy-release-preflight-v1", "candidate_commit": commit, "candidate_tree": tree,
            "run_id": run_id, "run_attempt": attempt, "cells": rows,
            "required": len(rows), "reported_completed_verified": verified,
            "preflight_cells_complete": verified == len(rows) and workflow_state_ok,
            "workflow_receipt_state_acceptable": workflow_state_ok, "release_authorized": False}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("candidate", "artifacts", "review"):
        selected = sub.add_parser(command, allow_abbrev=False)
        for name in ("commit", "tree", "version", "production-commit", "production-version"):
            selected.add_argument("--" + name, required=True)
        selected.add_argument("--cell", choices=tuple(CELLS))
        if command == "review":
            selected.add_argument("--run", type=Path, required=True)
            selected.add_argument("--jobs", type=Path, required=True)
            selected.add_argument("--run-id", type=int, required=True)
            selected.add_argument("--attempt", type=int, required=True)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        candidate = (ROOT, args.commit, args.tree, args.version, args.production_commit, args.production_version, args.cell)
        result = verify_candidate(*candidate)
        if args.command == "artifacts":
            artifacts = check_artifacts(ROOT, args.version)
            if verify_candidate(*candidate) != result:
                raise PreflightError("candidate changed during artifact verification")
            result.update(artifacts)
        elif args.command == "review":
            result.update(review_receipts(read_receipt(args.run), read_receipt(args.jobs), args.commit, args.tree,
                                          args.run_id, args.attempt))
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
        return 1 if args.command == "review" and not result["preflight_cells_complete"] else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, SyntaxError) as exc:
        detail = str(exc) if isinstance(exc, PreflightError) else "local verification could not complete"
        print(f"Release preflight incomplete: {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
