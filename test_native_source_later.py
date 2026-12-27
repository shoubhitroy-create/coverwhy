"""Controlled native producer and independent standalone CLI regressions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent
CANARY="AUDIT_NATIVE_SOURCE_8264"
A=b"a"*40;B=b"b"*40;C=b"c"*40;D=b"d"*40

def git_receipts(directory:Path)->dict[str,bytes]:
    repo=directory/"repo";repo.mkdir()
    env={**os.environ,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,"GIT_AUTHOR_NAME":"Synthetic Fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid","GIT_COMMITTER_NAME":"Synthetic Fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid",
         "GIT_AUTHOR_DATE":"2020-01-01T00:00:00Z","GIT_COMMITTER_DATE":"2020-01-01T00:00:00Z","LC_ALL":"C"}
    def git(*args,check=True):
        return subprocess.run(["git","-c","commit.gpgsign=false","-c","core.autocrlf=false",*args],cwd=repo,env=env,capture_output=True,check=check,timeout=15)
    git("init","-q","-b","main");(repo/"a.txt").write_bytes(b"base\n");(repo/"b.txt").write_bytes(b"b\n")
    git("add","a.txt","b.txt");git("commit","-qm","base")
    base=git("rev-parse","HEAD").stdout.decode().strip()
    (repo/"a.txt").write_bytes(b"staged\n");git("add","a.txt")
    (repo/"a.txt").write_bytes(b"working\n");(repo/"b.txt").write_bytes(b"working b\n");(repo/"new.txt").write_bytes(b"untracked\n")
    git("stash","push","-u","-m","fixture stash")
    out={
        "stash-meta.bin":git("log","-1","-z","--format=%H%x00%P","stash@{0}").stdout,
        "stash-index.bin":git("diff-tree","-r","--no-commit-id","--name-status","-z","--no-renames","stash@{0}^1","stash@{0}^2").stdout,
        "stash-working.bin":git("diff-tree","-r","--no-commit-id","--name-status","-z","--no-renames","stash@{0}^2","stash@{0}").stdout,
        "stash-untracked.bin":git("ls-tree","-r","--name-only","-z","stash@{0}^3").stdout,
    }
    git("switch","-qc","side",base);(repo/"a.txt").write_bytes(b"side\n");git("commit","-qam","side")
    git("switch","main");(repo/"a.txt").write_bytes(b"main\n");git("commit","-qam","main")
    result=git("merge","--no-edit","side",check=False);assert result.returncode==1
    (repo/"a.txt").write_bytes(b"resolved\n");git("add","a.txt");git("commit","-qm","resolution")
    out["merge-meta.bin"]=git("log","-1","-z","--format=%H%x00%P","HEAD").stdout
    out["merge-remerge.bin"]=git("show","--remerge-diff","--no-color","--no-renames","--numstat","-z","--format=%H","HEAD").stdout
    return out

def compiler_receipts(directory:Path)->dict[str,bytes]:
    env={**os.environ,"LC_ALL":"C","LANG":"C"};out={}
    template=(
        "#define FEATURE_LEVEL {level}\n"
        "struct sample {{ char small; {field_type} large; }} __attribute__((aligned({alignment})));\n"
        "volatile struct sample selected;\n"
        "int stack_work(int n) {{ volatile char buf[{buffer}]; buf[0]=(char)n; return buf[0]; }}\n"
        "extern float external(float x);\n"
        "void vec(float * restrict a,const float * restrict b,int n) {{\n"
        "    for (int i=0;i<n;i++) {{\n"
        "        a[i]={expression};\n"
        "    }}\n"
        "}}\n"
    )
    for which,values in (
        ("before",dict(level=1,field_type="int",alignment=8,buffer=16,expression="b[i]+1.0f")),
        ("after",dict(level=2,field_type="long",alignment=16,buffer=512,expression="external(b[i])")),
    ):
        folder=directory/which;folder.mkdir()
        source=template.format(**values);(folder/"sample.c").write_text(source)
        def run(*args,cwd=folder):return subprocess.run(args,cwd=cwd,env=env,capture_output=True,check=True,timeout=25).stdout
        out[f"macros-{which}.txt"]=run("gcc","-dM","-E","sample.c")
        run("gcc","-g","-O3","-fstack-usage","-fopt-info-vec-all=vector.txt",
            f"-fdebug-prefix-map={folder}=/fixture","-c","sample.c","-o","sample.o")
        out[f"layout-{which}.txt"]=run("readelf","--debug-dump=info","--wide","sample.o")
        out[f"stack-{which}.txt"]=(folder/"sample.su").read_bytes()
        out[f"vector-{which}.txt"]=(folder/"vector.txt").read_bytes()
    return out

class NativeSourceLater(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(prefix="cw-native-source-test-");self.addCleanup(t.cleanup);self.folder=Path(t.name).resolve()
    def invoke(self,route,*files,scope=True,extra=(),expected=0):
        paths=[]
        for i,data in enumerate(files):
            p=self.folder/f"{CANARY}-{i}.dat";p.write_bytes(data if isinstance(data,bytes) else data.encode());paths.append(str(p))
        args=[sys.executable,"-B","-m","coverwhy_native_source_later",route,*paths,*extra]
        if scope:args.append("--scope-attested")
        p=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,timeout=15)
        self.assertNotIn(CANARY,p.stdout+p.stderr)
        self.assertEqual(p.returncode,expected,(route,p.stderr))
        if expected:self.assertEqual(p.stdout,"");return None
        r=json.loads(p.stdout);self.assertTrue(r["advisory_only"]);self.assertFalse(r["scope_verified"]);return r

    def import_call(self,modules,packages=(),complete=True,scope=True,expected=0):
        args=[sys.executable,"-B","-m","coverwhy_native_source_later","local-import-contracts","--local-root","demo"]
        for flag,entries in (("--module",modules),("--package",packages)):
            for i,(name,text) in enumerate(entries):
                path=self.folder/f"{CANARY}-{flag[2:]}-{i}.py";path.write_text(text)
                args.extend([flag,name,str(path)])
        if scope:args.append("--scope-attested")
        if complete:args.append("--complete-local-inventory")
        p=subprocess.run(args,cwd=ROOT,text=True,capture_output=True,timeout=15)
        self.assertNotIn(CANARY,p.stdout+p.stderr);self.assertEqual(p.returncode,expected,p.stderr)
        if expected:return None
        return json.loads(p.stdout)

    def test_stash_layers(self):
        meta=A+b"\0"+B+b" "+C+b" "+D+b"\0"
        staged=b"M\0"+CANARY.encode()+b"\0A\0new\0"
        working=b"M\0"+CANARY.encode()+b"\0D\0else\0"
        out=self.invoke("stash-layer-inventory",meta,staged,working,b"untracked\0")
        self.assertEqual(out["counts"]["paths_listed_in_both_tracked_layers"],1)
        self.assertEqual(out["counts"]["distinct_listed_paths"],4)
        self.assertEqual(out["details"][0]["staged_status"],"modified")
        self.assertEqual(out["details"][0]["unstaged_status"],"modified")
        self.invoke("stash-layer-inventory",A+b"\0"+B+b" "+C+b"\0",staged,working,b"unexpected\0",expected=2)
        self.invoke("stash-layer-inventory",meta,b"M\0file\0A\0file\0",working,b"",expected=2)
        self.invoke("stash-layer-inventory",meta,b"R100\0old\0new\0",b"",b"",expected=2)

    def test_remerge(self):
        meta=A+b"\0"+B+b" "+C+b"\0"
        data=A+b"\0\n2\t5\t"+CANARY.encode()+b"\0-\t-\tbin\0"
        r=self.invoke("remerge-resolution-review",meta,data)
        self.assertEqual(r["counts"]["listed_remerge_changed_paths"],2)
        self.assertEqual(r["counts"]["listed_added_line_records"],2)
        self.assertEqual(r["counts"]["listed_removed_line_records"],5)
        self.assertEqual(r["counts"]["binary_path_records"],1)
        self.assertEqual(self.invoke("remerge-resolution-review",meta,A+b"\0")["review_observations"],0)
        self.invoke("remerge-resolution-review",meta,B+b"\0",expected=2)
        self.invoke("remerge-resolution-review",meta,A+b"\0\n-\t1\tfile\0",expected=2)

    def test_remerge_large_aggregate_is_lossless(self):
        meta=A+b"\0"+B+b" "+C+b"\0"
        # Individually supported line-count records can sum above the exact
        # JavaScript JSON integer range; preserve the exact odd value.
        rows=[f"{10**12 if i else 10**12-1}\t{10**12}\tfile-{i}\0".encode() for i in range(10_000)]
        r=self.invoke("remerge-resolution-review",meta,A+b"\0\n"+b"".join(rows))
        self.assertEqual(r["counts"]["listed_added_line_records"],"9999999999999999")
        self.assertEqual(r["counts"]["listed_removed_line_records"],"10000000000000000")
        self.assertEqual(r["counts"]["listed_remerge_changed_paths"],10_000)
        self.assertEqual(r["details"][0]["added_line_records"],10**12-1)
        self.assertEqual(r["omitted_details"],10_000-150)

    def test_local_imports(self):
        modules=[("demo.core","def present(): pass\n"),
                 ("demo.client",f"from .core import present, {CANARY}\nfrom demo.missing import absent\nfrom . import core\nimport external\n")]
        r=self.import_call(modules,[("demo","")])
        self.assertEqual(r["counts"]["unlisted_direct_local_symbols"],1)
        self.assertEqual(r["counts"]["missing_declared_local_modules"],1)
        self.assertEqual(r["counts"]["outside_selected_local_roots"],1)
        self.assertEqual(r["counts"]["listed_direct_local_symbols"],1)
        self.assertEqual(r["counts"]["written_import_target_records"],5)
        self.assertEqual(r["counts"]["listed_local_target_records"],3)
        self.assertEqual(r["counts"]["recorded_submodule_candidates"],1)
        dynamic=self.import_call([("demo.core","def __getattr__(name): return 1"),("demo.client","from demo.core import unknown")])
        self.assertEqual(dynamic["counts"]["unlisted_direct_local_symbols"],0)
        self.assertEqual(dynamic["status"],"limited_evidence")
        partial=self.import_call(modules,[("demo","")],complete=False)
        self.assertEqual(partial["counts"]["missing_declared_local_modules"],0)
        self.assertEqual(partial["counts"]["unlisted_direct_local_symbols"],0)
        self.assertEqual(partial["status"],"limited_evidence")
        invalid=self.import_call([("demo.core","def bad("),("demo.client","from demo.core import x")])
        self.assertEqual(invalid["counts"]["source_parse_unavailable"],1)
        self.assertEqual(invalid["counts"]["unlisted_direct_local_symbols"],0)
        self.import_call([("demo","pass"),("demo.core","pass")],expected=2)

    def test_macro_drift(self):
        a=b"#define LEVEL 1\n#define F(x) ((x)+1)\n#define "+CANARY.encode()+b" old\n"
        b=b"#define LEVEL 2\n#define F(x,y) ((x)+(y))\n#define EXTRA\n"
        r=self.invoke("effective-macro-drift",a,b)
        self.assertEqual(r["counts"]["recorded_declaration_changed"],2)
        self.assertEqual(r["counts"]["only_listed_before"],1)
        self.assertEqual(r["counts"]["only_listed_after"],1)
        self.assertEqual(self.invoke("effective-macro-drift",a,a)["review_observations"],0)
        self.invoke("effective-macro-drift",a,b"#define LEVEL 1\n#define LEVEL 2\n",expected=2)

    @staticmethod
    def dwarf(size:int,offset:int,alignment:int|None=8,bitfield=False):
        align=f"    <2f>   DW_AT_alignment : (data1) {alignment}\n" if alignment is not None else ""
        bit="    <3f> DW_AT_bit_size : (data1) 2\n" if bitfield else ""
        return (" <0><10>: Abbrev Number: 1 (DW_TAG_compile_unit)\n"
            " <1><20>: Abbrev Number: 2 (DW_TAG_structure_type)\n"
            f"    <21>   DW_AT_name : (strp) (offset: 0x2): {CANARY}\n"
            f"    <22>   DW_AT_byte_size : (data1) {size}\n"+align+
            " <2><30>: Abbrev Number: 3 (DW_TAG_member)\n"
            "    <31>   DW_AT_name : (string) field\n"
            f"    <32>   DW_AT_data_member_location : (data1) {offset}\n"+bit+
            " <2><40>: Abbrev Number: 0\n"
            " <1><41>: Abbrev Number: 0\n").encode()

    def test_layout(self):
        a=self.dwarf(8,4);b=self.dwarf(16,8,16)
        r=self.invoke("compiler-record-layout",a,b)
        self.assertEqual(r["counts"]["paired_layouts_with_observed_change"],1)
        self.assertEqual(r["details"][0]["common_members_with_changed_byte_offset"],1)
        self.assertEqual(r["details"][0]["after_size_bytes"],16)
        self.assertEqual(self.invoke("compiler-record-layout",a,a)["counts"]["paired_layouts_with_observed_change"],0)
        uncertain=self.invoke("compiler-record-layout",a,self.dwarf(16,8,None))
        self.assertEqual(uncertain["status"],"limited_evidence")
        bit=self.invoke("compiler-record-layout",a,self.dwarf(16,8,8,True))
        self.assertEqual(bit["counts"]["paired_layouts"],0)
        self.assertEqual(bit["status"],"limited_evidence")
        duplicate=self.invoke("compiler-record-layout",a,a+a)
        self.assertEqual(duplicate["counts"]["paired_layouts"],0)
        malformed=a.replace(b" <2><30>",b" <9><30>")
        self.invoke("compiler-record-layout",a,malformed,expected=2)

    def test_layout_explicit_termination_required(self):
        a=self.dwarf(8,4)
        # Drop the structure's explicit null marker even though the unit
        # remains terminated; a shallower record must not substitute.
        missing_child=a.replace(b" <2><40>: Abbrev Number: 0\n",b"")
        missing_unit=a.replace(b" <1><41>: Abbrev Number: 0\n",b"")
        extra=a.replace(b" <1><41>",b" <2><41>")
        malformed_null=a.replace(b"<2><40>: Abbrev Number: 0",b"<2><40>: Abbrev Number: invalid")
        for candidate in (missing_child,missing_unit,extra,malformed_null,
                          a.replace(b" <1><41>: Abbrev Number: 0\n",b"")+a,
                          a+b"  Compilation Unit @ offset 0x42:\n"):
            self.invoke("compiler-record-layout",a,candidate,expected=2)

    def test_actual_native_layout_mid_member_truncation(self):
        a=(ROOT/"examples/native-source-later/layout-after.txt").read_bytes()
        # Stop at the first member's location, preserving the newline. Both
        # a second member and the list terminator exist in the real receipt.
        rows=a.splitlines(keepends=True)
        cut=next(i+1 for i,line in enumerate(rows) if b"DW_AT_data_member_location" in line)
        self.assertGreater(len(rows),cut+2)
        self.invoke("compiler-record-layout",a,b"".join(rows[:cut]),expected=2)
        self.assertEqual(self.invoke("compiler-record-layout",a,a)["counts"]["paired_layouts_with_observed_change"],0)

    def test_stack_estimates(self):
        a=f"src.c:1:2:{CANARY}\t16\tstatic\n";b=f"src.c:4:2:{CANARY}\t64\tstatic\n"
        r=self.invoke("compiler-stack-usage",a,b)
        self.assertEqual(r["counts"]["paired_stack_estimate_or_kind_changed"],1)
        self.assertEqual(r["details"][0]["comparable_reported_byte_delta"],48)
        r=self.invoke("compiler-stack-usage",a,b,scope=False)
        self.assertIsNone(r["counts"]["paired_function_receipts"])
        self.assertIsNone(r["counts"]["paired_stack_estimate_or_kind_changed"])
        self.assertEqual(r["counts"]["before_unique_function_receipts"],1)
        self.assertEqual(r["review_observations"],0)
        q=self.invoke("compiler-stack-usage",a,b.replace("static","dynamic"))
        self.assertIsNone(q["details"][0]["comparable_reported_byte_delta"])
        self.assertEqual(q["counts"]["paired_candidate_unbounded_dynamic_kind"],1)
        self.assertEqual(self.invoke("compiler-stack-usage",a,a)["review_observations"],0)
        self.invoke("compiler-stack-usage",a,b.replace("64","-1"),expected=2)
        self.assertEqual(self.invoke("compiler-stack-usage",a,a+a)["status"],"limited_evidence")

    def test_native_comparison_requires_scope_attestation(self):
        ex=ROOT/"examples/native-source-later"
        for route,prefix,keys,individual in (
            ("effective-macro-drift","macros",("recorded_declaration_changed","same_recorded_declaration","only_listed_after","only_listed_before"),"before_listed_macros"),
            ("compiler-record-layout","layout",("paired_layouts","paired_layouts_with_observed_change","unpaired_record_layouts","paired_layout_alignment_unverified"),"before_supported_unique_layouts"),
            ("compiler-stack-usage","stack",("paired_function_receipts","unpaired_function_receipts","paired_stack_estimate_or_kind_changed","paired_candidate_unbounded_dynamic_kind"),"before_unique_function_receipts"),
        ):
            a,b=((ex/f"{prefix}-{side}.txt").read_bytes() for side in ("before","after"))
            output=self.invoke(route,a,b,scope=False)
            self.assertEqual(output["status"],"limited_evidence")
            self.assertEqual(output["review_observations"],0)
            self.assertGreater(output["counts"][individual],0)
            for key in keys:self.assertIsNone(output["counts"][key])
            self.assertTrue(all("pairing_scope_not_attested" in row["code"] for row in output["details"]))
            self.assertGreater(self.invoke(route,a,b)["review_observations"],0)

    def test_vectorization(self):
        a=f"src.c:4:2: optimized: loop vectorized using 16 byte vectors {CANARY}\n"
        b=f"src.c:4:2: missed: couldn't vectorize loop {CANARY}\n"
        r=self.invoke("compiler-vectorization-outcomes",a,b)
        self.assertEqual(r["counts"]["paired_locations_with_changed_record_categories"],1)
        self.assertEqual(r["details"][0]["after_missed_records"],1)
        self.assertEqual(self.invoke("compiler-vectorization-outcomes",a,a)["review_observations"],0)
        self.assertIsNone(self.invoke("compiler-vectorization-outcomes",a,b,scope=False)["counts"]["paired_locations"])
        q=self.invoke("compiler-vectorization-outcomes",a,f"unsupported {CANARY}\n")
        self.assertEqual(q["status"],"limited_evidence")
        self.invoke("compiler-vectorization-outcomes",a,b"\0",expected=2)

    @unittest.skipUnless(shutil.which("git"),"native Git unavailable")
    def test_native_git(self):
        receipts=git_receipts(self.folder)
        r=self.invoke("stash-layer-inventory",*[receipts[n] for n in ("stash-meta.bin","stash-index.bin","stash-working.bin","stash-untracked.bin")])
        self.assertEqual(r["counts"]["staged_path_records"],1)
        self.assertEqual(r["counts"]["unstaged_path_records"],2)
        self.assertEqual(r["counts"]["untracked_path_records"],1)
        q=self.invoke("remerge-resolution-review",receipts["merge-meta.bin"],receipts["merge-remerge.bin"])
        self.assertEqual(q["counts"]["listed_remerge_changed_paths"],1)
        self.assertGreater(q["counts"]["listed_removed_line_records"],0)

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("readelf"),"native compiler/binutils unavailable")
    def test_native_compiler(self):
        receipts=compiler_receipts(self.folder)
        r=self.invoke("effective-macro-drift",receipts["macros-before.txt"],receipts["macros-after.txt"])
        self.assertGreaterEqual(r["counts"]["recorded_declaration_changed"],1)
        d=self.invoke("compiler-record-layout",receipts["layout-before.txt"],receipts["layout-after.txt"])
        self.assertGreaterEqual(d["counts"]["paired_layouts_with_observed_change"],1)
        self.assertEqual(d["details"][0]["before_size_bytes"],8)
        self.assertEqual(d["details"][0]["after_size_bytes"],16)
        s=self.invoke("compiler-stack-usage",receipts["stack-before.txt"],receipts["stack-after.txt"])
        self.assertGreaterEqual(s["counts"]["paired_stack_estimate_or_kind_changed"],1)
        v=self.invoke("compiler-vectorization-outcomes",receipts["vector-before.txt"],receipts["vector-after.txt"])
        self.assertGreaterEqual(v["counts"]["before_optimized_record_rows"],1)
        self.assertGreaterEqual(v["counts"]["after_missed_record_rows"],1)

    def test_checked_in_examples_and_catalog(self):
        from coverwhy_native_source_later.__main__ import LIMITS
        cat=json.loads((ROOT/"docs/native-source-later-catalog.json").read_text())
        self.assertEqual(cat["public_route_count"],7)
        self.assertEqual({x["workflow"] for x in cat["workflows"]},set(LIMITS))
        for row in cat["workflows"]:
            key=row["workflow"];self.assertEqual(row["limits"],LIMITS[key])
            props=[ROOT/"examples/native-source-later"/f for f in row["examples"]]
            if key=="local-import-contracts":
                self.import_call([("demo.core",props[1].read_text()),("demo.client",props[2].read_text())],
                                 [("demo",props[0].read_text())])
            else:self.invoke(key,*(p.read_bytes() for p in props))

    def test_catalog_arg_privacy(self):
        from coverwhy_native_source_later.__main__ import LIMITS
        self.assertEqual(len(LIMITS),7)
        t=subprocess.run([sys.executable,"-B","-m","coverwhy_native_source_later",CANARY],cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(t.returncode,2);self.assertNotIn(CANARY,t.stderr+t.stdout)

if __name__=="__main__":unittest.main()
