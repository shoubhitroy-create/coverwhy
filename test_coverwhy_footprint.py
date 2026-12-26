"""Footprint evidence import, accounting, matching and adversarial cases."""
import errno
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from coverwhy_footprint import (
    InputError, MAX_BYTES, MAX_FILES, MAX_MODULES, MAX_TOTAL, attach_measurements,
    compare, parse_json, parse_snapshot, read_saved, summary,
)


def out(size=100, inputs=None, entry=None):
    row={"bytes":size,"inputs":{k:{"bytesInOutput":v} for k,v in (inputs or {}).items()},"exports":[]}
    if entry is not None:
        row["entryPoint"]=entry
    return row


def es(outputs=None, inputs=None):
    if outputs is None:
        outputs={"dist/app.js":out(100,{"src/app.js":70},"src/app.js")}
    if inputs is None:
        inputs={"src/app.js":90}
    return parse_snapshot({"inputs":{name:{"bytes":size,"imports":[]} for name,size in inputs.items()},
                           "outputs":outputs},"esbuild")


def f(path,size,gz=None):
    row={"path":path,"bytes":size}
    if gz is not None:
        row["gzip_bytes"]=gz
    return row


def man(*rows, scope="release",complete=True,profile=None):
    root={"schema":"coverwhy-footprint-manifest-v1","scope":scope,"complete":complete,"files":list(rows)}
    if profile is not None:
        root["gzip"]={"algorithm":"gzip","mode":"per-file","measured":True,"profile":profile}
    return parse_snapshot(root,"manifest")


class InputTests(unittest.TestCase):
    def test_explicit_schema_missing_fields(self):
        for payload in (None,[],{},{"inputs":{}},{"outputs":{}},{"inputs":{},"outputs":None}):
            with self.subTest(payload=payload),self.assertRaises(InputError):
                parse_snapshot(payload,"esbuild")
        with self.assertRaises(InputError):
            parse_snapshot({"files":[]},"manifest")
        with self.assertRaises(InputError):
            parse_snapshot({},"unknown")

    def test_json_duplicate_keys_and_nonfinite_numbers(self):
        for raw in (b'{"inputs":{},"inputs":{}}',b'{"x":NaN}',b'{"x":Infinity}',
                    b'{"x":1e9999}',b'{"x":999999999999999999999}',b'['*65+b']'*65,b'\xff',b'{"x":}'):
            with self.subTest(raw=raw[:50]),self.assertRaises(InputError):
                parse_json(raw)
        value={"x":"["*1000+'\\"'+"}"*1000}
        self.assertEqual(parse_json(json.dumps(value).encode()),value)

    def test_bounds(self):
        with self.assertRaises(InputError):
            parse_json(b" "*(MAX_BYTES+1))
        with self.assertRaises(InputError):
            man(*([f("x",1)]*(MAX_FILES+1)))
        with self.assertRaises(InputError):
            es({}, {str(i):1 for i in range(MAX_MODULES+1)})
        with self.assertRaises(InputError):
            man(f("x"*2049,1))

    def test_sizes_not_float_bool_string_negative_or_overflow(self):
        for value in (-1,True,12.0,"12",MAX_TOTAL+1):
            with self.subTest(value=value),self.assertRaises(InputError):
                man(f("file",value))
            with self.subTest(esbuild=value),self.assertRaises(InputError):
                es({"file":out(value)}, {})
        with self.assertRaises(InputError):
            man(f("a",MAX_TOTAL),f("b",1))
        with self.assertRaises(InputError):
            es({"a":out(MAX_TOTAL),"b":out(1)},{})

    def test_safe_manifest_paths_and_duplicates(self):
        for path in ("/absolute","../traversal","a/../b","a//b","./x","a\\b","C:/path",
                     "a:stream","a/","a/..","a/x.","a/x ","a\x00b","https://example.test"):
            with self.subTest(path=path),self.assertRaises(InputError):
                man(f(path,1))
        with self.assertRaises(InputError):
            man(f("same",1),f("same",10))

    def test_esbuild_alias_paths_rejected_but_exact_names_preserved(self):
        for names in (("dist/x","dist/./x"),("dist/x","dist/a/../x"),("dist/x","dist\\x")):
            with self.subTest(names=names),self.assertRaises(InputError):
                es({name:out() for name in names},{})
        a=es({"dist/file.js":out()}, {})
        b=es({"dist/File.js":out()}, {})
        r=compare(a,b)["comparison"]
        self.assertEqual(r["raw_file_presence"]["both"]["count"],0)

    def test_only_local_regular_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"x.json"
            path.write_text('{"inputs":{},"outputs":{}}')
            self.assertEqual(read_saved(str(path))["inputs"],{})
            for bad in ("http://example.test",str(Path(temp)),str(Path(temp)/"missing")):
                with self.subTest(bad=bad),self.assertRaises(InputError):
                    read_saved(bad)
            link=Path(temp)/"link.json"
            try:
                link.symlink_to(path)
            except OSError:
                return
            with self.assertRaises(InputError):
                read_saved(str(link))


