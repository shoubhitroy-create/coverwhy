"""Source-only strictly read-only local evidence query preview.

Read an explicitly selected local CoverWhy service database. Prints the
existing run, coverage history or test history JSON response. Does not
start HTTP, migrate, ingest, export, recover a journal or publish data.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout
from coverwhy_service_store import MAX_LIMIT, StoreError, open_reader


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("repeated query option")
        setattr(namespace, self.dest, values)


def _parser():
    parser = EvidenceArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="query", required=True)
    for name, summary in (
        ("run", "read one exact repository run"),
        ("history", "read one repository branch coverage series"),
        ("tests", "read one repository branch test series"),
    ):
        cmd = commands.add_parser(name, help=summary)
        cmd.add_argument("--db", type=Path, required=True, action=_Once)
        for label in ("project", "repository"):
            cmd.add_argument("--" + label, required=True, action=_Once)
        if name == "run":
            cmd.add_argument("--run-id", required=True, action=_Once)
        else:
            cmd.add_argument("--branch", required=True, action=_Once)
            if name == "history":
                cmd.add_argument("--scope", required=True, action=_Once,
                                 help="total, flag:LABEL or component:LABEL")
            cmd.add_argument("--since", action=_Once, help="inclusive UTC timestamp")
            cmd.add_argument("--until", action=_Once, help="exclusive UTC timestamp")
            cmd.add_argument("--cursor", action=_Once, help="next cursor from a matching prior page")
            cmd.add_argument("--limit", type=int, action=_Once,
                             help=f"page size (1–{MAX_LIMIT}; default 50)")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        with open_reader(args.db, recover_journal=False) as reader:
            if args.query == "run":
                document = reader.run(args.project, args.repository, args.run_id)
            else:
                kwargs = {"since": args.since, "until": args.until,
                          "limit": 50 if args.limit is None else args.limit,
                          "cursor": args.cursor}
                if args.query == "history":
                    document = reader.history(args.project, args.repository, args.branch,
                                              scope=args.scope, **kwargs)
                else:
                    document = reader.tests(args.project, args.repository, args.branch, **kwargs)
        return emit_stdout(json.dumps(document, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=True, allow_nan=False))
    except (StoreError, sqlite3.Error, OSError, ValueError):
        print("Unable to complete the read-only query. Check the selected store and query inputs; "
              "normal store recovery, if needed, must happen separately.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
