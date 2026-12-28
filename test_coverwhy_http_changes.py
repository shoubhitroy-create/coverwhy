"""Private HAR comparison, exact arithmetic and malformed evidence tests."""
from decimal import Decimal
from pathlib import Path
import errno
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from coverwhy_http_changes import (
    InputError, MAX_BYTES, MAX_ENTRIES, MAX_SAFE, compare, parse_har, parse_json,
    parse_origin, read_saved, summarize,
)

BASE="https://example.test"

def entry(url=BASE+"/a",status=200,total=10,method="GET",transfer=110,content=100,body=80,phases=None):
    return {"startedDateTime":"2026-01-01T00:00:00.001Z","time":total,
            "request":{"method":method,"url":url,"headersSize":10,"bodySize":0,"headers":[],"cookies":[],"queryString":[]},
            "response":{"status":status,"headersSize":30,"bodySize":body,"content":{"size":content},
                        "_transferSize":transfer,"redirectURL":"","headers":[],"cookies":[]},
            "timings": phases if phases is not None else {"blocked":-1,"dns":-1,"connect":-1,"send":1,"wait":5,"receive":4,"ssl":-1},
            "cache":{}}

def har(*rows,pages=None):
    log={"version":"1.2","creator":{"name":"fixture","version":"1"},"entries":list(rows)}
    if pages is not None: log["pages"]=pages
    return {"log":log}

def c(*rows,pages=None):
    return parse_har(har(*rows,pages=pages))


