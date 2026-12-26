"""Generate controlled local synthetic exception events, no network.

Every exception is caught by this test-only producer. Severity, handling,
release and population fields are deliberately supplied synthetic scenario
metadata, not claims about genuinely unhandled production crashes or users.
Only predefined opaque identities are exported; no message or traceback.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT=Path(__file__).parent


def controlled_exception(scenario: str) -> None:
    if scenario=="input":
        raise ValueError("Controlled test input")
    if scenario=="timeout":
        raise TimeoutError("Controlled test timeout")
    if scenario=="state":
        raise RuntimeError("Controlled test state")
    raise AssertionError("Unknown controlled scenario")


def event(scenario: str, id_: str, env: str, severity: str, handled: bool,
          alternate_context: bool=False) -> dict[str, Any]:
    try:
        controlled_exception(scenario)
    except (ValueError,TimeoutError,RuntimeError) as exc:
        # The mapping is the declared fixture identity. No exception content,
        # class/name from arbitrary code, frame names or stack paths are saved.
        key={ValueError:"family-A",TimeoutError:"family-B",RuntimeError:"family-C"}[type(exc)]
        return {"event_id":id_,"identity":{"kind":"fingerprint","key":key},
                "environment":env,"severity":severity,"handled":handled,
                "frame_keys":["frame-2" if alternate_context else "frame-1"],
                "context_keys":["context-2" if alternate_context else "context-1"]}
    raise AssertionError("Expected controlled exception")


def generated() -> dict[str,str]:
    base = [event("input",f"base-{i}","prod","error",True) for i in range(3)]
    base += [event("timeout",f"base-{i}","stage","warning",True) for i in range(3,6)]
    head = [event("input",f"head-{i}","prod","fatal",False,True) for i in range(2)]
    head += [event("state",f"head-{i}","prod","error",False) for i in range(2,6)]
    result={}
    for side,events,denominator in (("base",base,100),("candidate",head,50)):
        data={"schema":"coverwhy-crash-events-v1","scope":"synthetic-scope","release":side,
              "environments":["prod","stage"],"capture":{"complete":True,"sampling":"unsampled","window_seconds":60},
              "events":events,"population":{"attested_by_caller":True,
                  "sessions":{"total":denominator,"affected":5},"users":{"total":25,"affected":3}}}
        result[side+".json"]=json.dumps(data,ensure_ascii=True,sort_keys=True,indent=2)+"\n"
    return result


def main() -> int:
    p=argparse.ArgumentParser()
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    for name,content in generated().items():
        path=ROOT/name
        if args.check:
            if path.read_text(encoding="utf-8")!=content:
                return 1
        else:
            path.write_text(content,encoding="utf-8")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
