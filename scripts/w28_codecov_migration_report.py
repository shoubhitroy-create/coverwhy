"""W28 Codecov migration parity review wrapper (dry-run by default).

Wraps W28's real ``coverwhy_codecov_migrate.load_source()`` and
``coverwhy_codecov_migrate.migrate()`` directly — never duplicates its YAML
parser or translation math — and enriches the result into a deterministic,
human-reviewable Migration Assessment Report
(``coverwhy-codecov-migration-report-v1``) in JSON and Markdown.

Offline, stdlib-only, Python 3.9+. Never modifies input files, never overwrites
existing outputs, never publishes to hosted services, and never leaks tokens.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, NoReturn, Optional, Sequence, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import coverwhy  # noqa: E402
import coverwhy_codecov_migrate  # noqa: E402
import coverwhy_policy  # noqa: E402

SCHEMA_VERSION = "coverwhy-codecov-migration-report-v1"
TOOL_NAME = "w28-codecov-migration-report"

# Exact 10 official Codecov documentation URLs required by 00-SHARED-ENGINEERING-CONTRACT.md.
OFFICIAL_DOCS_URLS: Tuple[Tuple[str, str], ...] = (
    ("quick_start", "https://docs.codecov.com/docs/quick-start"),
    ("commit_status", "https://docs.codecov.com/docs/commit-status"),
    ("pull_request_comments", "https://docs.codecov.com/docs/pull-request-comments"),
    ("merging_reports", "https://docs.codecov.com/docs/merging-reports"),
    ("flags", "https://docs.codecov.com/docs/flags"),
    ("components", "https://docs.codecov.com/docs/components"),
    ("carryforward_flags", "https://docs.codecov.com/docs/carryforward-flags"),
    ("test_analytics", "https://docs.codecov.com/docs/test-analytics"),
    ("organization_analytics", "https://docs.codecov.com/docs/organization-analytics"),
    ("supported_report_formats", "https://docs.codecov.com/docs/supported-report-formats"),
)

_DOCS_BY_KEY: Dict[str, str] = dict(OFFICIAL_DOCS_URLS)

CATEGORIES: Tuple[str, ...] = (
    "flags",
    "components",
    "project_status",
    "patch_status",
    "ignore",
    "fixes",
    "carryforward",
    "after_n_builds",
    "comment",
    "codecov",
    "test_analytics",
    "org_analytics",
)

DISPOSITIONS: Tuple[str, ...] = (
    "translated_exact",
    "translated_stricter",
    "manual_review_semantic_diff",
    "unsupported_hosted_only",
    "rejected_unsafe",
)

_SECRET_KEY_RE = re.compile(
    r"(?:token|secret|password|passwd|api[_-]?key|credential|authorization|private[_-]?key|webhook[_-]?url)",
    re.IGNORECASE,
)

_SECRET_VALUE_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9\-_]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9\-_]{20,}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*"),
)

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


class ReportError(ValueError):
    """Unusable input, symlink/collision refusal, or invalid CLI invocation (exit 2)."""


# ------------------------------------------------------------ sanitization


def _redact_text(text: str) -> str:
    cleaned = text
    for pattern in _SECRET_VALUE_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def _escape_text(value: Any, *, single_line: bool = True, max_len: int = 512) -> str:
    """Redact secrets, strip ANSI/control chars, and neutralize CI workflow tokens."""
    raw = str(value)
    raw = _redact_text(raw)
    raw = _ANSI_RE.sub("", raw)
    raw = raw.replace("\r\n", " " if single_line else "\n").replace("\r", " " if single_line else "\n")
    if single_line:
        raw = raw.replace("\n", " ")
    raw = _CTRL_RE.sub(lambda m: f"\\x{ord(m.group(0)):02x}", raw)
    raw = raw.replace("##[", "#\\u0023[")
    raw = raw.replace("::", ":\\u003a")
    if len(raw) > max_len:
        raw = raw[: max_len - 3] + "..."
    return raw


def _md_cell(value: Any, max_len: int = 240) -> str:
    text = _escape_text(value, single_line=True, max_len=max_len)
    return text.replace("|", "\\|").replace("`", "\\`")


def _redact_tree(value: Any, key_hint: str = "") -> Any:
    """Deep-copy a parsed YAML/JSON structure with secrets redacted and control chars escaped."""
    if _SECRET_KEY_RE.search(key_hint) and not isinstance(value, (dict, list, type(None))):
        return "[REDACTED]"
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for k in sorted(value.keys(), key=lambda x: str(x)):
            ks = str(k)
            out[_escape_text(ks, single_line=True, max_len=128)] = _redact_tree(value[k], key_hint=ks)
        return out
    if isinstance(value, list):
        return [_redact_tree(item, key_hint=key_hint) for item in value]
    if isinstance(value, str):
        return _escape_text(value, single_line=False, max_len=4096)
    return value


def _safe_json_dumps(payload: Any, *, indent: int = 2) -> str:
    text = json.dumps(payload, indent=indent, sort_keys=True, ensure_ascii=True, allow_nan=False)
    return text.replace("##[", "#\\u0023[")


# ------------------------------------------------------------ file safety


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_regular_non_symlink(path: Path) -> bytes:
    """Refuse symlinks and non-regular files; read bounded bytes for SHA-256 verification."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise ReportError(f"cannot stat input file {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise ReportError(f"refusing symlink input: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise ReportError(f"refusing non-regular input file: {path}")
    if st.st_size > coverwhy_codecov_migrate.MAX_CONFIG_BYTES:
        raise ReportError(
            f"input file exceeds {coverwhy_codecov_migrate.MAX_CONFIG_BYTES} bytes: {path}"
        )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ReportError(f"cannot open input file safely {path}: {exc}") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(coverwhy_codecov_migrate.MAX_CONFIG_BYTES + 1)
    except OSError as exc:
        raise ReportError(f"cannot read input file {path}: {exc}") from exc
    if len(data) > coverwhy_codecov_migrate.MAX_CONFIG_BYTES:
        raise ReportError(
            f"input file exceeds {coverwhy_codecov_migrate.MAX_CONFIG_BYTES} bytes: {path}"
        )
    return data


def _write_exclusive_file(directory: Path, name: str, content: str) -> Tuple[str, str]:
    """Create one file exclusively inside a brand-new output directory (no symlink follow)."""
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise ReportError(f"unsafe output filename: {name!r}")
    target = directory / name
    data = content.encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o600)
    except FileExistsError as exc:
        raise ReportError(f"refusing to overwrite existing file: {target}") from exc
    except OSError as exc:
        raise ReportError(f"cannot create output file {target}: {exc}") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except OSError as exc:
        raise ReportError(f"cannot write output file {target}: {exc}") from exc
    return name, _sha256_bytes(data)


def _create_exclusive_out_dir(out_dir: Path) -> None:
    """Create a brand-new single-use directory; refuse existing paths or symlinks."""
    if os.path.lexists(out_dir):
        raise ReportError(f"refusing existing or symlink output path: {out_dir}")
    # Also refuse when any existing parent component is a symlink targeting outside?
    # Keep normal OS temp dirs working while explicitly refusing a symlink target itself.
    try:
        os.mkdir(out_dir, 0o700)
    except FileExistsError as exc:
        raise ReportError(f"refusing existing output directory: {out_dir}") from exc
    except OSError as exc:
        raise ReportError(f"cannot create output directory {out_dir}: {exc}") from exc


# ------------------------------------------------------------ classification


def _category_for_path(yaml_path: str) -> str:
    lower = yaml_path.lower()
    if "carryforward" in lower:
        return "carryforward"
    if "after_n_builds" in lower or "wait_for_ci" in lower:
        return "after_n_builds"
    if lower.startswith("ignore"):
        return "ignore"
    if lower.startswith("fixes") or "path_fixes" in lower:
        return "fixes"
    if lower.startswith("component_management") or ".paths" in lower and "status" in lower:
        return "components"
    if lower.startswith("coverage.status.patch"):
        return "patch_status"
    if lower.startswith("coverage.status.project") or lower.startswith("coverage.status.changes"):
        return "project_status"
    if lower.startswith("coverage.status"):
        return "project_status"
    if lower.startswith(("flags", "flag_management")) or ".flags" in lower:
        return "flags"
    if lower.startswith(("comment", "slack_app", "github_checks", "coverage.notify")):
        return "comment"
    if lower.startswith("codecov.notify"):
        return "after_n_builds" if "after_n" in lower else "comment"
    if "test_analytics" in lower:
        return "test_analytics"
    if "org_analytics" in lower or "organization_analytics" in lower:
        return "org_analytics"
    return "codecov"


def _docs_url_for_category(category: str) -> str:
    mapping = {
        "flags": _DOCS_BY_KEY["flags"],
        "components": _DOCS_BY_KEY["components"],
        "project_status": _DOCS_BY_KEY["commit_status"],
        "patch_status": _DOCS_BY_KEY["commit_status"],
        "ignore": _DOCS_BY_KEY["quick_start"],
        "fixes": _DOCS_BY_KEY["supported_report_formats"],
        "carryforward": _DOCS_BY_KEY["carryforward_flags"],
        "after_n_builds": _DOCS_BY_KEY["merging_reports"],
        "comment": _DOCS_BY_KEY["pull_request_comments"],
        "codecov": _DOCS_BY_KEY["quick_start"],
        "test_analytics": _DOCS_BY_KEY["test_analytics"],
        "org_analytics": _DOCS_BY_KEY["organization_analytics"],
    }
    return mapping.get(category, _DOCS_BY_KEY["quick_start"])


def _disposition_for_diagnostic(yaml_path: str, level: str, message: str) -> Tuple[str, str]:
    """Return (disposition, action_required) for one diagnostic from coverwhy_codecov_migrate."""
    lower_path = yaml_path.lower()
    lower_msg = message.lower()

    if lower_path == "codecov.token" or ("secret" in lower_msg and "not copied" in lower_msg):
        return (
            "rejected_unsafe",
            "Remove token from config and rotate it if shared; CoverWhy requires zero upload tokens.",
        )
    if "unsafe" in lower_msg or "traversal" in lower_msg:
        return ("rejected_unsafe", "Rewrite to a safe repository-relative pattern before migrating.")

    if "carryforward" in lower_path:
        return (
            "manual_review_semantic_diff",
            "Do NOT expect carried history to pass gates. CoverWhy marks absent flags STALE "
            "(historical_reference_only); re-run the flag or accept inconclusive status.",
        )

    if "after_n_builds" in lower_path:
        return (
            "manual_review_semantic_diff",
            "Replace async fan-in with explicit --expected-reports NAME=COUNT in coverwhy.json "
            "or --expect in coverwhy_ci.py so missing shards fail closed.",
        )

    if lower_path == "codecov.disable_default_path_fixes":
        return (
            "manual_review_semantic_diff",
            "Declare explicit path_fixes rules in coverwhy.json; CoverWhy never applies hidden CI regexes.",
        )

    if lower_path.startswith(("comment", "slack_app", "github_checks", "coverage.notify")) or (
        lower_path.startswith("codecov.notify") and "after_n_builds" not in lower_path
    ):
        return (
            "unsupported_hosted_only",
            "Use local-only CoverWhy outputs (coverwhy_pr_local_summary.py / examples/local-pr-review/ "
            "/ coverwhy_ci.py) instead of hosted PR bots or notifications.",
        )

    if lower_path in ("coverage.range", "codecov.strict_yaml_branch", "codecov.max_report_age"):
        return (
            "unsupported_hosted_only",
            "Enforce report freshness, color/display, and config review via your CI/Git workflow.",
        )

    if lower_path == "codecov.require_ci_to_pass" or lower_path.endswith(".if_ci_failed"):
        return (
            "unsupported_hosted_only",
            "Preserve native test exit code directly in CI and pass --native-exit to "
            "coverwhy_pr_local_summary.py or --native-exit-code to coverwhy_ci.py.",
        )

    if "test_analytics" in lower_path:
        return (
            "unsupported_hosted_only",
            "No hosted flaky-test database; use local coverwhy-tests (JUnit XML) instead.",
        )

    if "org_analytics" in lower_path or "organization_analytics" in lower_path:
        return (
            "unsupported_hosted_only",
            "No hosted organization dashboard in offline CoverWhy.",
        )

    if level == "note":
        return ("translated_exact", "Confirm mapped rule matches repository intent.")
    if level == "approximate":
        return (
            "translated_stricter",
            "Review stricter CoverWhy behavior before enabling blocking CI gates.",
        )
    # level == "unsupported"
    if any(
        hint in lower_msg
        for hint in (
            "adjust_base",
            "partials",
            "statement",
            "regex",
            "overlapping",
            "subset",
            "changes",
            "path filter",
            "joined",
            "conflicts with",
            "not comparable",
            "not the same",
            "no equivalent",
            "implied default",
            "flag_regexes",
            "ambiguous",
        )
    ):
        return (
            "manual_review_semantic_diff",
            "Human review required: Codecov and CoverWhy differ semantically here; "
            "confirm exact policy scope before adding a CoverWhy gate.",
        )
    return (
        "unsupported_hosted_only",
        "No direct CoverWhy equivalent; keep outside coverwhy.json or handle in CI.",
    )


def _classify_diagnostics(diagnostics: Sequence[Mapping[str, Any]]) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for diag in diagnostics:
        raw_path = str(diag.get("path", ""))
        level = str(diag.get("level", "unsupported"))
        raw_msg = str(diag.get("message", ""))
        category = _category_for_path(raw_path)
        disposition, action = _disposition_for_diagnostic(raw_path, level, raw_msg)
        items.append(
            {
                "category": category,
                "yaml_path": _escape_text(raw_path, single_line=True, max_len=200),
                "source_diagnostic_level": _escape_text(level, single_line=True, max_len=32),
                "disposition": disposition,
                "message": _escape_text(raw_msg, single_line=True, max_len=400),
                "action_required": _escape_text(action, single_line=True, max_len=320),
                "docs_url": _docs_url_for_category(category),
            }
        )
    return items


def _ensure_source_observations(
    source: Mapping[str, Any],
    items: List[Dict[str, str]],
    suggested_config: Optional[Mapping[str, Any]] = None,
) -> None:
    """Add explicit review items for notable source settings that migrate() mentions only briefly."""
    existing_paths = {item["yaml_path"] for item in items}

    # Surface cleanly translated ignore/fixes/components so every active section appears in the matrix.
    if isinstance(suggested_config, dict):
        if "ignore" in source and isinstance(suggested_config.get("ignore"), list) and "ignore" not in existing_paths:
            items.append(
                {
                    "category": "ignore",
                    "yaml_path": "ignore",
                    "source_diagnostic_level": "derived",
                    "disposition": "translated_exact",
                    "message": (
                        f"Translated {len(suggested_config['ignore'])} glob pattern(s) directly "
                        "into coverwhy.json ignore."
                    ),
                    "action_required": "Confirm glob patterns match intended excluded paths (no hidden regexes).",
                    "docs_url": _DOCS_BY_KEY["quick_start"],
                }
            )
        if "fixes" in source and isinstance(suggested_config.get("path_fixes"), list) and "fixes" not in existing_paths:
            items.append(
                {
                    "category": "fixes",
                    "yaml_path": "fixes",
                    "source_diagnostic_level": "derived",
                    "disposition": "translated_exact",
                    "message": (
                        f"Translated {len(suggested_config['path_fixes'])} literal prefix rule(s) "
                        "into coverwhy.json path_fixes."
                    ),
                    "action_required": "Verify report paths map cleanly relative to source_root.",
                    "docs_url": _DOCS_BY_KEY["supported_report_formats"],
                }
            )
        comps = suggested_config.get("components")
        if isinstance(comps, dict) and comps and "components" not in existing_paths:
            names = ", ".join(sorted(comps.keys()))
            items.append(
                {
                    "category": "components",
                    "yaml_path": "component_management",
                    "source_diagnostic_level": "derived",
                    "disposition": "translated_exact",
                    "message": _escape_text(
                        f"Translated component(s) into coverwhy.json components: {names}.",
                        single_line=True,
                    ),
                    "action_required": "Review each component's paths glob and optional flags restriction.",
                    "docs_url": _DOCS_BY_KEY["components"],
                }
            )

    # Explicitly surface carryforward: true declarations from legacy and modern sections.
    flags_section = source.get("flags")
    if isinstance(flags_section, dict):
        for name, entry in sorted(flags_section.items(), key=lambda kv: str(kv[0])):
            if isinstance(entry, dict) and entry.get("carryforward") is True:
                p = f"flags.{name}.carryforward"
                if p not in existing_paths:
                    items.append(
                        {
                            "category": "carryforward",
                            "yaml_path": _escape_text(p, single_line=True),
                            "source_diagnostic_level": "derived",
                            "disposition": "manual_review_semantic_diff",
                            "message": (
                                "Codecov carryforward reuses prior commit coverage as green; "
                                "CoverWhy marks carried flags STALE (historical_reference_only) "
                                "and never lets them satisfy a gate."
                            ),
                            "action_required": (
                                "Re-run the flag on gated commits or explicitly treat missing "
                                "flag runs as inconclusive."
                            ),
                            "docs_url": _DOCS_BY_KEY["carryforward_flags"],
                        }
                    )

    fm = source.get("flag_management")
    if isinstance(fm, dict):
        default_rules = fm.get("default_rules")
        if isinstance(default_rules, dict) and default_rules.get("carryforward") is True:
            p = "flag_management.default_rules.carryforward"
            if p not in existing_paths:
                items.append(
                    {
                        "category": "carryforward",
                        "yaml_path": _escape_text(p, single_line=True),
                        "source_diagnostic_level": "derived",
                        "disposition": "manual_review_semantic_diff",
                        "message": (
                            "Default carryforward: true applies across flags in Codecov; "
                            "CoverWhy treats carried data as stale history only, never fresh coverage."
                        ),
                        "action_required": "Review every flag expecting carryforward and supply fresh reports.",
                        "docs_url": _DOCS_BY_KEY["carryforward_flags"],
                    }
                )

    # Surface test_analytics / org_analytics presence if declared in YAML, or as explicit hosted-only rows.
    for key, cat, msg in (
        (
            "test_analytics",
            "test_analytics",
            "Hosted Codecov Test Analytics is not translated; use local JUnit triage (coverwhy-tests).",
        ),
        (
            "org_analytics",
            "org_analytics",
            "Hosted Codecov Organization Analytics has no offline CoverWhy equivalent.",
        ),
    ):
        if key not in source:
            items.append(
                {
                    "category": cat,
                    "yaml_path": f"(not_present:{key})",
                    "source_diagnostic_level": "derived",
                    "disposition": "unsupported_hosted_only",
                    "message": msg,
                    "action_required": "No action needed unless relying on Codecov hosted dashboards.",
                    "docs_url": _docs_url_for_category(cat),
                }
            )


def _build_category_summary(items: Sequence[Mapping[str, str]]) -> Dict[str, Dict[str, Any]]:
    summary: Dict[str, Dict[str, Any]] = {}
    for cat in CATEGORIES:
        cat_items = [item for item in items if item["category"] == cat]
        counts: Dict[str, int] = {d: 0 for d in DISPOSITIONS}
        for item in cat_items:
            counts[item["disposition"]] += 1
        summary[cat] = {
            "count": len(cat_items),
            "dispositions": {d: c for d, c in counts.items() if c > 0},
            "docs_url": _docs_url_for_category(cat),
        }
    return summary


def _build_disposition_totals(items: Sequence[Mapping[str, str]]) -> Dict[str, int]:
    totals: Dict[str, int] = {d: 0 for d in DISPOSITIONS}
    for item in items:
        totals[item["disposition"]] += 1
    return totals


def _build_pr_workflow_mapping() -> List[Dict[str, str]]:
    """Map Codecov PR/CI outputs exclusively to real existing W28 local-only modules."""
    return [
        {
            "codecov_feature": "commit_status (project / patch / flags / components)",
            "coverwhy_local_target": "coverwhy_policy.py (coverwhy-check)",
            "doc_ref": "docs/coverage-policy.md",
            "disposition": "translated_stricter",
            "notes": (
                "Offline strict JSON verdict with exact counts, snapshot baseline pinning "
                "(--baseline / --expect-baseline-commit / --expect-baseline-sha256), and "
                "mixed Go+line baseline null safety."
            ),
        },
        {
            "codecov_feature": "pull_request_comments (comment layout/behavior/require_changes)",
            "coverwhy_local_target": "coverwhy_pr_local_summary.py (examples/local-pr-review/)",
            "doc_ref": "docs/pr-local-summary.md",
            "disposition": "unsupported_hosted_only",
            "notes": (
                "Local developer Markdown combining strict policy exit, native test exit, "
                "pinned coverage/JUnit observations, and opt-in --patch-git-root line navigation. "
                "Never posts to a forge or executes report text."
            ),
        },
        {
            "codecov_feature": "after_n_builds / wait_for_ci / shard fan-in",
            "coverwhy_local_target": "coverwhy_ci.py (coverwhy-ci-report-v1) + expected_reports",
            "doc_ref": "docs/migration-from-codecov.md",
            "disposition": "manual_review_semantic_diff",
            "notes": (
                "Single-step batch verification instead of hosted async waiting. Missing shards "
                "remain missing_artifact/inconclusive; passing coverage never masks native failure."
            ),
        },
        {
            "codecov_feature": "github_checks annotations / slack_app / coverage.notify",
            "coverwhy_local_target": "none (local artifacts only; no publisher)",
            "doc_ref": "examples/local-pr-review/README.md",
            "disposition": "unsupported_hosted_only",
            "notes": (
                "CoverWhy does not send notifications, post Checks annotations, or invent a "
                "hosted publisher. Review generated JSON/Markdown locally."
            ),
        },
    ]


def _build_official_docs_matrix() -> List[Dict[str, str]]:
    """Parity summary for all 10 official Codecov docs URLs against exact W28 behavior."""
    return [
        {
            "key": "quick_start",
            "docs_url": _DOCS_BY_KEY["quick_start"],
            "w28_capability": "Offline local CLI (coverwhy-check, coverwhy-migrate); no account or token.",
            "parity_status": "new_actual_local_verification",
            "disposition": "translated_stricter",
        },
        {
            "key": "commit_status",
            "docs_url": _DOCS_BY_KEY["commit_status"],
            "w28_capability": "Numeric project/patch min & project max_drop_pp; no adjust_base, branches, only_pulls, or if_ci_failed.",
            "parity_status": "existing_verified",
            "disposition": "manual_review_semantic_diff",
        },
        {
            "key": "pull_request_comments",
            "docs_url": _DOCS_BY_KEY["pull_request_comments"],
            "w28_capability": "Local-only Markdown via coverwhy_pr_local_summary.py & examples/local-pr-review/; no hosted bot comments.",
            "parity_status": "unsupported",
            "disposition": "unsupported_hosted_only",
        },
        {
            "key": "merging_reports",
            "docs_url": _DOCS_BY_KEY["merging_reports"],
            "w28_capability": "Explicit expected_reports shard inventory; rejects duplicate physical files; never sums Go statements with lines.",
            "parity_status": "existing_verified",
            "disposition": "manual_review_semantic_diff",
        },
        {
            "key": "flags",
            "docs_url": _DOCS_BY_KEY["flags"],
            "w28_capability": "Per-flag format/reports/gates; refuses flag path filters, joined: false, and legacy/modern conflicts.",
            "parity_status": "existing_verified",
            "disposition": "manual_review_semantic_diff",
        },
        {
            "key": "components",
            "docs_url": _DOCS_BY_KEY["components"],
            "w28_capability": "Path-based components with explicit optional flags list; refuses flag_regexes.",
            "parity_status": "existing_verified",
            "disposition": "translated_stricter",
        },
        {
            "key": "carryforward_flags",
            "docs_url": _DOCS_BY_KEY["carryforward_flags"],
            "w28_capability": "carryforward: true displays STALE historical_reference_only; NEVER satisfies a gate or produces a complete baseline.",
            "parity_status": "existing_verified",
            "disposition": "manual_review_semantic_diff",
        },
        {
            "key": "test_analytics",
            "docs_url": _DOCS_BY_KEY["test_analytics"],
            "w28_capability": "Local JUnit XML triage via coverwhy-tests; no hosted flaky-rate dashboard.",
            "parity_status": "unsupported",
            "disposition": "unsupported_hosted_only",
        },
        {
            "key": "organization_analytics",
            "docs_url": _DOCS_BY_KEY["organization_analytics"],
            "w28_capability": "No hosted org analytics service or cross-repo SaaS dashboard.",
            "parity_status": "unsupported",
            "disposition": "unsupported_hosted_only",
        },
        {
            "key": "supported_report_formats",
            "docs_url": _DOCS_BY_KEY["supported_report_formats"],
            "w28_capability": "Policy FORMATS: " + ", ".join(coverwhy_policy.FORMATS) + ".",
            "parity_status": "existing_verified",
            "disposition": "manual_review_semantic_diff",
        },
    ]


def _build_human_review_checklist() -> List[str]:
    return [
        "Verify every uploaded coverage report is declared with --flag-report NAME=FORMAT:PATH (no silently dropped uploads).",
        "Confirm expected_reports shard count for every glob pattern (replaces Codecov after_n_builds async fan-in).",
        "Review partial-line semantics: only pass --assert-no-partials after independently confirming reports hold no branch data.",
        "Confirm carryforward expectations: CoverWhy treats absent carryforward flags as STALE / inconclusive, never fresh green.",
        "Review Go vs line-format separation: never aggregate Go statements with line formats; mixed baselines stay null in W28 coverwhy_policy.py.",
        "Inspect every refused gate (target: auto with adjust_base, patch target: auto, coverage.status.changes, flag_regexes, subset flags).",
        "Rotate any codecov.token found in the source file; CoverWhy requires zero upload tokens.",
        "Confirm CI preserves native test exit codes and routes local PR review through coverwhy_pr_local_summary.py / coverwhy_ci.py.",
    ]


def _build_carryforward_callout(source: Mapping[str, Any], suggested_config: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    carried_flags: List[str] = []
    if isinstance(suggested_config, dict):
        flags_map = suggested_config.get("flags")
        if isinstance(flags_map, dict):
            carried_flags = sorted(
                name
                for name, cfg in flags_map.items()
                if isinstance(cfg, dict) and cfg.get("carryforward") is True
            )
    source_has_carry = False
    flags_src = source.get("flags")
    if isinstance(flags_src, dict):
        source_has_carry = any(isinstance(v, dict) and v.get("carryforward") is True for v in flags_src.values())
    fm_src = source.get("flag_management")
    if isinstance(fm_src, dict):
        dr = fm_src.get("default_rules")
        if isinstance(dr, dict) and dr.get("carryforward") is True:
            source_has_carry = True
        indiv = fm_src.get("individual_flags")
        if isinstance(indiv, list) and any(
            isinstance(item, dict) and item.get("carryforward") is True for item in indiv
        ):
            source_has_carry = True
    return {
        "detected_in_source": source_has_carry,
        "carried_flags_in_suggested_config": carried_flags,
        "disposition": "manual_review_semantic_diff" if source_has_carry else "not_applicable",
        "semantic_difference": (
            "Codecov carryforward fills in a missing flag's coverage from a prior commit and can let "
            "a PR pass without re-running that flag. CoverWhy NEVER treats carried evidence as current "
            "coverage: absent carryforward flags are labeled STALE (historical_reference_only), do not "
            "count toward project or patch gates, and mark the resulting snapshot incomplete so it cannot "
            "be reused as a new complete baseline."
        ),
    }


def _detect_mixed_units(reports: Mapping[str, Tuple[str, List[str]]]) -> Dict[str, Any]:
    formats = sorted({fmt for fmt, _ in reports.values()})
    has_go = "go" in formats
    has_line = any(fmt != "go" for fmt in formats)
    mixed = has_go and has_line
    return {
        "formats": formats,
        "mixed_go_and_line_formats": mixed,
        "w28_baseline_policy_note": (
            "W28 coverwhy_policy.py keeps Go statement counts and line-based counts in separate units. "
            "A mixed total/component yields unit=None and baseline=None (JSON null) on max_drop_pp; "
            "configure gates per compatible flag or component instead."
        ),
    }


# ------------------------------------------------------------ core report builder


def generate_report(
    config_path: Path,
    flag_report_specs: Sequence[str],
    expected_report_specs: Sequence[str],
    *,
    assert_no_partials: bool = False,
) -> Dict[str, Any]:
    """Run W28's real coverwhy_codecov_migrate and build the enriched assessment report."""
    raw_before = _verify_regular_non_symlink(config_path)
    input_sha256 = _sha256_bytes(raw_before)

    # Delegate parsing and translation directly to W28's real module.
    try:
        reports, expected = coverwhy_codecov_migrate._reports(
            list(flag_report_specs),
            list(expected_report_specs),
        )
        source = coverwhy_codecov_migrate.load_source(config_path)
        migration_result = coverwhy_codecov_migrate.migrate(
            source,
            reports,
            expected=expected,
            assert_no_partials=assert_no_partials,
        )
    except coverwhy_codecov_migrate.MigrationError as exc:
        raise ReportError(_escape_text(exc, single_line=True, max_len=400)) from exc

    # Verify zero mutation of the input file bytes.
    raw_after = _verify_regular_non_symlink(config_path)
    if _sha256_bytes(raw_after) != input_sha256:
        raise ReportError(f"input file changed during migration analysis: {config_path}")

    items = _classify_diagnostics(migration_result["diagnostics"])
    suggested_config = migration_result["config"]
    _ensure_source_observations(source, items, suggested_config)
    redacted_source = _redact_tree(source)

    report: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "delegate": {
            "module": "coverwhy_codecov_migrate",
            "policy_schema_version": coverwhy_policy.SCHEMA_VERSION,
            "snapshot_schema_version": coverwhy_policy.SNAPSHOT_SCHEMA_VERSION,
            "supported_formats": list(coverwhy_policy.FORMATS),
            "coverwhy_version": coverwhy.__version__,
        },
        "input": {
            "filename": _escape_text(config_path.name, single_line=True, max_len=160),
            "sha256": input_sha256,
            "byte_length": len(raw_before),
            "mutated": False,
            "assert_no_partials": bool(assert_no_partials),
            "flag_reports": {
                name: {"format": fmt, "reports": [_escape_text(p, single_line=True) for p in paths]}
                for name, (fmt, paths) in sorted(reports.items())
            },
            "expected_reports": dict(sorted(expected.items())),
        },
        "migrate_exit_code": int(migration_result["exit_code"]),
        "status": (
            "fully_translated"
            if migration_result["exit_code"] == 0
            else "nothing_runnable"
            if suggested_config is None
            else "translated_with_review_items"
        ),
        "disposition_totals": _build_disposition_totals(items),
        "category_summary": _build_category_summary(items),
        "classified_items": items,
        "carryforward_review": _build_carryforward_callout(source, suggested_config),
        "mixed_units": _detect_mixed_units(reports),
        "pr_workflow_mapping": _build_pr_workflow_mapping(),
        "official_docs_matrix": _build_official_docs_matrix(),
        "human_review_checklist": _build_human_review_checklist(),
        "before_preview": redacted_source,
        "after_preview": suggested_config,
        "provenance_note": (
            "SHA-256 digests identify exact local file bytes only; they do not prove report "
            "authenticity, freshness, or complete test execution."
        ),
    }
    return report


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render bounded, escaped, human-reviewable Markdown from the assessment report."""
    lines: List[str] = [
        "# W28 Codecov Migration Assessment Report",
        "",
        f"- Schema: `{report['schema_version']}`",
        f"- Delegate: `{report['delegate']['module']}` (policy schema v{report['delegate']['policy_schema_version']}, snapshot schema v{report['delegate']['snapshot_schema_version']})",
        f"- Input: `{_md_cell(report['input']['filename'])}` (SHA-256 `{report['input']['sha256']}`, mutated: `false`)",
        f"- Status: `{report['status']}` (`migrate_exit_code={report['migrate_exit_code']}`)",
        "",
        "## Disposition Totals",
        "",
        "| Disposition | Count |",
        "|---|---:|",
    ]
    for disp in DISPOSITIONS:
        lines.append(f"| `{disp}` | {report['disposition_totals'][disp]} |")

    cf = report["carryforward_review"]
    lines.extend(
        [
            "",
            "## Carryforward Semantics",
            "",
            f"- Detected in source: `{str(cf['detected_in_source']).lower()}`",
            f"- Flags with `carryforward: true` in suggested config: `{', '.join(cf['carried_flags_in_suggested_config']) or 'none'}`",
            f"- {_escape_text(cf['semantic_difference'], single_line=True, max_len=600)}",
        ]
    )

    mu = report["mixed_units"]
    lines.extend(
        [
            "",
            "## Mixed-Unit Policy Note",
            "",
            f"- Declared formats: `{', '.join(mu['formats']) or 'none'}` (mixed Go+line: `{str(mu['mixed_go_and_line_formats']).lower()}`)",
            f"- {_escape_text(mu['w28_baseline_policy_note'], single_line=True, max_len=400)}",
        ]
    )

    lines.extend(
        [
            "",
            "## Classified Findings",
            "",
            "| Category | YAML Path | Disposition | W28 Level | Detail | Action Required |",
            "|---|---|---|---|---|---|",
        ]
    )
    for item in report["classified_items"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_md_cell(item['category'], 40)}`",
                    f"`{_md_cell(item['yaml_path'], 80)}`",
                    f"`{_md_cell(item['disposition'], 40)}`",
                    f"`{_md_cell(item['source_diagnostic_level'], 24)}`",
                    _md_cell(item["message"], 180),
                    _md_cell(item["action_required"], 180),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## PR & Output Workflow Mapping (Local-Only)",
            "",
            "| Codecov Feature | CoverWhy Local Target | Doc | Disposition | Notes |",
            "|---|---|---|---|---|",
        ]
    )
    for row in report["pr_workflow_mapping"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_cell(row["codecov_feature"], 80),
                    f"`{_md_cell(row['coverwhy_local_target'], 80)}`",
                    f"`{_md_cell(row['doc_ref'], 60)}`",
                    f"`{_md_cell(row['disposition'], 40)}`",
                    _md_cell(row["notes"], 200),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## Official Codecov Docs Reference Matrix",
            "",
            "| Topic | Official URL | W28 Parity Status | Disposition | W28 Capability |",
            "|---|---|---|---|---|",
        ]
    )
    for row in report["official_docs_matrix"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_md_cell(row['key'], 40)}`",
                    _md_cell(row["docs_url"], 100),
                    f"`{_md_cell(row['parity_status'], 40)}`",
                    f"`{_md_cell(row['disposition'], 40)}`",
                    _md_cell(row["w28_capability"], 160),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## Before / After Preview",
            "",
            "### Before (redacted parsed Codecov config)",
            "",
            "```json",
            _safe_json_dumps(report["before_preview"]),
            "```",
            "",
            "### After (suggested `coverwhy.json` from `coverwhy_codecov_migrate`)",
            "",
        ]
    )
    if report["after_preview"] is None:
        lines.append("No `coverwhy.json` was emitted (nothing runnable; inspect findings above).")
    else:
        lines.extend(["```json", _safe_json_dumps(report["after_preview"]), "```"])

    lines.extend(["", "## Human Review Checklist", ""])
    for item in report["human_review_checklist"]:
        lines.append(f"- [ ] {_escape_text(item, single_line=True, max_len=240)}")

    lines.extend(
        [
            "",
            f"> {_escape_text(report['provenance_note'], single_line=True, max_len=300)}",
            "",
        ]
    )
    return "\n".join(lines)


def write_bundle(out_dir: Path, report: Mapping[str, Any]) -> Dict[str, str]:
    """Write the review bundle exclusively into a brand-new single-use directory."""
    _create_exclusive_out_dir(out_dir)
    digests: Dict[str, str] = {}

    name, digest = _write_exclusive_file(
        out_dir,
        "migration-report.json",
        _safe_json_dumps(report) + "\n",
    )
    digests[name] = digest

    name, digest = _write_exclusive_file(
        out_dir,
        "migration-report.md",
        render_markdown(report),
    )
    digests[name] = digest

    name, digest = _write_exclusive_file(
        out_dir,
        "before-codecov.redacted.json",
        _safe_json_dumps(report["before_preview"]) + "\n",
    )
    digests[name] = digest

    if report["after_preview"] is None:
        name, digest = _write_exclusive_file(
            out_dir,
            "no-suggested-config.txt",
            "No coverwhy.json was emitted by coverwhy_codecov_migrate.\n"
            "Review migration-report.md and migration-report.json before writing any policy.\n",
        )
        digests[name] = digest
    else:
        name, digest = _write_exclusive_file(
            out_dir,
            "suggested-coverwhy.json",
            _safe_json_dumps(report["after_preview"]) + "\n",
        )
        digests[name] = digest

    sums_lines = [f"{digests[k]}  {k}" for k in sorted(digests)]
    sums_lines.append("")
    name, digest = _write_exclusive_file(out_dir, "sha256sums.txt", "\n".join(sums_lines))
    digests[name] = digest
    return digests


# ------------------------------------------------------------ CLI


def _build_parser() -> argparse.ArgumentParser:
    class SafeParser(argparse.ArgumentParser):
        def error(self, message: str) -> NoReturn:
            super().error(_escape_text(message, single_line=True, max_len=300))

    parser = SafeParser(
        prog="w28_codecov_migration_report",
        description=(
            "Wrap W28 coverwhy_codecov_migrate to emit a deterministic, human-reviewable "
            "migration assessment report (dry-run by default)."
        ),
        epilog="Exit 0: fully translated. 1: review/unsupported items or nothing runnable. 2: unusable input or collision.",
    )
    parser.add_argument("config", help="Path to codecov.yml (YAML subset) or JSON config")
    parser.add_argument(
        "--flag-report",
        action="append",
        default=[],
        metavar="NAME=FORMAT:PATH",
        help="Report declaration passed straight to coverwhy_codecov_migrate",
    )
    parser.add_argument(
        "--expected-reports",
        action="append",
        default=[],
        metavar="NAME=COUNT",
        help="Expected shard count passed straight to coverwhy_codecov_migrate",
    )
    parser.add_argument(
        "--assert-no-partials",
        action="store_true",
        help="Forwarded to coverwhy_codecov_migrate (assert reports have no branch data)",
    )
    fmt_group = parser.add_mutually_exclusive_group()
    fmt_group.add_argument("--json", action="store_true", help="Print JSON report to stdout")
    fmt_group.add_argument("--markdown", action="store_true", help="Print Markdown report to stdout (default)")
    parser.add_argument(
        "--out-dir",
        metavar="DIR",
        help="Opt-in exclusive single-use output directory (refuses existing paths or symlinks)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    coverwhy._escape_unprintable_output()
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = generate_report(
            Path(args.config),
            args.flag_report,
            args.expected_reports,
            assert_no_partials=args.assert_no_partials,
        )
        if args.out_dir is not None:
            write_bundle(Path(args.out_dir), report)
        if args.json:
            print(_safe_json_dumps(report))
        else:
            print(render_markdown(report))
        return int(report["migrate_exit_code"])
    except (ReportError, ValueError, OSError, UnicodeError) as exc:
        print(
            f"{TOOL_NAME}: error: {_escape_text(exc, single_line=True, max_len=400)}",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
