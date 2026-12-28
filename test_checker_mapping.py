"""Focused tests for the inert declarative checker adapter.

These JSON shapes model documented native producer fields; they are not
claims to be captured outputs of those producers.
"""
import json
import unittest
from unittest.mock import patch

from coverwhy_checker_mapping import ERROR, map_checker_report, validate_checker_mapping
from coverwhy_custom_quality import decode_custom_quality
from coverwhy_quality import MAX_COORD, QualityError


def encode(value):
    return json.dumps(value).encode()


def field(*path, optional=False):
    return {"path": list(path), "allow_missing": optional}


def mapping():
    return {
        "schema": "coverwhy-checker-map-v1", "tool": {"id": "pyright", "version": "1.1.400"},
        "rows": ["generalDiagnostics"], "fields": {
            "path": field("file"), "line": field("range", "start", "line"),
            "column": field("range", "start", "character"),
            "end_line": field("range", "end", "line"),
            "end_column": field("range", "end", "character"),
            "code": field("rule", optional=True), "severity": field("severity"),
            "message": field("message"),
        }, "coordinate_system": {"line_base": 0, "column_base": 0, "end": "exclusive"},
        "report_root": "/repo", "normalize_separators": False,
        "severity_map": {"error": "error", "warning": "warning", "information": "info"},
        "analyzed_files": None,
    }


def diagnostic(path="/repo/app.py", **kw):
    result = {"file": path, "severity": "error", "message": "Sensitive fixture message",
              "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 3}},
              "rule": "reportAssignmentType"}
    result.update(kw)
    return result


