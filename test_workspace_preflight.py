"""Expected flags from native runner CLIs. No workflow or script evaluation."""

import json
import unittest

from coverwhy_workspace.preflight import analyze, supported


CI = ".github/workflows/test.yml"


class PreflightTests(unittest.TestCase):
    def test_supported_names_only(self):
        for name in (
            CI,
            "sub/pytest.ini",
            "demo.csproj",
            "jest.config.cjs",
            "build.gradle.kts",
            ".gitlab-ci.yaml",
            ".circleci/config.yml",
            "azure-pipelines.yml",
            ".coveragerc",
            "vitest.config.mts",
            r"sub\package.json",
        ):
            with self.subTest(name=name):
                self.assertTrue(supported(name))
        for name in (
            "package-lock.json",
            "auth/package.json",
            "../pom.xml",
            "/tmp/Makefile",
            ".env",
            "workflow.yml",
            "bad\n/pytest.ini",
            "A:package.json",
            r"\\server\share\package.json",
        ):
            with self.subTest(name=name):
                self.assertFalse(supported(name))
                with self.assertRaises(ValueError):
                    analyze(name, b"")

    def test_runner_options(self):
        cases = [
            (CI, "python -m coverage json -o export", "coverage", ["coverage-py"]),
            (
                CI,
                "pytest --cov=app --cov-report=xml:out.xml --junitxml=ci.xml",
                "pytest",
                ["cobertura", "junit"],
            ),
            (
                "pyproject.toml",
                'addopts = "--cov-report json:cov.json"',
                "pytest",
                ["coverage-py"],
            ),
            (
                "package.json",
                '{"scripts":{"test":"jest --coverage --coverageReporters=lcov"}}',
                "jest",
                ["lcov"],
            ),
            (
                "package.json",
                '{"scripts":{"test":"vitest --coverage.reporter=lcov --reporter=junit"}}',
                "vitest",
                ["junit", "lcov"],
            ),
            (CI, "go test ./... -coverprofile=cover.out", "go test", ["go"]),
            (CI, "run: ./mvnw -B test", "Maven", ["junit"]),
            (CI, "run: ./gradlew test", "Gradle", ["junit"]),
            (
                CI,
                'dotnet test --collect:"XPlat Code Coverage"',
                "dotnet test",
                ["cobertura"],
            ),
        ]
        for path, command, runner, outputs in cases:
            with self.subTest(command=command):
                hint = analyze(path, command.encode())
                self.assertEqual(hint["path"], path)
                self.assertEqual(hint["outputs"], outputs)
                self.assertIn(runner, hint["commands"])
                self.assertEqual(hint["retention"], "unknown")
                self.assertIn("Static hints", hint["guidance"][0])

    def test_unknown_output_and_transient_data(self):
        result = analyze(CI, b"run: pytest --cov=app # --cov-report=xml")
        self.assertEqual(result["outputs"], [])
        self.assertIn(".coverage data", " ".join(result["guidance"]))
        result = analyze(CI, b"run: dotnet test --logger trx")
        self.assertEqual(result["outputs"], [])
        self.assertIn("unsupported", " ".join(result["guidance"]))
        self.assertEqual(analyze("package.json", b'{"name":"example"}')["outputs"], [])

    def test_upload_and_retention_uncertainty(self):
        upload = b"- uses: actions/upload-artifact@v4\n  with:\n    path: "
        artifact = analyze(CI, upload + b"build/bin")
        self.assertEqual(artifact["retention"], "artifact-hint")
        report = analyze(CI, upload + b"**/coverage.cobertura.xml")
        self.assertEqual(report["retention"], "report-upload-hint")
        self.assertEqual(report["outputs"], [])
        self.assertIn("expired", " ".join(report["guidance"]))
        self.assertEqual(analyze(CI, b"run: echo coverage.xml")["retention"], "unknown")

    def test_format_and_scope_hints(self):
        result = analyze(
            CI,
            b"""
        - run: pytest --cov=one --cov-report=xml
        - run: pytest --cov=two --cov-report=json
        """,
        )
        self.assertEqual(result["outputs"], ["cobertura", "coverage-py"])
        self.assertIn("Scope options vary", " ".join(result["guidance"]))
        self.assertIn("Multiple coverage formats", " ".join(result["guidance"]))

    def test_no_content_echoed(self):
        source = b"""run: pytest --cov=EXAMPLE --junitxml=EXAMPLE.xml
        env: ${{ secrets.EXAMPLE }}
        - run: echo ::warning::EXAMPLE
        - run: echo '<script>EXAMPLE</script>'
        """
        result = analyze(CI, source)
        encoded = json.dumps(result)
        for token in ("EXAMPLE", "secrets", "::", "${{", "<script>", "echo "):
            self.assertNotIn(token.lower(), encoded.lower())
        self.assertEqual(result, analyze(CI, source))

    def test_bounded_and_invalid_input(self):
        for text in (
            b"\xffpytest",
            b"pytest\0",
            b"x" * 4097 + b" pytest",
            b"\n" * 4096 + b"pytest",
            b"pytest\n" + b" " * (256 * 1024),
        ):
            hint = analyze(CI, text)
            self.assertFalse(hint["commands"])
            self.assertGreater(len(hint["guidance"]), 1)

    def test_project_keywords_do_not_configure_report_exports(self):
        text = b"""[project]
keywords = ["junit", "lcov", "cobertura"]
dependencies = ["pytest"]
"""
        result = analyze("pyproject.toml", text)
        self.assertEqual(result["commands"], [])
        self.assertEqual(result["outputs"], [])
        tool = b'[tool.pytest.ini_options]\naddopts = "--cov-report=xml"'
        self.assertEqual(
            analyze("pyproject.toml", text + tool)["outputs"], ["cobertura"]
        )
