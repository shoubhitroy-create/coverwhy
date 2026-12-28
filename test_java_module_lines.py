"""Native multi-root JaCoCo module and complementary execution-data receipts."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET

from coverwhy_java_module_lines import JaCoCoModuleShard, compare_jacoco_modules

FIX = Path(__file__).resolve().parent/"examples/jacoco-module-lines"
REV = (FIX/"revisions").read_text().splitlines()[1]
CONFIG = sha256(b"JDK21 -g; JaCoCo 0.8.16; same module binary and instrumentation").hexdigest()


def shard(module,run="true",prefix=None):
    data=(FIX/module/(run+".xml")).read_bytes()
    return JaCoCoModuleShard(data,sha256(data).hexdigest(),prefix or module+"/src",REV,CONFIG,"JaCoCo 0.8.16")


def modify(shard,doc):
    data=ET.tostring(doc)
    return replace(shard,data=data,report_sha256=sha256(data).hexdigest())


class JavaModules(unittest.TestCase):
    def compare(self, shards, **kw):
        return compare_jacoco_modules(shards,(FIX/"patch.diff").read_text(),source_root=FIX,**kw)

    def test_native_modules_same_package_and_name_distinct(self):
        report=self.compare([shard("one"),shard("two")],min_changed_coverage="50")
        self.assertEqual(report["status"],"complete")
        self.assertEqual(report["coverage_percent"],"50.00")
        self.assertEqual(report["counts"]["covered"],2)
        self.assertEqual(report["counts"]["uncovered"],2)
        self.assertEqual({row["path"] for row in report["files"]},
                         {"one/src/shared/A.java","two/src/shared/A.java"})
        self.assertEqual(report["changed_line_gate"]["status"],"pass")
        self.assertIsNone(report["branch_counts"])
        self.assertFalse(report["branch_merge_supported"])

    def test_native_same_module_line_or_matches_producer_combined(self):
        a,b,c=shard("one"),shard("one","false"),shard("two")
        merged=self.compare([a,b,c],min_changed_coverage="75")
        native=self.compare([shard("one","combined"),c],min_changed_coverage="75")
        self.assertEqual(merged["counts"],native["counts"])
        self.assertEqual(merged["files"],native["files"])
        self.assertEqual(merged["coverage_percent"],"75.00")
        self.assertEqual(merged["changed_line_gate"]["status"],"pass")
        self.assertFalse(merged["module_attestation"]["independently_verified"])
        self.assertEqual(merged,self.compare([c,b,a],min_changed_coverage="75"))
        self.assertEqual(self.compare([a,b,c],min_changed_coverage="75.0001")["changed_line_gate"]["status"],"fail")

    def test_report_missing_other_module_is_not_complete(self):
        r=self.compare([shard("one"),shard("one","false")],min_changed_coverage="0")
        self.assertEqual(r["status"],"inconclusive")
        self.assertIsNone(r["coverage_percent"])
        self.assertEqual(r["changed_line_gate"]["status"],"fail")

    def test_missing_source_is_not_complete(self):
        r=compare_jacoco_modules([shard("one"),shard("two")],(FIX/"patch.diff").read_text(),min_changed_coverage="0")
        self.assertEqual(r["status"],"inconclusive")
        self.assertIsNone(r["coverage_percent"])
        self.assertEqual(r["changed_line_gate"]["status"],"fail")

    def test_receipt_mismatch_and_duplicate_data_rejected(self):
        a,b=shard("one"),shard("one","false")
        for bad in (replace(b,configuration_sha256="0"*64),replace(b,source_revision="0"*40),
                    replace(b,producer="different"),replace(b,report_sha256="0"*64),
                    replace(b,project_prefix="../outside"),a):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.compare([a,bad])
        with self.assertRaises(ValueError):
            self.compare([a])

    def test_inconsistent_instruction_scope_rejected(self):
        a,b=shard("one"),shard("one","false")
        doc=ET.fromstring(b.data)
        line=doc.find(".//sourcefile/line[@nr='5']")
        line.set("mi","3")
        fs=doc.find(".//sourcefile")
        for parent in (fs,doc):
            counter=parent.find("counter[@type='INSTRUCTION']")
            counter.set("missed",str(int(counter.get("missed"))+1))
        # Even if sourcefile and root aggregate agree, same-module
        # instruction totals at an otherwise identical line differ.
        with self.assertRaisesRegex(ValueError,"identity scope"):
            self.compare([a,modify(b,doc)])

    def test_missing_instruction_totals_and_grouped_modules_hold(self):
        a,b=shard("one"),shard("two")
        for which in ("file","root"):
            doc=ET.fromstring(b.data)
            parent=doc.find(".//sourcefile") if which=="file" else doc
            parent.remove(parent.find("counter[@type='INSTRUCTION']"))
            with self.assertRaisesRegex(ValueError,"incomplete source evidence"):
                self.compare([a,modify(b,doc)])
        doc=ET.fromstring(b.data)
        group=ET.SubElement(doc,"group",{"name":"ambiguous"})
        package=doc.find("package")
        doc.remove(package)
        group.append(package)
        with self.assertRaisesRegex(ValueError,"unresolved or incomplete"):
            self.compare([a,modify(b,doc)])

    def test_distinct_module_prefix_overlap_cannot_merge(self):
        a,b=shard("one"),shard("two")
        # Move a package from the second native report under "one/src/shared".
        # Distinct prefix 'one' then package 'src/shared' collides with first.
        doc=ET.fromstring(b.data)
        doc.find("package").set("name","src/shared")
        with self.assertRaisesRegex(ValueError,"overlapping source identity"):
            self.compare([a,replace(modify(b,doc),project_prefix="one")])

    def test_filter_selects_module_without_faking_global_percentage(self):
        r=self.compare([shard("one"),shard("two")],diff_include=("two/*",),min_changed_coverage="50")
        self.assertEqual(r["counts"]["covered"],1)
        self.assertEqual(r["counts"]["uncovered"],1)
        self.assertEqual(r["changed_line_gate"]["status"],"pass")


class JavaModuleCLI(unittest.TestCase):
    def test_actual_cli_receipts_and_threshold(self):
        import json
        import subprocess
        import sys
        import tempfile
        from dataclasses import asdict
        with tempfile.TemporaryDirectory() as td:
            out=Path(td).resolve()/"receipts.json"
            inputs=[shard("one"),shard("one","false"),shard("two")]
            receipts=[{k:v for k,v in asdict(item).items() if k!="data"} for item in inputs]
            out.write_text(json.dumps(receipts),encoding="utf-8")
            command=[sys.executable,"-B",str(FIX.parents[1]/"coverwhy_java_module_lines.py"),
                     str(FIX/"one/true.xml"),str(FIX/"one/false.xml"),str(FIX/"two/true.xml"),
                     "--receipts",str(out),"--attest-receipts","--diff",str(FIX/"patch.diff"),
                     "--source-root",str(FIX)]
            result=subprocess.run(command+["--min-changed-coverage","75"],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            report=json.loads(result.stdout)
            self.assertEqual(report["coverage_percent"],"75.00")
            self.assertFalse(report["report_provenance_verified"])
            failed=subprocess.run(command+["--min-changed-coverage","75.0001"],capture_output=True,text=True)
            self.assertEqual(failed.returncode,1,failed.stderr)
            receipts[0]["report_sha256"]="0"*64
            out.write_text(json.dumps(receipts))
            invalid=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(invalid.returncode,2)
            self.assertEqual(invalid.stdout,"")
