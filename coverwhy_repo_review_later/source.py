"""Selected source and explicit CODEOWNERS-like evidence; no source execution."""
from __future__ import annotations

import ast
from collections import Counter
import re
import sys
from typing import Optional
from .common import MAX_SOURCE_BYTES, Report, lines, need, nul_records, path_label

_OWNER = re.compile(rb"(?:@[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,126})(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,126})?|[A-Za-z0-9_.+-]{1,128}@[A-Za-z0-9.-]{1,128})")
_SUFFIX = re.compile(rb"\*\.[A-Za-z0-9_-]{1,32}")

def owner_rules(data: bytes) -> tuple[list[tuple[int, str, bytes, int]], int]:
    result = []; unsupported = 0
    for slot, line in enumerate(lines(data), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(b"#"): continue
        fields = stripped.split()
        # Inline unescaped comment tokens only.
        for i, token in enumerate(fields):
            if token.startswith(b"#"):
                fields = fields[:i]; break
        if not fields: continue
        pattern, owners = fields[0], fields[1:]
        if not all(_OWNER.fullmatch(x) for x in owners) or len(set(owners)) != len(owners):
            unsupported += 1; continue
        if pattern == b"*":
            result.append((slot, "all", b"", len(owners))); continue
        if _SUFFIX.fullmatch(pattern):
            result.append((slot, "suffix", pattern[1:], len(owners))); continue
        if pattern.startswith(b"/"):
            # Root-anchored literal paths and directory prefixes only.
            raw = pattern[1:].rstrip(b"/")
            if not raw or any(x in raw for x in (b"*", b"?", b"[", b"]", b"!", b"#", b"\\")):
                unsupported += 1; continue
            if raw.startswith(b"/") or any(x in (b"", b".", b"..") for x in raw.split(b"/")):
                unsupported += 1; continue
            mode = "directory" if pattern.endswith(b"/") else "root_path"
            result.append((slot, mode, raw, len(owners))); continue
        unsupported += 1
    need(len(result) <= 2000)
    return result, unsupported

def owners_coverage(rules: bytes, changed: bytes, r: Report) -> None:
    parsed, unsupported = owner_rules(rules); paths = [path_label(x) for x in nul_records(changed)]
    need(len(paths) == len(set(paths)) and len(paths) * max(1, len(parsed)) <= 2_000_000)
    matched = 0; no_owner = 0
    for slot, path in enumerate(paths, 1):
        components = path.split(b"/")
        last: Optional[tuple[int, str, bytes, int]] = None
        for record in parsed:
            _, mode, patt, _count = record
            if (mode == "all" or (mode == "suffix" and any(part.endswith(patt) for part in components))
                or (mode == "root_path" and (path == patt or path.startswith(patt+b"/")))
                or (mode == "directory" and path.startswith(patt+b"/"))):
                last = record
        count = last[3] if last else 0
        if count:
            matched += 1
        else:
            no_owner += 1
        r.detail("last_supported_rule_observation", review=not count and not unsupported,
                 changed_path_slot=slot, matched_supported_rule_line=last[0] if last else None,
                 listed_owner_count=count, other_rules_unresolved=bool(unsupported))
    if unsupported: r.detail("unsupported_rules_may_override_supported_matches", unknown=True, unsupported_rule_rows=unsupported)
    r.counts = {"selected_changed_paths": len(paths), "supported_rules": len(parsed), "unsupported_rule_rows": unsupported,
                "paths_with_owner_in_last_supported_rule": matched, "paths_without_owner_in_supported_projection": no_owner}

# Stable lower-bound syntax markers supplement best-effort feature_version.
# This is not an exhaustive grammar compatibility table.
_MARKER_MINORS = {
    "assignment_expression": 8,
    "positional_only_parameters": 8,
    "match_statement": 10,
    "exception_group_handler": 11,
    "type_alias_statement": 12,
    "generic_type_parameter_syntax": 12,
}

def known_syntax_markers(text: str) -> Optional[Counter[str]]:
    try:
        tree = ast.parse(text, filename="<selected-source>", mode="exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    counts: Counter[str] = Counter()
    for i,node in enumerate(ast.walk(tree),1):
        need(i <= 60_000)
        if isinstance(node, ast.NamedExpr):
            counts["assignment_expression"] += 1
        if isinstance(node, ast.arguments) and node.posonlyargs:
            counts["positional_only_parameters"] += 1
        kind = type(node).__name__
        if kind == "Match":
            counts["match_statement"] += 1
        elif kind == "TryStar":
            counts["exception_group_handler"] += 1
        elif kind == "TypeAlias":
            counts["type_alias_statement"] += 1
        if kind in ("FunctionDef", "AsyncFunctionDef", "ClassDef") and getattr(node,"type_params",[]):
            counts["generic_type_parameter_syntax"] += 1
    return counts

def grammar_targets(before: bytes, after: bytes, r: Report, targets: list[str]) -> None:
    need(len(before) <= MAX_SOURCE_BYTES and len(after) <= MAX_SOURCE_BYTES)
    try:
        a = before.decode("utf-8-sig"); b = after.decode("utf-8-sig")
    except UnicodeError:
        need(False); return
    need("\x00" not in a and "\x00" not in b and 0 < len(targets) <= 12 and len(set(targets)) == len(targets))
    markers_a=known_syntax_markers(a);markers_b=known_syntax_markers(b)
    compared = 0; changed = 0; unavailable = 0
    for target in targets:
        need(bool(re.fullmatch(r"3\.(?:[7-9]|1[0-9])", target)))
        minor = int(target.split(".")[1])
        if minor > sys.version_info.minor or sys.version_info.major != 3:
            unavailable += 1
            r.detail("grammar_target_not_available_on_this_interpreter", unknown=True, target_minor=minor)
            continue
        def outcome(text: str, grammar_minor: int) -> str:
            try:
                ast.parse(text, filename="<selected-source>", mode="exec", feature_version=(3, grammar_minor))
            except SyntaxError:
                return "syntax_rejected"
            except (ValueError, RecursionError, MemoryError):
                return "parsing_unavailable"
            return "grammar_parse_accepted"
        left_parser,right_parser=outcome(a,minor),outcome(b,minor)
        def project(parser_result: str, markers: Optional[Counter[str]], target_minor: int) -> tuple[str, Optional[dict[str,int]]]:
            if markers is None:
                return parser_result, None
            beyond={name:n for name,n in markers.items() if _MARKER_MINORS[name]>target_minor}
            return ("post_target_syntax_marker_observed" if beyond else parser_result),beyond
        left,la=project(left_parser,markers_a,minor);right,rb=project(right_parser,markers_b,minor)
        if "parsing_unavailable" in (left_parser,right_parser):
            unavailable += 1
            r.detail("grammar_parser_unavailable", unknown=True, target_minor=minor,
                     before=left,after=right,before_target_parser=left_parser,after_target_parser=right_parser)
        else:
            compared += 1; changed += int(left != right or la != rb)
            r.detail("observed_grammar_parse_result",
                     review=left != right or la != rb or right in ("syntax_rejected","post_target_syntax_marker_observed"),
                     unknown=la is None or rb is None, target_minor=minor,
                     before=left,after=right,before_target_parser=left_parser,after_target_parser=right_parser,
                     before_known_post_target_markers=la,after_known_post_target_markers=rb)
    r.counts = {"selected_targets":len(targets),"targets_with_two_parse_results":compared,
                "changed_parse_results":changed,"unavailable_targets":unavailable,
                "local_interpreter_minor":sys.version_info.minor}
