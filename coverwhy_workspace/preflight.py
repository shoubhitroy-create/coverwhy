"""Bounded lexical hints only. Never import, expand or execute configuration."""

import json
import re
from pathlib import PurePosixPath

from .safeio import relative


_PROJECT_FILES = {
    "pyproject.toml",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    ".coveragerc",
    "package.json",
    "composer.json",
    "phpunit.xml",
    "phpunit.xml.dist",
    "phpunit.dist.xml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "directory.build.props",
    "coverlet.runsettings",
    "makefile",
}
_JS_CONFIG = re.compile(r"(?:jest|vitest|vite)\.config\.[cm]?[jt]s")
_DEFAULTS = {
    "go": "Go coverprofile (see -coverprofile).",
    "lcov": "LCOV (often coverage/lcov.info).",
    "coverage-py": "coverage.py JSON (often coverage.json).",
    "cobertura": "Cobertura XML (often coverage.xml or TestResults/*/coverage.cobertura.xml).",
    "junit": "JUnit XML (check the runner output path).",
}
# These are descriptions of runner options, never reconstructed project commands.
_EXAMPLES = {
    "pytest": "With pytest-cov installed, add --cov --cov-report=xml to your pytest invocation.",
    "coverage": "After collecting coverage.py data, use coverage json to export coverage.json.",
    "unittest": "With coverage.py installed, collect with coverage run -m unittest then use coverage json.",
    "go test": "Add -coverprofile=coverage.out to your go test invocation.",
    "jest": "For Jest, add --coverage --coverageReporters=lcov.",
    "vitest": "For Vitest, enable coverage with --coverage --coverage.reporter=lcov.",
    "PHPUnit": "With a configured coverage driver, add --log-junit and --coverage-cobertura to your usual PHPUnit invocation.",
    "dotnet test": 'If Coverlet collector is installed, add --collect:"XPlat Code Coverage" to dotnet test.',
}


def supported(path: str) -> bool:
    """Allow known config names, independent of the caller's safe-open checks."""
    try:
        p = PurePosixPath(*relative(path.lower().replace("\\", "/")))
    except ValueError:
        return False
    return bool(
        p.name in _PROJECT_FILES
        or _JS_CONFIG.fullmatch(p.name)
        or p.suffix in {".csproj", ".fsproj", ".vbproj", ".runsettings"}
        or (
            p.suffix in {".yaml", ".yml"}
            and (
                str(p.parent) == ".github/workflows"
                or str(p.with_suffix(""))
                in {".gitlab-ci", "azure-pipelines", ".circleci/config"}
            )
        )
    )


# Only fixed identifiers and fixed sentences can leave this module as hints.
_RUNNERS = {
    "pytest": r"\bpytest\b(?![-.])",
    "unittest": r"-m\s+unittest\b",
    "coverage": r"\bcoverage(?:3)?\s+(?:run|xml|json|lcov|report)\b",
    "go test": r"\bgo\s+test\b",
    "dotnet test": r"\bdotnet\s+test\b",
    "jest": r"\bjest\b(?![-.])",
    "vitest": r"\bvitest\b(?![-.])",
    "npm test": r"\b(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b",
    "Maven": r"maven-surefire-plugin",
    "PHPUnit": r"(?<![\w-])phpunit(?:\.phar|\.bat)?(?:\s|$|['\"])",
    "Gradle": r"usejunitplatform\s*\(",
}
_REPORT_FLAGS = {
    "coverage-py": r"\bcoverage3?\s+json\b|--cov-report[=\s]+json\b",
    "cobertura": r"\bcoverage3?\s+xml\b|--cov-report[=\s]+xml\b|--coverage-cobertura(?:[=\s]|$)|\bcobertura\b",
    "lcov": r"\bcoverage3?\s+lcov\b|--cov-report[=\s]+lcov\b|['\"]lcov(?:only)?['\"]"
    r"|(?:reporters?|reporter)\s*[=:]\s*lcov\b",
    "go": r"(?<!\w)-coverprofile[=\s]+[^\s]",
    "junit": r"--junit-?xml(?:[=\s]|$)|--log-junit(?:[=\s]|$)|\bjest-junit\b|\bjunitxml\b|"
    r"(?:reporters?|logger)\s*[=:]\s*['\"]?junit\b|['\"]junit['\"]",
}
_SCOPE = re.compile(
    r"(?:--cov|--source|-coverpkg|--include|--omit|--exclude)[=\s]+([^\s'\",;]+)"
)
_ARTIFACT = re.compile(
    r"\buses\s*:\s*['\"]?actions/upload-artifact@|^artifacts\s*:|^publish\s*:"
)
_REPORT_NAME = re.compile(
    r"\b(?:coverage(?:\.cobertura)?\.(?:xml|json|out)|lcov\.info|"
    r"junit\.xml|surefire-reports|test-results)\b"
)


