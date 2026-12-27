"""Native RIFF/WAV and explicit selected FFprobe / WebVTT saved evidence."""
from __future__ import annotations

from fractions import Fraction
import struct
import re
from typing import Any

from .core import choice, fraction, integer, need, obj, parse, rational, result, seq

MAX_WAVE = 16 * 1024 * 1024
MAX_VTT = 2 * 1024 * 1024


def wave_samples(raw: bytes) -> dict[str, Any]:
    """Supported RIFF little-endian PCM16; no playback or waveform output."""
    need(12 <= len(raw) <= MAX_WAVE and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
         and struct.unpack_from("<I", raw, 4)[0] == len(raw)-8)
    position = 12
    fmt = data = None
    chunks = 0
    while position < len(raw):
        need(position + 8 <= len(raw) and chunks < 10000)
        tag = raw[position:position+4]
        n = struct.unpack_from("<I", raw, position+4)[0]
        start = position+8
        end = start+n
        next_pos = end + n % 2
        need(next_pos <= len(raw))
        if n % 2:
            need(raw[end] == 0)
        if tag == b"fmt ":
            need(fmt is None and data is None and n == 16)
            fmt = struct.unpack_from("<HHIIHH", raw, start)
        elif tag == b"data":
            need(fmt is not None and data is None)
            data = raw[start:end]
        # Ancillary chunks are never interpreted or exposed.
        position = next_pos
        chunks += 1
    need(fmt is not None and data is not None and position == len(raw))
    assert fmt is not None and data is not None
    compression, channels, sample_rate, byte_rate, block_align, precision = fmt
    need(compression == 1 and precision == 16 and 1 <= channels <= 8 and 8000 <= sample_rate <= 192000
         and block_align == channels * 2 and byte_rate == sample_rate * block_align and len(data) % block_align == 0)
    frames = len(data) // block_align
    need(frames > 0)
    peaks = [0] * channels
    rails = [0] * channels
    zeroes = [0] * channels
    totals = [0] * channels
    all_zero = longest_zero_run = run = 0
    pattern = "<" + "h" * channels
    for frame in struct.iter_unpack(pattern, data):
        for index, n in enumerate(frame):
            peaks[index] = max(peaks[index], abs(n))
            rails[index] += n in (-32768, 32767)
            zeroes[index] += n == 0
            totals[index] += n
        if not any(frame):
            all_zero += 1
            run += 1
            longest_zero_run = max(longest_zero_run, run)
        else:
            run = 0
    rows = [{"channel_slot": i+1, "peak_absolute_sample": peaks[i], "full_scale_rail_sample_count": rails[i],
             "digital_zero_sample_count": zeroes[i], "mean_signed_sample_amplitude": fraction(Fraction(totals[i], frames))}
            for i in range(channels)]
    return result("pcm-signal-evidence", "review_observations" if any(rails) or all_zero == frames else "observations_only",
                  {"sample_rate_hz": sample_rate, "channel_count": channels, "frame_count": frames,
                   "recorded_duration_seconds": fraction(Fraction(frames,sample_rate)), "channels": rows,
                   "all_channels_digital_zero_frames": all_zero,
                   "longest_all_channel_digital_zero_run_frames": longest_zero_run},
                  "Exact digital PCM samples, not evidence of analog clipping, perceived loudness, microphone failure or intended silence. Full-scale rails and all-channel zero frames are literal observations.")


def _ignored_side_data(value: Any) -> None:
    # FFprobe 7.x can retain side_data_list even when -show_entries
    # explicitly suppresses its fields. Accept only a small scalar metadata
    # projection, never infer skip-samples, padding, codec/display or clock
    # behavior from it. Nested payloads/dicts/long fields are unsupported.
    for entry in seq(value,64):
        need(isinstance(entry,dict) and len(entry)<=32)
        for key,val in entry.items():
            need(re.fullmatch(r"[A-Za-z0-9_]{1,64}",key) is not None)
            acceptable=(val is None or type(val) is bool or type(val) is int and -(1<<63)<=val<(1<<63)
                        or isinstance(val,str) and len(val)<=512 and all(ord(c)>=32 and ord(c)!=127 for c in val))
            need(acceptable)


