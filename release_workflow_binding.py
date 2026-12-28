"""Build-job-only binding of exact release evidence to one GitHub run attempt.

The existing local upload verifier performs source, metadata, RECORD, sdist
and clean installed checks. This adapter adds immutable workflow context and
handoff metadata; it never publishes, requests tokens, or proves human review.
The OIDC jobs use a separate hash-only inline check, not these project files.
"""
from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from release_preflight import REPOSITORY, ROOT, SHA, VERSION, PreflightError, _git, read_receipt
from release_upload_verify import (
    RECEIPT_SCHEMA,
    artifact_names,
    verified_checkout,
    verify_download,
    verify_upload,
)

IDENTITY_SCHEMA = "coverwhy-release-workflow-identity-v1"
HANDOFF_SCHEMA = "coverwhy-release-workflow-handoff-v1"
WORKFLOW_PATH = ".github/workflows/publish-pypi.yml"
POSITIVE = re.compile(r"[1-9][0-9]{0,19}\Z")
# The pinned download-artifact action parses artifact IDs as JS numbers.
MAX_ARTIFACT_ID = 2**53 - 1
CHECKOUT_FIELDS = ("candidate_commit", "candidate_tree", "version", "ref",
                   "target", "tracked_blobs_verified", "manifest_sha256")


def _get(env: Mapping[str, str], key: str, pattern: re.Pattern[str] | None = None) -> str:
    value = env.get(key, "")
    if not value or (pattern is not None and not pattern.fullmatch(value)):
        raise PreflightError("missing or invalid release workflow context")
    return value


def _read_event(env: Mapping[str, str], ref: str) -> bool:
    # Only the actual runner event receipt's release fields are interpreted.
    payload = read_receipt(Path(_get(env, "GITHUB_EVENT_PATH")))
    release = payload.get("release")
    if (payload.get("action") != "published" or not isinstance(release, dict)
            or not isinstance(release.get("tag_name"), str)
            or ref != "refs/tags/" + release["tag_name"]
            or release.get("draft") is not False
            or type(release.get("prerelease")) is not bool):
        raise PreflightError("release event does not bind the exact published tag")
    # Existing workflow permits a build for a published prerelease, but its
    # release-event production job is ineligible. The OIDC guard also checks.
    return not release["prerelease"]


def build_identity(root: Path, env: Mapping[str, str]) -> dict[str, Any]:
    if env.get("GITHUB_JOB") != "build" or env.get("GITHUB_REPOSITORY") != REPOSITORY:
        raise PreflightError("unexpected release build job or repository")
    commit = _get(env, "GITHUB_SHA", SHA)
    ref = _get(env, "GITHUB_REF")
    workflow_ref = _get(env, "GITHUB_WORKFLOW_REF")
    workflow_sha = _get(env, "GITHUB_WORKFLOW_SHA", SHA)
    if workflow_sha != commit or workflow_ref != f"{REPOSITORY}/{WORKFLOW_PATH}@{ref}":
        raise PreflightError("workflow file revision or ref differs from the release event")
    run_id = _get(env, "GITHUB_RUN_ID", POSITIVE)
    run_attempt = _get(env, "GITHUB_RUN_ATTEMPT", POSITIVE)
    event = _get(env, "GITHUB_EVENT_NAME")
    if event == "workflow_dispatch":
        target = _get(env, "COVERWHY_DISPATCH_TARGET")
        version = _get(env, "COVERWHY_REVIEWED_VERSION", VERSION)
        tree = _get(env, "COVERWHY_REVIEWED_TREE", SHA)
        if _get(env, "COVERWHY_REVIEWED_COMMIT", SHA) != commit:
            raise PreflightError("manual expected commit differs from the workflow event")
        source = "dispatch_expected_identity"
        eligible = True
    elif event == "release":
        if not ref.startswith("refs/tags/v") or not VERSION.fullmatch(ref[len("refs/tags/v"):]):
            raise PreflightError("release event requires an exact version tag")
        version = ref[len("refs/tags/v"):]
        target = "pypi"
        eligible = _read_event(env, ref)
        # This is event identity, not an independent review attestation.
        tree = _git(root, "rev-parse", "HEAD^{tree}")
        source = "release_event_tag_identity"
    else:
        raise PreflightError("unsupported release workflow event")
    checkout = verified_checkout(root, commit, tree, version, ref, target)
    return {
        "schema": IDENTITY_SCHEMA, **checkout,
        "repository": REPOSITORY, "event": event, "workflow_ref": workflow_ref,
        "workflow_sha": workflow_sha, "run_id": run_id, "run_attempt": run_attempt,
        "artifact_name": f"python-package-distributions-{run_id}-{run_attempt}",
        "identity_source": source, "release_publish_eligible": eligible,
        "human_review_verified": False,
    }


