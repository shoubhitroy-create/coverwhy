"""Synthetic contracts and example inventories; no real environment access."""
from __future__ import annotations

import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import coverwhy_config_contract as cw

ROOT = Path(__file__).parent
EXAMPLE = ROOT / "examples" / "config-contract"
CANARY = "PRIVATE_CANARY_41762"


def contract(*keys: dict, scope: str = "demo") -> cw.Contract:
    return cw.parse_contract(json.dumps({"schema": "coverwhy-config-contract-v1",
                                         "scope": scope, "keys": keys}))


def item(name: str = "PORT", **kw: object) -> dict:
    return {"key": name, "required": True, **kw}


def check(c: cw.Contract, text: str, selected: set[str] | None = None) -> dict:
    return cw.check_template(c, cw.parse_template(text, c), selected=selected)


def inventory(c: cw.Contract, *keys: dict, scope: str = "demo") -> cw.Inventory:
    return cw.parse_inventory(json.dumps({"schema": "coverwhy-config-inventory-v1",
                                          "scope": scope, "keys": keys}), c)


def review(*entries: dict, scope: str = "demo") -> cw.ReviewExceptions:
    return cw.parse_exceptions(json.dumps({"schema": "coverwhy-config-review-exceptions-v1",
                                            "scope": scope, "exceptions": entries}))


class ContractParsingTests(unittest.TestCase):
    def test_sensitive_by_default(self) -> None:
        c = contract(item())
        self.assertTrue(c.keys["PORT"].sensitive)
        self.assertEqual(c.keys["PORT"].kind, "string")

    def test_explicit_non_sensitive_required(self) -> None:
        for spec in (item(default="123"), item(allowed_values=["a"]),
                     item(sensitive=True, default="123"), item(sensitive="false")):
            with self.subTest(spec=spec), self.assertRaises(cw.ContractError):
                contract(spec)

    def test_invalid_literal_constraints(self) -> None:
        for spec in (item(sensitive=False, default="x", type="integer"),
                     item(sensitive=False, default="1", allowed_values=["2"]),
                     item(sensitive=False, default="", nonempty=True),
                     item(sensitive=False, allowed_values=["1", "1"]),
                     item(sensitive=False, allowed_values=[]),
                     item(sensitive=False, allowed_values=["yes"], type="boolean")):
            with self.subTest(spec=spec), self.assertRaises(cw.ContractError):
                contract(spec)

    def test_replacement_must_be_declared(self) -> None:
        for specs in ((item(deprecated=True, replacement="MISSING"),),
                      (item(replacement="NEW"), item("NEW")),
                      (item(deprecated=True, replacement="PORT"),)):
            with self.assertRaises(cw.ContractError):
                contract(*specs)

    def test_replacement_cycles(self) -> None:
        with self.assertRaises(cw.ContractError):
            contract(item("A", deprecated=True, replacement="B"),
                     item("B", deprecated=True, replacement="A"))

    def test_duplicate_canonical_or_alias(self) -> None:
        for specs in ((item(), item()), (item(aliases=["PORT"]),),
                      (item(aliases=["OTHER"]), item("OTHER")),
                      (item(aliases=["SAME"]), item("OTHER", aliases=["SAME"])),
                      (item(aliases=["A", "A"]),)):
            with self.assertRaises(cw.ContractError):
                contract(*specs)

    def test_unknown_fields_and_invalid_key(self) -> None:
        for spec in (item(future=True), item("A.B"), item(required=1), item(type="float"),
                     item(sensitive=False, default=8), item(sensitive=False, default=None)):
            with self.subTest(spec=spec), self.assertRaises(cw.ContractError):
                contract(spec)

    def test_json_duplicate_keys_and_bounds(self) -> None:
        for text in ('{"schema":"x","schema":"x"}', "["*31+"]"*31,
                     '{"schema":'+"9"*100+'}', '{"schema":NaN}', '[]'):
            with self.assertRaises(cw.ContractError):
                cw.parse_contract(text)
        with patch.object(cw, "MAX_NODES", 3), self.assertRaises(cw.ContractError):
            contract(item())