def _timing(raw: bytes, section: str, stamp: str) -> tuple[dict[int, tuple[str, Fraction]], dict[int, list[tuple[int | None, int | None]]]]:
    d = obj(parse(raw), "streams", section, optional=("programs", "stream_groups"))
    # Restrict to explicitly selected simple standalone stream metadata. A
    # producer may emit empty optional groups even with fields suppressed.
    need(all(not seq(d[k]) for k in ("programs", "stream_groups") if k in d))
    streams: dict[int, tuple[str, Fraction]] = {}
    for row in seq(d["streams"],128):
        p=obj(row,"index","codec_type","time_base",optional=("side_data_list",))
        if "side_data_list" in p:_ignored_side_data(p["side_data_list"])
        i=integer(p["index"],0,2**31-1)
        need(i not in streams)
        streams[i]=(choice(p["codec_type"],("audio","video","subtitle","data","attachment","unknown")),rational(p["time_base"]))
    timings: dict[int,list[tuple[int | None,int | None]]] = {i:[] for i in streams}
    for row in seq(d[section]):
        p=obj(row,"stream_index",optional=(stamp,"duration","side_data_list"))
        if "side_data_list" in p:_ignored_side_data(p["side_data_list"])
        i=integer(p["stream_index"],0,2**31-1)
        need(i in streams)
        t=integer(p[stamp],-(1<<63),(1<<63)-1) if stamp in p else None
        # FFmpeg AV_NOPTS_VALUE is int64-min, a missing timestamp sentinel,
        # not a precise presentation instant. Native output often omits it.
        if t == -(1<<63):
            t = None
        duration=integer(p["duration"],0,(1<<63)-1) if "duration" in p else None
        timings[i].append((t,duration))
    return streams,timings


def av_envelope(raw: bytes, audio: int, video: int, complete: bool, tolerance_ms: int) -> dict[str, Any]:
    streams,timings = _timing(raw,"packets","pts")
    need(audio in streams and video in streams and streams[audio][0]=="audio" and streams[video][0]=="video")
    intervals: list[tuple[Fraction,Fraction] | None] = []
    metadata=[]
    for kind,i in (("audio",audio),("video",video)):
        entries=timings[i]
        valid=[(t,d) for t,d in entries if t is not None and d is not None and d>0]
        tb=streams[i][1]
        metadata.append({"stream_kind":kind,"listed_packets":len(entries),"packets_with_positive_duration_and_pts":len(valid),
                         "packets_without_complete_interval":len(entries)-len(valid)})
        intervals.append((min(t for t,_ in valid)*tb,max(t+d for t,d in valid)*tb) if entries and len(valid)==len(entries) else None)
    a,b=intervals
    comp=complete and a is not None and b is not None
    start=end=None
    if comp and a is not None and b is not None:
        start=a[0]-b[0]
        end=a[1]-b[1]
    exceeds = max(abs(start),abs(end)) > Fraction(tolerance_ms,1000) if start is not None and end is not None else None
    return result("av-presentation-envelope", "review_observations" if exceeds else "observations_only" if comp else "needs_evidence",
                  {"caller_attests_complete_capture":complete,"selected_streams":metadata,
                   "audio_minus_video_start_seconds":fraction(start),"audio_minus_video_end_seconds":fraction(end),
                   "declared_max_absolute_envelope_difference_ms":tolerance_ms,"declared_envelope_difference_exceeded":exceeds},
                  "Envelope uses complete listed packet presentation timestamp intervals only, not decoder delay, edit lists, audio/video content synchronization, contiguous coverage or playback correctness. Encoder priming and reordered packets may change endpoints; bounded scalar side-data metadata is ignored, not a padding correction.")


def frame_cadence(raw: bytes, stream: int, complete: bool) -> dict[str, Any]:
    streams, timings = _timing(raw,"frames","best_effort_timestamp")
    need(stream in streams and streams[stream][0]=="video")
    entries=timings[stream]
    tb=streams[stream][1]
    gaps=overlaps=duplicate=backward=unknown=0
    max_gap=0
    for (t,d),(n,_) in zip(entries,entries[1:]):
        if t is None or n is None:
            unknown+=1
            continue
        if n==t:duplicate+=1
        elif n<t:backward+=1
        if d is None or d<=0 or n<t:
            unknown+=1
            continue
        delta=n-t-d
        if delta>0:
            gaps+=1
            max_gap=max(max_gap,delta)
        elif delta<0:
            overlaps+=1
    incomplete = sum(t is None or d is None or d<=0 for t,d in entries)
    comp=complete and len(entries)>1 and not incomplete and not unknown
    findings=bool(gaps or overlaps or duplicate or backward)
    return result("frame-presentation-cadence", "review_observations" if findings else "observations_only" if comp else "needs_evidence",
                  {"caller_attests_complete_capture":complete,"listed_frames":len(entries),"adjacent_pairs":max(0,len(entries)-1),
                   "frames_without_positive_duration_and_timestamp":incomplete,"adjacent_pairs_without_comparable_interval":unknown,
                   "literal_adjacent_duplicate_timestamp_count":duplicate,"literal_adjacent_backward_timestamp_count":backward,
                   "listed_intervals_with_positive_gap":gaps,"listed_intervals_with_overlap":overlaps,
                   "largest_listed_positive_gap_seconds":fraction(max_gap*tb) if gaps else None,
                   "complete_selected_adjacent_interval_review":comp},
                  "Best-effort decoded presentation timestamp and explicit frame-duration adjacency only. Variable frame cadence may be intended; a gap/overlap is not proof of dropped frames, visual stutter or playback behavior. Bounded scalar side-data metadata is ignored. Partial capture cannot establish absence.")