def _arguments(identity: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (identity["candidate_commit"], identity["candidate_tree"], identity["version"],
            identity["ref"], identity["target"])


def _same_identity(root: Path, env: Mapping[str, str], original: dict[str, Any]) -> dict[str, Any]:
    current = build_identity(root, env)
    if current != original:
        raise PreflightError("release identity changed after the initial pre-build verification")
    return current


def verify_build(root: Path, dist: Path, original: dict[str, Any],
                 env: Mapping[str, str]) -> dict[str, Any]:
    current = _same_identity(root, env, original)
    # The actual two files in dist, not a separately generated release build.
    receipt = verify_upload(root, dist, *_arguments(current))
    if any(receipt.get(key) != current[key] for key in CHECKOUT_FIELDS):
        raise PreflightError("verified upload files differ from the pre-build identity")
    return receipt


def bind_handoff(root: Path, dist: Path, original: dict[str, Any],
                 receipt: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    current = _same_identity(root, env, original)
    if (set(receipt) != set(CHECKOUT_FIELDS) | {"schema", "artifacts", "verified_sdist_sources",
                                               "offline_installed_smoke", "release_authorized"}
            or receipt.get("schema") != RECEIPT_SCHEMA or receipt.get("release_authorized") is not False
            or receipt.get("offline_installed_smoke") is not True
            or any(receipt.get(key) != current[key] for key in CHECKOUT_FIELDS)
            or type(receipt.get("verified_sdist_sources")) is not int
            or receipt["verified_sdist_sources"] <= 0):
        raise PreflightError("missing or inconsistent actual-build verification receipt")
    names = artifact_names(current["version"])
    if not isinstance(receipt.get("artifacts"), dict) or set(receipt["artifacts"]) != set(names):
        raise PreflightError("expected verified wheel and sdist fingerprints")
    # An upload action's reported ID is attached AFTER that action succeeds.
    # The publish job selects this exact ID and independently hashes the
    # downloaded two files before its existing trusted-publishing action.
    artifact_id = _get(env, "COVERWHY_UPLOADED_ARTIFACT_ID", POSITIVE)
    if int(artifact_id) > MAX_ARTIFACT_ID:
        raise PreflightError("artifact ID is not exactly representable by the pinned download action")
    commit, tree, version, ref, target = _arguments(current)
    verify_download(dist, receipt, version, commit, tree, ref, target)
    return {"schema": HANDOFF_SCHEMA, "identity": current,
            "verification": receipt, "artifact_id": artifact_id,
            "human_review_verified": False, "release_authorized": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("identity", allow_abbrev=False)
    for name in ("verify", "handoff"):
        selected = commands.add_parser(name, allow_abbrev=False)
        selected.add_argument("--dist", type=Path, required=True)
        selected.add_argument("--identity", type=Path, required=True)
        if name == "handoff":
            selected.add_argument("--verification", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "identity":
            result = build_identity(ROOT, os.environ)
        else:
            original = read_receipt(args.identity)
            if args.command == "verify":
                result = verify_build(ROOT, args.dist.absolute(), original, os.environ)
            else:
                result = bind_handoff(ROOT, args.dist.absolute(), original,
                                      read_receipt(args.verification), os.environ)
        # Compact one-line JSON safe to transport as a GitHub job output. No
        # secrets, credentials or event body content enters this projection.
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError, RecursionError,
            EOFError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile, configparser.Error):
        print("Release build evidence incomplete; no publication approval established.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
