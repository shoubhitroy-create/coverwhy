"""Native JaCoCo grouped XML with explicit module source-root mapping."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from coverwhy_java_line_profiles import parse_java_line_profile

ROOT = Path(__file__).resolve().parent
SOURCE = """package demo;
public class Calc {
    public static int pick(boolean flag) {
        if (flag) {
            return 2;
        }
        return 4;
    }
    public static void main(String[] args) {
        pick(args[0].equals("yes"));
    }
}
"""
EXPORTER = """import java.io.*;
import org.jacoco.cli.internal.core.tools.ExecFileLoader;
import org.jacoco.cli.internal.core.analysis.*;
import org.jacoco.cli.internal.report.*;
import org.jacoco.cli.internal.report.xml.XMLFormatter;
public class GroupedExport {
    public static void main(String[] args) throws Exception {
        ExecFileLoader loader = new ExecFileLoader();
        loader.load(new File("one.exec"));
        loader.load(new File("two.exec"));
        try (FileOutputStream out = new FileOutputStream("grouped.xml")) {
            IReportVisitor visitor = new XMLFormatter().createVisitor(out);
            visitor.visitInfo(loader.getSessionInfoStore().getInfos(), loader.getExecutionDataStore().getContents());
            IReportGroupVisitor report = visitor.visitGroup("aggregate");
            for (String module : new String[] {"one", "two"}) {
                CoverageBuilder builder = new CoverageBuilder();
                new Analyzer(loader.getExecutionDataStore(), builder).analyzeAll(new File(module + "/classes"));
                report.visitGroup(module).visitBundle(builder.getBundle(module), new DirectorySourceFileLocator(new File(module + "/src"), "UTF-8", 4));
            }
            visitor.visitEnd();
        }
    }
}
"""
MAPPING = [
    {"from": "@group/one/one/@source/", "to": "one/src/"},
    {"from": "@group/two/two/@source/", "to": "two/src/"},
]


class GroupedJacocoNative(unittest.TestCase):
    def setUp(self):
        self.java = shutil.which("java")
        self.agent = os.environ.get("CW_GROUPED_JACOCO_AGENT")
        self.cli = os.environ.get("CW_GROUPED_JACOCO_CLI")
        if not self.java or not self.agent or not self.cli:
            self.skipTest("native JaCoCo agent/CLI jars and Java are not selected")
        self.agent, self.cli = str(Path(self.agent).resolve()), str(Path(self.cli).resolve())
        if not Path(self.agent).is_file() or not Path(self.cli).is_file():
            self.skipTest("native selected JaCoCo jars unavailable")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(ROOT),
                    "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_COMMITTER_NAME": "Controlled fixture",
                    "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        self.generate()

    def run_tool(self, args, rc=0):
        q = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env,
                           capture_output=True, check=False, timeout=45)
        self.assertEqual(q.returncode, rc, (args, q.stdout, q.stderr))
        return q

    def javac(self, *args):
        compiler = shutil.which("javac")
        cmd = [compiler] if compiler else [self.java, "-m", "jdk.compiler/com.sun.tools.javac.Main"]
        self.run_tool([*cmd, *args])

    def generate(self):
        for name, source, arg in (("one", SOURCE, "yes"),
                                  ("two", SOURCE.replace("return 2", "return 3").replace("return 4", "return 5"), "no")):
            directory = self.root / name
            (directory / "src/demo").mkdir(parents=True)
            (directory / "classes").mkdir()
            p = directory / "src/demo/Calc.java"
            p.write_text(source)
            self.javac("-g", "-d", directory / "classes", p)
            self.run_tool([self.java, f"-javaagent:{self.agent}=destfile={name}.exec,append=false,sessionid={name}",
                           "-cp", directory / "classes", "demo.Calc", arg])
            self.run_tool([self.java, "-jar", self.cli, "report", name + ".exec", "--classfiles",
                           directory / "classes", "--sourcefiles", directory / "src", "--xml", name + ".xml"])
        (self.root / "harness").mkdir()
        (self.root / "harness/GroupedExport.java").write_text(EXPORTER)
        self.javac("-cp", self.cli, "-d", "harness", "harness/GroupedExport.java")
        self.run_tool([self.java, "-cp", self.cli + os.pathsep + "harness", "GroupedExport"])

    def line_count(self, name):
        root = ET.parse(self.root / name).getroot()
        counter = next(n.attrib for n in root.findall("counter") if n.attrib["type"] == "LINE")
        return int(counter["covered"]), int(counter["covered"]) + int(counter["missed"])

    def config(self, gates, fixes=MAPPING, fmt="jacoco-grouped", flags_extra=None):
        return {"schema_version": 1, "flags": {"modules": {"format": fmt, "reports": ["grouped.xml"],
                                                             **(flags_extra or {})}},
                "path_fixes": fixes, **gates}

    def check(self, config, rc, args=()):
        (self.root / "coverwhy.json").write_text(json.dumps(config))
        p = self.run_tool([sys.executable, "-B", "-m", "coverwhy_policy", "--config", "coverwhy.json", "--json", *args], rc)
        if rc == 2:
            return p.stderr.decode()
        return json.loads(p.stdout)

    def test_native_grouped_counts_and_explicit_mapping(self):
        self.assertEqual((self.line_count("one.xml"), self.line_count("two.xml"), self.line_count("grouped.xml")),
                         ((4, 6), (4, 6), (8, 12)))
        raw = (self.root / "grouped.xml").read_bytes()
        with self.assertRaisesRegex(ValueError, "duplicate or nested source file"):
            parse_java_line_profile(raw, "jacoco")
        observed = parse_java_line_profile(raw, "jacoco", grouped_paths=True)
        self.assertEqual(observed.profile.files, {"@group/one/one/@source/demo/Calc.java": (4, 6),
                                                  "@group/two/two/@source/demo/Calc.java": (4, 6)})
        self.assertFalse(observed.uncertain or observed.profile.notes or observed.profile.incomplete)
        for minimum, rc, verdict in (("66.66", 0, "pass"), ("66.67", 1, "fail")):
            with self.subTest(minimum=minimum):
                result = self.check(self.config({"project": {"min": minimum}}), rc)
                self.assertEqual((result["verdict"], result["checks"][0]["actual"]), (verdict, "66.66"))
                self.assertEqual((result["scopes"]["total"]["covered"], result["scopes"]["total"]["measured"]), (8, 12))
        result = self.check(self.config({"project": {"min": "66.66"}, "components": {
            "one": {"paths": ["one/**"], "project": {"min": "66.66"}},
            "two": {"paths": ["two/**"], "project": {"min": "66.66"}}}}), 0,
            args=("--save-snapshot", "grouped.snapshot.json"))
        self.assertEqual({c["actual"] for c in result["checks"]}, {"66.66"})
        self.assertTrue(json.loads((self.root / "grouped.snapshot.json").read_text())["complete"])

    def test_native_grouped_missing_mapping_or_unsupported_metrics(self):
        for fixes in ([], MAPPING[:1]):
            result = self.check(self.config({"project": {"min": "0"}}, fixes), 1)
            self.assertEqual(result["verdict"], "inconclusive")
            self.assertIn("cannot map report path", json.dumps(result["problems"]))
        err = self.check(self.config({"project": {"min": "0"}},
                                     [MAPPING[0], {**MAPPING[1], "to": "one/src/"}]), 2)
        self.assertIn("overlap", err)
        # Default JaCoCo still refuses unresolved module identities.
        result = self.check(self.config({"project": {"min": "0"}}, [], "jacoco"), 1)
        self.assertEqual(result["verdict"], "inconclusive")
        for metric in ("branches", "functions"):
            # Grouped metrics now use the same explicitly mapped identities;
            # the default ungrouped format remains conservative.
            for cfg in (self.config({}, flags_extra={metric: {"project": {"min": "0"}}}),
                        self.config({metric: {"project": {"min": "0"}}})):
                result = self.check(cfg, 0)
                self.assertEqual(result["verdict"], "pass")
            result = self.check(self.config({metric: {"project": {"min": "0"}}}, MAPPING[:1]), 1)
            self.assertEqual(result["verdict"], "inconclusive")

    def test_native_group_counter_mismatch_withholds_score(self):
        # Controlled invalid receipt derived from the genuine native XML:
        # group counter differs while file and global counters still agree.
        document = ET.parse(self.root / "grouped.xml")
        group = document.getroot().find("group")
        counter = next(n for n in group.findall("counter") if n.attrib["type"] == "LINE")
        counter.set("covered", str(int(counter.attrib["covered"]) - 1))
        document.write(self.root / "grouped.xml", encoding="utf-8")
        result = self.check(self.config({"project": {"min": "0"}}), 1)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("group-level counters disagree", json.dumps(result["problems"]))

    def test_native_grouped_patch_distinguishes_equal_relative_lines(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("native Git unavailable")
        config = self.config({"patch": {"min": "50"}})
        (self.root / "coverwhy.json").write_text(json.dumps(config))
        sources = [self.root / name / "src/demo/Calc.java" for name in ("one", "two")]
        original = [p.read_text() for p in sources]
        for p, text in zip(sources, original):
            p.write_text(text.replace("return 2;", "return 20;").replace("return 3;", "return 30;"))
        self.run_tool([git, "init", "-q"])
        self.run_tool([git, "add", "coverwhy.json", *sources])
        self.run_tool([git, "commit", "-qm", "base"])
        base = self.run_tool([git, "rev-parse", "HEAD"]).stdout.decode().strip()
        for p, text in zip(sources, original):
            p.write_text(text)
        self.run_tool([git, "add", *sources])
        self.run_tool([git, "commit", "-qm", "head"])
        head = self.run_tool([git, "rev-parse", "HEAD"]).stdout.decode().strip()
        args = ["--git-base", base, "--policy-commit", base, "--expect-tested-commit", head]
        result = self.check(config, 0, args)
        self.assertEqual(result["checks"][0]["actual"], "50.00")
        self.assertEqual(result["patch_files"]["one/src/demo/Calc.java"]["covered"], [5])
        self.assertEqual(result["patch_files"]["two/src/demo/Calc.java"]["uncovered"], [5])


if __name__ == "__main__":
    unittest.main()