class EsbuildTests(unittest.TestCase):
    def test_exact_attribution_and_unassigned_including_maps(self):
        s=es({"dist/app.js":out(100,{"src/app.js":70},"src/app.js"),
              "dist/app.js.map":out(80)},{"src/app.js":90})
        r=summary(s)
        self.assertEqual(r["raw_bytes"],180)
        self.assertEqual(r["attribution"]["input_bytes_in_outputs"],70)
        self.assertEqual(r["attribution"]["unassigned_output_bytes"],110)
        self.assertEqual(r["modules"]["largest_emitted_inputs"][0]["source_bytes"],90)
        self.assertEqual(r["modules"]["largest_emitted_inputs"][0]["emitted_bytes"],70)

    def test_shared_input_emitted_in_multiple_chunks_not_counted_as_unique_source(self):
        s=es({"a.js":out(100,{"node_modules/pkg/main.js":50}),
              "b.js":out(80,{"node_modules/pkg/main.js":40})},{"node_modules/pkg/main.js":1000})
        r=summary(s)
        self.assertEqual(r["raw_bytes"],180)
        row=r["modules"]["largest_emitted_inputs"][0]
        self.assertEqual(row["emitted_bytes"],90)
        self.assertEqual(row["source_bytes"],1000)
        self.assertEqual(row["outputs_with_nonzero_attribution"],2)
        self.assertEqual(row["category"],"node_modules_path")

    def test_reject_missing_undeclared_or_excessattribution(self):
        for outputs in ({"a.js":out(10,{"src/app.js":11})},{"a.js":out(10,{"x.js":1})},
                        {"a.js":{"bytes":1}}, {"a.js":out(10,{"src/app.js":-1})},
                        {"a.js":out(10,{"src/app.js":1},"x.js")}):
            with self.subTest(outputs=outputs),self.assertRaises(InputError):
                es(outputs)

    def test_source_input_without_emission_is_not_raw_output(self):
        s=es({"file.js":out(10,{"src/main.js":5})},{"src/main.js":100,"src/unused.js":9999})
        r=summary(s)
        self.assertEqual(r["raw_bytes"],10)
        self.assertEqual(r["modules"]["listed_inputs"],2)
        self.assertEqual(r["modules"]["inputs_with_emitted_bytes"],1)

    def test_module_and_residual_delta_reconcile_raw_total(self):
        a=es({"index.js":out(100,{"src/app.js":80})},{"src/app.js":100})
        b=es({"index.js":out(140,{"src/app.js":100,"src/new.js":10}),
              "index.js.map":out(20)},{"src/app.js":200,"src/new.js":10})
        r=compare(a,b)["comparison"]
        self.assertEqual(r["raw_attribution_accounting"],{"input_attributed_delta_bytes":30,
                         "unassigned_output_delta_bytes":30,"raw_delta_bytes":60})
        self.assertEqual(r["module_changes"]["largest_growth"][0]["emitted_delta_bytes"],20)
        self.assertEqual(r["raw_category_changes"][0]["category"],"script")

    def test_hash_renames_stay_unmatched_even_same_entrypoint(self):
        a=es({"dist/chunk-A.js":out(50,{"src/app.js":40},"src/app.js")})
        b=es({"dist/chunk-B.js":out(60,{"src/app.js":45},"src/app.js")})
        r=compare(a,b)["comparison"]
        self.assertEqual(r["raw_file_presence"]["both"]["count"],0)
        self.assertEqual(r["raw_file_presence"]["only_before"]["net_delta_bytes"],-50)
        self.assertEqual(r["raw_file_presence"]["only_after"]["net_delta_bytes"],60)
        self.assertEqual(r["module_changes"]["largest_growth"][0]["emitted_delta_bytes"],5)
        self.assertEqual(r["entry_point_rename_candidates"]["rows"][0]["status"],"unique_entry_point_candidate")

    def test_multi_output_entrypoint_ambiguity(self):
        a=es({"a.js":out(10,{},"src/app.js"),"b.js":out(10,{},"src/app.js")})
        b=es({"c.js":out(12,{},"src/app.js")})
        r=compare(a,b)["comparison"]
        self.assertEqual(r["entry_point_rename_candidates"]["rows"][0]["status"],"ambiguous_entry_point_candidates")

    def test_manifest_does_not_invent_module_attribution(self):
        r=compare(man(f("x.js",1)),man(f("x.js",2)))["comparison"]
        self.assertIsNone(r["module_changes"])
        self.assertIsNone(r["raw_attribution_accounting"])