class TemplateChecks(unittest.TestCase):
    def test_missing_required_vs_optional(self) -> None:
        c = contract(item(), item("OPT", required=False))
        result = check(c, "")
        self.assertEqual(result["counts"], {"optional_missing": 1, "required_missing": 1})

    def test_unknown_template_key(self) -> None:
        c = contract(item())
        result = check(c, "PORT=8000\nUNEXPECTED=abc\n")
        self.assertEqual(result["counts"]["undeclared_template_key"], 1)

    def test_deprecated_replacement_presence(self) -> None:
        c = contract(item("OLD", deprecated=True, replacement="NEW"), item("NEW", aliases=["NEXT"]))
        result = check(c, "OLD=x\nNEXT=y\n", {"OLD"})
        row = result["rows"][0]
        self.assertTrue(row["deprecated_present"])
        self.assertTrue(row["replacement_present"])
        self.assertFalse(check(c, "OLD=x\n", {"OLD"})["rows"][0]["replacement_present"])

    def test_alias_collision_no_precedence_guess(self) -> None:
        c = contract(item(aliases=["HTTP_PORT", "LISTEN"], sensitive=False, default="8000"))
        for text in ("PORT=8000\nHTTP_PORT=9000", "HTTP_PORT=8000\nLISTEN=9000"):
            row = check(c, text)["rows"][0]
            self.assertEqual(row["presence"], "alias_collision")
            self.assertEqual(row["checks"], {"literal_evidence": "unknown_alias_collision"})

    def test_required_alias_only_explicit(self) -> None:
        c = contract(item(aliases=["HTTP_PORT"], sensitive=False, default="8000"))
        result = check(c, "HTTP_PORT=8000")
        self.assertEqual(result["counts"]["required_alias_only"], 1)
        self.assertEqual(result["rows"][0]["presence"], "alias_only")
        self.assertEqual(result["rows"][0]["checks"]["default"], "matches")

    def test_default_override(self) -> None:
        c = contract(item(sensitive=False, default="8000", type="integer"))
        row = check(c, "PORT=8080")["rows"][0]
        self.assertEqual(row["checks"]["default"], "differs")
        self.assertEqual(row["checks"]["type"], "matches")
        self.assertNotIn("8080", json.dumps(row))
        self.assertNotIn("8000", json.dumps(row))

    def test_synthetic_stale_default_pin_and_separate_findings(self) -> None:
        # Minimized example of the reported stale example/default mismatch:
        # this is an explicit synthetic contract, not a claim about live code.
        c = contract(item("ENGINE_DIARIZER_BACKEND", sensitive=False, default="native",
                          allowed_values=["native", "pyannote"]),
                     item("OIDC_REQUIRED"),
                     item("OLD_SHIM", required=False, deprecated=True,
                          replacement="ENGINE_DIARIZER_BACKEND"))
        result = check(c, "ENGINE_DIARIZER_BACKEND=pyannote\nOLD_SHIM=legacy\nUNDECLARED_DEAD_KEY=x")
        counts = result["counts"]
        self.assertEqual(counts["default_differs"], 1)
        self.assertEqual(counts["allowed_values_matches"], 1)
        self.assertEqual(counts["required_missing"], 1)
        self.assertEqual(counts["undeclared_template_key"], 1)
        self.assertEqual(counts["deprecated_present"], 1)
        self.assertEqual(counts["replacement_present"], 1)
        rendered = json.dumps(result)
        for value in ("ENGINE_DIARIZER_BACKEND", "pyannote", "native", "OIDC_REQUIRED",
                      "OLD_SHIM", "UNDECLARED_DEAD_KEY", "legacy"):
            self.assertNotIn(value, rendered)

    def test_default_equality_exact_lexical(self) -> None:
        c = contract(item(sensitive=False, default="1.0", type="decimal"))
        self.assertEqual(check(c, "PORT=1.00")["counts"]["default_differs"], 1)
        self.assertEqual(check(c, "PORT=1.00")["counts"]["type_matches"], 1)

    def test_missing_default_distinct(self) -> None:
        c = contract(item(sensitive=False))
        self.assertEqual(check(c, "PORT=8080")["rows"][0]["checks"]["default"], "not_declared")

    def test_type_validation(self) -> None:
        for kind, value in (("integer", "01"), ("integer", "1.0"), ("decimal", "1e3"), ("boolean", "True")):
            result = check(contract(item(sensitive=False, type=kind)), "PORT="+value)
            self.assertEqual(result["counts"]["type_violates"], 1)
        for kind, value in (("integer", "-5"), ("decimal", "-1.25"), ("boolean", "true")):
            result = check(contract(item(sensitive=False, type=kind)), "PORT="+value)
            self.assertEqual(result["counts"]["type_matches"], 1)

    def test_allowed_value_and_nonempty_constraints(self) -> None:
        c = contract(item(sensitive=False, nonempty=True, allowed_values=["prod", "dev"]))
        self.assertEqual(check(c, "PORT=staging")["counts"]["allowed_values_violates"], 1)
        self.assertEqual(check(c, "PORT=''")["counts"]["nonempty_violates"], 1)
        self.assertEqual(check(c, "PORT=prod")["counts"]["nonempty_matches"], 1)

    def test_sensitive_not_retained_or_compared(self) -> None:
        c = contract(item(type="integer", nonempty=True))
        inv = cw.parse_template("PORT="+CANARY, c)
        self.assertEqual(inv.entries["PORT"].literal_state, "withheld")
        self.assertIsNone(inv.entries["PORT"].value)
        row = cw.check_template(c, inv)["rows"][0]
        self.assertEqual(row["checks"]["type"], "unknown")
        self.assertEqual(row["checks"]["nonempty"], "unknown")
        self.assertEqual(row["checks"]["default"], "unknown")

    def test_unknown_value_not_retained(self) -> None:
        c = contract(item())
        inv = cw.parse_template("UNEXPECTED="+CANARY, c)
        self.assertIsNone(inv.entries["UNEXPECTED"].value)

    def test_interpolation_unknown(self) -> None:
        c = contract(item(sensitive=False, default="8000"))
        for text in ("PORT=${OTHER}", "PORT=$OTHER", 'PORT="http://${HOST}/a"'):
            row = check(c, text)["rows"][0]
            self.assertEqual(row["checks"]["default"], "unknown")

    def test_hash_ambiguous_not_empty(self) -> None:
        c = contract(item(sensitive=False, nonempty=True))
        self.assertEqual(check(c, "PORT=#comment")["counts"]["nonempty_unknown"], 1)
        self.assertEqual(check(c, "PORT=")["counts"]["nonempty_violates"], 1)

    def test_quoted_literal_and_comment_syntax(self) -> None:
        c = contract(item(sensitive=False, default="a # b"))
        self.assertEqual(check(c, 'export PORT = "a # b" # comment\r\n')["counts"]["default_matches"], 1)
        c = contract(item(sensitive=False, default="prod"))
        self.assertEqual(check(c, "PORT=prod # comment")["counts"]["default_matches"], 1)

    def test_shell_style_and_duplicate_refused(self) -> None:
        c = contract(item(sensitive=False))
        for text in ("PORT=1\nPORT=2\n", "PORT=$(echo x)", "PORT=`echo x`",
                     "PORT=abc\\\nOTHER=1", 'PORT="unterminated\nOTHER=1',
                     "PORT=1;evil", "PORT", "PORT=1\x00", "PORT=${UNFINISHED"):
            with self.subTest(text=text), self.assertRaises(cw.ContractError):
                cw.parse_template(text, c)

    def test_inventory_scope_mismatch(self) -> None:
        c = contract(item())
        inv = inventory(c, {"key": "PORT"}, scope="other")
        self.assertEqual(cw.check_template(c, inv)["status"], "scope_mismatch")
        self.assertFalse(cw.check_template(c, inv)["rows"])

    def test_inventory_literal_and_key_only(self) -> None:
        c = contract(item(sensitive=False, default="8000"), item("SECRET"))
        inv = inventory(c, {"key": "PORT", "literal": True, "value": "8000"}, {"key": "SECRET"})
        self.assertEqual(cw.check_template(c, inv)["counts"]["default_matches"], 1)
        inv = inventory(c, {"key": "PORT"})
        self.assertEqual(cw.check_template(c, inv, selected={"PORT"})["counts"]["default_unknown"], 1)

    def test_inventory_bad_literal_presence(self) -> None:
        c = contract(item(sensitive=False))
        for entry in ({"key": "PORT", "value": "1"}, {"key": "PORT", "literal": True},
                      {"key": "PORT", "literal": True, "value": 1}):
            with self.assertRaises(cw.ContractError):
                inventory(c, entry)
        with self.assertRaises(cw.ContractError):
            inventory(c, {"key": "PORT"}, {"key": "PORT"})

    def test_inventory_sensitive_values_discarded(self) -> None:
        c = contract(item())
        inv = inventory(c, {"key": "PORT", "literal": True, "value": CANARY})
        self.assertEqual(inv.entries["PORT"], cw.Observed("withheld"))

    def test_selected_exact_alias(self) -> None:
        c = contract(item(aliases=["HTTP_PORT"]), item("OTHER"))
        result = check(c, "PORT=1\nOTHER=2", {"HTTP_PORT", "UNKNOWN"})
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["selected_keys_not_observed"], 1)

    def test_bounded_rows_and_summary(self) -> None:
        c = contract(*(item(f"KEY_{i}") for i in range(300)))
        r = check(c, "")
        self.assertEqual(r["counts"]["required_missing"], 300)
        self.assertEqual(len(r["rows"]), 250)
        self.assertEqual(r["omitted"], 50)

    def test_template_limits(self) -> None:
        c = contract(item())
        with patch.object(cw, "MAX_LINE", 5), self.assertRaises(cw.ContractError):
            cw.parse_template("PORT=123", c)
        with patch.object(cw, "MAX_LINES", 1), self.assertRaises(cw.ContractError):
            cw.parse_template("PORT=1\n", c)


