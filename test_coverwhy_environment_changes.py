"""Native runtime capture and synthetic cross-platform, private evidence tests."""
import copy
import errno
import io
import json
import locale
import os
from pathlib import Path
import platform
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_environment_changes as env

ROOT = Path(__file__).resolve().parent
PRIVATE = "WORKSTATION_ACCOUNT_PRIVATE_6427"
OPAQUE = "1.2.3+hiddenbuildlabel"


def declared(**maps):
    return {"schema": env.DECLARED, **maps}


def synthetic(**changes):
    # Explicit synthetic cross-platform fixture, not a claimed native capture.
    runtime = {"os_family": "linux", "interpreter_architecture": "x86_64", "pointer_bits": 64,
               "byte_order": "little", "path_style": "posix", "python_implementation": "cpython",
               "python_version": "3.12.1", "filesystem_encoding": "utf-8", "filesystem_errors": "surrogateescape",
               "preferred_encoding": "utf-8", "stdout_encoding": "utf-8", "locale_ctype": "C.UTF-8",
               "locale_numeric": "C", "locale_time": "C",
               "flags": {**{name: False for name in env._BOOL_FLAGS}, "optimize": 0}}
    runtime.update(changes)
    return {"schema": env.SCHEMA, "runtime": runtime,
            "declared": declared(tools={"node": "20.1.0"}, artifacts={"build-package": "a" * 64},
                                 locks={"project-lock": "b" * 64}, configs={"test-profile": "linux-unit"})}


def req(*items):
    return {"schema": env.REQUIREMENTS, "requirements": list(items)}


class EnvironmentChangesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cw-env-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def write(self, name, value):
        path = self.root / name
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        return path

    def cli(self, *args, expected=0, extra_env=None):
        p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_environment_changes", *map(str, args)],
                           cwd=ROOT, capture_output=True, text=True, timeout=15, env=extra_env)
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        self.assertNotIn(PRIVATE, p.stdout + p.stderr)
        self.assertEqual(p.stderr, "")
        return json.loads(p.stdout)

    def test_native_actual_snapshot_runtime_allowlist(self):
        result = self.cli("snapshot", extra_env={**os.environ, "SAMPLE_API_TOKEN": PRIVATE, "HOME": PRIVATE,
                                                  "USERNAME": PRIVATE, "COMPUTERNAME": PRIVATE})
        self.assertEqual(result["schema"], env.SCHEMA)
        runtime = result["runtime"]
        self.assertEqual(set(runtime), set(env._RUNTIME_FIELDS))
        self.assertEqual(runtime["python_version"], env._runtime_version())
        self.assertEqual(runtime["pointer_bits"], struct.calcsize("P") * 8)
        self.assertEqual(runtime["path_style"], "windows" if os.name == "nt" else "posix")
        self.assertEqual(runtime["os_family"], env._os_family(sys.platform))
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(result["declared"], env._validate_declared(declared()))

    def test_no_host_or_environment_queries_and_no_locale_set(self):
        # Raising mocks prove capture doesn't call these Python discovery APIs.
        # Locale query is allowed, but changing the locale or reading defaults
        # would be an environment side effect. Observe its actual call shape.
        ambient = Mock(side_effect=AssertionError("ambient lookup"))
        class ForbiddenEnvironment:
            def __iter__(self):
                raise AssertionError("environment enumeration")
            def __getitem__(self, _key):
                raise AssertionError("environment lookup")
            def get(self, *_args):
                raise AssertionError("environment lookup")
        query = locale.setlocale
        def query_only(category, *args):
            self.assertFalse(args, "capture changed locale")
            return query(category)
        with (patch.object(os, "environ", ForbiddenEnvironment()), patch.object(os, "getenv", ambient),
              patch.object(os, "uname", ambient, create=True), patch.object(os, "getlogin", ambient, create=True),
              patch.object(Path, "home", ambient), patch.object(platform, "uname", ambient),
              patch.object(platform, "machine", ambient), patch.object(socket, "gethostname", ambient),
              patch.object(subprocess, "run", ambient), patch.object(locale, "setlocale", side_effect=query_only)):
            result = env.snapshot()
        self.assertEqual(result["runtime"]["python_version"], env._runtime_version())
        ambient.assert_not_called()

    def test_synthetic_windows_and_unknown_build_tags(self):
        self.assertEqual(env._build_architecture("win-amd64"), "x86_64")
        self.assertEqual(env._build_architecture("win-arm64"), "arm64")
        self.assertEqual(env._build_architecture("aarch64-linux-gnu"), "arm64")
        self.assertIsNone(env._build_architecture("darwin"))
        self.assertIsNone(env._build_architecture(PRIVATE))
        self.assertEqual(env._encoding("CP65001"), "utf-8")
        self.assertEqual(env._encoding("windows-1252"), "cp1252")
        self.assertIsNone(env._encoding(PRIVATE))
        self.assertEqual(env._os_family("win32"), "windows")
        self.assertIsNone(env._os_family(PRIVATE))

    def test_explicit_declared_snapshot_only_uses_supplied_fact_values(self):
        source = self.write("declared.json", declared(tools={"node": "22.0.1", "rust": None}, artifacts={"build-package": "a" * 64},
                                                       locks={"workspace": "b" * 64}, configs={"ci-scope": "debug-linux"}))
        result = self.cli("snapshot", "--declared", source)
        self.assertEqual(result["declared"]["tools"], {"node": "22.0.1", "rust": None})
        self.assertEqual(result["declared"]["artifacts"]["build-package"], "a" * 64)
        self.assertEqual(result["declared"]["configs"]["ci-scope"], "debug-linux")
        self.assertNotIn(str(source), json.dumps(result))

    def test_compare_cross_environment_and_repro_inputs_privately(self):
        a = synthetic()
        b = synthetic(os_family="windows", interpreter_architecture="arm64", path_style="windows", python_version="3.13.0rc1",
                      filesystem_encoding="utf-8", filesystem_errors="surrogatepass", preferred_encoding="cp1252", stdout_encoding="cp1252",
                      locale_ctype="en_US.cp1252", locale_numeric="en_US.cp1252")
        b["runtime"]["flags"]["optimize"] = 1
        b["declared"]["tools"]["node"] = "22.0.0"
        b["declared"]["artifacts"]["build-package"] = "c" * 64
        b["declared"]["locks"] = {}
        b["declared"]["configs"]["test-profile"] = "windows-full"
        result = self.cli("compare", self.write("base.json", a), self.write("head.json", b), "--json")
        self.assertEqual(result["status"], "recorded-drift")
        self.assertEqual(result["provenance_status"], "recorded-mismatch-or-missing")
        fields = {row["field"]: row for row in result["runtime"]}
        self.assertEqual(fields["python_version"]["direction"], "higher")
        self.assertEqual(fields["os_family"]["candidate"], "windows")
        self.assertEqual(fields["stdout_encoding"]["status"], "changed")
        self.assertEqual(fields["flag.optimize"]["status"], "changed")
        self.assertFalse(result["comparison_scope_proven"])
        self.assertEqual(result["declared"]["tools"][0]["evidence"], "user-declared")
        self.assertEqual(result["declared"]["tools"][0]["direction"], "higher")
        self.assertEqual(result["declared"]["artifacts"][0]["status"], "changed")
        self.assertEqual(result["declared"]["locks"][0]["status"], "missing-candidate")
        text = json.dumps(result)
        for private in ("build-package", "project-lock", "test-profile", "linux-unit", "windows-full", "a" * 64, "b" * 64, "c" * 64):
            self.assertNotIn(private, text)
        self.assertGreaterEqual(len(result["review_reasons"]), 4)

    def test_local_view_only_exposes_explicit_aliases_never_artifact_values(self):
        a, b = synthetic(), synthetic()
        b["declared"]["configs"]["test-profile"] = "different-scope"
        result = env.compare(a, b, local=True)
        self.assertEqual(result["declared"]["configs"][0]["alias"], "test-profile")
        output = json.dumps(result)
        self.assertNotIn("different-scope", output)
        self.assertNotIn("linux-unit", output)
        self.assertNotIn("a" * 64, output)

    def test_missing_and_unknown_provenance_not_equal(self):
        a = synthetic(interpreter_architecture=None)
        a["declared"] = declared()
        result = env.compare(a, copy.deepcopy(a))
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["provenance_status"], "inconclusive")
        self.assertEqual(result["counts"]["runtime"]["unknown"], 1)
        self.assertEqual(set(result["missing_provenance_categories"]), {"artifacts", "locks", "configs"})
        self.assertFalse(result["comparison_scope_proven"])
        b = copy.deepcopy(a)
        b["declared"]["locks"] = {"missing-lock": None}
        result = env.compare(a, b)
        self.assertEqual(result["declared"]["locks"][0]["status"], "missing-baseline")

    def test_equal_saved_facts_not_certified_reproducibility(self):
        a = synthetic()
        result = env.compare(a, copy.deepcopy(a))
        self.assertEqual(result["status"], "no-recorded-drift")
        self.assertEqual(result["provenance_status"], "matching-declared-facts")
        self.assertFalse(result["comparison_scope_proven"])
        self.assertTrue(result["advisory_only"])

    def test_opaque_version_drift_order_unknown_and_value_withheld(self):
        a, b = synthetic(), synthetic()
        a["declared"]["tools"]["node"] = OPAQUE
        b["declared"]["tools"]["node"] = "1.2.4+anotherhiddenlabel"
        result = env.compare(a, b)
        row = result["declared"]["tools"][0]
        self.assertEqual(row["status"], "changed")
        self.assertEqual(row["direction"], "unknown")
        self.assertEqual(row["baseline"], "opaque-version")
        self.assertNotIn(OPAQUE, json.dumps(result))
        self.assertNotIn("anotherhiddenlabel", json.dumps(result))

    def test_numeric_and_prerelease_predicates_are_explicit_not_resolver(self):
        descriptor = synthetic(python_version="3.13.0rc1")
        descriptor["declared"]["tools"]["node"] = "v20.1.0-rc.2"
        rules = req({"target": "python", "op": "<", "value": "3.13.0"},
                    {"target": "python", "op": ">=", "value": "3.12.9"},
                    {"target": "tool", "alias": "node", "op": ">", "value": "20.1.0-rc.1"},
                    {"target": "tool", "alias": "node", "op": "==", "value": "20.1"},
                    {"target": "tool", "alias": "node", "op": "<", "value": "20.1.0"},
                    {"target": "os_family", "op": "==", "value": "windows"})
        result = self.cli("check", self.write("env.json", descriptor), self.write("requirements.json", rules), "--json")
        self.assertEqual(result["status"], "recorded-requirement-mismatch")
        self.assertEqual(result["counts"], {"met": 4, "not-met": 2, "unknown": 0})
        self.assertEqual([r["status"] for r in result["requirements"]], ["met", "met", "met", "not-met", "met", "not-met"])
        self.assertEqual(result["requirements"][0]["evidence"], "saved-runtime-record")
        self.assertEqual(result["requirements"][2]["evidence"], "user-declared")

    def test_exact_opaque_and_missing_constraints_distinguish_unknown(self):
        a = synthetic(python_version=None)
        a["declared"]["tools"]["node"] = OPAQUE
        rules = req({"target": "tool", "alias": "node", "op": "exact", "value": OPAQUE},
                    {"target": "tool", "alias": "node", "op": ">=", "value": "1.2.0"},
                    {"target": "tool", "alias": "missing", "op": "exact", "value": "1"},
                    {"target": "python", "op": ">=", "value": "3.9"})
        result = env.check(a, rules)
        self.assertEqual(result["counts"], {"met": 1, "not-met": 0, "unknown": 3})
        self.assertEqual(result["status"], "inconclusive")
        self.assertNotIn(OPAQUE, json.dumps(result))

    def test_literal_vs_numeric_equal_and_version_boundaries(self):
        a = synthetic(python_version="3.10.0")
        result = env.check(a, req({"target": "python", "op": "exact", "value": "3.10"},
                                  {"target": "python", "op": "==", "value": "3.10"},
                                  {"target": "python", "op": ">", "value": "3.9.999999"}))
        self.assertEqual([r["status"] for r in result["requirements"]], ["not-met", "met", "met"])
        for label in ("1.0002", "1.2.3.4.5", "1.2.3+build", "1.2.3.post1", "9" * 64):
            with self.subTest(label=label):
                self.assertIsNone(env._ordered(label))
                with self.assertRaises(env.EnvironmentInputError):
                    env.check(a, req({"target": "python", "op": ">=", "value": label}))
        self.assertEqual(env._direction("1.2.3", "v1.2.3.0"), "equal-numeric-order")

    def test_actual_snapshot_against_runtime_requirement(self):
        descriptor = self.cli("snapshot")
        rules = req({"target": "python", "op": ">=", "value": "3.9"})
        result = self.cli("check", self.write("runtime.json", descriptor), self.write("requirements.json", rules), "--json")
        self.assertEqual(result["counts"]["met"], 1)
        self.assertTrue(result["advisory_only"])

    def test_compare_check_never_observe_current_host(self):
        a = synthetic()
        with patch.object(env, "capture_runtime", side_effect=AssertionError("ambient host capture")):
            self.assertEqual(env.compare(a, a)["status"], "no-recorded-drift")
            self.assertEqual(env.check(a, req({"target": "python", "op": ">", "value": "3.9"}))["counts"]["met"], 1)

    def test_invalid_required_predicates_and_schema_rejected(self):
        a = synthetic()
        valid = {"target": "python", "op": ">=", "value": "3.9"}
        for rules in (req(), req(valid, valid), req({**valid, "alias": "node"}), req({**valid, "target": "host"}),
                      req({**valid, "op": "~="}), req({**valid, "value": None}), req({"target": "tool", "op": "==", "value": "1"}),
                      req({"target": "os_family", "op": ">=", "value": "linux"})):
            with self.assertRaises(env.EnvironmentInputError):
                env.check(a, rules)
        invalid = copy.deepcopy(a)
        invalid["runtime"]["hostname"] = PRIVATE
        with self.assertRaises(env.EnvironmentInputError):
            env.compare(a, invalid)
        invalid = copy.deepcopy(a)
        invalid["runtime"]["flags"]["isolated"] = 1
        with self.assertRaises(env.EnvironmentInputError):
            env.compare(a, invalid)

    def test_invalid_declaration_shapes_and_privacy(self):
        for doc in (None, {"schema": env.DECLARED, "cwd": PRIVATE}, declared(tools={"node": "https://bad"}),
                    declared(tools={"token": "1.2"}), declared(configs={"job": "../../private"}),
                    declared(locks={"build": PRIVATE}), declared(tools={str(i): "1.2" for i in range(65)})):
            path = self.write("declared.json", doc)
            result = self.cli("snapshot", "--declared", path, expected=2)
            self.assertEqual(result["status"], "invalid-input")

    def test_adversarial_json_duplicate_nested_oversized_and_numeric_tokens(self):
        payloads = [b'{"schema":"a","schema":"b"}', b'{"schema":"x","tools":{"node":' + b"9" * 5000 + b"}}",
                    b"[" * 2000 + b"]" * 2000, b"{" + b" " * (env.MAX_BYTES + 1), b'{"value":NaN}', b'{"value":1e999}']
        for data in payloads:
            with self.subTest(size=len(data)):
                path = self.write("report.json", data)
                result = self.cli("snapshot", "--declared", path, expected=2)
                self.assertEqual(result["status"], "invalid-input")
                self.assertNotIn("Traceback", json.dumps(result))

    def test_nonregular_private_and_linked_input(self):
        a = self.write(".env", declared())
        self.assertEqual(self.cli("snapshot", "--declared", a, expected=2)["status"], "invalid-input")
        a = self.write("declarations.json", declared())
        linked = self.root / "other.json"
        try:
            os.link(a, linked)
        except OSError:
            self.skipTest("hard links unavailable")
        self.assertEqual(self.cli("snapshot", "--declared", linked, expected=2)["status"], "invalid-input")

    def test_symlink_not_followed(self):
        a = self.write("declared.json", declared())
        target = self.root / "linked.json"
        try:
            target.symlink_to(a)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.cli("snapshot", "--declared", target, expected=2)["status"], "invalid-input")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unsupported")
    def test_fifo_never_read(self):
        name = self.root / "stream.json"
        os.mkfifo(name)
        self.assertEqual(self.cli("snapshot", "--declared", name, expected=2)["status"], "invalid-input")

    def test_argument_errors_hide_untrusted_values(self):
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_environment_changes", "compare", "x", "y", "--bad", PRIVATE],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(PRIVATE, result.stdout + result.stderr)

    def test_actual_closed_pipe_and_ordinary_output_error(self):
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_environment_changes", "snapshot"], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert p.stdout is not None and p.stderr is not None
        p.stdout.close()
        err = p.stderr.read(); p.stderr.close()
        self.assertEqual(p.wait(timeout=15), 0, err)
        self.assertNotIn("BrokenPipeError", err)
        mock = Mock(spec=io.TextIOBase)
        mock.write.side_effect = OSError(errno.ENOSPC, PRIVATE)
        mock.fileno.side_effect = OSError(errno.EBADF, PRIVATE)
        with patch("coverwhy_environment_changes.sys.stdout", mock), patch("coverwhy_environment_changes._quarantine_stdout") as quarantine:
            with patch("coverwhy_environment_changes.sys.stderr", io.StringIO()) as err_stream:
                self.assertEqual(env._emit("report", 0), 2)
                self.assertNotIn(PRIVATE, err_stream.getvalue())
            quarantine.assert_called_once()


if __name__ == "__main__":
    unittest.main()
