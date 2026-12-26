"""Synthetic examples shaped from the public Prometheus and OTLP specifications."""
from __future__ import annotations

import errno
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import coverwhy_telemetry_changes as cw

ROOT = Path(__file__).parent
EXAMPLE = ROOT / "examples" / "telemetry"
CANARY = "PRIVATE_CANARY_X903"


def gauge(value: str, name: str = "metric", labels: str = "") -> str:
    return f"# TYPE {name} gauge\n{name}{labels} {value}\n"


def counter(value: str, created: str | None = None) -> str:
    if created is None:
        return f"# TYPE metric_total counter\nmetric_total {value}\n"
    return f"# TYPE metric counter\nmetric_total {value}\nmetric_created {created}\n# EOF\n"


def histogram(values: tuple[int, int, int], bounds: tuple[str, str] = ("0.1", "0.5")) -> str:
    return (
        "# TYPE metric histogram\n"
        f'metric_bucket{{le="{bounds[0]}"}} {values[0]}\n'
        f'metric_bucket{{le="{bounds[1]}"}} {values[1]}\n'
        f'metric_bucket{{le="+Inf"}} {values[2]}\n'
        f"metric_count {values[2]}\nmetric_sum 1.5\n"
    )


def compare(a: str, b: str, **kwargs: object) -> dict:
    return cw.compare_metrics(cw.parse_metrics(a), cw.parse_metrics(b), **kwargs)  # type: ignore[arg-type]


def span(i: int, parent: int = 0, *, trace: str = "b" * 32, op: str = "op",
         start: int = 1000, end: int = 2000, status: int = 0) -> dict:
    return {"traceId": trace, "spanId": f"{i:016x}", "parentSpanId": f"{parent:016x}" if parent else "",
            "name": op, "kind": 2, "startTimeUnixNano": str(start),
            "endTimeUnixNano": str(end), "status": {"code": status}}


def envelope(spans: list[dict], service: str | None = "svc", namespace: str | None = None,
             scope: str = "scope") -> str:
    attrs = [] if service is None else [{"key": "service.name", "value": {"stringValue": service}}]
    if namespace is not None:
        attrs.append({"key": "service.namespace", "value": {"stringValue": namespace}})
    return json.dumps({"resourceSpans": [{"resource": {"attributes": attrs},
                                         "scopeSpans": [{"scope": {"name": scope}, "spans": spans}]}]})


