"""Safety regressions found after v0.7.0. Each failed on the released commit."""
import errno
import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import baseline
import coverwhy
import summary

ROOT = Path(__file__).resolve().parent
PY = ('{"meta":{"format":3,"version":"7.18.0","branch_coverage":false},'
      '"files":{"app.py":{"executed_lines":[1],"missing_lines":[]}}}')


def added_file(quoted):
    """A Git diff entry for a new one-line file whose quoted name is given."""
    return (f'diff --git "a/{quoted}" "b/{quoted}"\nnew file mode 100644\nindex 0000000..1111111\n'
            f'--- /dev/null\n+++ "b/{quoted}"\n@@ -0,0 +1 @@\n+y = 2\n')


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()

    def put(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_py(self, script, *args, **kwargs):
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
        return subprocess.run([sys.executable, "-B", str(ROOT / script), *map(str, args)],
                              text=True, cwd=self.tmp, timeout=60, **kwargs)


class DiffTextOutput(Case):
    def test_patch_paths_cannot_start_a_command_or_reach_the_terminal(self):
        self.put("c.json", PY)
        self.put("p.patch", added_file(r"z\n::error title=X::fake\n.py")
                 + added_file(r"e\033[2Jred.py")
                 + 'diff --git "a/o\\n::warning::a.py" "b/n\\n::warning::b.py"\nsimilarity index 100%\n'
                   'rename from "o\\n::warning::a.py"\nrename to "n\\n::warning::b.py"\n')
        done = self.run_py("coverwhy.py", "c.json", "c.json", "--diff", "p.patch")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([line for line in done.stdout.splitlines() if line.lstrip().startswith("::")], [])
        self.assertNotIn("\x1b", done.stdout)
        self.assertIn(r"z\n::error title=X::fake\n.py", done.stdout)
        self.assertIn(r"o\n::warning::a.py -> n\n::warning::b.py", done.stdout)

    def test_source_warning_is_escaped(self):
        import pydiff

        report = {"before": [1, 1], "after": [1, 1], "unit": "executable lines", "delta_pp": 0.0,
                  "excluded_before": 0, "excluded_after": 0, "disjoint_paths": False,
                  "summary": dict.fromkeys(("changed_covered", "changed_missed", "changed_excluded",
                                            "changed_unmapped", "existing_newly_covered",
                                            "existing_lost_coverage", "newly_excluded", "no_longer_excluded",
                                            "deleted_covered", "deleted_missed", "deleted_excluded"), 0),
                  "renamed_files": [], "unmatched_diff_files": [], "files": [],
                  "source_warnings": ["a\n::error::w: source file not found"]}
        report["summary"]["changed_line_coverage_pct"] = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pydiff.render_python_diff(report)
        self.assertNotIn("\n::error", out.getvalue())


class OperationalErrors(Case):
    """Exit 1 means a failed check. A run that could not finish or report must exit 2."""

    def reports(self, count=1):
        lines = "".join(f"pkg/f{i}.go:1.1,2.2 1 1\n" for i in range(count))
        self.put("base.out", "mode: set\n" + lines)
        self.put("head.out", "mode: set\n" + lines.replace(" 1 1\n", " 2 1\n"))

    def assert_refused(self, done):
        self.assertEqual(done.returncode, 2, done.stderr)
        if done.stderr is not None:
            self.assertNotIn("Traceback", done.stderr)
            self.assertNotIn("Exception ignored", done.stderr)
            self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)

    @unittest.skipUnless(os.path.exists("/dev/full"), "requires /dev/full (Linux)")
    def test_full_disk_under_stdout(self):
        for count in (1, 3000):
            self.reports(count)
            for extra, unbuffered in (((), ""), (("--json",), ""), ((), "1"), (("--json",), "1")):
                with self.subTest(count=count, extra=extra, unbuffered=unbuffered), open("/dev/full", "w") as full:
                    self.assert_refused(self.run_py("coverwhy.py", "base.out", "head.out", "--max-drop-pp", "0",
                                                    *extra, stdout=full,
                                                    env={**os.environ, "PYTHONUNBUFFERED": unbuffered}))
        # Unbuffered, argparse itself swallows the failed write, so only the buffered case is ours.
        with open("/dev/full", "w") as full:
            self.assert_refused(self.run_py("coverwhy.py", "--version", stdout=full,
                                            env={**os.environ, "PYTHONUNBUFFERED": ""}))

    @unittest.skipUnless(os.path.exists("/dev/full"), "requires /dev/full (Linux)")
    def test_full_disk_under_stderr_never_passes(self):
        self.reports()
        with open("/dev/full", "w") as full:  # nothing to say on stderr: the pass stands
            self.assertEqual(self.run_py("coverwhy.py", "base.out", "head.out", "--min-coverage", "100",
                                         stderr=full).returncode, 0)
        self.put("b/a.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("b/gone.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("h/a.out", "mode: set\nf.go:1.1,2.2 1 0\n")
        for minimum in ("0", "50"):  # passing with a warning, and failing
            with self.subTest(minimum=minimum), open("/dev/full", "w") as full:
                done = self.run_py("coverwhy.py", "b", "h", "--min-coverage", minimum, stderr=full)
                self.assertEqual(done.returncode, 2)

    @unittest.skipIf(os.name == "nt", "a closed descriptor is arranged with POSIX preexec_fn")
    def test_closed_stdout(self):
        self.reports()
        self.assert_refused(self.run_py("coverwhy.py", "base.out", "head.out", "--max-drop-pp", "0",
                                        stdout=None, preexec_fn=lambda: os.close(1)))

    @unittest.skipIf(os.name == "nt", "Windows reports a closed pipe as EINVAL, not BrokenPipeError")
    def test_closed_stderr_reader_keeps_the_verdict(self):
        self.put("b/a.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("b/gone.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("h/a.out", "mode: set\nf.go:1.1,2.2 1 0\n")
        for minimum, expected in (("0", 0), ("50", 1)):
            with self.subTest(minimum=minimum):
                read, write = os.pipe()
                os.close(read)
                try:
                    done = self.run_py("coverwhy.py", "b", "h", "--min-coverage", minimum, stderr=write)
                finally:
                    os.close(write)
                self.assertEqual(done.returncode, expected)

    def test_exhausted_memory_and_unprintable_totals(self):
        self.reports()
        args = [str(self.tmp / "base.out"), str(self.tmp / "head.out"), "--max-drop-pp", "0"]
        err = io.StringIO()
        with mock.patch.object(coverwhy, "read_profile", side_effect=MemoryError), \
                contextlib.redirect_stderr(err):
            self.assertEqual(coverwhy.main(args), 2)
        self.assertEqual(err.getvalue(), "coverwhy: error: out of memory\n")
        # Only operational errors are converted; a programming error stays visible.
        with mock.patch.object(coverwhy, "read_profile", side_effect=KeyError("bug")), \
                self.assertRaises(KeyError):
            coverwhy.main(args)

    @unittest.skipUnless(hasattr(sys, "set_int_max_str_digits"), "this Python has no integer digit limit")
    def test_totals_beyond_the_digit_limit(self):
        self.put("big.out", "mode: set\n" + "".join(f"a.go:{i}.1,{i}.2 {'9' * 4300} 1\n" for i in range(1, 12)))
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                done = self.run_py("coverwhy.py", "big.out", "big.out", *extra)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertIn("more than 19 digits", done.stderr)

    def test_action_reports_operational_errors(self):
        self.reports()
        env = {"COVER_HEAD": str(self.tmp / "head.out"), "GITHUB_OUTPUT": str(self.tmp / "out"),
               "GITHUB_STEP_SUMMARY": str(self.tmp)}  # a directory cannot be appended to
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(err):
            self.assertEqual(summary.main(), 2)
        self.assertEqual(len(err.getvalue().splitlines()), 1)
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(summary, "read_profile", side_effect=MemoryError):
            self.assertEqual(summary.main(), 2)


class HtmlOutput(Case):
    GOOD = "mode: set\na/b.go:1.1,2.2 1 1\n"
    BAD = "mode: set\na/b.go:1.1,2.2 1 0\n"

    def setUp(self):
        super().setUp()
        self.base = self.put("base.out", self.GOOD)
        self.head = self.put("head.out", self.BAD)

    def html(self, output, *extra, sources=("base.out", "head.out"), **kwargs):
        return self.run_py("coverwhy.py", *sources, *extra, "--html", output, **kwargs)

    def assert_is_page(self, path):
        data = path.read_bytes()
        self.assertTrue(data.startswith(b"<!doctype html>"))
        self.assertTrue(data.rstrip().endswith(b"</html>"))

    def assert_refused(self, done, untouched, text):
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn("is one of the input files", done.stderr)
        self.assertEqual(untouched.read_text(encoding="utf-8"), text)

    def leftovers(self):
        return [p.name for p in self.tmp.rglob(".coverwhy-*")]

    def test_refuses_to_replace_a_report_input(self):
        # Streams and devices are still written directly, even when stdout is a file.
        self.assertEqual(self.html(os.devnull).returncode, 0)
        if os.path.exists("/dev/stdout"):
            done = self.html("/dev/stdout")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("</html>", done.stdout)
            with open(self.tmp / "redirected", "w") as out:
                self.assertEqual(self.html("/dev/stdout", stdout=out).returncode, 0)
            self.assertNotEqual((self.tmp / "redirected").stat().st_size, 0)
        for output in ("base.out", "head.out", str(self.head)):
            with self.subTest(output=output):
                self.assert_refused(self.html(output), self.base, self.GOOD)
                self.assertEqual(self.head.read_text(encoding="utf-8"), self.BAD)

    def test_refuses_an_input_reached_through_a_link(self):
        for make in (os.symlink, os.link):
            link = self.tmp / f"{make.__name__}.html"
            try:
                make(self.head, link)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"cannot create links on this platform: {error}")
            with self.subTest(make=make.__name__):
                self.assert_refused(self.html(link.name), self.head, self.BAD)

    def test_refuses_patch_test_and_directory_inputs(self):
        junit = '<testsuite name="s"><testcase classname="c" name="n"/></testsuite>'
        tests = [self.put("tb.xml", junit), self.put("th.xml", junit)]
        self.assert_refused(self.html("th.xml", "--tests", "tb.xml", "th.xml"), tests[1], junit)
        self.put("c.json", PY)
        patch = self.put("p.patch", added_file("n.py"))
        self.assert_refused(self.html("p.patch", "--diff", "p.patch", sources=("c.json", "c.json")),
                            patch, added_file("n.py"))
        inner = self.put("bd/sub/r.out", self.GOOD)
        self.put("hd/sub/r.out", self.GOOD)
        self.assert_refused(self.html("bd/sub/r.out", sources=("bd", "hd")), inner, self.GOOD)
        self.assertEqual(self.html("bd/page.html", sources=("bd", "hd")).returncode, 0)

    def test_failed_write_keeps_the_earlier_report_and_success_keeps_its_nature(self):
        page = self.put("page.html", "earlier report")
        args = [str(self.base), str(self.head), "--html", str(page)]
        with mock.patch("os.replace", side_effect=OSError(28, "No space left on device")), \
                contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
            coverwhy.main(args)
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("page.html", err.getvalue())
        self.assertEqual(page.read_text(encoding="utf-8"), "earlier report")
        self.assertEqual(self.leftovers(), [])
        # An earlier report is still replaced, keeping its mode; a new one follows the umask.
        os.chmod(page, 0o640)
        old = os.umask(0o027)
        try:
            self.assertEqual(self.html("page.html").returncode, 0)
            self.assertEqual(self.html("new.html").returncode, 0)
        finally:
            os.umask(old)
        self.assert_is_page(page)
        if os.name != "nt":  # Windows keeps only a read-only flag
            self.assertEqual(page.stat().st_mode & 0o777, 0o640)
            self.assertEqual((self.tmp / "new.html").stat().st_mode & 0o777, 0o640)
        # A link stays a link and its target is updated.
        try:
            os.symlink(page, self.tmp / "latest.html")
        except (OSError, NotImplementedError):
            return  # links are not available here
        page.write_text("earlier report", encoding="utf-8")
        self.assertEqual(self.html("latest.html").returncode, 0)
        self.assertTrue((self.tmp / "latest.html").is_symlink())
        self.assert_is_page(page)
        self.assertEqual(self.leftovers(), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs RLIMIT_FSIZE and SIGXFSZ")
    def test_file_size_limit_leaves_no_partial_report(self):
        import resource
        import signal

        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (512, 512))

        page = self.put("page.html", "earlier report")
        self.assertEqual(self.html("page.html", preexec_fn=limit).returncode, 2)
        self.assertEqual(page.read_text(encoding="utf-8"), "earlier report")
        self.assertEqual(self.html("new.html", preexec_fn=limit).returncode, 2)
        self.assertFalse((self.tmp / "new.html").exists())
        self.assertEqual(self.leftovers(), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs file names that are not valid UTF-8")
    def test_file_name_that_is_not_text(self):
        for side in ("bd", "hd"):
            self.put(f"{side}/x", "")
            (self.tmp / side / "x").rename(self.tmp / side / os.fsdecode(b"r\xff.out"))
            (self.tmp / side / os.fsdecode(b"r\xff.out")).write_text(self.GOOD, encoding="utf-8")
        page = self.put("page.html", "earlier report")
        done = self.html("page.html", sources=("bd", "hd"))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_is_page(page)
        self.assertIn(rb"r\udcff.out", page.read_bytes())


SHA = "a" * 40
CONFIG = "b" * 64


class CachedBaselineFailures(Case):
    """A failure must become a status, so that the documented fallback still happens."""

    class Response:
        def __init__(self, body=b"", error=None):
            self.body, self.error, self.headers = io.BytesIO(body), error, {}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, size=-1):
            if self.error:
                raise self.error
            return self.body.read(size)

    def listing(self):
        name = baseline.build_artifact_name("go", CONFIG, SHA)
        run = {"id": 5, "head_sha": SHA, "repository_id": 1, "head_repository_id": 1}
        return json.dumps({"artifacts": [{
            "name": name, "id": 1, "created_at": baseline._format_utc(baseline.datetime.now(baseline.timezone.utc)),
            "archive_download_url": "https://api.github.com/zip", "workflow_run": run}]}).encode()

    def fetch(self, *responses):
        replies = iter(responses)

        def opener(request, timeout):
            reply = next(replies)
            if isinstance(reply, BaseException):
                raise reply
            return reply

        result = baseline.fetch_github_artifact(
            repository="o/r", expected_commit=SHA, expected_format="go", expected_config_hash=CONFIG,
            dest_dir=self.tmp / "dest", opener=opener)
        self.assertFalse(result["verified"])
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])
        return result["status"]

    def test_broken_transfers_become_a_status(self):
        cut = http.client.IncompleteRead(b"part")
        bad = http.client.BadStatusLine("garbage")
        self.assertEqual(self.fetch(self.Response(error=cut)), "error")
        self.assertEqual(self.fetch(bad), "error")
        self.assertEqual(self.fetch(self.Response(self.listing()), self.Response(error=cut)), "error")
        self.assertEqual(self.fetch(self.Response(self.listing()), bad), "error")

    def test_deeply_nested_listing(self):
        self.assertEqual(self.fetch(self.Response(b"[" * 200_000)), "corrupt")

    def test_damaged_lzma_member(self):
        archive = self.tmp / "a.zip"
        try:
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_LZMA) as bundle:
                bundle.writestr("manifest.json", "{}" * 50)
                bundle.writestr("report.out", "x" * 50)
        except RuntimeError as error:
            self.skipTest(f"this Python has no lzma: {error}")
        data = bytearray(archive.read_bytes())
        start = 30 + len("manifest.json") + 4  # the member's LZMA properties
        data[start:start + 5] = b"\xff" * 5
        archive.write_bytes(data)
        with self.assertRaises(baseline.BaselineError) as caught:
            baseline._safe_extract_bundle_zip(archive, self.tmp / "out")
        self.assertEqual(caught.exception.status, "corrupt")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["a.zip"])

    def bundle(self, **changes):
        report = self.put("r.out", "mode: set\na/b.go:1.1,2.2 1 1\n")
        manifest = self.tmp / "bundle" / "manifest.json"
        baseline.create_baseline_manifest(
            report_path=report, manifest_path=manifest, commit_sha=SHA, repository="o/r", toolchain="t",
            test_command="c", copy_report_to_dir=manifest.parent)
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data.update(changes)
        manifest.write_text(json.dumps(data), encoding="utf-8")
        return manifest

    def verify(self, manifest, *extra, **kwargs):
        return self.run_py("baseline.py", "verify", "--manifest", manifest, "--expected-commit", SHA,
                           "--expected-repo", "o/r", *extra, **kwargs)

    def test_timestamp_outside_the_calendar_falls_back(self):
        for stamp in ("0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"):
            with self.subTest(stamp=stamp):
                manifest = self.bundle(created_at=stamp)
                output = self.tmp / "gh"
                done = self.verify(manifest, "--emit-fallback-output",
                                   env={**os.environ, "GITHUB_OUTPUT": str(output)})
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("status=corrupt\n", output.read_text(encoding="utf-8"))
                self.assertEqual(self.verify(manifest).returncode, 1)

    def test_enormous_max_age_is_a_usage_error(self):
        done = self.verify(self.bundle(), "--max-age-days", str(10**12))
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertNotIn("Traceback", done.stderr)


