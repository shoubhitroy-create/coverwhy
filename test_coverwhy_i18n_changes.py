"""Synthetic explicit JSON locale exports; no translation engine or source scan."""
import errno
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_i18n_changes as i18n


def locale(obj):
    return i18n.parse_locale(json.dumps(obj))


def audit(source, target, **kwargs):
    return i18n.audit_locale(locale(source), locale(target), "en", "fr", "ui", **kwargs)


def plural(messages=None, expected=None):
    return i18n.parse_plural_spec(json.dumps({
        "schema_version": 1, "messages": messages or [["cart", "items"]],
        "expected_categories": expected or {"en": ["one", "other"], "fr": ["one", "many", "other"]},
    }))


class LocaleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.source = self.directory / "source.json"
        self.target = self.directory / "target.json"

    def command(self, source, target, *args):
        self.source.write_text(json.dumps(source), encoding="utf-8")
        self.target.write_text(json.dumps(target), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "coverwhy_i18n_changes", "check", str(self.source), "--source-label", "en",
             "--scope", "ui", "--target", "fr", str(self.target), *args],
            capture_output=True, check=False,
        )

    def test_exact_missing_extra_empty_inventory(self):
        result = audit({"menu": {"a": "A", "b": "B", "c": "C"}}, {"menu": {"a": "translated", "b": " \n", "d": "extra"}}).output
        self.assertEqual(result["nonplural_key_counts"], {"present": 1, "missing": 1, "empty": 1, "tree_conflict": 0, "extra": 1})
        self.assertEqual(result["source"]["recorded_string_keys"], 3)
        self.assertEqual(result["target"]["empty_string_keys"], 1)
        self.assertFalse(result["scope_verified"])

    def test_dot_and_nested_key_paths_do_not_alias(self):
        result = audit({"a.b": "flat", "a": {"b": "nested"}}, {"a": {"b": "translated"}}).output
        self.assertEqual(result["nonplural_key_counts"]["missing"], 1)
        self.assertEqual(result["nonplural_key_counts"]["present"], 1)

    def test_tree_conflict_not_double_counted_as_missing_extra(self):
        result = audit({"menu": {"a": "A", "b": "B"}}, {"menu": "flat"}).output
        self.assertEqual(result["nonplural_key_counts"]["tree_conflict"], 2)
        self.assertEqual(result["nonplural_key_counts"]["missing"], 0)
        self.assertEqual(result["nonplural_key_counts"]["extra"], 0)
        self.assertEqual(len(result["tree_type_conflicts"]), 1)
        self.assertEqual(result["tree_type_conflicts"][0]["source_type"], "object")

    def test_reverse_tree_conflict(self):
        result = audit({"a": "leaf"}, {"a": {"b": "nested", "c": "nested"}}).output
        self.assertEqual(result["nonplural_key_counts"]["tree_conflict"], 1)
        self.assertEqual(result["nonplural_key_counts"]["extra"], 0)

    def test_named_contract_counts_multiplicity_and_reorder(self):
        result = audit({"a": "{name} {name} {city}", "b": "{first} {second}"},
                       {"a": "{name} {city}", "b": "{second} {first}"}).output
        self.assertEqual(result["placeholder_contract_counts"], {"mismatch": 1, "matched": 1})
        mismatch = result["findings"][0]["placeholder_contract"]
        self.assertEqual(mismatch["missing_occurrences"], 1)
        self.assertNotIn("name", json.dumps(mismatch))

    def test_printf_positions_and_type_reorder(self):
        result = audit({"a": "%s %d", "b": "%s %d", "c": "%% %1$s"},
                       {"a": "%2$d %1$s", "b": "%d %s", "c": "%1$s %%"}, style="printf").output
        self.assertEqual(result["placeholder_contract_counts"], {"matched": 2, "mismatch": 1})

    def test_unsupported_icu_i18next_and_ambiguous_escapes_inconclusive(self):
        for text in ("{n, plural, one {one} other {many}}", "{{name}}", "\\{name}",
                     "'{name}'", "${name}", "{name:format}", "%(name)s", "%02d", "%1$s %d",
                     "%2$s", "%1$s %1$d", "{x} %s", "{", "100%"):
            with self.subTest(text=text):
                result = audit({"a": text}, {"a": text}).output
                self.assertEqual(result["placeholder_contract_counts"], {"inconclusive": 1})

    def test_explicit_grammar_not_other_family(self):
        self.assertEqual(audit({"a": "%s"}, {"a": "%s"}, style="named").output["placeholder_contract_counts"],
                         {"inconclusive": 1})
        self.assertEqual(audit({"a": "{name}"}, {"a": "{name}"}, style="printf").output["placeholder_contract_counts"],
                         {"inconclusive": 1})

    def test_blank_source_or_target_not_placeholder_success(self):
        result = audit({"a": "", "b": "{name}", "c": "{name}"}, {"a": "value", "b": ""}).output
        self.assertEqual(result["placeholder_contract_counts"], {"not_compared_missing_or_empty": 3})

    def test_source_target_plural_categories_explicit_separate(self):
        source = {"cart": {"items": {"one": "{n} item", "other": "{n} items"}}}
        target = {"cart": {"items": {"one": "{n} objet", "many": "", "other": "{count} objets", "unexpected": "x"}}}
        result = audit(source, target, plurals=plural()).output
        self.assertEqual(result["nonplural_key_counts"], {"present": 0, "missing": 0, "empty": 0,
                                                          "tree_conflict": 0, "extra": 0})
        row = result["plural_messages"][0]
        self.assertEqual(row["target"]["empty_categories"], ["many"])
        self.assertEqual(row["target"]["unexpected_category_count"], 1)
        self.assertEqual(result["source_plural_counts"], {"present": 2})
        self.assertEqual(result["target_plural_counts"], {"present": 2, "empty": 1})
        contracts = {c["category"]: c["placeholder_contract"]["status"] for c in row["category_contracts"]}
        self.assertEqual(contracts["other"], "mismatch")
        self.assertEqual(contracts["many"], "not_compared_no_shared_nonempty_category_reference")

    def test_language_specific_plural_leaf_without_source_reference_not_failed(self):
        source = {"cart": {"items": {"one": "one", "other": "other"}}}
        target = {"cart": {"items": {"one": "un", "many": "{n} nombreux", "other": "autres"}}}
        row = audit(source, target, plurals=plural()).output["plural_messages"][0]
        many = next(c for c in row["category_contracts"] if c["category"] == "many")
        self.assertEqual(many["placeholder_contract"]["status"], "not_compared_no_shared_nonempty_category_reference")

    def test_missing_plural_and_ancestor_shape_conflict(self):
        source = {"cart": {"items": {"one": "one", "other": "other"}}}
        result = audit(source, {"cart": "flat"}, plurals=plural()).output
        self.assertEqual(result["target_plural_counts"], {"shape_conflict": 3})
        self.assertEqual(result["plural_messages"][0]["target"]["parent_status"], "shape_conflict")
        result = audit(source, {}, plurals=plural()).output
        self.assertEqual(result["target_plural_counts"], {"missing": 3})

    def test_icu_number_sign_in_configured_plural_not_parsed(self):
        source = {"cart": {"items": {"one": "# item", "other": "items"}}}
        target = {"cart": {"items": {"one": "# objet", "many": "many", "other": "objets"}}}
        result = audit(source, target, plurals=plural()).output
        one = result["plural_messages"][0]["category_contracts"][0]
        self.assertEqual(one["placeholder_contract"]["status"], "inconclusive")

    def test_plural_spec_invalid_categories_overlap_and_missing_expectations(self):
        for messages, expected in (([["x"], ["x", "y"]], {"en": ["one"]}),
                                   ([["x"]], {"en": ["one", "one"]}),
                                   ([["x"]], {"en": ["wrong"]})):
            with self.subTest(messages=messages), self.assertRaises(i18n.LocaleInputError):
                plural(messages, expected)
        spec = plural(expected={"en": ["one", "other"]})
        with self.assertRaisesRegex(i18n.LocaleInputError, "expectations"):
            audit({}, {}, plurals=spec)

    def test_fallback_exact_reference_equality_approved_and_unapproved(self):
        ref = locale({"a": "PRIVATE_FALLBACK", "b": "same", "c": "source", "d": "x"})
        approvals = i18n.parse_approvals(json.dumps({"schema_version": 1, "approved_fallbacks": {"fr": [["b"]]}}))
        result = audit({"a": "source", "b": "same", "c": "source", "d": "x"},
                       {"a": "PRIVATE_FALLBACK", "b": "same", "c": "translated"},
                       fallback=i18n.Fallback(ref, approvals)).output
        review = result["fallback_reference"]
        self.assertEqual(review["approved_reference_equal_count"], 1)
        self.assertEqual(review["unapproved_reference_equal_count"], 1)
        self.assertEqual(review["compared_nonempty_reference_texts"], 3)
        self.assertNotIn("PRIVATE_FALLBACK", json.dumps(result))

    def test_fallback_must_have_explicit_approval_for_target(self):
        with self.assertRaisesRegex(i18n.LocaleInputError, "approval file"):
            audit({"a": "x"}, {"a": "x"}, fallback=i18n.Fallback(locale({"a": "x"}), {}))

    def test_before_after_shared_keys_and_scope_new_key_regression_separate(self):
        before_source = locale({"a": "A", "b": "B", "removed": "old"})
        after_source = locale({"a": "A changed", "b": "B", "new": "N"})
        before = {"fr": locale({"a": "translated", "b": "", "removed": "translated"}),
                  "de": locale({"a": "translated"})}
        after = {"fr": locale({"b": "translated"}), "es": locale({"a": "translated"})}
        result = i18n.compare_locales(before_source, after_source, before, after, "en", "ui")
        row = result["locale_comparisons"][0]
        self.assertEqual(row["nonplural_completeness_changes"]["state_transitions"],
                         {"empty_to_present": 1, "present_to_missing": 1})
        self.assertEqual(row["nonplural_completeness_changes"]["new_source_scope_missing"], 1)
        self.assertEqual(row["nonplural_completeness_changes"]["removed_source_scope_keys"], 1)
        self.assertEqual(result["source_scope_nonplural_counts"], {"before": 3, "after": 3, "added": 1, "removed": 1})
        self.assertEqual(result["candidate_only_locale_labels"], ["es"])
        self.assertEqual(result["base_only_locale_labels"], ["de"])
        self.assertEqual(len(result["locale_comparisons"]), 1)

    def test_before_after_placeholder_regression_no_guess_for_prior_inconclusive(self):
        before_source = locale({"a": "{name}", "b": "{{unknown}}", "c": "{x}"})
        after_source = locale({"a": "{name}", "b": "{ok}", "c": "{x}"})
        before = {"fr": locale({"a": "{name}", "b": "{{unknown}}", "c": "{x}"})}
        after = {"fr": locale({"a": "no token", "b": "no token", "c": "{{unknown}}"})}
        row = i18n.compare_locales(before_source, after_source, before, after, "en", "ui")["locale_comparisons"][0]
        self.assertEqual(row["new_placeholder_mismatches_after_previous_match"], 1)
        self.assertEqual(row["new_placeholder_inconclusive_after_previous_match"], 1)

    def test_before_after_plural_and_fallback_drift(self):
        source = locale({"a": "something", "cart": {"items": {"one": "one", "other": "other"}}})
        before = {"fr": locale({"a": "translated", "cart": {"items": {"one": "un", "other": "autres"}}})}
        after = {"fr": locale({"a": "fallback", "cart": {"items": {"one": "un", "many": "many", "other": "autres"}}})}
        approvals = {"fr": frozenset()}
        fallback = i18n.Fallback(locale({"a": "fallback"}), approvals)
        row = i18n.compare_locales(source, source, before, after, "en", "ui", plurals=plural(),
                                   before_fallback=fallback, after_fallback=fallback)["locale_comparisons"][0]
        self.assertEqual(row["plural_category_changes"]["state_transitions"], {"missing_to_present": 1})
        self.assertEqual(row["fallback_reference_equality_drift"]["newly_reference_equal_unapproved"], 1)

    def test_tree_type_changes_between_versions_even_if_both_aligned(self):
        before, after = locale({"a": "old"}), locale({"a": {"b": "new"}})
        result = i18n.compare_locales(before, after, {"fr": before}, {"fr": after}, "en", "ui")
        self.assertEqual(len(result["source_tree_type_changes"]), 1)
        self.assertEqual(len(result["locale_comparisons"][0]["target_tree_type_changes"]), 1)

    def test_shared_detail_budget_keeps_exact_counts_across_targets(self):
        source = locale({f"key{n}": "hello" for n in range(20)})
        empty = locale({})
        with patch.object(i18n, "MAX_REPORT_DETAILS", 5):
            result = i18n.check_locales(source, {"fr": empty, "de": empty}, "en", "ui")
        self.assertEqual([item["nonplural_key_counts"]["missing"] for item in result["audits"]], [20, 20])
        self.assertEqual(sum(len(item["findings"]) for item in result["audits"]), 5)
        self.assertEqual(sum(item["omitted_finding_rows"] for item in result["audits"]), 35)
        self.assertEqual(result["detail_budget"]["omitted_detail_rows"], 35)

    def test_detail_cap_does_not_truncate_before_after_transitions(self):
        source = locale({"a":"x","b":"y","c":"z"})
        before = {"fr": locale({"a":"a","b":"b","c":"c"})}
        after = {"fr": locale({})}
        with patch.object(i18n, "MAX_REPORT_DETAILS", 1):
            result = i18n.compare_locales(source, source, before, after, "en", "ui")
        row = result["locale_comparisons"][0]
        self.assertEqual(row["nonplural_completeness_changes"]["state_transitions"], {"present_to_missing": 3})
        self.assertEqual(row["after"]["omitted_finding_rows"], 2)

    def test_private_key_budget_and_plural_omissions(self):
        source = locale({"very-long-private-key": "hello"})
        with patch.object(i18n, "MAX_PRIVATE_KEY_CHARS", 4):
            result = i18n.check_locales(source, {"fr": locale({})}, "en", "ui", private=True)
        self.assertEqual(result["audits"][0]["omitted_finding_rows"], 1)
        self.assertEqual(result["detail_budget"]["retained_private_key_chars"], 0)
        self.assertNotIn("very-long-private-key", json.dumps(result))
        with patch.object(i18n, "MAX_REPORT_DETAILS", 1):
            result = i18n.check_locales(locale({}), {"fr": locale({})}, "en", "ui", plurals=plural())
        audit = result["audits"][0]
        self.assertEqual(audit["target_plural_counts"], {"missing": 3})
        self.assertEqual(audit["omitted_plural_message_rows"], 1)
        self.assertEqual(audit["omitted_plural_category_contract_rows"], 3)
        self.assertEqual(result["detail_budget"]["omitted_detail_rows"], 4)

    def test_comparison_work_counts_repeated_source(self):
        src = locale({f"k{n}":"x" for n in range(10)})
        with patch.object(i18n, "MAX_COMPARISON_NODES", 19), self.assertRaisesRegex(i18n.LocaleInputError, "split by locale"):
            i18n.check_locales(src, {"fr": locale({}), "de": locale({})}, "en", "ui")
        with patch.object(i18n, "MAX_COMPARISON_NODES", 19), self.assertRaisesRegex(i18n.LocaleInputError, "split by locale"):
            i18n.compare_locales(src, src, {"fr":locale({})}, {"fr":locale({})}, "en", "ui")

    def test_json_duplicate_invalid_types_and_bounds(self):
        for text in ('{"a":"x","a":"y"}', '{"a":{"b":"x","b":"y"}}', '{"a":null}', '{"a":[1]}',
                     '{"a":true}', '{"a":1.5}', '{"a":"\\uD800"}', '{"a":"\\u0000"}',
                     '{"nested":' + '{"x":'*40 + '"a"' + '}'*40 + '}'):
            with self.subTest(text=text), self.assertRaises(i18n.LocaleInputError):
                i18n.parse_locale(text)
        with patch.object(i18n, "MAX_BYTES", 5), self.assertRaises(i18n.LocaleInputError):
            locale({"a": "x"})
        with patch.object(i18n, "MAX_NODES", 2), self.assertRaises(i18n.LocaleInputError):
            locale({"a":"1","b":"2","c":"3"})

    def test_aggregate_plural_budget(self):
        spec = plural()
        with patch.object(i18n, "MAX_TOTAL_PLURAL_CATEGORY_CHECKS", 1), self.assertRaisesRegex(i18n.LocaleInputError, "aggregate"):
            i18n.check_locales(locale({}), {"fr": locale({})}, "en", "ui", plurals=spec)

    def test_normalized_duplicate_locale_labels_rejected(self):
        with self.assertRaisesRegex(i18n.LocaleInputError, "distinct"):
            i18n.check_locales(locale({}), {"fr": locale({}), "FR": locale({})}, "en", "ui")

    def test_cli_privacy_and_opt_in_key_array(self):
        src = {"PRIVATE_KEY": "PRIVATE_SOURCE {PRIVATE_PARAM}"}
        dst = {"PRIVATE_KEY": "PRIVATE_TARGET"}
        result = self.command(src, dst, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn(b"PRIVATE_", result.stdout + result.stderr)
        optin = self.command(src, dst, "--json", "--show-private-keys")
        self.assertIn(b"PRIVATE_KEY", optin.stdout)
        self.assertNotIn(b"PRIVATE_SOURCE", optin.stdout)
        self.assertNotIn(b"PRIVATE_PARAM", optin.stdout)
        self.assertNotIn(b"PRIVATE_TARGET", optin.stdout)

    def test_cli_multi_target_and_changed_scope(self):
        self.source.write_text('{"a":"x"}')
        self.target.write_text('{"a":"y"}')
        other = self.directory / "other.json"
        other.write_text('{}')
        args = [sys.executable, "-m", "coverwhy_i18n_changes", "check", str(self.source),
                "--source-label", "en", "--scope", "ui", "--target", "fr", str(self.target),
                "--target", "de", str(other), "--json"]
        result = subprocess.run(args, check=False, capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(json.loads(result.stdout)["audits"]), 2)

    def test_cli_malformed_private_error_and_arguments(self):
        self.source.write_text('{"PRIVATE_KEY":"x","PRIVATE_KEY":"y"}')
        self.target.write_text('{}')
        args = [sys.executable, "-m", "coverwhy_i18n_changes", "check", str(self.source),
                "--source-label", "en", "--scope", "ui", "--target", "fr", str(self.target), "--json"]
        result = subprocess.run(args, check=False, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["status"], "inconclusive")
        self.assertNotIn(b"PRIVATE_KEY", result.stdout + result.stderr)
        result = subprocess.run([sys.executable, "-m", "coverwhy_i18n_changes", "PRIVATE_ARG"], check=False, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"PRIVATE_ARG", result.stdout + result.stderr)

    def test_real_closed_pipe(self):
        self.source.write_text('{"a":"x"}')
        self.target.write_text('{"a":"y"}')
        args = [sys.executable, "-m", "coverwhy_i18n_changes", "check", str(self.source),
                "--source-label", "en", "--scope", "ui", "--target", "fr", str(self.target), "--json"]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertNotIn(b"Traceback", err)

    def test_ordinary_output_error_not_success(self):
        broken = Mock(spec=io.TextIOBase)
        broken.fileno.return_value = 1
        broken.isatty.return_value = False
        broken.encoding = "utf-8"
        broken.write.side_effect = OSError(errno.ENOSPC, "PRIVATE_OUTPUT")
        sink = Mock(spec=io.TextIOBase)
        sink.fileno.return_value = 9
        with patch.object(i18n.sys, "stdout", broken), patch.object(i18n.sys, "stderr", io.StringIO()) as errors, \
                patch.object(i18n, "open", return_value=sink, create=True), patch.object(i18n.os, "dup2"), \
                patch.object(i18n, "_stdout_is_pipe", return_value=False):
            code = i18n._emit("report", 0)
            self.assertEqual(code, 2)
            self.assertIn("Cannot write report output", errors.getvalue())
            self.assertNotIn("PRIVATE_OUTPUT", errors.getvalue())

    def test_regular_local_files_and_no_traversal(self):
        self.source.write_text('{"a":"x"}')
        try:
            self.target.symlink_to(self.source)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(i18n.LocaleInputError, "regular"):
            i18n.read_locale(str(self.target))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no native FIFOs")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.source)
        with patch.object(i18n.os, "open", side_effect=AssertionError("must not open FIFO")):
            with self.assertRaisesRegex(i18n.LocaleInputError, "regular"):
                i18n.read_locale(str(self.source))


if __name__ == "__main__":
    unittest.main()
