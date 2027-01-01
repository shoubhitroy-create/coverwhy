from app import value
import sys
assert value(True) == 1
if len(sys.argv) == 2:
    assert value(False) == 1