class ManifestTests(unittest.TestCase):
    def test_added_removed_resized_exact_accounting(self):
        a=man(f("a.js",10),f("b.js",20),f("old.css",30),f("same",0))
        b=man(f("a.js",30),f("b.js",10),f("new.css",15),f("same",0))
        r=compare(a,b)["comparison"]
        self.assertEqual(r["raw_delta_bytes"],-5)
        self.assertEqual(r["raw_file_presence"],{"both":{"count":3,"net_delta_bytes":10},
                                                 "only_before":{"count":1,"net_delta_bytes":-30},
                                                 "only_after":{"count":1,"net_delta_bytes":15}})
        self.assertEqual(r["matched_raw_resize"]["count"],2)
        self.assertEqual(r["matched_raw_resize"]["growth_bytes"],20)
        self.assertEqual(r["matched_raw_resize"]["shrink_bytes"],-10)

    def test_scope_mismatch_blocks_deltas(self):
        r=compare(man(f("x",1),scope="web"),man(f("x",3),scope="server"))
        self.assertEqual(r["status"],"incompatible_declared_scopes")
        self.assertIsNone(r["comparison"])
        self.assertEqual(r["after"]["raw_bytes"],3)

    def test_partial_scope_qualified_budget(self):
        a=man(f("x",10),complete=False)
        self.assertEqual(summary(a,raw_budget=20)["raw_budget"]["status"],"inconclusive_partial_scope")
        self.assertEqual(summary(a,raw_budget=5)["raw_budget"]["status"],"listed_over_budget")
        r=compare(a,man(f("x",20)))
        self.assertIn("partial",r["scope_note"])

    def test_exact_integer_near_js_safe_max(self):
        a=man(f("a",MAX_TOTAL-1))
        b=man(f("a",MAX_TOTAL))
        self.assertEqual(compare(a,b)["comparison"]["raw_delta_bytes"],1)

    def test_randomized_file_change_reconciliation(self):
        rng=random.Random(987)
        for _ in range(100):
            old={f"f/{i}.js":rng.randrange(1000) for i in range(10) if rng.randrange(2)}
            new={f"f/{i}.js":rng.randrange(1000) for i in range(10) if rng.randrange(2)}
            r=compare(man(*(f(k,v) for k,v in old.items())),man(*(f(k,v) for k,v in new.items())))["comparison"]
            self.assertEqual(r["raw_delta_bytes"],sum(new.values())-sum(old.values()))
            self.assertEqual(sum(v["net_delta_bytes"] for v in r["raw_file_presence"].values()),r["raw_delta_bytes"])
            self.assertEqual(sum(x["raw_delta_bytes"] for x in r["raw_category_changes"]),r["raw_delta_bytes"])

    def test_rank_growth_shrink_bounded(self):
        a=man(*(f(str(i),100) for i in range(50)))
        b=man(*(f(str(i),100+i) for i in range(50)))
        r=compare(a,b)["comparison"]["raw_file_changes"]
        self.assertEqual(r["growth_count"],49)
        self.assertEqual(len(r["largest_growth"]),20)
        self.assertEqual(r["largest_growth"][0]["raw_delta_bytes"],49)


