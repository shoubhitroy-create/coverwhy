"""Native-producer supply evidence: local read-only advisory tools."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout

from . import (
    checksums,
    depfiles,
    elf_dynamic,
    gitlinks,
    jar_receipts,
    jpms,
    lfs,
    link_map,
    node_exports,
    oci_graph,
    oci_overlay,
    pip_receipts,
    pkg_config,
    source_maps,
)
from .common import EvidenceError, read
from .text_report import render


def analyze(args: Any) -> dict[str, Any]:
    if args.command == "checksums":
        selected = []
        for raw in args.file:
            label, sep, value = raw.partition("=")
            if not sep or not value:
                raise EvidenceError("expected explicit label=path")
            selected.append((label, Path(value)))
        return checksums.analyze(read(args.manifest), selected)
    if args.command == "lfs":
        return lfs.analyze(read(args.pointer), args.object)
    if args.command == "depfiles":
        return depfiles.analyze(
            read(args.candidate),
            read(args.before) if args.before else None,
            args.changed,
            args.same_scope,
        )
    if args.command == "gitlinks":
        return gitlinks.analyze(
            read(args.index),
            read(args.config),
            read(args.before_index) if args.before_index else None,
            read(args.before_config) if args.before_config else None,
            args.complete_scope,
        )
    if args.command == "elf-dynamic":
        return elf_dynamic.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "pip-receipts":
        return pip_receipts.analyze(
            read(args.install_report),
            read(args.inspect_report),
            args.same_scope,
            args.fresh_target,
        )
    if args.command == "node-exports":
        return node_exports.analyze(
            read(args.before),
            read(args.candidate),
            args.subpath,
            args.conditions,
            args.same_scope,
        )
    if args.command == "oci-graph":
        mappings = []
        for raw in args.blob:
            key, sep, value = raw.partition("=")
            if not sep or not value:
                raise EvidenceError("expected explicit digest=path")
            mappings.append((key, Path(value)))
        return oci_graph.analyze(read(args.index), mappings, args.platform)
    if args.command == "oci-overlay":
        return oci_overlay.analyze(
            args.layer, args.before_layer, args.require_file, args.same_scope
        )
    if args.command == "source-map":
        sources = []
        for raw in args.source:
            slot, sep, value = raw.partition("=")
            if (
                not sep
                or not value
                or not slot.isascii()
                or not slot.isdigit()
                or len(slot) > 5
            ):
                raise EvidenceError("expected source-slot=explicit path")
            sources.append((int(slot), Path(value)))
        return source_maps.analyze(
            read(args.mapping),
            read(args.before) if args.before else None,
            args.generated,
            sources,
            args.lookup,
            args.same_scope,
        )
    if args.command == "jar":
        from coverwhy_evidence_io import read_selected_bytes

        return jar_receipts.analyze(
            read_selected_bytes(args.archive, jar_receipts.MAX_JAR_BYTES),
            read_selected_bytes(args.before, jar_receipts.MAX_JAR_BYTES)
            if args.before
            else None,
            args.release,
            args.entry,
            args.same_scope,
            args.preview_enabled,
        )
    if args.command == "jpms":
        return jpms.analyze(
            read(args.before), read(args.candidate), args.access, args.same_scope
        )
    if args.command == "pkg-config":
        return pkg_config.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "link-map":
        return link_map.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    raise EvidenceError("unknown route")


def main(argv: list[str] | None = None) -> int:
    parser = EvidenceArgumentParser(
        prog="python -m coverwhy_supply_evidence_next", description=__doc__
    )
    sub = parser.add_subparsers(dest="command", required=True)
    checks = sub.add_parser(
        "checksums",
        help="Compare explicitly selected artifact bytes with a SHA-256 manifest.",
    )
    checks.add_argument("manifest", type=Path)
    checks.add_argument(
        "--file",
        action="append",
        required=True,
        help="Manifest label=explicit local file",
    )
    lfs_cmd = sub.add_parser(
        "lfs",
        help="Compare a saved LFS pointer with an explicitly selected materialized file.",
    )
    lfs_cmd.add_argument("pointer", type=Path)
    lfs_cmd.add_argument("--object", type=Path)
    deps = sub.add_parser(
        "depfiles", help="Inspect saved compiler-produced Make dependency edges."
    )
    deps.add_argument("candidate", type=Path)
    deps.add_argument("--before", type=Path)
    deps.add_argument("--changed", action="append", default=[])
    deps.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    links = sub.add_parser(
        "gitlinks",
        help="Reconcile saved Git index gitlinks and submodule config records.",
    )
    links.add_argument("index", type=Path)
    links.add_argument("config", type=Path)
    links.add_argument("--before-index", type=Path)
    links.add_argument("--before-config", type=Path)
    links.add_argument(
        "--complete-scope",
        action="store_true",
        help="Attest comparable complete index/config receipt scope",
    )
    elf = sub.add_parser(
        "elf-dynamic", help="Compare two saved GNU readelf dynamic sections."
    )
    elf.add_argument("before", type=Path)
    elf.add_argument("candidate", type=Path)
    elf.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    pip = sub.add_parser(
        "pip-receipts",
        help="Reconcile saved pip install --report and pip inspect JSON.",
    )
    pip.add_argument("install_report", type=Path)
    pip.add_argument("inspect_report", type=Path)
    pip.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    pip.add_argument(
        "--fresh-target",
        action="store_true",
        help="Attest an intentionally fresh comparable installation target for requested/inventory checks",
    )
    node = sub.add_parser(
        "node-exports",
        help="Compare literal Node package exports under explicit active conditions.",
    )
    node.add_argument("before", type=Path)
    node.add_argument("candidate", type=Path)
    node.add_argument("--subpath", action="append", required=True)
    node.add_argument("--conditions", action="append", required=True)
    node.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    graph = sub.add_parser(
        "oci-graph",
        help="Review selected OCI index/manifest/config/layer descriptor references.",
    )
    graph.add_argument("index", type=Path)
    graph.add_argument(
        "--blob", action="append", default=[], help="Explicit sha256:digest=local path"
    )
    graph.add_argument("--platform", action="append", default=[])
    overlay = sub.add_parser(
        "oci-overlay",
        help="Inspect regular-file-only ordered uncompressed layer tar changesets.",
    )
    overlay.add_argument("--layer", action="append", type=Path, required=True)
    overlay.add_argument("--before-layer", action="append", type=Path, default=[])
    overlay.add_argument("--require-file", action="append", default=[])
    overlay.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    smap = sub.add_parser(
        "source-map",
        help="Inspect or compare explicit flat v3 source maps and optional source text.",
    )
    smap.add_argument("mapping", type=Path)
    smap.add_argument("--before", type=Path)
    smap.add_argument("--generated", type=Path)
    smap.add_argument(
        "--source",
        action="append",
        default=[],
        help="1-based source index=explicit local file",
    )
    smap.add_argument(
        "--lookup", action="append", default=[], help="Zero-based generated line:column"
    )
    smap.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    jar = sub.add_parser(
        "jar",
        help="Inspect effective multi-release JAR member, class-header and service-provider evidence.",
    )
    jar.add_argument("archive", type=Path)
    jar.add_argument("--before", type=Path)
    jar.add_argument("--release", action="append", required=True)
    jar.add_argument("--entry", action="append", default=[])
    jar.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    jar.add_argument("--preview-enabled", action="store_true")
    mod = sub.add_parser(
        "jpms",
        help="Compare literal named JDK module exports/opens/requires declarations.",
    )
    mod.add_argument("before", type=Path)
    mod.add_argument("candidate", type=Path)
    mod.add_argument(
        "--access",
        action="append",
        default=[],
        help="Explicit package=external-consumer-module",
    )
    mod.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    pc = sub.add_parser(
        "pkg-config",
        help="Compare saved pkg-config normal/static flags and requirement clauses.",
    )
    pc.add_argument("before", type=Path)
    pc.add_argument("candidate", type=Path)
    pc.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    lm = sub.add_parser(
        "link-map",
        help="Compare saved GNU ld archive inclusion and discarded input records.",
    )
    lm.add_argument("before", type=Path)
    lm.add_argument("candidate", type=Path)
    lm.add_argument(
        "--same-scope",
        action="store_true",
        help="Attest comparable selected evidence scope; not proof of actual execution or completeness",
    )
    for cmd in (
        checks,
        lfs_cmd,
        deps,
        links,
        elf,
        pip,
        node,
        graph,
        overlay,
        smap,
        jar,
        mod,
        pc,
        lm,
    ):
        cmd.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = analyze(args)
    except (
        EvidenceError,
        EvidenceIOError,
        OSError,
        ValueError,
        TypeError,
        RecursionError,
    ):
        try:
            sys.stderr.write(
                "Invalid, unsupported or unavailable native supply evidence.\n"
            )
            sys.stderr.flush()
        except (OSError, ValueError, UnicodeError):
            pass
        return 2
    if args.json:
        output = json.dumps(report, sort_keys=True, ensure_ascii=True)
    else:
        output = render(report)
    return emit_stdout(output)


if __name__ == "__main__":
    raise SystemExit(main())
