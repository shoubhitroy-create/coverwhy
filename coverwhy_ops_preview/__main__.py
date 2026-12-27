"""One local receipt at a time; no scanning, execution, networking or gates."""
import sys

from coverwhy_evidence_io import EvidenceArgumentParser as Parser
from ._core import InputError, check_workflow, load, safe_print
from .rollout import WORKFLOWS as ROLLOUT

from .recovery import WORKFLOWS as RECOVERY
from .service import WORKFLOWS as SERVICE
from .network import WORKFLOWS as NETWORK
from .portability import WORKFLOWS as PORTABILITY
from .messaging import WORKFLOWS as MESSAGING
from .capacity import WORKFLOWS as CAPACITY
from .lifecycle import WORKFLOWS as LIFECYCLE
from .storage import WORKFLOWS as STORAGE
from .operations import WORKFLOWS as OPERATIONS
REGISTRY = {**ROLLOUT, **RECOVERY, **SERVICE, **NETWORK, **PORTABILITY, **MESSAGING, **CAPACITY, **LIFECYCLE, **STORAGE, **OPERATIONS}


def main(argv=None):
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="workflow", required=True)
    sub.add_parser("catalog", help="List explicit saved-report workflow contracts.")
    for key, (question, _) in REGISTRY.items():
        item = sub.add_parser(key, help=question)
        item.add_argument("receipt", help="Explicit normalized saved JSON input")
    args = parser.parse_args(argv)
    if args.workflow == "catalog":
        return safe_print({"schema": "coverwhy-ops-catalog-v1", "workflows": [
            {"id": key, "question": question} for key, (question, _) in REGISTRY.items()]})
    try:
        return safe_print(check_workflow(REGISTRY, args.workflow, load(args.receipt)))
    except InputError as err:
        print(str(err), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
