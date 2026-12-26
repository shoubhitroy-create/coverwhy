"""Resource boundary for parsing untrusted reports. No workspace path arguments."""

import json
import sys


def main():
    if sys.platform.startswith("linux"):
        import resource

        cap = 384 * 1024 * 1024
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(
            resource.RLIMIT_AS, (cap if hard < 0 else min(cap, hard), hard)
        )
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from .formats import identify

    try:
        result = identify(sys.stdin.buffer.read(32 * 1024 * 1024 + 1))
    except ValueError:
        return 3
    print(json.dumps(result))
    return 0