class EvolutionTests(unittest.TestCase):
    def test_new_required_and_removed(self) -> None:
        a = contract(item("A"), item("B", required=False))
        b = contract(item("B"), item("C"))
        r = cw.compare_contracts(a, b)
        self.assertEqual(r["counts"], {"key_added_required": 1, "key_removed": 1, "required_enabled": 1})

    def test_scope_mismatch_no_changes(self) -> None:
        a, b = contract(item(), scope="A"), contract(item("NEW"), scope="B")
        r = cw.compare_contracts(a, b)
        self.assertEqual(r["status"], "scope_mismatch")
        self.assertEqual(r["rows"], [])

    def test_default_changed_and_allowed_exact_set(self) -> None:
        a = contract(item(sensitive=False, default="1", allowed_values=["1","2"]))
        b = contract(item(sensitive=False, default="2", allowed_values=["2","1"]))
        r = cw.compare_contracts(a, b)
        self.assertEqual(r["counts"], {"default_changed": 1})

    def test_default_add_remove(self) -> None:
        a = contract(item(sensitive=False))
        b = contract(item(sensitive=False, default=""))
        self.assertEqual(cw.compare_contracts(a, b)["counts"], {"default_added": 1})
        self.assertEqual(cw.compare_contracts(b, a)["counts"], {"default_removed": 1})

    def test_sensitivity_change_unknown(self) -> None:
        a = contract(item(sensitive=False, default="1", allowed_values=["1","2"]))
        b = contract(item())
        r = cw.compare_contracts(a, b)["counts"]
        self.assertEqual(r, {"allowed_values_comparison_unknown": 1,
                             "default_comparison_unknown": 1, "sensitivity_changed": 1})

    def test_deprecated_replacement_alias_and_constraint_changes(self) -> None:
        a = contract(item(sensitive=False, aliases=["OLD"], type="integer"), item("NEXT"))
        b = contract(item(sensitive=False, deprecated=True, replacement="NEXT", nonempty=True,
                          allowed_values=["prod"]), item("NEXT"))
        r = cw.compare_contracts(a, b)["counts"]
        for field in ("aliases_changed", "deprecated_enabled", "replacement_changed", "type_changed",
                      "allowed_values_changed", "nonempty_enabled"):
            self.assertEqual(r[field], 1)

    def test_alias_ownership_change_not_auto_rename(self) -> None:
        a = contract(item("A", aliases=["ALIAS"]))
        b = contract(item("B", aliases=["ALIAS"]))
        self.assertEqual(cw.compare_contracts(a, b)["counts"], {"key_added_required": 1, "key_removed": 1})

    def test_exception_annotation_not_suppression(self) -> None:
        a = contract(item(sensitive=False, default="1"))
        b = contract(item(sensitive=False, default="2"))
        exc = review({"key": "PORT", "change": "default_changed", "reason": CANARY},
                     {"key": "PORT", "change": "key_removed", "reason": "unmatched"})
        r = cw.compare_contracts(a, b, exceptions=exc)
        self.assertEqual(r["counts"], {"default_changed": 1})
        self.assertEqual(r["matched_exceptions"], 1)
        self.assertEqual(r["unmatched_exceptions"], 1)
        self.assertTrue(r["rows"][0]["changes"][0]["review_exception_present"])
        self.assertNotIn(CANARY, json.dumps(r))

    def test_exception_scope_and_invalid_reason(self) -> None:
        a = contract(item()); b = contract(item("NEW"))
        self.assertEqual(cw.compare_contracts(a, b, exceptions=review(scope="other"))["status"],
                         "exception_scope_mismatch")
        for e in ({"key":"PORT","change":"key_removed","reason":""},
                  {"key":"PORT","change":"unknown","reason":"reason"},
                  {"key":"PORT","change":"key_removed"}):
            with self.assertRaises(cw.ContractError):
                review(e)

    def test_selection_canonical_not_alias(self) -> None:
        a = contract(item("A", aliases=["ALIAS"]))
        b = contract(item("B", aliases=["ALIAS"]))
        r = cw.compare_contracts(a, b, selected={"ALIAS"})
        self.assertEqual(r["selected_keys_not_observed"], 1)
        self.assertEqual(r["rows"], [])


