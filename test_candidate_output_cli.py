"""Future candidate-only output/config CLI, actual Git and atomic writer controls."""
from base64 import b64encode
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("git"), "native Git is required")
class CandidateOutputCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.source = self.repo / "app.py"
        self.source.write_bytes(b"x = 1\ny = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.base = self.git("rev-parse", "HEAD")
        self.source.write_bytes(b"x = 2\ny = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "candidate")
        self.head = self.git("rev-parse", "HEAD")
        self.patch = self.root / "change.patch"
        self.patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff", self.base, self.head]))
        self.report = self.root / "head.info"
        self.report.write_text("SF:app.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        self.policy = self.root / "policy.json"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def run_cli(self, *flags, source=True, native=False, as_json=True, tty_mock=False):
        argv = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py")]
        if tty_mock:
            # Portable launcher for the interactive branch. The default
            # actual subprocess has a pipe and must reject the option.
            argv = [sys.executable, "-B", "-c",
                    "import sys; from unittest.mock import patch; "
                    "sys.path.insert(0, sys.argv.pop(1)); "
                    "from coverwhy_candidate_diff import main; "
                    "guard = patch.object(sys.stdout, 'isatty', return_value=True); guard.start(); "
                    "raise SystemExit(main(sys.argv[1:]))", str(ROOT)]
        argv += [str(self.report), "--format", "lcov"]
        if native:
            argv += ["--git-root", str(self.repo), "--git-mode", "committed", "--git-base", self.base, "--git-head", self.head]
        else:
            argv += ["--diff", str(self.patch)]
        if source:
            argv += ["--source-root", str(self.repo)]
        if as_json:
            argv += ["--json"]
        return subprocess.run(argv + list(flags), capture_output=True, text=True)

    def result(self, proc, rc):
        self.assertEqual(proc.returncode, rc, proc.stderr)
        return json.loads(proc.stdout)

    def test_all_four_outputs_preserve_failed_gate(self):
        targets = {"json": self.root / "review.json", "markdown": self.root / "review.md",
                   "html": self.root / "review.html", "annotations": self.root / "review.txt"}
        flags = [item for fmt, path in targets.items() for item in ("--" + fmt + "-file", str(path))]
        payload = self.result(self.run_cli(*flags, "--min-changed-coverage", "100"), 1)
        self.assertEqual(json.loads(targets["json"].read_text()), payload)
        self.assertIn("FAIL", targets["markdown"].read_text())
        self.assertIn("Content-Security-Policy", targets["html"].read_text())
        self.assertNotIn("<script", targets["html"].read_text())
        annotations = targets["annotations"].read_text()
        self.assertIn("::warning file=app.py,line=2", annotations)
        self.assertNotIn("y = 2", annotations)
        self.assertEqual(payload["changed_line_gate"]["status"], "fail")
        self.assertEqual(self.run_cli(*flags, "--min-changed-coverage", "100").returncode, 2)
        self.assertEqual(json.loads(targets["json"].read_text()), payload)

    def test_terminal_source_is_explicit_local_and_never_saved(self):
        out = self.root / "review.json"
        markdown = self.root / "review.md"
        html = self.root / "review.html"
        annotations = self.root / "review.txt"
        proc = self.run_cli("--min-changed-coverage", "100", "--json-file", str(out),
                            "--markdown-file", str(markdown), "--html-file", str(html),
                            "--annotations-file", str(annotations), "--show-uncovered-source",
                            native=True, as_json=False, tty_mock=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("[uncovered] | y = 2", proc.stdout)
        self.assertIn("[covered] | x = 2", proc.stdout)
        self.assertIn("source may contain secrets", proc.stdout)
        self.assertIn("Threshold failed:", proc.stderr)
        for dest in (out, markdown, html, annotations):
            self.assertNotIn("y = 2", dest.read_text(encoding="utf-8"))
            self.assertNotIn("x = 2", dest.read_text(encoding="utf-8"))
        plain = self.run_cli(native=True, as_json=False)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertNotIn("y = 2", plain.stdout)

    def test_terminal_source_rejects_pipe_saved_patch_and_incompatible_metrics(self):
        target = self.root / "review.json"
        for kwargs, extra in (({"native": True}, ()), ({"native": False, "tty_mock": True}, ()),
                              ({"native": True, "tty_mock": True, "source": False}, ()),
                              ({"native": True, "tty_mock": True}, ("--fully-covered-changed-lines",)),
                              ({"native": True, "tty_mock": True}, ("--quiet",))):
            with self.subTest(kwargs=kwargs, extra=extra):
                proc = self.run_cli("--show-uncovered-source", "--json-file", str(target), *extra,
                                    as_json=False, **kwargs)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertFalse(target.exists())
                self.assertNotIn("y = 2", proc.stdout)
        proc = self.run_cli("--show-uncovered-source", native=True, as_json=True, tty_mock=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)

    def test_terminal_source_rejects_stale_checkout_without_partial_report(self):
        self.source.write_text("x = 2\ny = 2\n# not in committed source\n", encoding="utf-8")
        target = self.root / "review.json"
        proc = self.run_cli("--show-uncovered-source", "--json-file", str(target),
                            native=True, as_json=False, tty_mock=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())
        self.assertNotIn("y = 2", proc.stdout)

    def test_terminal_source_escapes_runner_commands_and_caps_text(self):
        self.source.write_text("x = 3\n# ##[warning] " + "Z" * 300 + "\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "long hostile-looking line")
        self.head = self.git("rev-parse", "HEAD")
        proc = self.run_cli("--show-uncovered-source", native=True, as_json=False, tty_mock=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[truncated]", proc.stdout)
        self.assertIn("#\\x23[warning]", proc.stdout)
        self.assertNotIn("##[warning]", proc.stdout)
        self.assertNotIn("Z" * 250, proc.stdout)

    def test_terminal_source_rows_are_bounded(self):
        self.source.write_text("".join(f"x{i} = {i}\n" for i in range(150)), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "large literal source context")
        self.head = self.git("rev-parse", "HEAD")
        self.report.write_text("SF:app.py\n" + "".join(f"DA:{i},0\n" for i in range(1, 151)) +
                               "LF:150\nLH:0\nend_of_record\n", encoding="utf-8")
        proc = self.run_cli("--show-uncovered-source", native=True, as_json=False, tty_mock=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.count("[uncovered] | "), 120)
        self.assertIn("Additional source context rows omitted: 30.", proc.stdout)
        self.assertNotIn("[uncovered] | x149", proc.stdout)

    def test_observed_floor_saved_outputs_and_forged_status(self):
        from copy import deepcopy
        from coverwhy_diff_review_summary import render_markdown
        from coverwhy_report_writer import _recorded_status
        self.report.write_text("SF:app.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        targets = {fmt: self.root / ("observed." + suffix)
                   for fmt, suffix in (("json", "json"), ("markdown", "md"), ("html", "html"))}
        flags = [item for fmt, path in targets.items() for item in ("--" + fmt + "-file", str(path))]
        proc = self.run_cli(*flags, "--min-observed-changed-coverage", "100")
        payload = self.result(proc, 0)
        self.assertIn("complete changed-line coverage is not established", proc.stderr)
        self.assertEqual(json.loads(targets["json"].read_text()), payload)
        for fmt in ("markdown", "html"):
            content = targets[fmt].read_text()
            self.assertIn("Observed changed-line floor", content)
            self.assertIn("Not a complete changed-line gate", content)
            self.assertIn("N/A (not established)", content)
        for key, value in (("subset_evidence_valid", False), ("full_changed_line_evidence_complete", True),
                           ("measured", 2), ("status", "fail"), ("threshold", "101"), ("unmeasured", 0)):
            forged = deepcopy(payload)
            forged["observed_changed_line_gate"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_markdown(forged)
        for key, value in (("source_verified", False), ("report_incomplete_count", 1), ("report_note_count", 1)):
            forged = deepcopy(payload)
            forged["changed_line_evidence"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_markdown(forged)
        forged = deepcopy(payload)
        forged["git_patch"] = {"untracked_paths_omitted": True}
        with self.assertRaises(ValueError):
            render_markdown(forged)
        forged = deepcopy(payload)
        forged["incomplete"] = {"head": ["conflicting integrity warning"]}
        with self.assertRaises(ValueError):
            render_markdown(forged)
        failed = self.result(self.run_cli("--min-observed-changed-coverage", "0", source=False), 1)
        self.assertEqual(_recorded_status(failed, None), 1)
        with self.assertRaises(ValueError):
            _recorded_status(failed, 0)

    def test_full_metric_with_ordinary_source_highlighting_is_rejected_before_output(self):
        target = self.root / "full-highlight.html"
        self.policy.write_text(json.dumps({"schema": 1, "min_fully_covered_changed_lines": "0"}), encoding="utf-8")
        for extra in (("--fully-covered-changed-lines",), ("--min-fully-covered-changed-lines", "0"),
                      ("--config-file", str(self.policy))):
            with self.subTest(extra=extra):
                result = self.run_cli("--html-file", str(target), "--html-source-highlighting", *extra, native=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("ordinary-line source highlighting", result.stderr)
                self.assertFalse(target.exists())

    def test_branch_or_outputs_keep_distinct_branch_gate(self):
        fixture = ROOT / "examples/branch-line-adapters/shards"
        a, b = fixture / "shard-a.lcov", fixture / "shard-b.lcov"
        receipts = self.root / "branch.json"
        receipts.write_text(json.dumps([{"report_sha256": sha256(path.read_bytes()).hexdigest(),
                                        "source_revision": "0a3342cb63d34d81ff69f3856da4f179ac8c36ee",
                                        "configuration_sha256": sha256(b"same branch configuration").hexdigest(),
                                        "producer": "coverage.py 7.18.1"} for path in (a, b)]))
        out = self.root / "branch-review.json"
        markdown = self.root / "branch-review.md"
        process = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"), str(a), str(b),
                                  "--format", "lcov", "--diff", str(fixture / "patch.diff"), "--source-root", str(fixture),
                                  "--same-revision-and-config", "--branch-shard-attestations", str(receipts),
                                  "--min-changed-branch-coverage", "100", "--json-file", str(out),
                                  "--markdown-file", str(markdown), "--json"], capture_output=True, text=True)
        report = self.result(process, 0)
        self.assertEqual(json.loads(out.read_text()), report)
        self.assertEqual(report["changed_branch_gate"]["measured"], 2)
        self.assertIn("Changed-branch gate", markdown.read_text())
        self.assertFalse(report["changed_branch_evidence"]["merge_attestation"]["independently_verified"])

    def test_proved_no_applicable_output_never_fabricates_score(self):
        self.git("rm", "app.py")
        self.git("commit", "-qm", "delete only")
        self.base, self.head = self.head, self.git("rev-parse", "HEAD")
        out = self.root / "na.json"
        markdown = self.root / "na.md"
        report = self.result(self.run_cli("--min-changed-coverage", "100", "--allow-no-applicable",
                                         "--json-file", str(out), "--markdown-file", str(markdown), native=True), 0)
        self.assertEqual(json.loads(out.read_text()), report)
        self.assertEqual(report["changed_line_gate"]["status"], "not_applicable")
        self.assertIsNone(report["changed_line_evidence"]["coverage_percent"])
        self.assertIn("NOT APPLICABLE", markdown.read_text())

    def test_preflight_existing_or_missing_source_writes_nothing(self):
        out = self.root / "new.json"
        bad = self.root / "exists.md"
        bad.write_text("preserve")
        proc = self.run_cli("--json-file", str(out), "--markdown-file", str(bad))
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(bad.read_text(), "preserve")
        self.assertFalse(out.exists())
        proc = self.run_cli("--json-file", str(out), "--annotations-file", str(self.root / "warnings.txt"), source=False)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(self.run_cli("--json-file", str(self.report)).returncode, 2)
        self.assertIn("LF:2", self.report.read_text())

    def test_new_native_outputs_outside_worktree_only(self):
        before = self.git("status", "--porcelain")
        inside = self.repo / "result.json"
        self.assertEqual(self.run_cli("--json-file", str(inside), native=True).returncode, 2)
        self.assertFalse(inside.exists())
        outside = self.root / "result.json"
        report = self.result(self.run_cli("--json-file", str(outside), "--min-changed-coverage", "50", native=True), 0)
        self.assertEqual(json.loads(outside.read_text()), report)
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_native_writer_refuses_identity_even_after_lexical_comparison_misses(self):
        # Model Windows' long-vs-short name mismatch on any platform: the
        # candidate's lexical precheck sees an unrelated spelling, but the
        # protected writer opens the original filename inside the worktree.
        # This test fails on the old lexical-only implementation.
        from argparse import Namespace
        from unittest.mock import patch
        from coverwhy_candidate_diff import _write_selected_outputs
        from coverwhy_workspace import safeio
        report=self.result(self.run_cli(native=True),0)
        target=self.repo/"hidden-alias.json"
        fake=self.root/"alternate-spelling"/target.name
        args=Namespace(json_file=target,markdown_file=None,html_file=None,annotations_file=None,
                       git_root=self.repo,html_source_highlighting=False,source_root=self.repo,
                       normalize_separators=False,diff_text="")
        original=safeio.validate_root
        calls=0
        def validate(path):
            nonlocal calls
            if path==target:
                calls+=1
                if calls==1:
                    return fake
            return original(path)
        with patch.object(safeio,"validate_root",side_effect=validate),self.assertRaises(ValueError):
            _write_selected_outputs(args,report,0)
        self.assertGreaterEqual(calls,2)
        self.assertFalse(target.exists())
        self.assertEqual(self.git("status","--porcelain"),"")

    @unittest.skipUnless(os.name=="nt", "native Windows short-path alias")
    def test_native_outputs_refuse_short_name_worktree_alias(self):
        # Actual Windows API, not a normalized string pretending to be an
        # alias. Some Windows volumes disable 8.3 names; only this specific
        # alias test skips then, not the ordinary worktree boundary test.
        import ctypes
        from ctypes import wintypes
        long=self.root/"Long Native Git Worktree"
        self.repo.rename(long)
        self.repo=long
        self.source=long/"app.py"
        api=ctypes.WinDLL("kernel32",use_last_error=True)
        get_short=api.GetShortPathNameW
        get_short.argtypes=(wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD)
        get_short.restype=wintypes.DWORD
        size=get_short(str(long),None,0)
        if not size:
            self.skipTest("Windows short-name API unavailable")
        buf=ctypes.create_unicode_buffer(size)
        written=get_short(str(long),buf,size)
        if not written or written>=size:
            self.skipTest("Windows short-name API unavailable")
        alias=Path(buf.value)
        target=alias/"unsafe.json"
        self.assertTrue(os.path.samefile(alias,long))
        if long.resolve() in target.parents:
            self.skipTest("volume has no distinct 8.3 worktree spelling")
        outside=self.root/"outside.md"
        before=self.git("status","--porcelain")
        proc=self.run_cli("--json-file",str(target),"--markdown-file",str(outside),native=True)
        self.assertEqual(proc.returncode,2,proc.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(outside.exists())
        self.assertEqual(self.git("status","--porcelain"),before)
        # A genuine outside path with a forward-slash drive spelling remains
        # allowed; the identity guard is not a blanket Windows output refusal.
        proc=self.run_cli("--json-file",(self.root/"safe.json").as_posix(),native=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertTrue((self.root/"safe.json").exists())

    def test_explicit_typed_config_cli_precedence(self):
        raw = b'{"schema":1,"min_changed_coverage":"100","diff_include":["app.py"],"diff_exclude":[]}'
        self.policy.write_bytes(raw)
        report = self.result(self.run_cli("--config-file", str(self.policy)), 1)
        self.assertEqual(report["config_receipt"]["config_sha256"], sha256(raw).hexdigest())
        self.assertEqual(report["config_receipt"]["effective_options"]["min_changed_coverage"], "100")
        self.assertEqual(report["config_receipt"]["cli_overrides"], [])
        report = self.result(self.run_cli("--config-file", str(self.policy), "--min-changed-coverage", "50",
                                          "--diff-include", "*.py"), 0)
        self.assertEqual(report["config_receipt"]["effective_options"]["diff_include"], ["*.py"])
        self.assertEqual(report["config_receipt"]["cli_overrides"], ["min_changed_coverage", "diff_include"])
        # No auto-discovery: the adjacent file cannot silently set a policy.
        no_policy = self.result(self.run_cli(), 0)
        self.assertNotIn("config_receipt", no_policy)
        self.assertNotIn("changed_line_gate", no_policy)

    def test_invalid_config_fails_before_any_write(self):
        target = self.root / "not-written.json"
        for raw in (b'{"schema":1,"git_root":"./repo"}', b'{"schema":1,"min_changed_coverage":100}',
                    b'{"schema":1,"allow_no_applicable":true}', b'{"schema":true}',
                    b'{"schema":1,"diff_include":["../*"]}', b'{"schema":1,"min_changed_coverage":"bad"}',
                    b'{"schema":1,"schema":1}', b'{}'):
            with self.subTest(raw=raw):
                self.policy.write_bytes(raw)
                proc = self.run_cli("--config-file", str(self.policy), "--json-file", str(target),
                                   "--min-changed-coverage", "0", "--diff-include", "*.py")
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertFalse(target.exists())

    def test_paired_quiet_preserves_exit_and_html(self):
        output = self.root / "paired.html"
        cmd = [sys.executable, "-B", str(ROOT / "coverwhy.py"), str(self.report), str(self.report),
               "--format", "lcov", "--diff", str(self.patch), "--source-root", str(self.repo),
               "--min-changed-coverage", "100", "--quiet", "--html", str(output)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("Threshold failed", proc.stderr)
        self.assertTrue(output.is_file())
        self.assertEqual(subprocess.run(cmd + ["--json"], capture_output=True).returncode, 2)

    def test_highlight_html_contains_digest_and_coordinates_but_no_source(self):
        self.source.write_bytes(b'x = 2\ny = "<script>alert(9)</script> PRIVATE_SENTINEL_123"\n')
        self.git("add", "app.py")
        self.git("commit", "-qm", "synthetic fixture")
        self.head = self.git("rev-parse", "HEAD")
        ordinary = self.root / "default.html"
        opted = self.root / "opted.html"
        markdown = self.root / "review.md"
        default = self.result(self.run_cli("--min-changed-coverage", "100", "--html-file", str(ordinary), native=True), 1)
        report = self.result(self.run_cli("--min-changed-coverage", "100", "--html-file", str(opted),
                                          "--markdown-file", str(markdown), "--html-source-highlighting", native=True), 1)
        self.assertEqual(default, report)
        text = opted.read_text()
        self.assertNotIn("source-highlight-file", ordinary.read_text())
        self.assertNotIn("<script>", ordinary.read_text())
        for result in (text, ordinary.read_text(), markdown.read_text(), json.dumps(report)):
            self.assertNotIn("PRIVATE_SENTINEL_123", result)
            self.assertNotIn(str(self.repo), result)
        self.assertIn(sha256(self.source.read_bytes()).hexdigest(), text)
        self.assertIn('class="covered" data-line="1"', text)
        self.assertIn('class="uncovered" data-line="2"', text)
        self.assertIn('type="file"', text)
        self.assertIn("may display secrets", text)
        self.assertIn("textContent", text)
        self.assertIn("connect-src 'none'", text)
        # The actual exact inline script and style each have a matching CSP hash.
        for tag in ("script", "style"):
            content = re.search(f"<{tag}>(.*?)</{tag}>", text, re.S)
            self.assertIsNotNone(content)
            encoded = b64encode(sha256(content.group(1).encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{encoded}'", text)
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("localStorage", text)

    def test_highlight_refuses_saved_mutable_or_missing_opt_in_requirements(self):
        target = self.root / "not-written.html"
        flags = ("--html-source-highlighting", "--html-file", str(target))
        for source, native in ((True, False), (False, True)):
            with self.subTest(source=source, native=native):
                self.assertEqual(self.run_cli(*flags, source=source, native=native).returncode, 2)
                self.assertFalse(target.exists())
        self.assertEqual(self.run_cli("--html-source-highlighting", native=True).returncode, 2)
        cmd = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"), str(self.report),
               "--format", "lcov", "--source-root", str(self.repo), "--git-root", str(self.repo),
               "--git-mode", "working-tree", *flags]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
        self.assertFalse(target.exists())

    def test_highlight_exact_source_mismatch_outside_hunk_refuses_all_outputs(self):
        self.source.write_bytes(self.source.read_bytes() + b"added_after_patch = 3\n")
        target = self.root / "not-written.html"
        other = self.root / "not-written.json"
        proc = self.run_cli("--html-source-highlighting", "--html-file", str(target),
                            "--json-file", str(other), native=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(other.exists())
        self.assertNotIn("added_after_patch", proc.stderr)

    def test_highlight_protected_source_rejects_hardlink_or_symlink(self):
        target = self.root / "not-written.html"
        other = self.root / "exact.py"
        other.write_bytes(self.source.read_bytes())
        self.source.unlink()
        try:
            os.link(other, self.source)
        except OSError as exc:
            self.skipTest(f"hardlinks unavailable: {exc}")
        proc = self.run_cli("--html-source-highlighting", "--html-file", str(target), native=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())
        self.source.unlink()
        try:
            self.source.symlink_to(other)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        proc = self.run_cli("--html-source-highlighting", "--html-file", str(target), native=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())

    def test_highlight_private_source_path_is_not_projected(self):
        private = self.repo / ".env.py"
        private.write_bytes(b"value = 1\n")
        self.git("add", "-f", ".env.py")
        self.git("commit", "-qm", "private fixture")
        self.base = self.git("rev-parse", "HEAD")
        private.write_bytes(b"value = 2\n")
        self.git("commit", "-qam", "changed private fixture")
        self.head = self.git("rev-parse", "HEAD")
        self.report.write_text("SF:.env.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        target = self.root / "not-written.html"
        proc = self.run_cli("--html-source-highlighting", "--html-file", str(target), native=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())

    def test_highlight_keeps_unchanged_context_unclassified(self):
        self.source.write_bytes(b"x = 1\ny = 1\nz = 1\n")
        self.git("commit", "-qam", "more context")
        self.base = self.git("rev-parse", "HEAD")
        self.source.write_bytes(b"x = 1\ny = 2\nz = 1\n")
        self.git("commit", "-qam", "one changed line")
        self.head = self.git("rev-parse", "HEAD")
        self.report.write_text("SF:app.py\nDA:1,1\nDA:2,0\nDA:3,0\nLF:3\nLH:1\nend_of_record\n")
        target = self.root / "context.html"
        self.result(self.run_cli("--html-source-highlighting", "--html-file", str(target),
                                 "--min-changed-coverage", "100", native=True), 1)
        text = target.read_text()
        self.assertIn('class="context" data-line="1"', text)
        self.assertIn('class="uncovered" data-line="2"', text)
        self.assertIn('class="context" data-line="3"', text)

    def test_highlight_source_bounds_refuse_without_partial_output(self):
        self.source.write_bytes(b"x = 1\n" + b"#" + b"a" * (512 * 1024) + b"\n")
        self.git("commit", "-qam", "oversized base")
        self.base = self.git("rev-parse", "HEAD")
        self.source.write_bytes(b"x = 2\n" + b"#" + b"a" * (512 * 1024) + b"\n")
        self.git("commit", "-qam", "oversized candidate")
        self.head = self.git("rev-parse", "HEAD")
        self.report.write_text("SF:app.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        target = self.root / "not-written.html"
        proc = self.run_cli("--html-source-highlighting", "--html-file", str(target), native=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(target.exists())