class CheckerMapping(unittest.TestCase):
    def map(self, rows, cfg=None, **kwargs):
        return map_checker_report(encode({"generalDiagnostics": rows, **kwargs}), encode(cfg or mapping()))

    def rejected(self, rows, cfg=None, **kwargs):
        with self.assertRaisesRegex(QualityError, "^" + ERROR.replace(".", r"\.") + "$"):
            self.map(rows, cfg, **kwargs)

    def test_nested_zero_based_pyright_shape(self):
        value = self.map([diagnostic()])
        d = decode_custom_quality(value)
        self.assertEqual(d.report.producer, "custom:pyright")
        self.assertIsNone(d.source_revision)
        self.assertIsNone(d.configuration_sha256)
        self.assertFalse(d.report.complete)
        finding, = d.report.findings
        self.assertEqual((finding.source, finding.line, finding.column, finding.end_line, finding.end_column),
                         (("", "app.py"), 2, 1, 2, 4))
        self.assertEqual((finding.rule, finding.level), ("reportAssignmentType", "error"))

    def test_flat_one_based_hadolint_shape(self):
        cfg = mapping()
        cfg.update(tool={"id": "hadolint", "version": "2.12"}, rows=[], report_root=None,
                   severity_map={"warning":"warning", "style":"note"},
                   coordinate_system={"line_base":1,"column_base":1,"end":"exclusive"})
        cfg["fields"] = dict(path=field("file"), line=field("line"), column=field("column"),
                             end_line=None, end_column=None, code=field("code"),
                             severity=field("level"), message=field("message"))
        payload = map_checker_report(encode([{"file":"Dockerfile","line":2,"column":1,
                                              "code":"DL3008","level":"warning","message":"pin package"}]),
                                     encode(cfg))
        d = decode_custom_quality(payload)
        f, = d.report.findings
        self.assertEqual((f.source, f.line, f.column, f.end_line), (("", "Dockerfile"),2,1,None))
        self.assertFalse(d.report.complete)

    def test_empty_and_inventory_cannot_certify_complete(self):
        cfg = mapping()
        cfg["analyzed_files"] = ["analyzed"]
        d = decode_custom_quality(self.map([], cfg, analyzed=["/repo/app.py"]))
        self.assertEqual(d.report.inventory, frozenset({("", "app.py")}))
        self.assertFalse(d.report.complete)
        self.assertFalse(json.loads(self.map([], cfg, analyzed=[]))["scope"]["complete"])

    def test_optional_missing_is_explicit_never_type_coercion(self):
        row = diagnostic()
        del row["rule"]
        self.assertIsNone(decode_custom_quality(self.map([row])).report.findings[0].rule)
        cfg = mapping()
        cfg["fields"]["code"]["allow_missing"] = False
        self.rejected([row], cfg)
        row = diagnostic(rule=123)
        self.rejected([row])
        self.rejected([diagnostic(range=None)])
        row = diagnostic()
        del row["message"]
        self.rejected([row])

    def test_required_selector_and_strict_mapping_keys(self):
        for mutate in (
            lambda c:c.update(scope={"complete":True}),
            lambda c:c["fields"].update(path=None),
            lambda c:c["fields"]["path"].update(allow_missing=True),
            lambda c:c["fields"]["line"].update(path=["file"]),  # conflicting selectors
            lambda c:c.update(rows="$.generalDiagnostics"),
            lambda c:c.update(rows=["generalDiagnostics","*"]),
            lambda c:c.update(rows=[True]),
            lambda c:c.update(rows=["x"]*17),
            lambda c:c.update(rows=[-1]),
            lambda c:c["tool"].update(module="os"),
            lambda c:c["tool"].update(id="PYRIGHT"),
            lambda c:c["coordinate_system"].update(end="inclusive"),
            lambda c:c["coordinate_system"].update(line_base=True),
        ):
            with self.subTest(mutate=mutate):
                cfg = mapping()
                mutate(cfg)
                self.rejected([diagnostic()],cfg)

    def test_pure_mapping_preflight_does_not_access_report(self):
        with patch("coverwhy_checker_mapping._lookup", side_effect=AssertionError("lookup forbidden")):
            self.assertIsNone(validate_checker_mapping(encode(mapping())))
        # Validation passes regardless of whether the eventual report has the
        # expected schema. Runtime validation still rejects a missing array.
        with self.assertRaises(QualityError):
            map_checker_report(encode({}), encode(mapping()))

    def test_preflight_rejects_malformed_map_before_checker_run(self):
        for mutate in (
            lambda c: c["tool"].update(id="NOPE"),
            lambda c: c["tool"].update(version=""),
            lambda c: c.update(rows="$.not.a.literal.selector"),
            lambda c: c["coordinate_system"].update(line_base=True),
            lambda c: c["fields"]["message"].update(allow_missing=True),
            lambda c: c.update(report_root="/repo/../elsewhere"),
            lambda c: c["severity_map"].update(error="fatal"),
            lambda c: c.update(scope={"complete":True}),
        ):
            with self.subTest(mutate=mutate):
                cfg=mapping()
                mutate(cfg)
                with self.assertRaises(QualityError) as exc:
                    validate_checker_mapping(encode(cfg))
                self.assertEqual(str(exc.exception),ERROR)
                with self.assertRaises(QualityError):
                    map_checker_report(encode({"generalDiagnostics":[]}),encode(cfg))
        for bad in (b"",b'{"schema":1,"schema":2}', b"x"*65537):
            with self.assertRaises(QualityError):
                validate_checker_mapping(bad)

    def test_literal_index_selector(self):
        cfg = mapping()
        cfg["rows"] = ["runs",0,"diagnostics"]
        report = {"runs":[{"diagnostics":[diagnostic()]}]}
        self.assertEqual(len(decode_custom_quality(map_checker_report(encode(report),encode(cfg))).report.findings),1)
        cfg["rows"][1] = 1
        self.rejected([diagnostic()], cfg)

    def test_coordinates_bounds_boolean_and_location_order(self):
        for line in (True,-1,MAX_COORD,1.5,"1"):
            with self.subTest(line=line):
                row = diagnostic()
                row["range"]["start"]["line"] = line
                self.rejected([row])
        row=diagnostic()
        row["range"]["end"]["character"]=-1
        self.rejected([row])
        row=diagnostic()
        row["range"]["end"]["line"]=0
        self.rejected([row])
        row=diagnostic()
        row["range"]["start"]["line"]=None
        self.rejected([row])

    def test_severity_mapping_is_exact(self):
        self.rejected([diagnostic(severity="unknown")])
        self.rejected([diagnostic(severity=1)])
        cfg=mapping()
        cfg["severity_map"]["error"]="fatal"
        self.rejected([diagnostic()],cfg)
        cfg=mapping()
        cfg["severity_map"]={}
        self.rejected([diagnostic()],cfg)

    def test_path_stripping_and_separator_opt_in(self):
        cfg=mapping()
        cfg.update(report_root="C:/build",normalize_separators=True)
        f,=decode_custom_quality(self.map([diagnostic(chr(92).join(("C:","build","src","app.py")))],cfg)).report.findings
        self.assertEqual(f.source,("", "src/app.py"))
        cfg["normalize_separators"]=False
        self.rejected([diagnostic(chr(92).join(("C:","build","src","app.py")))],cfg)
        for bad in ("http://url/app.py", "file:///repo/app.py", "/repo2/app.py", "/repo/../app.py",
                    "/repo/./app.py", "/repo/dir//app.py", "/repo/app.py:stream", "C:app.py",
                    "//server/share/app.py", "/repo/aux.txt", "/repo/dir./x"):
            with self.subTest(bad=bad):
                self.rejected([diagnostic(bad)])

    def test_root_and_path_spelling_collisions_refused(self):
        for root in ("relative", "/repo/", "/repo/../private", "//server/share", "C:/x/", r"C:\\x"):
            cfg=mapping();cfg["report_root"]=root
            self.rejected([diagnostic()],cfg)
        for a,b in (("/repo/app.py","app.py"),("App.py","app.py"),("café.py","cafe\u0301.py")):
            self.rejected([diagnostic(a),diagnostic(b)])

    def test_inventory_missing_aliases_and_findings_outside(self):
        cfg=mapping();cfg["analyzed_files"]=["analyzed"]
        self.rejected([diagnostic()],cfg)
        self.rejected([diagnostic()],cfg,analyzed=["/repo/other.py"])
        self.rejected([diagnostic()],cfg,analyzed=["/repo/app.py","/repo/app.py"])
        self.rejected([diagnostic()],cfg,analyzed=["/repo/app.py","app.py"])
        d=decode_custom_quality(self.map([diagnostic()],cfg,analyzed=["/repo/app.py"]))
        self.assertFalse(d.report.complete)

    def test_duplicate_keys_depth_and_nonfinite_refused(self):
        for raw in (b'{"generalDiagnostics":[],"generalDiagnostics":[]}',
                    b'{"generalDiagnostics":[],"n":NaN}',
                    b'{"generalDiagnostics":[],"n":'+b'['*70+b']'*70+b'}'):
            with self.assertRaises(QualityError):
                map_checker_report(raw,encode(mapping()))
        with self.assertRaises(QualityError):
            map_checker_report(encode({"generalDiagnostics":[]}),b'{"schema":1,"schema":2}')

    def test_input_output_and_record_limits(self):
        with patch("coverwhy_checker_mapping.MAX_MAPPING_BYTES",8),self.assertRaises(QualityError):
            self.map([])
        with patch("coverwhy_checker_mapping.MAX_FINDINGS",1),self.assertRaises(QualityError):
            self.map([diagnostic(),diagnostic()])
        with patch("coverwhy_checker_mapping.MAX_BYTES",500),self.assertRaises(QualityError):
            # Input remains bounded but the mapped output exceeds the bound.
            cfg=mapping()
            cfg["fields"]={"path":field("f"),"message":field("m"),"line":None,"column":None,
                           "end_line":None,"end_column":None,"severity":None,"code":None}
            cfg["severity_map"]={}
            self.map([{"f":"a.py","m":"x"} for _ in range(4)],cfg)

    def test_error_text_is_fixed_and_contains_no_selected_data(self):
        row=diagnostic("secret\u0000sentinel")
        try:
            self.map([row])
        except QualityError as exc:
            self.assertEqual(str(exc),ERROR)
            self.assertNotIn("sentinel",str(exc))
        else:
            self.fail("invalid input accepted")


if __name__ == "__main__":
    unittest.main()