class CliTests(unittest.TestCase):
    def invoke(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "coverwhy_config_contract", *args],
                              cwd=ROOT, env=env, text=True, capture_output=True, timeout=10)

    def test_standalone_examples(self) -> None:
        before = str(EXAMPLE / "contract-before.json")
        cases = [
            ["check", before, str(EXAMPLE / "template.env.example")],
            ["check", before, str(EXAMPLE / "inventory.json"), "--format", "inventory"],
            ["evolve", before, str(EXAMPLE / "contract-after.json"), "--exceptions",
             str(EXAMPLE / "review-exceptions.json")],
        ]
        for case in cases:
            for flags in ([], ["--json"]):
                p = self.invoke(*case, *flags)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertNotIn("DB_PASSWORD", p.stdout)
                if flags:
                    self.assertTrue(json.loads(p.stdout)["advisory_only"])
                else:
                    self.assertIn("advisory only", p.stdout)

    def test_no_environment_read_or_shell_execution(self) -> None:
        before = str(EXAMPLE / "contract-before.json")
        env_example = str(EXAMPLE / "template.env.example")
        a = self.invoke("check", before, env_example, "--json")
        b = self.invoke("check", before, env_example, "--json", env={**os.environ, "PORT": "77777", "MODE": "prod"})
        self.assertEqual(a.stdout, b.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"example"
            sentinel = Path(tmp)/"should-not-exist"
            path.write_text(f"PORT=$(touch {sentinel})", encoding="utf-8")
            fail = self.invoke("check", before, str(path))
            self.assertEqual(fail.returncode, 2)
            self.assertFalse(sentinel.exists())

    def test_private_key_value_scope_and_path_not_emitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (CANARY + "-contract")
            template = Path(tmp) / (CANARY + "-template")
            d = {"schema": "coverwhy-config-contract-v1", "scope": CANARY,
                 "keys": [item(CANARY, sensitive=False, default=CANARY+"1")]}
            path.write_text(json.dumps(d), encoding="utf-8")
            template.write_text(f"{CANARY}={CANARY}2\n", encoding="utf-8")
            for flags in ([], ["--json"]):
                p = self.invoke("check", str(path), str(template), *flags)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertNotIn(CANARY, p.stdout+p.stderr)
            p = self.invoke("check", str(path), str(template), CANARY)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stderr)
            template.write_text("BAD "+CANARY, encoding="utf-8")
            p = self.invoke("check", str(path), str(template))
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stderr)
            self.assertNotIn("Traceback", p.stderr)

    def test_nonregular_and_url_refused(self) -> None:
        before = str(EXAMPLE / "contract-before.json")
        for path in (str(EXAMPLE), "https://example.invalid/" + CANARY):
            p = self.invoke("check", before, path)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stderr)

    def test_closed_pipe_no_shutdown_traceback(self) -> None:
        cmd = [sys.executable, "-m", "coverwhy_config_contract", "check",
               str(EXAMPLE/"contract-before.json"), str(EXAMPLE/"template.env.example"), "--json"]
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(err, b"")

    def test_normal_output_error(self) -> None:
        broken = Mock(spec=io.TextIOBase)
        broken.fileno.return_value = 1
        broken.isatty.return_value = False
        broken.encoding = "utf-8"
        broken.write.side_effect = OSError(errno.ENOSPC, CANARY)
        with patch.object(cw.sys, "stdout", broken), patch.object(cw.sys, "stderr", io.StringIO()) as errors, \
                patch.object(cw, "_stdout_is_pipe", return_value=False), patch.object(cw, "_discard_failed_stdout"):
            result = cw.main(["check", str(EXAMPLE/"contract-before.json"), str(EXAMPLE/"template.env.example")])
            self.assertEqual(result, 2)
            self.assertNotIn(CANARY, errors.getvalue())


if __name__ == "__main__":
    unittest.main()