class GzipTests(unittest.TestCase):
    def test_measured_per_file_compatible_profile_and_budget(self):
        a=man(f("x",100,70),f("y",1,21),profile="gzip9")
        b=man(f("x",150,80),f("y",1,21),profile="gzip9")
        r=compare(a,b,raw_budget=200,gzip_budget=100)
        self.assertEqual(r["comparison"]["raw_delta_bytes"],50)
        self.assertEqual(r["comparison"]["gzip"]["delta_bytes"],10)
        self.assertEqual(r["after"]["gzip_budget"]["status"],"listed_over_budget")
        self.assertEqual(r["after"]["raw_budget"]["status"],"listed_within_budget")

    def test_incompatible_profile_partial_missing_no_estimate(self):
        a=man(f("x",100,50),profile="a")
        b=man(f("x",150,55),profile="b")
        self.assertIsNone(compare(a,b)["comparison"]["gzip"]["delta_bytes"])
        c=man(f("x",150,60),f("y",1),profile="a")
        r=summary(c,gzip_budget=100)
        self.assertEqual(r["gzip"]["status"],"partial_measurement")
        self.assertEqual(r["gzip"]["measured_subtotal_bytes"],60)
        self.assertIsNone(r["gzip"]["all_listed_files_bytes"])
        self.assertEqual(r["gzip_budget"]["status"],"unavailable_measurement")
        self.assertIsNone(compare(a,c)["comparison"]["gzip"]["delta_bytes"])
        self.assertEqual(summary(es(),gzip_budget=10)["gzip_budget"]["status"],"unavailable_measurement")

    def test_gzip_without_profile_bad_values_or_bad_descriptor(self):
        with self.assertRaises(InputError):
            man(f("x",100,50))
        for size in (0,19,-1,True,50.0):
            with self.subTest(size=size),self.assertRaises(InputError):
                man(f("x",100,size),profile="gzip")
        for descriptor in ({"algorithm":"brotli","mode":"per-file","profile":"x","measured":True},
                           {"algorithm":"gzip","mode":"archive","profile":"x","measured":True},
                           {"algorithm":"gzip","mode":"per-file","profile":"x","measured":False}):
            with self.subTest(descriptor=descriptor),self.assertRaises(InputError):
                parse_snapshot({"schema":"coverwhy-footprint-manifest-v1","scope":"x","complete":True,
                                "files":[f("x",10,25)],"gzip":descriptor},"manifest")

    def test_companion_requires_exact_list_and_raw_bytes(self):
        a=es()
        for bad in (man(f("dist/app.js",101,50),profile="gzip"),
                    man(f("dist/wrong.js",100,50),profile="gzip"),
                    man(f("dist/app.js",100,50),profile="gzip",complete=False)):
            with self.subTest(bad=bad),self.assertRaises(InputError):
                attach_measurements(a,bad)
            self.assertIsNone(a.gzip_total)
        attach_measurements(a,man(f("dist/app.js",100,50),profile="gzip"))
        self.assertEqual(a.gzip_total,50)
        self.assertEqual(summary(a)["gzip"]["measured_files"],1)

    def test_gzip_greater_than_raw_is_possible(self):
        r=summary(man(f("tiny",1,21),profile="gzip"))
        self.assertEqual(r["gzip"]["all_listed_files_bytes"],21)