class ParserTests(unittest.TestCase):
    def test_private_fields_never_emitted(self):
        row=entry()
        row["request"]["headers"]=[{"name":"Authorization","value":"PRIVATE_TOKEN"}]
        row["request"]["cookies"]=[{"name":"private","value":"PRIVATE_COOKIE"}]
        row["request"]["postData"]={"text":"PRIVATE_BODY"}
        row["response"]["content"]["text"]="PRIVATE_RESPONSE"
        row["serverIPAddress"]="192.0.2.1"
        text=json.dumps(summarize(c(row)))
        for private in ("PRIVATE_TOKEN","PRIVATE_COOKIE","PRIVATE_BODY","PRIVATE_RESPONSE","192.0.2.1","example.test"):
            self.assertNotIn(private,text)

    def test_bad_core_and_dates(self):
        for obj in ({},har({}),{"log":{"version":"1.1","creator":{"name":"x","version":"x"},"entries":[]}}):
            with self.subTest(obj=obj),self.assertRaises(InputError): parse_har(obj)
        for changes in ({"time":-2},{"time":True},{"time":"1"},{"startedDateTime":"2026-02-30T00:00:00Z"},
                      {"startedDateTime":"2026-01-01T00:00:00"},{"timings":None}):
            with self.subTest(changes=changes),self.assertRaises(InputError): c({**entry(),**changes})

    def test_wrong_url_method_status_and_metadata(self):
        for url in ("file:///etc/passwd","https://u:pw@example.test/a","https://example.test:99999/a",
                    "https://example.test/a\n","https://[::1","https://example.test\\a"):
            with self.subTest(url=url),self.assertRaises(InputError): c(entry(url))
        for status in (-1,99,600,False,200.0):
            with self.subTest(status=status),self.assertRaises(InputError): c(entry(status=status))
        row=entry(); row["request"]["headers"]="PRIVATE"
        with self.assertRaises(InputError): c(row)
        with self.assertRaises(InputError): c(entry(method="bad method"))

    def test_duplicate_json_nonfinite_depth(self):
        for raw in (b'{"log":{},"log":{}}',b'{"x":NaN}',b'{"x":Infinity}',b'{"x":1e99999}',
                    b'['*65+b']'*65,b'\xff',b'{"x":}'):
            with self.subTest(raw=raw[:20]),self.assertRaises(InputError): parse_json(raw)

    def test_caps_and_exact_aggregate_bytes(self):
        with self.assertRaises(InputError): parse_json(b" "*(MAX_BYTES+1))
        with self.assertRaises(InputError): c(*([entry()]*(MAX_ENTRIES+1)))
        with self.assertRaises(InputError): c(entry(transfer=MAX_SAFE),entry(transfer=1))
        for value in (-2, True,1.1,"8"):
            with self.subTest(value=value),self.assertRaises(InputError): c(entry(transfer=value))

    def test_local_file_and_link(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"a.har"; path.write_text(json.dumps(har(entry())))
            self.assertEqual(len(parse_har(read_saved(str(path))).entries),1)
            for bad in ("https://example.test/file",str(Path(temp)),str(Path(temp)/"missing")):
                with self.assertRaises(InputError): read_saved(bad)
            link=Path(temp)/"link"
            try: link.symlink_to(path)
            except OSError: return
            with self.assertRaises(InputError): read_saved(str(link))

    def test_duplicate_pages_invalid_cache_flags(self):
        with self.assertRaises(InputError): c(entry(),pages=[{"id":"a"},{"id":"a"}])
        row=entry(); row["response"]["_fromDiskCache"]="yes"
        with self.assertRaises(InputError): c(row)


class MatchingTests(unittest.TestCase):
    def test_same_total_error_endpoint_swap(self):
        a=c(entry(BASE+"/one",200),entry(BASE+"/two",500))
        b=c(entry(BASE+"/two",200),entry(BASE+"/one",500))
        r=compare(a,b)
        self.assertEqual(r["http_error_count_delta"],0)
        self.assertEqual(r["matched_status_transitions"]["http_error_appeared"],1)
        self.assertEqual(r["matched_status_transitions"]["http_error_disappeared"],1)
        self.assertEqual(r["matched_status_transitions"]["status_changed"],2)
        self.assertNotIn("example.test",json.dumps(r))

    def test_method_default_port_case_fragment(self):
        a=c(entry("HTTPS://Example.Test:443/a#part"))
        self.assertEqual(compare(a,c(entry(BASE+"/a")))["matched_requests"],1)
        self.assertEqual(compare(a,c(entry(BASE+"/a",method="POST")))["matched_requests"],0)
        self.assertEqual(compare(a,c(entry(BASE+"/A")))["matched_requests"],0)

    def test_duplicates_and_changed_query_abstain(self):
        a=c(entry(BASE+"/dup"),entry(BASE+"/dup"),entry(BASE+"/search?q=one"))
        b=c(entry(BASE+"/dup"),entry(BASE+"/dup"),entry(BASE+"/search?q=two"))
        r=compare(a,b)
        self.assertEqual(r["matched_requests"],0)
        self.assertEqual(r["duplicates"]["groups"],1)
        self.assertEqual(r["changed_query_variants"]["groups"],1)
        self.assertNotIn("q=one",json.dumps(r))

    def test_empty_query_and_order_distinct(self):
        for before,after in ((BASE+"/a",BASE+"/a?"),(BASE+"/a?x=1&y=2",BASE+"/a?y=2&x=1")):
            self.assertEqual(compare(c(entry(before)),c(entry(after)))["changed_query_variants"]["groups"],1)

    def test_body_change_limits_latency_not_status_observation(self):
        a=entry(method="POST",status=200)
        b=entry(method="POST",status=500,total=20)
        a["request"]["bodySize"]=10; b["request"]["bodySize"]=20
        r=compare(c(a),c(b))
        self.assertEqual(r["matched_status_transitions"]["http_error_appeared"],1)
        self.assertEqual(r["matched_pairs"]["rows"][0]["latency_status"],"recorded_payload_scope_changed")
        self.assertEqual(r["latency"]["comparable_pairs"],0)

    def test_no_http_response_not_http_error(self):
        r=compare(c(entry(status=200)),c(entry(status=0,total=-1)))
        self.assertEqual(r["http_error_count_delta"],0)
        self.assertEqual(r["no_http_response_count_delta"],1)
        self.assertEqual(r["matched_status_transitions"]["no_http_response_appeared"],1)


class TimingTests(unittest.TestCase):
    def test_ssl_not_added_twice(self):
        p={"blocked":0,"dns":1,"connect":3,"send":1,"wait":4,"receive":1,"ssl":2}
        r=compare(c(entry(total=10,phases=p)),c(entry(total=15,phases={**p,"wait":9})))
        self.assertNotIn("recorded_total_phase_sum_differs",r["before"]["issues"])
        row=r["latency"]["largest_increases"]["rows"][0]
        self.assertEqual(Decimal(row["observed_total_change_ms"]),5)
        self.assertEqual(row["largest_observed_additive_phase_increase"]["phase"],"wait")

    def test_unknown_timing_not_zero(self):
        r=compare(c(entry(total=-1)),c(entry(total=100)))
        row=r["matched_pairs"]["rows"][0]
        self.assertIsNone(row["observed_total_change_ms"])
        self.assertEqual(r["latency"]["comparable_pairs"],0)
        self.assertIsNone(row["phase_changes"]["dns"]["observed_change_ms"])

    def test_exact_decimal_timing(self):
        a=c(entry(BASE+"/x",total=Decimal("0.100000000000001")),entry(BASE+"/y",total=1))
        b=c(entry(BASE+"/x",total=Decimal("0.300000000000001")),entry(BASE+"/y",total=4))
        r=compare(a,b)
        self.assertEqual(r["latency"]["largest_increases"]["rows"][0]["before_slot"],2)
        self.assertEqual(Decimal(r["latency"]["largest_increases"]["rows"][1]["observed_total_change_ms"]),Decimal("0.2"))

    def test_inconsistent_phase_sum_flag(self):
        p={"blocked":1,"dns":1,"connect":1,"send":1,"wait":1,"receive":1,"ssl":2}
        r=summarize(c(entry(total=10,phases=p)))
        self.assertEqual(r["issues"]["recorded_total_phase_sum_differs"],1)
        self.assertEqual(r["issues"]["ssl_phase_exceeds_recorded_connect"],1)

    def test_random_exact_deltas(self):
        rng=random.Random(912)
        for _ in range(100):
            x=Decimal(rng.randrange(10000))/100
            y=Decimal(rng.randrange(10000))/100
            r=compare(c(entry(total=x)),c(entry(total=y)))
            self.assertEqual(Decimal(r["matched_pairs"]["rows"][0]["observed_total_change_ms"]),y-x)


class ByteCacheScopeTests(unittest.TestCase):
    def test_distinct_body_content_transfer_arithmetic(self):
        r=compare(c(entry(transfer=140,content=200,body=100)),c(entry(transfer=110,content=300,body=80)))
        self.assertEqual(r["listed_byte_deltas"]["response_body"],-20)
        self.assertEqual(r["listed_byte_deltas"]["response_content"],100)
        self.assertEqual(r["listed_byte_deltas"]["response_transfer_extension"],-30)
        self.assertEqual(r["matched_byte_drivers"]["response_content"]["largest_increases"][0]["observed_change_bytes"],100)

    def test_unknown_transfer_not_estimated(self):
        r=compare(c(entry(transfer=-1)),c(entry(transfer=100)),confirm_comparable=True,max_transfer_growth=50)
        self.assertIsNone(r["listed_byte_deltas"]["response_transfer_extension"])
        self.assertEqual(r["budgets"]["recorded_transfer_extension_growth_bytes"]["status"],"inconclusive_measurement")

    def test_cache_304_not_inferred_from_zero_bytes(self):
        a=entry(status=304,transfer=0,body=0); b=entry(status=200,transfer=100,body=80)
        b["response"]["_fromDiskCache"]=True
        r=compare(c(a),c(b))
        self.assertEqual(r["before"]["cache_markers"]["disk_cache_marker"]["unreported"],1)
        self.assertEqual(r["before"]["cache_markers"]["http_304_responses"],1)
        self.assertEqual(r["after"]["cache_markers"]["disk_cache_marker"]["recorded_true"],1)
        self.assertEqual(r["before"]["redirect_status_count"],0)

    def test_redirect_target_never_exposed(self):
        row=entry(status=302); row["response"]["redirectURL"]="https://PRIVATE.test/next"
        r=summarize(c(row))
        self.assertEqual(r["redirect_status_count"],1)
        self.assertEqual(r["redirect_target_metadata_count"],1)
        self.assertNotIn("PRIVATE",json.dumps(r))

    def test_origin_scope_exact_anonymous(self):
        first={parse_origin("https://example.test")}
        a=c(entry(BASE+"/a"),entry("https://cdn.example.test/x"))
        b=c(entry(BASE+"/a"),entry("https://else.test/x"),entry("http://example.test/x"))
        r=compare(a,b,first_party=first)
        self.assertEqual(r["before"]["other_recorded_origin_count"],1)
        self.assertEqual(r["after"]["other_recorded_origin_count"],2)
        self.assertEqual(r["origin_changes"]["other_recorded_origin_count_delta"],1)
        self.assertEqual(r["origin_changes"]["only_before_count"],1)
        self.assertEqual(r["origin_changes"]["only_after_count"],2)
        self.assertNotIn("example.test",json.dumps(r))
        self.assertIsNone(compare(a,b)["before"]["other_recorded_origin_count"])

    def test_scope_attestation_and_page_drift(self):
        a=c(entry(),pages=[{"id":"p1"}])
        b=c(entry(),entry(BASE+"/b"),pages=[{"id":"p1"},{"id":"p2"}])
        r=compare(a,b,confirm_comparable=True,max_request_growth=0)
        self.assertEqual(r["scope"]["status"],"recorded_scope_drift")
        self.assertEqual(r["budgets"]["request_count_growth"]["status"],"unverified_scope")
        self.assertEqual(compare(c(entry()),c(entry(),entry()),max_request_growth=0)["budgets"]["request_count_growth"]["status"],"unverified_scope")
        self.assertEqual(compare(c(entry()),c(entry(),entry()),confirm_comparable=True,max_request_growth=0)["budgets"]["request_count_growth"]["status"],"observed_exceedance")

    def test_partial_latency_not_within_budget(self):
        r=compare(c(entry()),c(entry(),entry(BASE+"/new")),confirm_comparable=True,max_latency_growth_ms=Decimal(10))
        self.assertEqual(r["budgets"]["largest_matched_latency_growth_ms"]["status"],"incomplete_matching_scope")

    def test_compression_disagreement_not_recomputed(self):
        row=entry(content=100,body=80); row["response"]["content"]["compression"]=50
        r=summarize(c(row))
        self.assertEqual(r["issues"]["recorded_compression_disagrees_with_sizes"],1)
        self.assertEqual(r["bytes"]["response_body"]["all_listed_requests_bytes"],80)


class CliTests(unittest.TestCase):
    def test_stdin_budget_no_gate(self):
        payload=json.dumps(har(entry())).encode()
        cmd=[sys.executable,str(Path(__file__).with_name("coverwhy_http_changes.py"))]
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"before.har"; path.write_text(json.dumps(har()))
            r=subprocess.run(cmd+[str(path),"-","--json","--confirm-comparable","--max-request-growth","0"],input=payload,capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)["budgets"]["request_count_growth"]["status"],"observed_exceedance")

    def test_invalid_cli_safe_errors(self):
        cmd=[sys.executable,str(Path(__file__).with_name("coverwhy_http_changes.py")),"-","--json"]
        r=subprocess.run(cmd,input=b'{"PRIVATE_TOKEN":bad}',capture_output=True)
        self.assertEqual(r.returncode,2)
        self.assertNotIn(b"PRIVATE_TOKEN",r.stderr)
        self.assertNotIn(b"Traceback",r.stderr)

    def test_closed_pipe_no_shutdown_error(self):
        cmd=[sys.executable,str(Path(__file__).with_name("coverwhy_http_changes.py")),"-","--json"]
        child=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert child.stdout is not None
        child.stdout.close()
        child.stdout=None
        _,err=child.communicate(input=json.dumps(har(entry())).encode(),timeout=10)
        self.assertEqual(child.returncode,0,err)
        self.assertNotIn(b"Traceback",err)

    def test_ordinary_output_failure_remains_error(self):
        import coverwhy_http_changes as mod
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"a.har"; path.write_text(json.dumps(har(entry())))
            failed=Mock(spec=io.TextIOBase)
            failed.fileno.return_value=1
            failed.isatty.return_value=False
            failed.encoding="utf-8"
            failed.write.side_effect=OSError(errno.ENOSPC,"disk full")
            with patch.object(mod.sys,"stdout",failed),patch.object(mod.sys,"stderr",io.StringIO()) as errors, \
                    patch.object(mod,"_stdout_is_pipe",return_value=False),patch.object(mod,"_discard_failed_stdout") as discard:
                self.assertEqual(mod.main([str(path)]),2)
                self.assertIn("Cannot write report output",errors.getvalue())
                discard.assert_called_once()


if __name__=="__main__":
    unittest.main()