class BaselineLogText(Case):
    """Manifest and argument text must not reach the runner as a command."""

    verify = CachedBaselineFailures.verify
    bundle = CachedBaselineFailures.bundle

    def assert_no_command(self, done):
        for text in (done.stdout, done.stderr):
            self.assertNotIn("##[", text)
            self.assertEqual([line for line in text.splitlines()
                              if line.startswith("::") and not line.startswith("::warning title=CoverWhy ")], [])

    def test_manifest_strings(self):
        manifest = self.bundle(branch="##[error]x%0A::error::y")
        for extra in (("--expected-branch", "main", "--emit-fallback-output"), ("--expected-branch", "main"),
                      ("--json",)):
            with self.subTest(extra=extra):
                done = self.verify(manifest, *extra)
                self.assert_no_command(done)
                if "--emit-fallback-output" in extra:
                    self.assertIn("%250A", done.stdout)  # the runner decodes this back to %0A
                if "--json" in extra:
                    self.assertEqual(json.loads(done.stdout)["manifest"]["branch"], "##[error]x%0A::error::y")

    def test_argument_and_path_errors(self):
        for args in (("verify", "--manifest", "m", "--expected-commit", SHA, "--expected-repo", "o/r",
                      "x\n::error::argv"),
                     ("x\n::error::command",),
                     ("config-hash", "--format", "go", "--toolchain", "t", "--test-command", "c",
                      "--config-file", "##[error]missing")):
            with self.subTest(args=args[0]):
                done = self.run_py("baseline.py", *args)
                self.assertEqual(done.returncode, 2)
                self.assert_no_command(done)


