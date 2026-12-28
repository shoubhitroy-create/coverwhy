"""Native controlled artifacts and strict semantic/CLI/privacy regressions."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import tempfile
import sys
import unittest
from fractions import Fraction


ROOT=Path(__file__).resolve().parent
EX=ROOT/"examples/artifact-quality"


def invoke(*args: str):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_artifact_quality",*args],cwd=ROOT,text=True,capture_output=True,timeout=30)


def artifact(name: str) -> bytes:
    return (EX/name).read_bytes()


def fixture(name: str):
    return json.loads(artifact(name))


def frac(value):
    return Fraction(int(value["numerator"]),int(value["denominator"])) if value is not None else None


class ArtifactQuality(unittest.TestCase):
    def _run(self,name:str,raw:bytes,*args:str,rc:int=0,suffix:str=".report"):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/("private-artifact-canary"+suffix);p.write_bytes(raw)
            q=invoke(name,str(p),*args,"--json")
            self.assertEqual(q.returncode,rc,q.stderr)
            self.assertNotIn("private-artifact",q.stdout+q.stderr)
            self.assertNotIn("Traceback",q.stdout+q.stderr)
            return json.loads(q.stdout) if rc==0 else None

    def test_pcm_native_and_malformed(self):
        good=self._run("pcm-signal-evidence",artifact("signal-ordinary.wav"))
        self.assertEqual(good["status"],"observations_only")
        x=self._run("pcm-signal-evidence",artifact("signal-rails.wav"));m=x["metrics"]
        self.assertEqual(x["status"],"review_observations")
        self.assertEqual((m["frame_count"],m["all_channels_digital_zero_frames"],m["longest_all_channel_digital_zero_run_frames"]),(8,5,3))
        self.assertEqual([c["full_scale_rail_sample_count"] for c in m["channels"]],[1,1])
        self.assertEqual(frac(m["recorded_duration_seconds"]),Fraction(1,1000))
        self.assertEqual(frac(m["channels"][0]["mean_signed_sample_amplitude"]),Fraction(32779,8))
        raw=artifact("signal-rails.wav")
        bad=bytearray(raw);struct.pack_into("<I",bad,28,1) # impossible byte rate
        malformed=(raw[:-1],raw+b"extra",bytes(bad),b"RF64"+raw[4:])
        for blob in malformed:self._run("pcm-signal-evidence",blob,rc=2)
        plain=invoke("pcm-signal-evidence",str(EX/"signal-rails.wav"));self.assertIn("Longest all-channel zero run (frames): 3",plain.stdout)

    def test_packet_native_alignment_and_scope(self):
        args=("--audio-stream","1","--video-stream","0","--tolerance-ms","100","--complete-capture")
        o=self._run("av-presentation-envelope",artifact("packets-aligned-native.json"),*args);self.assertEqual(o["status"],"observations_only")
        self.assertEqual(frac(o["metrics"]["audio_minus_video_end_seconds"]),0)
        o=self._run("av-presentation-envelope",artifact("packets-native.json"),*args);self.assertEqual(o["status"],"review_observations")
        self.assertEqual(frac(o["metrics"]["audio_minus_video_end_seconds"]),Fraction(-2,5));self.assertTrue(o["metrics"]["declared_envelope_difference_exceeded"])
        o=self._run("av-presentation-envelope",artifact("packets-native.json"),*args[:-1]);self.assertIsNone(o["metrics"]["audio_minus_video_end_seconds"])
        d=fixture("packets-native.json");del d["packets"][0]["duration"]
        o=self._run("av-presentation-envelope",json.dumps(d).encode(),*args);self.assertEqual(o["status"],"needs_evidence")
        d["packets"][0]["stream_index"]=99;self._run("av-presentation-envelope",json.dumps(d).encode(),*args,rc=2)
        d=fixture("packets-native.json");d["streams"][0]["time_base"]="1/0";self._run("av-presentation-envelope",json.dumps(d).encode(),*args,rc=2)
        self._run("av-presentation-envelope",artifact("packets-native.json"),"--audio-stream","0","--video-stream","1","--tolerance-ms","100",rc=2)

    def test_native_ffprobe_side_metadata_is_bounded_and_not_interpreted(self):
        for kind,route,args in (("packets","av-presentation-envelope",("--audio-stream","1","--video-stream","0","--tolerance-ms","100","--complete-capture")),
                                ("frames","frame-presentation-cadence",("--video-stream","0","--complete-capture"))):
            # Real H264/AAC producer with B-frames/priming side-data;
            # suppressed projection still leaves [{ }] in FFprobe7.1.6.
            base=fixture(kind+"-side-native.json")
            suppressed=fixture(kind+"-side-suppressed-native.json")
            orig=self._run(route,json.dumps(base).encode(),*args)
            self.assertEqual(orig,self._run(route,json.dumps(suppressed).encode(),*args))
            side=next(r for r in base[kind] if "side_data_list" in r)
            side["side_data_list"]=[{"side_data_type":"PRIVATE_SIDE_DATA_CANARY","skip_samples":99999}]
            o=self._run(route,json.dumps(base).encode(),*args);self.assertEqual(orig,o)
            self.assertNotIn("PRIVATE_SIDE_DATA_CANARY",json.dumps(o))
            side["side_data_list"]=[{"nested":[1,2]}];self._run(route,json.dumps(base).encode(),*args,rc=2)
            side["side_data_list"]=[{}]*65;self._run(route,json.dumps(base).encode(),*args,rc=2)

    def test_reserved_av_nopts_value_is_missing_evidence(self):
        # Native FFmpeg AV_NOPTS_VALUE, not a literal presentation timestamp.
        d=fixture("packets-native.json");d["packets"][0]["pts"]=-(1<<63)
        o=self._run("av-presentation-envelope",json.dumps(d).encode(),"--audio-stream","1","--video-stream","0","--tolerance-ms","100","--complete-capture")
        self.assertEqual(o["status"],"needs_evidence")
        self.assertIsNone(o["metrics"]["audio_minus_video_start_seconds"])
        self.assertIsNone(o["metrics"]["audio_minus_video_end_seconds"])
        self.assertEqual(o["metrics"]["selected_streams"][1]["packets_without_complete_interval"],1)
        f=fixture("frames-native.json");f["frames"][1]["best_effort_timestamp"]=-(1<<63)
        o=self._run("frame-presentation-cadence",json.dumps(f).encode(),"--video-stream","0","--complete-capture")
        self.assertEqual(o["status"],"needs_evidence")
        self.assertFalse(o["metrics"]["complete_selected_adjacent_interval_review"])
        self.assertEqual(o["metrics"]["literal_adjacent_backward_timestamp_count"],0)

    def test_packet_negative_preroll_and_lossless_fraction(self):
        d={"streams":[{"index":0,"codec_type":"video","time_base":"1/1000000000"},{"index":1,"codec_type":"audio","time_base":"1/1000000000"}],
           "packets":[{"stream_index":0,"pts":-2,"duration":1},{"stream_index":1,"pts":(1<<63)-2,"duration":1}]}
        # Large exact numerator remains a decimal string, not a lossy JS int.
        o=self._run("av-presentation-envelope",json.dumps(d).encode(),"--audio-stream","1","--video-stream","0","--tolerance-ms","1","--complete-capture")
        self.assertEqual(frac(o["metrics"]["audio_minus_video_start_seconds"]),Fraction(1<<63,10**9))

    def test_frame_cadence_native_and_synthetic_missing_frame(self):
        args=("--video-stream","0","--complete-capture")
        o=self._run("frame-presentation-cadence",artifact("frames-native.json"),*args);self.assertEqual(o["status"],"observations_only")
        self.assertEqual(o["metrics"]["listed_frames"],5);self.assertTrue(o["metrics"]["complete_selected_adjacent_interval_review"])
        d=fixture("frames-native.json");d["frames"].pop(2)
        o=self._run("frame-presentation-cadence",json.dumps(d).encode(),*args);self.assertEqual(o["metrics"]["listed_intervals_with_positive_gap"],1)
        self.assertEqual(frac(o["metrics"]["largest_listed_positive_gap_seconds"]),Fraction(1,5))
        d=fixture("frames-native.json");d["frames"][1]["best_effort_timestamp"]=0
        o=self._run("frame-presentation-cadence",json.dumps(d).encode(),*args);self.assertEqual(o["metrics"]["literal_adjacent_duplicate_timestamp_count"],1)
        d=fixture("frames-native.json");del d["frames"][1]["best_effort_timestamp"]
        o=self._run("frame-presentation-cadence",json.dumps(d).encode(),*args);self.assertFalse(o["metrics"]["complete_selected_adjacent_interval_review"]);self.assertEqual(o["status"],"needs_evidence")
        d["frames"][0]["duration"]=-1;self._run("frame-presentation-cadence",json.dumps(d).encode(),*args,rc=2)
        o=self._run("frame-presentation-cadence",artifact("frames-native.json"),"--video-stream","0");self.assertEqual(o["status"],"needs_evidence")

    def test_webvtt_native_and_overlap_timing(self):
        args=("--media-duration-ms","1000","--complete-capture")
        good=self._run("subtitle-cue-timing",artifact("cues-native.vtt"),*args);self.assertEqual(good["status"],"observations_only")
        self.assertEqual(good["metrics"]["listed_cue_union_within_declared_duration_ms"],800)
        bad=b"WEBVTT\r\n\r\nNOTE private-frame\r\n\r\nprivate-id\r\n00:00.050 --> 00:00.600\r\nprivate-caption-canary\r\n\r\n00:00.500 --> 00:01.100\r\nprivate-ending\r\n"
        o=self._run("subtitle-cue-timing",bad,*args);m=o["metrics"]
        self.assertEqual(o["status"],"review_observations");self.assertEqual((m["cue_starts_inside_an_earlier_cue_interval"],m["cues_ending_after_declared_media_duration"],m["listed_cue_union_within_declared_duration_ms"]),(1,1,950))
        self.assertNotIn("private-caption",json.dumps(o));self.assertNotIn("private-id",json.dumps(o))
        o=self._run("subtitle-cue-timing",artifact("cues-native.vtt"),*args[:-1]);self.assertIsNone(o["metrics"]["uncovered_declared_time_ms"])
        for blob in [b"WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00.000,MPEGTS:0\n\n",b"WEBVTT\n\n00:00.800 --> 00:00.100\nx\n",b"WEBVTT\n\n00:00.100 --> 00:00.200 align:start\nx\n"]:
            self._run("subtitle-cue-timing",blob,*args,rc=2)

    def test_missing_webvtt_blank_separator_does_not_hide_second_cue(self):
        malformed=b"WEBVTT\n\n00:00.000 --> 00:00.800\ncaption\n00:00.500 --> 00:01.500\nother\n"
        self._run("subtitle-cue-timing",malformed,"--media-duration-ms","1000","--complete-capture",rc=2)
        # Escaped displayed arrow text is not a raw timing arrow.
        good=b"WEBVTT\n\n00:00.000 --> 00:00.800\ncaption --&gt; arrow\n"
        o=self._run("subtitle-cue-timing",good,"--media-duration-ms","1000","--complete-capture")
        self.assertEqual(o["metrics"]["listed_cues"],1)

    def test_pdffonts_native_positive_adverse_privacy(self):
        o=self._run("pdf-font-embedding-evidence",artifact("fonts-embedded-native.txt"),"--complete-capture");self.assertEqual(o["status"],"observations_only")
        o=self._run("pdf-font-embedding-evidence",artifact("fonts-native.txt"),"--complete-capture");self.assertEqual(o["status"],"review_observations")
        self.assertEqual(o["metrics"]["fonts_marked_not_embedded"],1);self.assertEqual(o["metrics"]["fonts_without_explicit_to_unicode_map"],1)
        self.assertNotIn("Helvetica",json.dumps(o));self.assertNotIn("DejaVu",json.dumps(o))
        raw=artifact("fonts-embedded-native.txt");self._run("pdf-font-embedding-evidence",raw+raw.splitlines()[-1]+b"\n","--complete-capture",rc=2)
        self._run("pdf-font-embedding-evidence",raw.replace(b"yes yes yes",b"yes xxx yes"),"--complete-capture",rc=2)
        o=self._run("pdf-font-embedding-evidence",raw);self.assertEqual(o["status"],"needs_evidence")

    def test_pdf_text_layer_native_paired_and_scope(self):
        base,candidate=str(EX/"bbox-base-native.xml"),str(EX/"bbox-candidate-native.xml")
        q=invoke("pdf-text-layer-evidence",base,base,"--same-page-order","--complete-capture","--json")
        self.assertEqual(q.returncode,0,q.stderr);self.assertEqual(json.loads(q.stdout)["status"],"observations_only")
        q=invoke("pdf-text-layer-evidence",base,candidate,"--same-page-order","--complete-capture","--json")
        self.assertEqual(q.returncode,0,q.stderr);m=json.loads(q.stdout)["metrics"]
        self.assertEqual(m["paired_pages_with_newly_absent_listed_words"],1);self.assertEqual(m["changed_page_slots"][0]["page_slot"],2)
        self.assertNotIn("Synthetic",q.stdout);self.assertNotIn("ReportLab",q.stdout)
        q=invoke("pdf-text-layer-evidence",base,candidate,"--complete-capture","--json");m=json.loads(q.stdout)
        self.assertEqual(m["status"],"needs_evidence");self.assertIsNone(m["metrics"]["paired_pages_with_newly_absent_listed_words"]);self.assertIsNone(m["metrics"]["listed_page_count_change"])
        o=self._run("pdf-text-layer-evidence",artifact("bbox-candidate-native.xml"),"--complete-capture");self.assertEqual(o["metrics"]["before_or_single"]["pages_without_listed_nonempty_words"],1)

    def test_xml_malformed_dtd_and_unknown_scope(self):
        raw=artifact("bbox-base-native.xml")
        for blob in [raw[:-4],raw.replace(b"<!DOCTYPE html",b"<!DOCTYPE other",1),raw.replace(b"width=\"200.000000\"",b"width=\"NaN\"",1),
                     b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///private-artifact-canary">]><foo>&xxe;</foo>',raw.replace(b"</word>",b"</private-artifact-canary>",1)]:
            self._run("pdf-text-layer-evidence",blob,"--complete-capture",rc=2)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fewer.xml"
            # Remove one whole page (native shape); count delta needs explicit
            # pairing attestation and never fabricates ordinal correspondences.
            text=artifact("bbox-base-native.xml").decode();i=text.index("  <page",text.index("  <page")+1);j=text.index("</page>",i)+len("</page>");p.write_text(text[:i]+text[j:])
            args=("pdf-text-layer-evidence",str(EX/"bbox-base-native.xml"),str(p),"--complete-capture","--json")
            o=json.loads(invoke(*args).stdout);self.assertIsNone(o["metrics"]["listed_page_count_change"])
            o=json.loads(invoke(*args,"--same-page-order").stdout);self.assertEqual(o["metrics"]["listed_page_count_change"],-1);self.assertIsNone(o["metrics"]["changed_page_slots"])

    def test_duplicate_json_privacy_and_input_boundary(self):
        self._run("frame-presentation-cadence",b'{"streams":[],"streams":[],"frames":[]}',"--video-stream","0",rc=2)
        q=invoke("private-route","private-path");self.assertEqual(q.returncode,2);self.assertNotIn("private-",q.stderr)
        q=invoke("av-presentation-envelope",str(EX/"packets-native.json"),"--audio-stream","private-int","--video-stream","0","--tolerance-ms","100");self.assertEqual(q.returncode,2);self.assertNotIn("private-",q.stderr)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"source.wav";p.write_bytes(artifact("signal-ordinary.wav"));link=Path(d)/"link.wav"
            try:link.symlink_to(p)
            except OSError:return
            self.assertEqual(invoke("pcm-signal-evidence",str(link),"--json").returncode,2)

if __name__=="__main__":unittest.main()
