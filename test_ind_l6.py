"""A covered JaCoCo branch must have an executed instruction on its line."""
import unittest

from coverwhy_java_line_profiles import parse_java_line_profile


def read(ci, cb):
    return parse_java_line_profile(
        f'<report name="demo"><package name=""><sourcefile name="A.java">'
        f'<line nr="1" mi="{4-ci}" ci="{ci}" mb="{2-cb}" cb="{cb}"/>'
        f'<counter type="INSTRUCTION" missed="{4-ci}" covered="{ci}"/>'
        f'<counter type="BRANCH" missed="{2-cb}" covered="{cb}"/>'
        f'<counter type="LINE" missed="{int(not ci)}" covered="{int(bool(ci))}"/>'
        '</sourcefile></package></report>', "jacoco")


class JaCoCoConsistency(unittest.TestCase):
    def test_covered_branch_without_covered_instruction(self):
        for cb in (1, 2):
            with self.subTest(cb=cb), self.assertRaisesRegex(ValueError, "covered instruction"):
                read(0, cb)

    def test_mixed_line_and_branch_status_remains_valid(self):
        for ci, cb in ((0, 0), (2, 0), (2, 2), (4, 1), (4, 2)):
            with self.subTest(ci=ci, cb=cb):
                parsed = read(ci, cb)
                self.assertEqual(parsed.branches["A.java"][1], (cb, 2 - cb))
                self.assertEqual(parsed.lines["A.java"][1], ci > 0)
