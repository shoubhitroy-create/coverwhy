"""Controlled local response producer; no HTTP listener, request or network."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent


def respond(revision: str, case: str) -> tuple[int, Any]:
    """A deliberately small synthetic handler, not a real service."""
    if case == "account":
        if revision == "base":
            return 200, {"id": 1, "plan": "free", "legacy": True}
        return 200, {"id": 1, "name": "Example", "plan": "expired", "debug": False}
    if case == "inventory":
        return 200, {"items": [{"id": 7, "price": 1.25}], "quantity": 1}
    if case == "profile":
        return 200, {"profile": None} if revision == "base" else {"profile": {}}
    if case == "health":
        return (200 if revision == "base" else 500), {"ready": True}
    raise ValueError("Unknown synthetic case.")


def serialized(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2) + "\n"


def generated() -> dict[str, str]:
    result = {}
    for revision in ("base", "candidate"):
        entries = []
        for case in ("account", "inventory", "profile", "health"):
            code, payload = respond(revision, case)
            entries.append({"case": case, "body": payload, "status": code})
        result[revision+".json"] = serialized({"schema": "coverwhy-response-cases-v1",
            "scope": "synthetic-local-producer", "complete": True, "cases": entries})
    result["raw-inventory.json"] = serialized(respond("base","inventory")[1])
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, text in generated().items():
        target = ROOT/name
        if args.check:
            if target.read_text(encoding="utf-8") != text:
                return 1
        else:
            target.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
