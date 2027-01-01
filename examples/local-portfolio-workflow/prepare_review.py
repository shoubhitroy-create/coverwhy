"""Run the local portfolio preparation helper from the matching source checkout."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coverwhy_portfolio_prepare import main, prepare  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
