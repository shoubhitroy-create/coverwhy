"""Offline generated media/document artifact evidence; no live producers."""
from __future__ import annotations

import json
import sys
from typing import Sequence

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes, read_selected_pair
from . import documents, media
from .core import Invalid, MAX_JSON, integer, need


def _cli_int(s: str) -> int:
    import re
    need(re.fullmatch(r"[0-9]{1,12}",s) is not None)
    return int(s)


def main(argv: Sequence[str] | None = None) -> int:
    parser=EvidenceArgumentParser(prog="python -m coverwhy_artifact_quality",description=__doc__)
    sub=parser.add_subparsers(dest="workflow",required=True)
    for name in ("pcm-signal-evidence","av-presentation-envelope","frame-presentation-cadence","subtitle-cue-timing","pdf-font-embedding-evidence","pdf-text-layer-evidence"):
        p=sub.add_parser(name)
        p.add_argument("evidence",help="explicit selected local saved artifact/report")
        p.add_argument("--json",action="store_true",help="emit privacy-minimized structured evidence")
        if name!="pcm-signal-evidence":p.add_argument("--complete-capture",action="store_true",help="caller attests relevant evidence collection is complete")
        if name=="av-presentation-envelope":
            p.add_argument("--audio-stream",required=True,type=_cli_int);p.add_argument("--video-stream",required=True,type=_cli_int)
            p.add_argument("--tolerance-ms",required=True,type=_cli_int)
        if name=="frame-presentation-cadence":p.add_argument("--video-stream",required=True,type=_cli_int)
        if name=="subtitle-cue-timing":p.add_argument("--media-duration-ms",required=True,type=_cli_int)
        if name=="pdf-text-layer-evidence":
            p.add_argument("candidate",nargs="?");p.add_argument("--same-page-order",action="store_true",help="explicit page ordinal identity attestation")
    try:
        a=parser.parse_args(argv)
        name=a.workflow
        if name=="pcm-signal-evidence":o=media.wave_samples(read_selected_bytes(a.evidence,media.MAX_WAVE))
        elif name=="av-presentation-envelope":
            o=media.av_envelope(read_selected_bytes(a.evidence,MAX_JSON),integer(a.audio_stream,0,2**31-1),integer(a.video_stream,0,2**31-1),a.complete_capture,integer(a.tolerance_ms,0,10**9))
        elif name=="frame-presentation-cadence":o=media.frame_cadence(read_selected_bytes(a.evidence,MAX_JSON),integer(a.video_stream,0,2**31-1),a.complete_capture)
        elif name=="subtitle-cue-timing":o=media.cue_timing(read_selected_bytes(a.evidence,media.MAX_VTT),integer(a.media_duration_ms,1,10**12),a.complete_capture)
        elif name=="pdf-font-embedding-evidence":o=documents.pdf_fonts(read_selected_bytes(a.evidence,documents.MAX_FONTS),a.complete_capture)
        else:
            need(not a.same_page_order or a.candidate is not None)
            raw,other=read_selected_pair(a.evidence,a.candidate,documents.MAX_BBOX) if a.candidate is not None else (read_selected_bytes(a.evidence,documents.MAX_BBOX),None)
            o=documents.pdf_text_layer(raw,other,a.complete_capture,a.same_page_order)
    except (EvidenceIOError,Invalid,ValueError,OverflowError,RecursionError,OSError):
        print("CoverWhy: invalid, inaccessible or unsupported selected artifact evidence.",file=sys.stderr);return 2
    if a.json:return emit_stdout(json.dumps(o,ensure_ascii=True,allow_nan=False,sort_keys=True,indent=2),limit_bytes=2*1024*1024)
    metrics=o["metrics"]
    headlines={
        "pcm-signal-evidence":(("sample_rate_hz","Sample rate (Hz)"),("channel_count","Channels"),("frame_count","Captured frames"),("all_channels_digital_zero_frames","All-channel digital-zero frames"),("longest_all_channel_digital_zero_run_frames","Longest all-channel zero run (frames)")),
        "av-presentation-envelope":(("audio_minus_video_start_seconds","Audio minus video starting extent (seconds)"),("audio_minus_video_end_seconds","Audio minus video ending extent (seconds)"),("declared_envelope_difference_exceeded","Declared envelope tolerance exceeded")),
        "frame-presentation-cadence":(("listed_frames","Listed frames"),("listed_intervals_with_positive_gap","Listed interval gaps"),("listed_intervals_with_overlap","Listed interval overlaps"),("literal_adjacent_duplicate_timestamp_count","Duplicate adjacent timestamps")),
        "subtitle-cue-timing":(("listed_cues","Listed cues"),("cue_starts_inside_an_earlier_cue_interval","Overlapping cue starts"),("cues_ending_after_declared_media_duration","Cues ending past duration")),
        "pdf-font-embedding-evidence":(("listed_fonts","Listed fonts"),("fonts_marked_not_embedded","Nonembedded font records"),("fonts_without_explicit_to_unicode_map","Fonts without explicit ToUnicode")),
        "pdf-text-layer-evidence":(("listed_page_count_change","Page count difference"),("paired_pages_with_newly_absent_listed_words","Paired pages newly without extracted words")),
    }
    lines=[name+": "+o["status"]]
    if name=="pdf-text-layer-evidence":
        data=metrics["before_or_single"];lines.append(f"First report: {data['listed_pages']} pages, {data['pages_without_listed_nonempty_words']} without listed words")
        if metrics["after"] is not None:
            data=metrics["after"];lines.append(f"Second report: {data['listed_pages']} pages, {data['pages_without_listed_nonempty_words']} without listed words")
    for key,label in headlines[name]:
        value=metrics[key]
        if isinstance(value,dict):value=value["numerator"]+"/"+value["denominator"]
        lines.append(label+": "+("unverified" if value is None else str(value)))
    lines+=[o["limits"][-1],"Use --json for privacy-minimized details; advisory only."]
    return emit_stdout("\n".join(lines))

if __name__=="__main__":raise SystemExit(main())