class PrivacyCliTests(unittest.TestCase):
    def test_default_report_no_private_paths_scopes_or_profiles(self):
        secret="PRIVATE_PACKAGE"
        a=man(f(f"{secret}/app.js",100,60),scope=secret,profile=secret)
        b=man(f(f"{secret}/app.js",120,65),scope=secret,profile=secret)
        self.assertNotIn(secret,json.dumps(compare(a,b)))
        self.assertIn(secret,json.dumps(compare(a,b,show_paths=True)))
        r=es({f"{secret}.js":out(100,{secret:80},secret)},{secret:90})
        self.assertNotIn(secret,json.dumps(summary(r)))

    def test_cli_no_default_gate_and_stdin_json(self):
        before={"schema":"coverwhy-footprint-manifest-v1","scope":"x","complete":True,"files":[f("x",1)]}
        after={**before,"files":[f("x",2)]}
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_footprint.py")),"--format","manifest","--json","--raw-budget","1"]
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"before.json"
            path.write_text(json.dumps(before))
            p=subprocess.run(args+[str(path),"-"],input=json.dumps(after).encode(),capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)["after"]["raw_budget"]["status"],"listed_over_budget")

    def test_parse_error_safe(self):
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_footprint.py")),"--format","esbuild","-"]
        p=subprocess.run(args,input=b'{"SECRET_TOKEN":bad}',capture_output=True)
        self.assertEqual(p.returncode,2)
        self.assertNotIn(b"SECRET_TOKEN",p.stderr)
        self.assertNotIn(b"Traceback",p.stderr)

    def test_broken_pipe(self):
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_footprint.py")),"--format","esbuild","-","--json"]
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None  # read end remains closed; do not start a reader thread on it
        _,err=proc.communicate(input=b'{"inputs":{},"outputs":{}}',timeout=10)
        self.assertEqual(proc.returncode,0,err)
        self.assertNotIn(b"BrokenPipeError",err)
        self.assertNotIn(b"Traceback",err)


    def test_windows_pipe_error_classification_is_not_general_output_success(self):
        import coverwhy_footprint as module
        with patch.object(module.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated closed Windows CRT pipe")
            self.assertTrue(module._broken_stdout_error(err, True))
            self.assertFalse(module._broken_stdout_error(err, False))
            self.assertFalse(module._broken_stdout_error(OSError(errno.ENOSPC, "disk full"), True))
        self.assertTrue(module._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_failed_buffer_is_quarantined_even_when_redirect_does_not_fix_it(self):
        import coverwhy_footprint as module
        stale = Mock()
        stale.fileno.return_value = 1
        stale.flush.side_effect = OSError(errno.EINVAL, "simulated persistent Windows buffer")
        stale.close.side_effect = OSError(errno.EINVAL, "simulated bad handle")
        sink = Mock()
        sink.fileno.return_value = 9
        with patch.object(module.sys, "stdout", stale), patch.object(module.sys, "__stdout__", stale), \
                patch("coverwhy_safe_output.open", return_value=sink, create=True), \
                patch.object(module.os, "dup2") as redirect:
            module._discard_failed_stdout()
            redirect.assert_called_once_with(9, 1)
            stale.flush.assert_called_once()
            stale.close.assert_called_once()
            self.assertIs(module.sys.stdout, sink)
            self.assertIs(module.sys.__stdout__, sink)

    def test_ordinary_output_failure_remains_error(self):
        import coverwhy_footprint as module
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "saved.json"
            path.write_text(json.dumps({"inputs":{},"outputs":{}}))
            # Python 3.14 argparse probes stdout's real descriptor for color
            # support before reaching the deliberately failing report write.
            broken = Mock(spec=io.TextIOBase)
            broken.fileno.return_value = 1
            broken.isatty.return_value = False
            broken.encoding = "utf-8"
            broken.write.side_effect = OSError(errno.ENOSPC, "simulated full output")
            with patch.object(module.sys, "stdout", broken), patch.object(module.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(module, "_stdout_is_pipe", return_value=False), \
                    patch.object(module, "_discard_failed_stdout") as discard:
                code = module.main(["--format", "esbuild", str(path)])
                self.assertEqual(code, 2)
                self.assertIn("Cannot write report output", errors.getvalue())
                discard.assert_called_once()


if __name__ == "__main__":
    unittest.main()
