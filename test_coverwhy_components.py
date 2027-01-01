"""Opt-in component CLI contract: overlap and unknown scope must not invent totals."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def lcov(files):
    result = []
    for path, hits in files.items():
        result += [f"SF:{path}", *(f"DA:{line},{hit}" for line, hit in enumerate(hits, 1)),
                   f"LF:{len(hits)}", f"LH:{sum(bool(h) for h in hits)}", "end_of_record"]
    return "\n".join(result) + "\n"


def pycov(files):
    return json.dumps({"meta": {"format":3,"version":"7.18.1","branch_coverage":False},
        "files": {name:{"executed_lines":[i for i,h in enumerate(hits,1) if h],
                        "missing_lines":[i for i,h in enumerate(hits,1) if not h],
                        "excluded_lines":[]} for name,hits in files.items()}})


class ComponentsCLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base = self.root / "base.info"
        self.head = self.root / "head.info"
        self.a = {"svc/api/a.py":[1,0], "svc/db/b.py":[1,1,0], "svcfoo/c.py":[0], "misc.py":[1]}
        self.b = {"svc/api/a.py":[1,1], "svc/db/b.py":[1,0,0], "svcfoo/c.py":[0], "misc.py":[1]}
        self.write(self.a,self.b)

    def write(self,a,b,producer=lcov):
        self.base.write_text(producer(a),encoding="utf-8")
        self.head.write_text(producer(b),encoding="utf-8")

    def cli(self,*args,base=None,head=None,single=False,json_out=True):
        paths = [str(base or self.base)] if single else [str(base or self.base),str(head or self.head)]
        cmd = [sys.executable,"-B",str(ROOT/"coverwhy.py"),*paths]
        if json_out:
            cmd += ["--json"]
        return subprocess.run(cmd+list(args),cwd=self.root,capture_output=True,text=True,timeout=10)

    def inspect(self,done,expected=0):
        self.assertEqual(done.returncode,expected,done.stderr)
        return json.loads(done.stdout)

    def test_overlap_and_weighted_counts_do_not_change_project_results(self):
        legacy = self.inspect(self.cli())
        run = self.cli("--component","svc=svc", "--component","svc=svc/api/", "--component","api=svc/api")
        report = self.inspect(run)
        evidence = report.pop("component_evidence")
        self.assertEqual(report,legacy)
        rows = {r["name"]:r for r in evidence["components"]}
        self.assertEqual((rows["svc"]["base"]["observed_covered"],rows["svc"]["base"]["observed_measured"]),(3,5))
        self.assertEqual(rows["svc"]["head"]["coverage_percent"],"60.00")
        self.assertEqual(rows["api"]["head"]["coverage_percent"],"100.00")
        self.assertEqual(rows["api"]["delta_pp"],50.0)
        self.assertEqual(evidence["membership"]["head"],{"mapped_files":4,"unresolved_files":0,
            "overlapping_mapped_files":1,"unassigned_mapped_files":2})
        self.assertEqual(evidence["status"],"reported")
        reverse = self.inspect(self.cli("--component","api=svc/api","--component","svc=svc/api","--component","svc=svc"))
        self.assertEqual(reverse["component_evidence"], evidence)

    def test_disjoint_prefixes_union_once_and_exact_component_boundary(self):
        r = self.inspect(self.cli("--component","group=svc/api","--component","group=misc.py"))
        row = r["component_evidence"]["components"][0]
        self.assertEqual(row["head"]["matched_files"],2)
        self.assertEqual(row["head"]["observed_measured"],3)
        self.assertEqual(row["head"]["observed_covered"],3)
        self.assertEqual(r["component_evidence"]["membership"]["head"]["unassigned_mapped_files"],2)

    def test_missing_expected_prefix_and_both_side_absence_not_zero(self):
        r = self.inspect(self.cli("--component","all=svc/api","--component","all=missing"),1)
        row = r["component_evidence"]["components"][0]
        self.assertEqual(row["head"]["unmatched_prefixes"],["missing"])
        self.assertIsNone(row["head"]["coverage_percent"])
        self.assertIsNone(row["delta_pp"])
        empty = self.inspect(self.cli("--component","none=missing"),1)["component_evidence"]["components"][0]
        self.assertIsNone(empty["head"]["observed_covered"])
        self.assertIsNone(empty["head"]["observed_measured"])
        self.assertEqual(empty["head"]["matched_files"],0)

    def test_missing_file_in_component_never_certified_as_improvement(self):
        self.write({"svc/a.py":[1,1],"svc/lost.py":[0,0]}, {"svc/a.py":[1,1]})
        legacy = self.inspect(self.cli("--min-coverage","100"))
        self.assertEqual(legacy["after"],[2,2])
        r = self.inspect(self.cli("--component","svc=svc","--min-coverage","100"),1)
        row = r["component_evidence"]["components"][0]
        self.assertEqual((row["base"]["observed_measured"],row["head"]["observed_measured"]),(4,2))
        self.assertEqual(row["base_only_file_count"],1)
        self.assertEqual(row["base_only_file_sample"],["svc/lost.py"])
        self.assertIsNone(row["head"]["coverage_percent"])
        self.assertIsNone(row["delta_pp"])

    def test_different_denominator_same_file_and_zero_measurement_withheld(self):
        self.write({"svc/a.py":[1,0],"svc/b.py":[1]}, {"svc/a.py":[1],"svc/b.py":[1]})
        r = self.inspect(self.cli("--component","svc=svc"),1)["component_evidence"]["components"][0]
        self.assertEqual(r["changed_file_measurement_count"],1)
        self.assertIsNone(r["delta_pp"])
        self.write({"svc/a.py":[1],"empty.py":[]},{"svc/a.py":[1],"empty.py":[]})
        row = self.inspect(self.cli("--component","scope=svc","--component","scope=empty.py"),1)["component_evidence"]["components"][0]
        self.assertEqual(row["head"]["unmeasured_prefixes"],["empty.py"])
        self.assertIsNone(row["head"]["coverage_percent"])

    def test_parser_caution_withholds_all_scores_even_present_paths(self):
        damaged=lcov(self.b).replace("LF:2","LF:3",1)
        self.head.write_text(damaged,encoding="utf-8")
        row = self.inspect(self.cli("--component","db=svc/db"),1)["component_evidence"]["components"][0]
        self.assertIn("head report has incomplete or inconsistent producer evidence",row["reasons"])
        self.assertIsNone(row["head"]["coverage_percent"])

    def test_path_aliases_not_counted_and_unresolved_paths_block_scores(self):
        self.write({"svc/a.py":[1],"./svc/a.py":[1]}, {"svc/a.py":[1],"./svc/a.py":[1]})
        e = self.inspect(self.cli("--component","svc=svc"),1)["component_evidence"]
        self.assertEqual(e["membership"]["head"]["unresolved_files"],2)
        self.assertIsNone(e["components"][0]["head"]["observed_measured"])
        self.write({"svc/a.py":[1],"svc/../other.py":[1]}, {"svc/a.py":[1],"svc/../other.py":[1]})
        r = self.inspect(self.cli("--component","svc=svc"),1)["component_evidence"]
        self.assertEqual(r["membership"]["head"]["unresolved_files"],1)
        self.assertIsNone(r["components"][0]["head"]["coverage_percent"])

    def test_explicit_separator_and_dot_prefix_handling(self):
        self.write({r"C:\repo\svc\a.py":[1,0]}, {"C:/repo/svc/a.py":[1,1]})
        self.inspect(self.cli("--component","svc=C:/repo/svc"),1)
        row = self.inspect(self.cli("--component",r"svc=C:\repo\svc","--normalize-separators"))["component_evidence"]["components"][0]
        self.assertEqual(row["head"]["coverage_percent"],"100.00")
        self.write({"./svc/a.py":[1,0]},{"svc/a.py":[1,1]})
        row = self.inspect(self.cli("--component","svc=./svc"))["component_evidence"]["components"][0]
        self.assertEqual(row["delta_pp"],50.0)

    def test_project_exclusions_and_threshold_keep_existing_semantics(self):
        legacy = self.inspect(self.cli("--exclude","svc/db/*","--min-coverage","100"),1)
        r = self.inspect(self.cli("--exclude","svc/db/*","--component","svc=svc","--min-coverage","100"),1)
        e=r.pop("component_evidence")
        self.assertEqual(r,legacy)
        self.assertEqual(e["components"][0]["head"]["coverage_percent"],"100.00")
        self.assertEqual(e["status"],"reported")

    def test_single_coveragepy_and_text_html_reports(self):
        self.base = self.root/"single.json"
        self.base.write_text(pycov({"svc/a.py":[1,0],"misc.py":[1]}),encoding="utf-8")
        r = self.inspect(self.cli("--component","svc=svc","--format","coverage-py",single=True))
        self.assertEqual(r["mode"],"single")
        row=r["component_evidence"]["components"][0]
        self.assertNotIn("base",row)
        self.assertEqual(row["head"]["coverage_percent"],"50.00")
        self.assertIsNone(row["delta_pp"])
        out=self.root/"report.html"
        run=self.cli("--component","svc=svc","--format","coverage-py","--html",str(out),single=True,json_out=False)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn("Named component evidence (reported)",run.stdout)
        self.assertIn("virtual report-path subsets",out.read_text(encoding="utf-8"))

    def test_go_weighted_statements_and_cobertura_units(self):
        r=self.inspect(self.cli("--format","go","--component","api=app/api",base=ROOT/"examples/base.out",head=ROOT/"examples/head.out"))
        e=r["component_evidence"]
        self.assertEqual(e["unit"],"statements")
        self.assertEqual((e["components"][0]["head"]["observed_covered"],e["components"][0]["head"]["observed_measured"]),(8,10))
        self.assertEqual(e["components"][0]["head"]["coverage_percent"],"80.00")
        def cobertura(files):
            classes=[]
            for name,hits in files.items():
                lines=''.join(f'<line number="{i}" hits="{hit}"/>' for i,hit in enumerate(hits,1))
                classes.append(f'<class name="c" filename="{name}"><lines>{lines}</lines></class>')
            n=sum(map(len,files.values())); c=sum(sum(bool(h) for h in hits) for hits in files.values())
            return f'<coverage lines-valid="{n}" lines-covered="{c}"><packages><package name="p"><classes>'+''.join(classes)+'</classes></package></packages></coverage>'
        self.base=self.root/"base.xml"; self.head=self.root/"head.xml"
        self.write({"svc/a.py":[1,0],"svc/b.py":[1]}, {"svc/a.py":[1,1],"svc/b.py":[1]},cobertura)
        e=self.inspect(self.cli("--format","cobertura","--component","svc=svc"))["component_evidence"]
        self.assertEqual(e["unit"],"lines")
        self.assertEqual(e["components"][0]["head"]["coverage_percent"],"100.00")

    def test_invalid_specs_rejected_and_diff_directory_modes_not_ignored(self):
        for value in ("no-equals","name=","name=svc/*","name=svc/../foo","bad name=svc","a="+"x"*513,"name=/"):
            with self.subTest(value=value):
                run=self.cli("--component",value)
                self.assertEqual(run.returncode,2,run.stderr)
                self.assertNotIn("Traceback",run.stderr)
        self.assertEqual(self.cli("--component","name=svc","--component","name=./svc/").returncode,2)
        self.assertEqual(self.cli("--component","name=svc","--diff",str(self.root/"missing.diff")).returncode,2)
        self.assertEqual(self.cli("--component","name=svc",base=self.root,head=self.root).returncode,2)
        self.assertEqual(self.cli(*[v for n in range(33) for v in ("--component",f"component{n}=svc")]).returncode,2)
        self.assertEqual(self.cli(*[v for n in range(65) for v in ("--component",f"c=dir{n}")]).returncode,2)


if __name__ == "__main__":
    unittest.main()
