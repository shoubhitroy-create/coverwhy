import unittest

from coverwhy_interop_diagnostics.batch4 import WORKFLOWS
from coverwhy_interop_diagnostics.core import run


def switches(kind, states, complete=False):
    spec = {"schema_version": 1, "workflow": "switch-constraints", "complete": complete, "evidence": {
        "states": [{"name": k, "enabled": v} for k, v in states.items()],
        "constraints": [{"kind": kind, "names": ["a", "b", "c"]}]}}
    return run("switch-constraints", spec, WORKFLOWS["switch-constraints"])["observation_counts"]


class LinkedSwitches(unittest.TestCase):
    def test_missing_state_does_not_hide_a_split_group(self):
        self.assertEqual(switches("all-or-none", {"a": True, "b": False}), {"linked_switch_group_partially_enabled": 1})

    def test_undecided_groups_still_need_evidence(self):
        for states in ({"a": True}, {"a": True, "b": True}, {"a": False, "b": False}, {}):
            self.assertEqual(switches("all-or-none", states), {"constraint_switch_evidence_missing": 1})

    def test_complete_groups_are_unchanged(self):
        for value in (True, False):
            self.assertEqual(switches("all-or-none", dict.fromkeys("abc", value), True), {})
        self.assertEqual(switches("all-or-none", {"a": True, "b": True, "c": False}, True),
                         {"linked_switch_group_partially_enabled": 1})


if __name__ == "__main__":
    unittest.main()
