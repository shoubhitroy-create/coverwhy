"""Reproduce the checked-in synthetic normalized evidence fixtures.

Only contained temporary HTML files and locally declared argparse interfaces
are inspected; HTTP/status and snippet outcomes are explicitly synthetic.
No network, command, help invocation, arbitrary source scan or snippet run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCOPE = "synthetic-doc-set"
PRODUCER = {"name": "controlled-fixture", "version": "1", "configuration": "fixed-scope"}
DOC = "docs/quickstart.md"


class Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.ids.update(value for name, value in attrs if name == "id" and value is not None)


def http(target: str, status: int | None, line: int, **extra: Any) -> dict[str, Any]:
    row = {"document": DOC, "target": target, "kind": "http", "observation": "http_response" if status is not None else "timeout",
           "fragment": "not_applicable", "line": line, **extra}
    if status is not None:
        row["http_status"] = status
    return row


def local(root: Path, file: str, anchor: str | None, line: int) -> dict[str, Any]:
    # Only fixed files created by this fixture generator under its temporary root.
    target = file + ("#" + anchor if anchor else "")
    path = root / file
    fragment = "unknown" if anchor else "not_applicable"
    if path.is_file() and anchor:
        parser = Anchors()
        parser.feed(path.read_text(encoding="utf-8"))
        fragment = "present" if anchor in parser.ids else "missing"
    return {"document": DOC, "target": target, "kind": "local",
            "observation": "local_file_present" if path.is_file() else "local_file_missing",
            "fragment": fragment, "line": line}


def links() -> tuple[dict[str, Any], dict[str, Any]]:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        base, candidate = root / "before", root / "after"
        base.mkdir()
        candidate.mkdir()
        (base / "guide.html").write_text('<h2 id="install">Install</h2>', encoding="utf-8")
        (candidate / "guide.html").write_text('<h2 id="setup">Setup</h2>', encoding="utf-8")
        (base / "reference.html").write_text("<p>Reference</p>", encoding="utf-8")
        before_local = [local(base, "guide.html", "install", 8), local(base, "reference.html", None, 9)]
        after_local = [local(candidate, "guide.html", "install", 8), local(candidate, "reference.html", None, 9)]
    site = "https://example.test/"
    before = [http(site+"changed",200,1), http(site+"old",404,2), http(site+"rate",200,3),
              http(site+"unknown",None,4), http(site+"gone",404,5), http(site+"reached",404,6),
              http(site+"redirect",200,7,redirect={"hops":1,"final_target":site+"v1"}),
              *before_local, http(site+"uncertain-redirect",200,10,redirect={"hops":0})]
    after = [http(site+"changed",404,1), http(site+"old",410,2), http(site+"rate",429,3),
             http(site+"unknown",404,4), http(site+"candidate-only",404,5), http(site+"reached",200,6),
             http(site+"redirect",200,7,redirect={"hops":2,"final_target":site+"v2"}),
             *after_local, http(site+"uncertain-redirect",200,10)]
    return ({"schema":"coverwhy-doc-links-v1","scope":SCOPE,"producer":PRODUCER,"complete":True,"links":before},
            {"schema":"coverwhy-doc-links-v1","scope":SCOPE,"producer":PRODUCER,"complete":True,"links":after})


def implementation(previous: bool) -> dict[str, Any]:
    parser = argparse.ArgumentParser(prog="toy", add_help=False)
    sub = parser.add_subparsers()
    commands = {"compare":sub.add_parser("compare",add_help=False)}
    if previous:
        commands["legacy"] = sub.add_parser("legacy",add_help=False)
        commands["compare"].add_argument("--old")
    else:
        commands["inspect"] = sub.add_parser("inspect",add_help=False)
        commands["compare"].add_argument("--format")
    commands["compare"].add_argument("--json",action="store_true")
    entries: list[dict[str, Any]] = []
    # Using only explicitly constructed fixture parser declarations; no help
    # execution, CLI run, command discovery or user-source inspection.
    for name, subparser in commands.items():
        command = ["toy",name]
        entries.append({"kind":"command","command":command})
        for action in subparser._actions:
            for spelling in action.option_strings:
                entries.append({"kind":"option","command":command,"token":spelling})
    entries.append({"kind":"example","command":["toy","compare"],"token":"quickstart"})
    return {"schema":"coverwhy-doc-interface-v1","role":"implementation","scope":SCOPE,"complete":True,
            "entries":entries,"pins":[{"name":"toy","value":"0.7.0" if previous else "0.7.1"}]}


def documentation() -> dict[str, Any]:
    data = implementation(True)
    data["role"] = "documentation"
    data["entries"].append({"kind":"example","command":["toy","compare"],"token":"legacy-snippet"})
    return data


def snippet_fixtures() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    snippets = [
        ("quickstart","toy compare base head",True),
        ("changed","toy compare --json base head",True),
        ("unrun","toy inspect base",True),
        ("passed","toy compare --format json base head",True),
        ("slow","toy inspect --help",False),
        ("optional","toy compare --old",False),
    ]

    def digest(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    manifest = {"schema":"coverwhy-doc-snippets-v1","scope":SCOPE,"complete":True,
                "snippets":[{"id":name,"fingerprint":digest(text),"required":required} for name,text,required in snippets]}
    current = {"quickstart":("failed",snippets[0][1]),"changed":("passed","old snippet text"),
               "passed":("passed",snippets[3][1]),"slow":("timeout",snippets[4][1]),
               "optional":("skipped",snippets[5][1]),"orphan":("passed","not declared")}
    prior = {"quickstart":("passed",snippets[0][1]),"changed":("passed","old snippet text"),
             "passed":("failed",snippets[3][1])}

    def report(values: dict[str, tuple[str,str]]) -> dict[str, Any]:
        return {"schema":"coverwhy-doc-snippet-results-v1","scope":SCOPE,"complete":True,"producer":PRODUCER,
                "results":[{"id":name,"fingerprint":digest(text),"outcome":outcome} for name,(outcome,text) in values.items()]}

    return manifest, report(prior), report(current)


def generate() -> dict[str, dict[str, Any]]:
    before, after = links()
    manifest, previous, results = snippet_fixtures()
    return {"links-before.json":before,"links-after.json":after,"documentation.json":documentation(),
            "implementation-before.json":implementation(True),"implementation-after.json":implementation(False),
            "snippets.json":manifest,"example-results-before.json":previous,"example-results-after.json":results}


if __name__ == "__main__":
    for name, evidence in generate().items():
        (HERE / name).write_text(json.dumps(evidence, ensure_ascii=True, indent=2, sort_keys=True) + "\n", encoding="utf-8")