def analyze(path: str, data: bytes) -> dict:
    """Inspect one selected config. All evidence is file-local and indicative."""
    if not supported(path):
        raise ValueError("unknown or unsafe configuration path")
    commands: set[str] = set()
    outputs: set[str] = set()
    scopes: set[tuple[str, ...]] = set()
    guidance = [
        "Static hints only. Verify actual files and paths after a completed run."
    ]
    retention = "unknown"

    def result():
        return dict(
            path=path,
            commands=sorted(commands),
            outputs=sorted(outputs),
            retention=retention,
            guidance=guidance,
        )

    if b"\0" in data:
        guidance.append("Binary configuration skipped. Provide UTF-8 text.")
        return result()
    if len(data) > 256 * 1024:
        guidance.append("Configuration exceeds 256 KiB. Inspect it manually.")
        return result()
    try:
        text = data.decode("utf-8-sig").lower()
    except UnicodeError:
        guidance.append("Configuration is not UTF-8. Inspect it manually.")
        return result()

    name = PurePosixPath(path.lower().replace("\\", "/")).name
    is_phpunit_xml = name in {"phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml"}
    if name == "composer.json":
        # Dependency declarations and prose are not executable script evidence.
        # Parse the bounded JSON, then inspect top-level script strings only.
        try:
            config = json.loads(text, parse_int=lambda _: 0, parse_float=lambda _: 0)
            scripts = config.get("scripts", {}) if isinstance(config, dict) else {}
            lines: list[str] = []
            if isinstance(scripts, dict):
                for value in scripts.values():
                    values = value if isinstance(value, list) else [value]
                    lines.extend(v for v in values if isinstance(v, str))
            text = "\n".join(lines)
        except (ValueError, RecursionError):
            guidance.append("Composer configuration is not valid JSON. Inspect it manually.")
            return result()
    if is_phpunit_xml:
        # Only a lexical hint: do not parse entities, resolve schemas, or read
        # any outputFile path. Strip comments, including unfinished comments.
        text = re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.DOTALL)
        if re.search(r"<phpunit(?:\s|>)", text):
            commands.add("PHPUnit")
        if re.search(r"<junit\b[^<>]{0,4096}\boutputfile\s*=", text):
            outputs.add("junit")
        if re.search(r"<cobertura\b[^<>]{0,4096}\boutputfile\s*=", text):
            outputs.add("cobertura")
        if re.search(r"<(?:clover|openclover)\b", text):
            guidance.append("Clover is not Cobertura XML. Export Cobertura instead.")
        # Do not infer exports from arbitrary attributes, schema names, prose,
        # or the generic 'cobertura' marker used for CI commands.
        text = ""

    artifact, xplat, unsupported, skipped, transient = False, False, False, False, False
    # Package descriptions, keywords and dependencies do not configure
    # exports. In TOML, keep only relevant tool sections when sectioned.
    in_tool = True
    # Inspect independent lines. The limits also bound regex inputs on hostile files.
    for index, raw in enumerate(text.splitlines()):
        if index >= 4096:
            skipped = True
            break
        if len(raw) > 4096:
            skipped = True
            continue
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("//", "<!--", "/*", ";", "name:")):
            continue
        if path.lower().endswith("pyproject.toml"):
            if line.startswith("[") and line.endswith("]"):
                in_tool = line.startswith(
                    ("[tool.pytest", "[tool.coverage", "[tool.poe", "[tool.hatch")
                )
            if not in_tool or re.match(
                r"(?:description|keywords|dependencies)\s*=", line
            ):
                continue
        if _ARTIFACT.search(line):
            artifact = True
            if retention == "unknown":
                retention = "artifact-hint"
        elif line.startswith(("- uses:", "- name:", "- run:", "run:")):
            artifact = False
        if artifact:
            if _REPORT_NAME.search(line):
                retention = "report-upload-hint"
            if line.startswith(("path:", "paths:", "name:", "uses:", "- uses:")):
                continue
        if re.search(r"\b(?:opencover|jacoco|trx)\b", line):
            unsupported = True
        if "xplat code coverage" in line:
            xplat = True
        if "--cov" in line or "coverage run" in line or "-coverpkg" in line:
            scope = tuple(sorted(_SCOPE.findall(line)))
            if scope:
                scopes.add(scope)
        # Separate runner and goal searches avoid repeated scans of long suffixes.
        if re.search(r"\b(?:mvnw?|mvnw\.cmd)\s", line) and re.search(
            r"\b(?:test|verify|package)\b", line
        ):
            commands.add("Maven")
        if re.search(r"\bgradlew?\s", line) and re.search(r"\b(?:test|check)\b", line):
            commands.add("Gradle")
        for label, pattern in _RUNNERS.items():
            if re.search(pattern, line):
                commands.add(label)
        for fmt, pattern in _REPORT_FLAGS.items():
            if re.search(pattern, line):
                outputs.add(fmt)
        if "--cov" in line or "coverage run" in line:
            transient = True
        if "--cov-report" in line:
            commands.add("pytest")

    if skipped:
        guidance.append(
            "Only the first 4096 lines up to 4096 characters each were inspected."
        )
    if xplat and not unsupported:
        outputs.add("cobertura")
    if "Maven" in commands:
        outputs.add("junit")
        guidance.append(
            "Check target/surefire-reports/TEST-*.xml for each Maven module."
        )
    if "Gradle" in commands:
        outputs.add("junit")
        guidance.append(
            "Check build/test-results/test/TEST-*.xml for each Gradle project."
        )
    if "PHPUnit" in commands:
        guidance.append(
            "Keep PHPUnit selection, PHP and coverage-driver versions, source filters and includeUncoveredFiles equivalent."
        )
        if "junit" not in outputs:
            guidance.append("Use --log-junit for a saved JUnit report.")
        if "cobertura" not in outputs:
            guidance.append("Use --coverage-cobertura with a configured compatible coverage driver.")
    if unsupported:
        guidance.append(
            "Check for unsupported OpenCover, JaCoCo or TRX output. Verify the actual XML format."
        )
    if len(scopes) > 1:
        guidance.append(
            "Scope options vary. Check source selection and exclusions before pairing."
        )
    if len(outputs - {"junit"}) > 1:
        guidance.append(
            "Multiple coverage formats appear. Pair only like formats with equivalent scope."
        )
    for fmt in sorted(outputs):
        guidance.append("Look for " + _DEFAULTS[fmt])
    if transient and not (outputs - {"junit"}):
        guidance.append(
            "Native .coverage data alone is insufficient. Export coverage.py JSON or XML."
        )
    if not outputs:
        guidance.append("Could not verify a supported report export.")
        for command in sorted(commands):
            if command in _EXAMPLES:
                guidance.append(_EXAMPLES[command])
    if retention == "report-upload-hint":
        guidance.append(
            "Possible report upload. Confirm a prior run is available and has not expired."
        )
    elif retention == "artifact-hint":
        guidance.append(
            "Artifact settings found. Cannot verify that they retain reports."
        )
    else:
        guidance.append("No report retention recognized in this file.")
    guidance.append(
        "Save a baseline separately before the next change. Keep runner settings and scope consistent."
    )
    return result()