STAMP=r"(?:(\d{2,6}):)?([0-5]\d):([0-5]\d)\.(\d{3})"
TIMING=re.compile(r"("+STAMP+r") --> ("+STAMP+r")")

def _millis(parts: tuple[str | None,...]) -> int:
    h,m,s,ms=parts
    assert m is not None and s is not None and ms is not None
    return ((int(h or '0')*60+int(m))*60+int(s))*1000+int(ms)


def cue_timing(raw: bytes, duration_ms: int, complete: bool) -> dict[str, Any]:
    need(0<len(raw)<=MAX_VTT)
    text=raw.decode("utf-8-sig","strict").replace("\r\n","\n")
    need(not any(ord(c)<32 and c not in "\n\t" for c in text))
    lines=text.split("\n");need(len(lines)<=50000 and all(len(s)<=8192 for s in lines) and lines[0]=="WEBVTT")
    # Restrict to simple file-local timing with no external timestamp map,
    # regions, styles or cue settings. Native generated blank-line blocks.
    need(len(lines)>1 and lines[1].strip()=="")
    blocks: list[list[str]]=[];block: list[str]=[]
    for line in lines[2:]:
        if not line.strip():
            if block:blocks.append(block);block=[]
        else:block.append(line)
    if block:blocks.append(block)
    need(len(blocks)<=MAX_ROWS_LOCAL)
    intervals: list[tuple[int,int]]=[];notes=0
    for block_lines in blocks:
        b=block_lines
        if b[0]=="NOTE" or b[0].startswith("NOTE "):
            notes+=1;continue
        if b[0] in ("STYLE","REGION") or any(s.startswith("X-TIMESTAMP-MAP") for s in b):
            need(False)
        timing_at=0 if "-->" in b[0] else 1
        need(len(b)>timing_at+1)
        # Simple WebVTT cue text cannot contain the raw timing arrow. In
        # particular, a missing blank separator must not turn a second cue
        # into harmless payload and falsely report no overlap.
        need(all("-->" not in line for line in b[timing_at+1:]))
        match=TIMING.fullmatch(b[timing_at])
        need(match is not None)
        assert match is not None
        start,end=_millis(match.groups()[1:5]),_millis(match.groups()[6:10])
        need(start<end)
        intervals.append((start,end))
    out_of_range=sum(b>duration_ms for _,b in intervals)
    # Sorted interval sweep; count newly overlapping cue starts, not pairwise
    # overlap cardinality. Clip only for measured in-duration union.
    overlaps=0;active_end=-1;covered=0;union_end=0
    for begin,finish in sorted(intervals):
        overlaps+=begin<active_end
        active_end=max(active_end,finish)
        c,e=min(begin,duration_ms),min(finish,duration_ms)
        covered+=max(0,e-max(c,union_end));union_end=max(union_end,e)
    return result("subtitle-cue-timing", "review_observations" if overlaps or out_of_range else "observations_only" if complete and intervals else "needs_evidence",
                  {"caller_attests_complete_capture":complete,"listed_cues":len(intervals),"ignored_note_blocks":notes,
                   "cue_starts_inside_an_earlier_cue_interval":overlaps,"cues_ending_after_declared_media_duration":out_of_range,
                   "declared_media_duration_ms":duration_ms,"listed_cue_union_within_declared_duration_ms":covered,
                   "uncovered_declared_time_ms":duration_ms-covered if complete else None},
                  "Explicit WebVTT local cue timing only; overlap can be intentional, uncovered time isn't proof of missing captions. No timestamp-map/settings/style/region support, cue text output, media inspection or caption accuracy claim.")

MAX_ROWS_LOCAL=10000