class MetricsTests(unittest.TestCase):
    def test_gauge_explicit_elapsed_and_scope(self) -> None:
        a, b = gauge("1.25"), gauge("-1.5")
        row = compare(a, b, same_scope=True, elapsed_seconds=Decimal("2"))["series"][0]
        self.assertEqual(row["change"], "-2.75")
        self.assertEqual(row["elapsed_seconds"], "2")
        self.assertNotIn("change", compare(a, b)["series"][0])
        self.assertEqual(compare(a, b, same_scope=True)["series"][0]["status"], "elapsed_time_required")

    def test_precise_decimal(self) -> None:
        row = compare(gauge("1e100"), gauge("1e-100"), same_scope=True,
                      elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["change"], "-" + "9" * 100 + "." + "9" * 100)

    def test_counter_exact_fraction(self) -> None:
        row = compare(counter("10"), counter("11"), same_scope=True,
                      same_counter_epoch=True, elapsed_seconds=Decimal(3))["series"][0]
        self.assertEqual(row["observed_increment"], "1")
        self.assertEqual(row["exact_increment_per_second"], {"numerator": "1", "denominator": "3"})

    def test_no_rate_without_epoch(self) -> None:
        row = compare(counter("1"), counter("2"), same_scope=True,
                      elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "counter_epoch_unattested")
        self.assertNotIn("observed_increment", row)

    def test_no_rate_without_elapsed(self) -> None:
        row = compare(counter("1"), counter("2"), same_scope=True,
                      same_counter_epoch=True)["series"][0]
        self.assertEqual(row["status"], "elapsed_time_required")

    def test_counter_decrease(self) -> None:
        row = compare(counter("10"), counter("1"), same_scope=True, same_counter_epoch=True,
                      elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "counter_decreased_unknown")
        self.assertNotIn("observed_increment", row)

    def test_created_timestamp_changes_even_increasing(self) -> None:
        row = compare(counter("10", "100"), counter("20", "200"), same_scope=True,
                      same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "creation_evidence_changed_or_missing")
        self.assertNotIn("observed_increment", row)

    def test_created_timestamp_missing(self) -> None:
        base = counter("10", "100")
        head = "# TYPE metric counter\nmetric_total 20\n# EOF\n"
        row = compare(base, head, same_scope=True, same_counter_epoch=True,
                      elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "creation_evidence_changed_or_missing")

    def test_prometheus_created_gauge_separate(self) -> None:
        doc = counter("1") + gauge("1700000000", "metric_created")
        self.assertEqual(len(cw.parse_metrics(doc).series), 2)

    def test_prometheus_changed_creation_gauge_prevents_rate(self) -> None:
        base = counter("10") + gauge("100", "metric_created")
        head = counter("20") + gauge("200", "metric_created")
        result = compare(base, head, same_scope=True, same_counter_epoch=True,
                         elapsed_seconds=Decimal(1), metrics={"metric_total"})
        self.assertEqual(result["series"][0]["status"], "possible_creation_gauge_changed")
        self.assertNotIn("observed_increment", result["series"][0])

    def test_scope_selection_exact_labels(self) -> None:
        base = gauge("1", labels='{a="1",b="2"}')
        head = gauge("2", labels='{b="2",a="1"}') + 'metric{a="1",b="3"} 3\n'
        result = compare(base, head, same_scope=True, elapsed_seconds=Decimal(1))
        self.assertEqual(result["status_counts"], {"candidate_only": 1, "matched": 1})

    def test_exact_label_selection(self) -> None:
        a = gauge("1", labels='{a="1",b="2"}') + 'metric{a="2",b="2"} 8\n'
        b = gauge("2", labels='{a="1",b="2"}') + 'metric{a="2",b="2"} 9\n'
        result = compare(a, b, same_scope=True, elapsed_seconds=Decimal(1), labels={"a":"1","b":"2"})
        self.assertEqual(result["observed_series"], 1)
        self.assertEqual(result["series"][0]["base_value"], "1")

    def test_label_escaping_and_duplicates(self) -> None:
        base = gauge("1", labels=r'{a="a\n\\\""}')
        self.assertEqual(next(iter(cw.parse_metrics(base).series))[1], (("a", 'a\n\\"'),))
        with self.assertRaises(cw.TelemetryError):
            cw.parse_metrics(gauge("1", labels='{a="1",a="2"}'))
        with self.assertRaises(cw.TelemetryError):
            cw.parse_metrics(gauge("1", labels=r'{a="x\x"}'))

    def test_selection_missing(self) -> None:
        result = compare(gauge("1"), gauge("2"), metrics={"unknown"})
        self.assertEqual(result["observed_series"], 0)
        self.assertEqual(result["selected_families_not_observed"], 1)
        self.assertEqual(result["comparison_status"], "observations_only")

    def test_typed_counter_gauge_change(self) -> None:
        result = compare(gauge("1", "metric_total"), counter("2"))
        self.assertEqual(result["series"][0]["status"], "type_changed")

    def test_cross_format_inconclusive(self) -> None:
        result = compare(gauge("1"), gauge("2") + "# EOF\n", same_scope=True,
                         elapsed_seconds=Decimal(2))
        self.assertFalse(result["scope_attested"])
        self.assertEqual(result["series"][0]["status"], "scope_unattested")

    def test_unsupported_counted(self) -> None:
        doc = gauge("1") + "# TYPE other summary\nother{quantile=\"0.95\"} 3\nunknown 9\n"
        result = compare(doc, doc, same_scope=True, elapsed_seconds=Decimal(1))
        self.assertEqual(result["base_unsupported_samples"], 2)
        self.assertEqual(result["comparison_status"], "partial")

    def test_invalid_metrics_fail_closed(self) -> None:
        for doc in (gauge("1") + "metric 1\n", gauge("1") + "# TYPE metric gauge\n",
                    "metric 1\n# TYPE metric gauge\n", gauge("NaN"), gauge("1e101"),
                    gauge("1" * 51), counter("-1"), gauge("1 12345"),
                    gauge("1") + "# EOF\nmetric 2\n",
                    "# TYPE metric histogram\n# TYPE metric_count gauge\nmetric_count 1\n",
                    "# TYPE metric counter\nmetric 1\n# EOF\n"):
            with self.subTest(doc=doc):
                with self.assertRaises(cw.TelemetryError):
                    cw.parse_metrics(doc)

    def test_bad_elapsed_and_epoch(self) -> None:
        for elapsed in (Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("1e999")):
            with self.assertRaises(cw.TelemetryError):
                compare(counter("1"), counter("2"), elapsed_seconds=elapsed)
        with self.assertRaises(cw.TelemetryError):
            compare(counter("1"), counter("2"), same_counter_epoch=True)

    def test_histogram_exact_brackets(self) -> None:
        row = compare(histogram((90, 97, 100)), histogram((92, 107, 120)),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(10))["series"][0]
        self.assertEqual(row["base_p95_interval"]["lower_exclusive"], "0.1")
        self.assertEqual(row["base_p95_interval"]["upper_inclusive"], "0.5")
        self.assertEqual(row["interval_count"], 20)
        self.assertEqual(row["interval_p95"]["lower_exclusive"], "0.5")
        self.assertIsNone(row["interval_p95"]["upper_inclusive"])
        self.assertNotIn("p95_exact", row)

    def test_histogram_changed_boundaries(self) -> None:
        row = compare(histogram((1, 2, 3)), histogram((2, 3, 4), ("0.2", "0.5")),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "histogram_boundaries_changed")
        self.assertNotIn("interval_count", row)

    def test_histogram_same_exact_numeric_boundaries(self) -> None:
        row = compare(histogram((1, 2, 3)), histogram((2, 3, 4), ("0.100", "0.50")),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "matched")
        self.assertEqual(row["interval_count"], 1)

    def test_histogram_decreasing_unknown(self) -> None:
        row = compare(histogram((1, 2, 3)), histogram((0, 3, 4)),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "histogram_count_decreased_unknown")

    def test_histogram_inconsistent_interval(self) -> None:
        row = compare(histogram((1, 3, 5)), histogram((3, 4, 6)),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertEqual(row["status"], "histogram_interval_inconsistent")

    def test_histogram_empty_no_quantile(self) -> None:
        row = compare(histogram((0, 0, 0)), histogram((0, 0, 0)),
                      same_scope=True, same_counter_epoch=True, elapsed_seconds=Decimal(1))["series"][0]
        self.assertIsNone(row["base_p95_interval"])
        self.assertIsNone(row["interval_p95"])

    def test_histogram_malformed(self) -> None:
        valid = histogram((1, 2, 3))
        for doc in (histogram((2, 1, 3)), histogram((1, 2, 3), ("0.1", "0.10")),
                    histogram((1, 2, 3), ("0.5", "0.1")),
                    valid.replace('metric_count 3', 'metric_count 4'),
                    valid.replace('metric_count 3', 'metric_count 3.5'),
                    valid.replace('metric_bucket{le="+Inf"} 3\n', ''),
                    valid.replace('metric_count 3\n', ''),
                    valid.replace('metric_bucket{le="0.1"} 1', 'metric_bucket 1')):
            with self.subTest(doc=doc):
                with self.assertRaises(cw.TelemetryError):
                    cw.parse_metrics(doc)

    def test_output_limit(self) -> None:
        doc = "# TYPE metric gauge\n" + "".join(f'metric{{i="{i}"}} 1\n' for i in range(300))
        result = compare(doc, doc)
        self.assertEqual(result["observed_series"], 300)
        self.assertEqual(result["omitted_series"], 50)
        self.assertEqual(len(result["series"]), 250)

    def test_input_limits(self) -> None:
        with patch.object(cw, "MAX_SAMPLES", 1):
            with self.assertRaises(cw.TelemetryError):
                cw.parse_metrics(gauge("1") + gauge("2", "other"))
        with patch.object(cw, "MAX_LINE", 5):
            with self.assertRaises(cw.TelemetryError):
                cw.parse_metrics(gauge("1"))

    def test_duplicate_order_independent_labels(self) -> None:
        doc = gauge("1", labels='{a="x",b="y"}') + 'metric{b="y",a="x"} 2\n'
        with self.assertRaises(cw.TelemetryError):
            cw.parse_metrics(doc)


class TracesTests(unittest.TestCase):
    def test_operation_status_and_duration(self) -> None:
        a = cw.parse_traces(envelope([span(1, status=1, end=1500)]))
        b = cw.parse_traces(envelope([span(1, trace="c" * 32, status=2, end=3000)]))
        row = cw.compare_traces(a, b, same_scope=True)["operations"][0]
        self.assertEqual(row["observed_change"]["explicit_error_spans"], 1)
        self.assertEqual(row["observed_change"]["duration_p95_ns"], 1500)
        self.assertEqual(row["status"], "matched_observations")

    def test_unset_not_success(self) -> None:
        a = cw.parse_traces(envelope([span(1)]))
        b = cw.compare_traces(a, a)["operations"][0]
        self.assertEqual(b["base"]["explicit_ok_spans"], 0)
        self.assertEqual(b["base"]["unset_status_spans"], 1)
        self.assertNotIn("observed_change", b)

    def test_exact_namespace_and_scope(self) -> None:
        a = cw.parse_traces(envelope([span(1)], namespace="ns", scope="one"))
        for other in (envelope([span(1)], namespace="other", scope="one"),
                      envelope([span(1)], namespace="ns", scope="two")):
            b = cw.parse_traces(other)
            self.assertEqual(cw.compare_traces(a, b)["status_counts"],
                             {"base_only": 1, "candidate_only": 1})

    def test_operation_selection_exact(self) -> None:
        a = cw.parse_traces(envelope([span(1, op="a"), span(2, op="b")]))
        result = cw.compare_traces(a, a, operations={("svc", "a"), ("svc", "missing")})
        self.assertEqual(result["observed_operations"], 1)
        self.assertEqual(result["selected_operations_not_observed"], 1)

    def test_unknown_service_unpaired(self) -> None:
        a = cw.parse_traces(envelope([span(1)], service=None))
        b = cw.compare_traces(a, a, same_scope=True)
        self.assertEqual(b["observed_operations"], 0)
        self.assertEqual(b["base_spans_missing_service_identity"], 1)

    def test_missing_parent_and_root(self) -> None:
        a = cw.parse_traces(envelope([span(1, 2)]))
        self.assertEqual(a.structural_counts["spans_missing_parent"], 1)
        self.assertEqual(a.structural_counts["traces_without_observed_root"], 1)
        self.assertEqual(cw.compare_traces(a, a, same_scope=True)["comparison_status"], "partial")

    def test_parent_in_different_trace_not_matched(self) -> None:
        a = cw.parse_traces(envelope([span(1), span(2, 1, trace="c" * 32)]))
        self.assertEqual(a.structural_counts["spans_missing_parent"], 1)

    def test_multiple_roots_and_cycles(self) -> None:
        a = cw.parse_traces(envelope([span(1), span(2), span(3, 4), span(4, 3), span(5, 3),
                                      span(6, 6)]))
        self.assertEqual(a.structural_counts["traces_multiple_observed_roots"], 1)
        self.assertEqual(a.structural_counts["parent_cycles_observed"], 2)

    def test_parent_containment_and_overlap(self) -> None:
        a = cw.parse_traces(envelope([span(1), span(2, 1, start=1100, end=1600),
                                      span(3, 1, start=1500, end=2200),
                                      span(4, 1, start=1501, end=1501)]))
        self.assertEqual(a.structural_counts["spans_outside_parent_timestamp_range"], 1)
        self.assertEqual(a.structural_counts["sibling_spans_with_observed_overlap"], 1)

    def test_nearest_rank_no_interpolation(self) -> None:
        a = cw.parse_traces(envelope([span(i, end=1000+i) for i in range(1, 21)]))
        row = cw.compare_traces(a, a)["operations"][0]["base"]
        self.assertEqual(row["duration_p50_ns"], 10)
        self.assertEqual(row["duration_p95_ns"], 19)

    def test_uint64_and_case_insensitive_ids(self) -> None:
        a = cw.parse_traces(envelope([span(1, trace="A" * 32, end=2**64-1),
                                      span(2, 1, trace="a" * 32)]))
        self.assertEqual(a.structural_counts["spans_missing_parent"], 0)
        self.assertEqual(a.spans[0].end, 2**64-1)

    def test_invalid_traces_fail_closed(self) -> None:
        bad_span = span(1); bad_span["traceId"] = "0" * 32
        invalid_timestamp = span(1); invalid_timestamp["endTimeUnixNano"] = "18446744073709551616"
        invalid_enum = span(1); invalid_enum["status"] = {"code": "STATUS_CODE_ERROR"}
        invalid_float = span(1); invalid_float["startTimeUnixNano"] = 1000.5
        for text in (envelope([span(1), span(1)]), envelope([span(1, start=2000, end=1000)]),
                     envelope([bad_span]), envelope([invalid_timestamp]), envelope([invalid_enum]),
                     envelope([invalid_float]), '{"resourceSpans":[],"resourceSpans":[]}',
                     '{"resourceSpans":[]}\n{"resourceSpans":[]}', '{"resourceSpans":null}',
                     '{"resourceSpans": [{"instrumentationLibrarySpans":[] }]}',
                     "[" * 41 + "]" * 41):
            with self.subTest(text=text[:40]):
                with self.assertRaises(cw.TelemetryError):
                    cw.parse_traces(text)

    def test_dropped_resource_attributes_unknown(self) -> None:
        doc = json.loads(envelope([span(1)]))
        doc["resourceSpans"][0]["resource"]["droppedAttributesCount"] = 1
        a = cw.parse_traces(json.dumps(doc))
        self.assertEqual(a.scope_identity_missing, 1)

    def test_wrong_namespace_type_unknown(self) -> None:
        doc = json.loads(envelope([span(1)]))
        doc["resourceSpans"][0]["resource"]["attributes"].append(
            {"key": "service.namespace", "value": {"intValue": "3"}})
        self.assertEqual(cw.parse_traces(json.dumps(doc)).scope_identity_missing, 1)

    def test_duplicate_resource_attribute(self) -> None:
        doc = json.loads(envelope([span(1)]))
        attrs = doc["resourceSpans"][0]["resource"]["attributes"]
        attrs.append(attrs[0])
        with self.assertRaises(cw.TelemetryError):
            cw.parse_traces(json.dumps(doc))

    def test_large_integer_and_structure_bounds(self) -> None:
        with self.assertRaises(cw.TelemetryError):
            cw.parse_traces('{"resourceSpans":[],"ignored":' + '9' * 100 + '}')
        with patch.object(cw, "MAX_JSON_NODES", 4):
            with self.assertRaises(cw.TelemetryError):
                cw.parse_traces(envelope([span(1)]))


class CliTests(unittest.TestCase):
    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "coverwhy_telemetry_changes", *args],
                              cwd=ROOT, text=True, capture_output=True, timeout=10)

    def test_real_entrypoint_examples(self) -> None:
        for kind, suffix in (("metrics", ".prom"), ("traces", ".otlp.json")):
            args = [kind, str(EXAMPLE / ("base" + suffix)), str(EXAMPLE / ("candidate" + suffix)),
                    "--same-scope"]
            if kind == "metrics":
                args += ["--elapsed-seconds", "10", "--same-counter-epoch"]
            for as_json in (False, True):
                result = self.invoke(*(args + (["--json"] if as_json else [])))
                self.assertEqual(result.returncode, 0, result.stderr)
                if as_json:
                    self.assertTrue(json.loads(result.stdout)["advisory_only"])
                else:
                    self.assertIn("advisory only", result.stdout)

    def test_privacy_canary_in_both_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (CANARY + ".report")
            metric = gauge("1", CANARY, '{secret="' + CANARY + '"}')
            trace = envelope([span(1, op=CANARY)], service=CANARY, namespace=CANARY, scope=CANARY)
            for kind, content in (("metrics", metric), ("traces", trace)):
                path.write_text(content, encoding="utf-8")
                for flags in ([], ["--json"]):
                    result = self.invoke(kind, str(path), str(path), "--same-scope", *flags)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn(CANARY, result.stdout + result.stderr)
            result = self.invoke("metrics", str(path), str(path), CANARY)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(CANARY, result.stderr)

    def test_corrupt_file_and_nonregular_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / CANARY
            path.write_text(gauge(CANARY), encoding="utf-8")
            for target in (path, Path(tmp), path.parent / "missing"):
                result = self.invoke("metrics", str(target), str(target), "--json")
                self.assertEqual(result.returncode, 2)
                self.assertNotIn(CANARY, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_closed_pipe_no_shutdown_traceback(self) -> None:
        for command, suffix in (("metrics", ".prom"), ("traces", ".otlp.json")):
            for flags in ([], ["--json"]):
                args = [sys.executable, "-m", "coverwhy_telemetry_changes", command,
                        str(EXAMPLE / ("base" + suffix)), str(EXAMPLE / ("candidate" + suffix)),
                        *flags]
                proc = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                assert proc.stdout is not None
                proc.stdout.close()
                proc.stdout = None
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err)
                self.assertEqual(err, b"")

    def test_windows_pipe_error_classification(self) -> None:
        with patch.object(cw.os, "name", "nt"):
            error = OSError(errno.EINVAL, "simulated closed CRT pipe")
            self.assertTrue(cw._broken_stdout_error(error, True))
            self.assertFalse(cw._broken_stdout_error(error, False))
            for code in (errno.ENOSPC, errno.EIO):
                self.assertFalse(cw._broken_stdout_error(OSError(code, "simulated output error"), True))
        self.assertTrue(cw._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_failed_stdout_buffer_quarantined(self) -> None:
        stale = Mock(spec=io.TextIOBase)
        stale.fileno.return_value = 1
        stale.flush.side_effect = OSError(errno.EINVAL, "simulated persistent buffer")
        stale.close.side_effect = OSError(errno.EINVAL, "simulated bad handle")
        sink = Mock(spec=io.TextIOBase)
        sink.fileno.return_value = 9
        with patch.object(cw.sys, "stdout", stale), patch.object(cw.sys, "__stdout__", stale), \
                patch("coverwhy_safe_output.open", return_value=sink, create=True), \
                patch.object(cw.os, "dup2") as redirect:
            cw._discard_failed_stdout()
            redirect.assert_called_once_with(9, 1)
            stale.flush.assert_called_once()
            stale.close.assert_called_once()
            self.assertIs(cw.sys.stdout, sink)
            self.assertIs(cw.sys.__stdout__, sink)

    def test_ordinary_output_error_remains_error(self) -> None:
        for code in (errno.ENOSPC, errno.EIO, errno.EINVAL):
            # Realistic text-stream spec is needed for Python 3.14 argparse.
            broken = Mock(spec=io.TextIOBase)
            broken.fileno.return_value = 1
            broken.isatty.return_value = False
            broken.encoding = "utf-8"
            broken.write.side_effect = OSError(code, CANARY)
            with patch.object(cw.sys, "stdout", broken), \
                    patch.object(cw.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(cw, "_stdout_is_pipe", return_value=False), \
                    patch.object(cw, "_discard_failed_stdout") as discard:
                result = cw.main(["metrics", str(EXAMPLE / "base.prom"), str(EXAMPLE / "candidate.prom")])
                self.assertEqual(result, 2)
                self.assertIn("Cannot write telemetry report output.", errors.getvalue())
                self.assertNotIn(CANARY, errors.getvalue())
                discard.assert_called_once()

    def test_help_and_advisory_exit(self) -> None:
        self.assertEqual(self.invoke("--help").returncode, 0)
        self.assertEqual(self.invoke("metrics", "--help").returncode, 0)
        result = self.invoke("traces", str(EXAMPLE / "base.otlp.json"),
                             str(EXAMPLE / "candidate.otlp.json"), "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["comparison_status"], "observations_only")


if __name__ == "__main__":
    unittest.main()