class CliLogText(Case):
    def assert_no_command(self, done):
        for text in (done.stdout, done.stderr):
            self.assertNotIn("##[", text)
            self.assertEqual([line for line in text.splitlines() if line.lstrip().startswith("::")], [])

    def test_skip_and_symlink_warnings(self):
        for side in ("b", "h"):
            self.put(f"{side}/r.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("h/##[error]a.json", "{}")
        self.put("b/##[group]c.xml", "<testsuite/>")
        done = self.run_py("coverwhy.py", "b", "h", "--min-coverage", "1")
        self.assertIn("unrelated JSON file", done.stderr)
        self.assert_no_command(done)
        done = self.run_py("coverwhy.py", "b", "h", "--format", "cobertura")
        self.assertIn("unrelated .xml file", done.stderr)
        self.assert_no_command(done)
        try:
            os.symlink(self.tmp / "b", self.tmp / "h" / "##[warning]link", target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"cannot create links on this platform: {error}")
        done = self.run_py("coverwhy.py", "b", "h")
        self.assertIn("symlinked folder", done.stderr)
        self.assert_no_command(done)

    def test_argument_errors(self):
        done = self.run_py("coverwhy.py", "a", "b", "x\n::error::argv ##[error]y")
        self.assertEqual(done.returncode, 2)
        self.assertIn("unrecognized arguments", done.stderr)
        self.assert_no_command(done)


class HtmlReplacementFallback(unittest.TestCase):
    """Updating an existing report must work wherever 0.7.0 could write to it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.report = self.folder / "report.html"
        self.report.write_text("old", encoding="utf-8")

    def check_written(self):
        self.assertEqual(self.report.read_text(encoding="utf-8"), "new")
        self.assertEqual([p.name for p in self.folder.glob(".coverwhy-*")], [])

    def test_mounted_or_locked_target_is_written_in_place(self):
        for code in (errno.EBUSY, errno.EPERM, errno.EACCES):
            with self.subTest(code=code):
                self.report.write_text("old", encoding="utf-8")
                with mock.patch("coverwhy.os.replace", side_effect=OSError(code, "refused")):
                    coverwhy._write_html(self.report, "new")
                self.check_written()

    def test_hard_linked_report_keeps_its_other_name_current(self):
        other = self.folder / "other.html"
        try:
            os.link(self.report, other)
        except OSError as error:
            self.skipTest(f"no hard links here: {error}")
        coverwhy._write_html(self.report, "new")
        self.check_written()
        self.assertEqual(other.read_text(encoding="utf-8"), "new")

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "changing the owner needs root")
    def test_owner_is_kept(self):
        os.chown(self.report, 65534, 65534)
        coverwhy._write_html(self.report, "new")
        self.check_written()
        info = os.stat(self.report)
        self.assertEqual((info.st_uid, info.st_gid), (65534, 65534))


if __name__ == "__main__":
    unittest.main()
