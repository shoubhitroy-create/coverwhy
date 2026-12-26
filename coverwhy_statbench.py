"""Offline repeated-run evidence from native benchstat CSV and hyperfine JSON.

No commands are executed and no p-values are computed. Statistical advisories
require explicit trust, reported p plus effect thresholds, adequate recorded
samples and matching declared environment. No automatic gate.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
import io
import json
import os
import re
import stat
import sys
from typing import Any, Optional

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 20_000
MAX_RESULTS = 2000
MAX_SAMPLES = 500_000
MIN_RUNS = 6
MAX_NAME = 2048
MAX_NUMBER = Decimal("1e30")
MIN_NUMBER = Decimal("1e-30")
MAX_SECONDS = Decimal("31622400")
TOP = 20
UNITS = {"sec/op": ("time_per_operation", 0), "s/op": ("time_per_operation", 0),
         "ms/op": ("time_per_operation", -3), "us/op": ("time_per_operation", -6),
         "ns/op": ("time_per_operation", -9), "B/op": ("allocated_bytes_per_operation", 0),
         "allocs/op": ("allocations_per_operation", 0)}
CANONICAL = {"time_per_operation": "s/op", "allocated_bytes_per_operation": "B/op",
             "allocations_per_operation": "allocs/op", "wall_time_per_run": "s/run"}
P_CELL = re.compile(r"(?:p=([01]\.[0-9]{3}) )?n=([0-9]{1,8})(?:\+([0-9]{1,8}))?")
NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
PCT = re.compile(r"[+-]?[0-9]{1,32}(?:\.[0-9]{1,12})?%")
CONTEXT_FIELDS = ("benchmark", "cpu", "toolchain", "config")
BASIS = (
    "Recorded repeated-run summaries are descriptive, not causal regressions. The minimum sample count is "
    "an evidence-quality heuristic, not guaranteed statistical power. Hyperfine p-values are not inferred. "
    "Benchstat p-values and CI cells are externally reported and rounded; raw samples, test assumptions, warnings "
    "on stderr, multiple testing and provenance are not independently verified. Only explicitly trusted reported "
    "p-values plus effect and alpha thresholds, finite reported intervals, adequate counts and matching declared "
    "environment can support an advisory. Equal declared environment is not proof of equal actual conditions. "
    "Wall time, time/op, allocated bytes/op and allocs/op remain separate; no automatic gate."
)


class InputError(ValueError):
    """Static safe diagnostic."""


@dataclass
class Evidence:
    slot: int
    identity: tuple[str, ...]
    center: Decimal
    samples: int
    spread: Optional[Decimal]
    iqr: Optional[Decimal]
    valid: bool


@dataclass
class ReportedPair:
    table: int
    row: int
    metric: str
    before: Optional[Decimal]
    after: Optional[Decimal]
    before_ci: Optional[Decimal]
    after_ci: Optional[Decimal]
    before_n: Optional[int]
    after_n: Optional[int]
    p: Optional[Decimal]
    producer_delta: Optional[Decimal]
    delta_state: str
    ambiguous: bool = False


@dataclass
class Benchstat:
    pairs: list[ReportedPair]
    supported_tables: int
    unsupported_tables: int
    skipped_geomeans: int


@dataclass
class Hyperfine:
    entries: list[Evidence]
    sample_count: int


def _parse_int(text: str) -> int:
    if len(text)>24:
        raise InputError("JSON integer exceeds supported length.")
    return int(text)


def _parse_decimal(text: str) -> Decimal:
    if len(text)>64:
        raise InputError("JSON number exceeds supported length.")
    try:
        n=Decimal(text)
    except InvalidOperation:
        raise InputError("Invalid numeric evidence.") from None
    if not n.is_finite() or abs(n.adjusted())>50:
        raise InputError("Number exceeds supported range.")
    return n


def _bad_constant(_value: str) -> Any:
    raise InputError("Non-finite JSON numbers are unsupported.")


def _pairs(pairs: list[tuple[str,Any]]) -> dict[str,Any]:
    result: dict[str,Any]={}
    for key,value in pairs:
        if key in result:
            raise InputError("Duplicate JSON object key.")
        result[key]=value
    return result


def parse_json(raw: bytes) -> Any:
    if len(raw)>MAX_BYTES:
        raise InputError("Input exceeds 16 MiB.")
    quoted=escaped=False
    depth=tokens=0
    for byte in raw:
        if quoted:
            if escaped:
                escaped=False
            elif byte==92:
                escaped=True
            elif byte==34:
                quoted=False
        elif byte==34:
            quoted=True
        elif byte in (91,123):
            depth+=1
            tokens+=1
            if depth>64:
                raise InputError("JSON exceeds 64 nesting levels.")
        elif byte in (93,125):
            depth-=1
            tokens+=1
            if depth<0:
                raise InputError("Invalid JSON structure.")
        elif byte in (44,58):
            tokens+=1
        if tokens>2_000_000:
            raise InputError("JSON exceeds two million structural elements.")
    try:
        return json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs,parse_int=_parse_int,
                          parse_float=_parse_decimal,parse_constant=_bad_constant)
    except (UnicodeError,json.JSONDecodeError,RecursionError,OverflowError):
        raise InputError("Expected valid UTF-8 JSON within limits.") from None


def read_saved(path: str) -> bytes:
    try:
        if path=="-":
            raw=sys.stdin.buffer.read(MAX_BYTES+1)
        else:
            if not path or path.startswith(("//","\\\\")) or "://" in path:
                raise InputError("Select a local regular file or '-'.")
            old=os.lstat(path)
            if not stat.S_ISREG(old.st_mode) or getattr(old,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0):
                raise InputError("Select a regular file, not a link or device.")
            if old.st_size>MAX_BYTES:
                raise InputError("Input exceeds 16 MiB.")
            flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_BINARY",0)|getattr(os,"O_NONBLOCK",0)
            with os.fdopen(os.open(path,flags),"rb") as handle:
                opened=os.fstat(handle.fileno())
                if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(old,opened):
                    raise InputError("Input changed while opening.")
                raw=handle.read(MAX_BYTES+1)
                end=os.fstat(handle.fileno())
                if (opened.st_size,opened.st_mtime_ns,opened.st_ctime_ns)!=(end.st_size,end.st_mtime_ns,end.st_ctime_ns):
                    raise InputError("Input changed while reading.")
    except (OSError,ValueError) as exc:
        if isinstance(exc,InputError):
            raise
        raise InputError("Cannot read selected saved input.") from None
    if len(raw)>MAX_BYTES:
        raise InputError("Input exceeds 16 MiB.")
    return raw


def _number(value: Any,signed: bool=False) -> Decimal:
    if type(value) is int:
        if abs(value)>10**30:
            raise InputError("Number outside supported range.")
        n=Decimal(value)
    elif isinstance(value,Decimal):
        n=value
    elif type(value) is float:
        n=Decimal(str(value))
    else:
        raise InputError("Expected numeric benchmark evidence.")
    if (not n.is_finite() or len(n.as_tuple().digits)>40 or abs(n.adjusted())>50 or
            n<0 and not signed or n.copy_abs()>MAX_NUMBER or n!=0 and n.copy_abs()<MIN_NUMBER):
        raise InputError("Number outside supported range.")
    return n if n!=0 else Decimal(0)


def _cell(value: str,signed: bool=False) -> Decimal:
    if len(value)>64 or not NUM.fullmatch(value):
        raise InputError("Unsupported CSV numeric cell.")
    return _number(_parse_decimal(value),signed)


def _time(value: Any) -> Decimal:
    n=_number(value)
    if n>MAX_SECONDS:
        raise InputError("Timing exceeds 366 days.")
    return n


def _count(value: str) -> int:
    n=int(value)
    if not 1<=n<=100_000_000:
        raise InputError("Invalid sample count.")
    return n


def _name(value: Any) -> str:
    if not isinstance(value,str) or not value.strip() or len(value)>MAX_NAME:
        raise InputError("Missing or invalid bounded identity.")
    return value


def _percentage(value: str,signed: bool=False) -> Decimal:
    if not PCT.fullmatch(value):
        raise InputError("Unsupported CSV percentage cell.")
    return _cell(value[:-1],signed)


def _ci(value: str) -> Optional[Decimal]:
    return None if value in ("","∞","?") else _percentage(value)


def _normalize(value: str,unit: str) -> Optional[Decimal]:
    if not value:
        return None
    with localcontext() as ctx:
        ctx.prec=100
        metric,exp=UNITS[unit]
        n=_cell(value).scaleb(exp)
    if n>MAX_NUMBER or n!=0 and n<MIN_NUMBER or metric=="time_per_operation" and n>MAX_SECONDS:
        raise InputError("Converted metric outside supported range.")
    return n


def _parse_p(value: str) -> tuple[Optional[Decimal],Optional[int],Optional[int]]:
    if not value:
        return None,None,None
    match=P_CELL.fullmatch(value)
    if match is None:
        raise InputError("Unsupported benchstat p/sample-count cell.")
    a=_count(match[2])
    b=_count(match[3]) if match[3] is not None else a
    p=Decimal(match[1]) if match[1] is not None else None
    if p is not None and not 0<=p<=1:
        raise InputError("Reported p-value outside [0,1].")
    return p,a,b


def _blank(row: list[str]) -> bool:
    return not row or all(cell=="" for cell in row)


def parse_benchstat(raw: bytes) -> Benchstat:
    """Native two-input benchstat CSV subset; record ordinals, not raw labels."""
    if len(raw)>MAX_BYTES:
        raise InputError("Input exceeds 16 MiB.")
    try:
        reader=csv.reader(io.StringIO(raw.decode("utf-8"),newline=""),strict=True)
        rows: list[tuple[int,list[str]]]=[]
        for index,row in enumerate(reader,1):
            if index>MAX_ROWS:
                raise InputError("CSV exceeds 20,000 records.")
            if len(row)>7 or any(len(cell)>MAX_NAME for cell in row):
                raise InputError("Unsupported CSV shape or cell length; choose two-input benchstat CSV.")
            rows.append((index,row))
    except (UnicodeError,csv.Error):
        raise InputError("Expected valid UTF-8 benchstat CSV.") from None
    pairs: list[ReportedPair]=[]
    supported=unsupported=geomeans=tables=0
    i=0
    while i<len(rows):
        _,raw_row=rows[i]
        if _blank(raw_row) or len(raw_row)==1 and ":" in raw_row[0]:
            i+=1
            continue
        header=raw_row+[""]*(7-len(raw_row))
        if not (header[0]==header[2]==header[4]==header[5]==header[6]=="" and header[1].strip() and header[3].strip()):
            raise InputError("Expected native benchstat two-input header.")
        i+=1
        if i>=len(rows):
            raise InputError("Truncated benchstat table header.")
        _,shape=rows[i]
        if len(shape)!=7 or shape[0] or shape[2]!="CI" or shape[4]!="CI" or shape[5:]!=["vs base","P"]:
            raise InputError("Expected benchstat metric/CI/delta/P columns.")
        if shape[1]!=shape[3]:
            raise InputError("Benchstat columns use incompatible units.")
        unit=shape[1]
        enabled=unit in UNITS
        tables+=1
        if enabled:
            supported+=1
        else:
            unsupported+=1
        i+=1
        items: list[tuple[str,ReportedPair]]=[]
        while i<len(rows):
            row_number,raw_cells=rows[i]
            if _blank(raw_cells) or len(raw_cells)==1 and ":" in raw_cells[0]:
                break
            cells=raw_cells+[""]*(7-len(raw_cells))
            if not cells[0]:
                break
            i+=1
            if not enabled:
                continue
            if cells[0]=="geomean" and cells[2]==cells[4]==cells[6]=="":
                geomeans+=1
                continue
            name=_name(cells[0])
            a,b=_normalize(cells[1],unit),_normalize(cells[3],unit)
            ca,cb=_ci(cells[2]),_ci(cells[4])
            if a is None and b is None or a is None and cells[2] or b is None and cells[4]:
                raise InputError("Incomplete benchstat benchmark row.")
            p,n1,n2=_parse_p(cells[6])
            delta=None
            delta_state="unreported"
            if cells[5]=="~":
                delta_state="producer_suppressed"
            elif cells[5]=="?":
                delta_state="producer_undefined"
            elif cells[5]:
                delta=_percentage(cells[5],True)
                delta_state="producer_reported"
            if a is None or b is None:
                if cells[5] or cells[6]:
                    raise InputError("One-sided row contains unsupported comparison evidence.")
            elif a==0:
                if delta is not None and not (b==0 and delta==0):
                    raise InputError("Reported percentage conflicts with zero baseline.")
            elif delta is not None:
                with localcontext() as ctx:
                    ctx.prec=100
                    calc=(b-a)*100/a
                    if abs(calc-delta)>Decimal("0.005000000001")+abs(calc)*Decimal("1e-12"):
                        raise InputError("Benchstat displayed delta disagrees with recorded centers.")
            items.append((name,ReportedPair(tables,row_number,UNITS[unit][0],a,b,ca,cb,n1,n2,p,delta,delta_state)))
        counts=Counter(name for name,_ in items)
        for name,pair in items:
            pair.ambiguous=counts[name]!=1
            pairs.append(pair)
    if not tables:
        raise InputError("No native benchstat comparison tables found.")
    return Benchstat(pairs,supported,unsupported,geomeans)


def _close(a: Decimal,b: Decimal) -> bool:
    return abs(a-b)<=max(abs(a),abs(b))*Decimal("1e-8")+Decimal("1e-18")


def _quantile(data: list[Decimal],quarter: int) -> Decimal:
    index,remainder=divmod((len(data)-1)*quarter,4)
    return data[index] if remainder==0 else (data[index]*(4-remainder)+data[index+1]*remainder)/4


def parse_hyperfine(obj: Any) -> Hyperfine:
    if not isinstance(obj,dict) or not isinstance(obj.get("results"),list):
        raise InputError("Expected native hyperfine JSON results array.")
    rows=obj["results"]
    if len(rows)>MAX_RESULTS:
        raise InputError("Hyperfine input exceeds 2,000 result records.")
    entries=[]
    samples=0
    for slot,row in enumerate(rows,1):
        if not isinstance(row,dict):
            raise InputError("Each hyperfine result must be an object.")
        identity=[_name(row.get("command"))]
        params=row.get("parameters",{})
        if not isinstance(params,dict) or len(params)>64:
            raise InputError("Invalid hyperfine parameter metadata.")
        for key,value in sorted(params.items()):
            identity.extend((_name(key),_name(value)))
        values,codes=row.get("times"),row.get("exit_codes")
        if not isinstance(values,list) or not values or not isinstance(codes,list) or len(values)!=len(codes):
            raise InputError("Hyperfine requires nonempty times and one exit code per sample.")
        samples+=len(values)
        if samples>MAX_SAMPLES:
            raise InputError("Hyperfine input exceeds 500,000 samples.")
        if any(type(code) is not int or not -(1<<31)<=code<(1<<32) for code in codes):
            raise InputError("Invalid hyperfine exit code.")
        if "unit" in row and row["unit"]!="s":
            raise InputError("Native hyperfine times must be seconds.")
        data=sorted(_time(value) for value in values)
        n=len(data)
        for key in ("user","system"):
            if row.get(key) is not None:
                _time(row[key])  # validated but never compared as wall time
        with localcontext() as ctx:
            ctx.prec=100
            median=_quantile(data,2)
            iqr=_quantile(data,3)-_quantile(data,1) if n>=2 else None
            mean=sum(data,Decimal(0))/n
            spread=((sum(((x-mean)*(x-mean) for x in data),Decimal(0))/(n-1)).sqrt() if n>1 else None)
            for key,computed in (("min",data[0]),("max",data[-1]),("mean",mean),("median",median)):
                if not _close(_time(row.get(key)),computed):
                    raise InputError("Hyperfine summary disagrees with saved timing samples.")
            reported=row.get("stddev")
            if spread is not None:
                if reported is None or not _close(_time(reported),spread):
                    raise InputError("Hyperfine standard deviation disagrees with saved timing samples.")
            elif reported is not None and _time(reported)!=0:
                raise InputError("Single-sample hyperfine spread is inconsistent.")
        entries.append(Evidence(slot,tuple(identity),median,n,spread,iqr,all(code==0 for code in codes)))
    return Hyperfine(entries,samples)


def assess_environment(obj: Any=None) -> dict[str,Any]:
    """Optional user declarations, never values or proof of environment."""
    if obj is None:
        return {"status":"unverified","changed_fields":[],"missing_fields":list(CONTEXT_FIELDS)}
    if not isinstance(obj,dict) or not isinstance(obj.get("before"),dict) or not isinstance(obj.get("after"),dict):
        raise InputError("Environment evidence must contain before and after objects.")
    first,second=obj["before"],obj["after"]
    changed=[]
    missing=[]
    for field in CONTEXT_FIELDS:
        a,b=first.get(field),second.get(field)
        if a is not None:
            a=_name(a)
        if b is not None:
            b=_name(b)
        if a is None or b is None:
            missing.append(field)
        elif a!=b:
            changed.append(field)
    status="environment_drift" if changed else ("unverified" if missing else "matching_declarations")
    return {"status":status,"changed_fields":changed,"missing_fields":missing,
            "basis":"User-declared workload, CPU, toolchain and configuration; not independently measured."}


def _string(n: Optional[Decimal]) -> Optional[str]:
    if n is None:
        return None
    if not n:
        return "0"
    with localcontext() as ctx:
        ctx.prec=100
        return str(n.normalize())


def _pct(n: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec=100
        return format(n.quantize(Decimal("0.000001")),"f")


def _options(effect: Decimal,alpha: Optional[Decimal],trusted: bool) -> tuple[Decimal,Optional[Decimal]]:
    effect=_number(effect)
    if effect>10000:
        raise InputError("Effect threshold exceeds 10000 percent.")
    if (alpha is not None)!=trusted:
        raise InputError("Trust opt-in and explicit alpha must be supplied together.")
    if alpha is not None:
        alpha=_number(alpha)
        if not 0<alpha<1:
            raise InputError("Alpha must be strictly between zero and one.")
    return effect,alpha


def _effect(before: Optional[Decimal],after: Optional[Decimal],threshold: Decimal
            ) -> tuple[Optional[Decimal],str]:
    if before is None:
        return None,"only_after"
    if after is None:
        return None,"only_before"
    if before==0:
        return None,"zero_baseline_percentage_undefined"
    with localcontext() as ctx:
        ctx.prec=100
        d=after-before
        change=d*100/before
        crosses=abs(d)*100>=before*threshold
        direction=("increase" if d>0 else "decrease") if d!=0 and crosses else "within_threshold"
    return change,direction


def _disposition(direction: str,adequate: bool,env: dict[str,Any]) -> str:
    if direction in ("only_after","only_before","zero_baseline_percentage_undefined"):
        return direction
    if env["status"]=="environment_drift":
        return "environment_drift_inconclusive"
    if not adequate:
        return "insufficient_repeated_samples"
    if direction=="increase":
        return "observed_increase_no_significance_claim"
    if direction=="decrease":
        return "observed_decrease_no_significance_claim"
    return "within_effect_threshold"


def _ranks(records: list[dict[str,Any]]) -> dict[str,Any]:
    # Separate units and distinguish observed/advisory labels. Never add
    # seconds, allocated bytes and allocation counts.
    groups: dict[str,list[dict[str,Any]]]={}
    for r in records:
        groups.setdefault(r["metric"],[]).append(r)
    result={}
    for metric,rows in sorted(groups.items()):
        up=[row for row in rows if row["direction"]=="increase"]
        down=[row for row in rows if row["direction"]=="decrease"]
        up.sort(key=lambda x:Decimal(x["change_percent"]),reverse=True)
        down.sort(key=lambda x:Decimal(x["change_percent"]))
        result[metric]={"unit":CANONICAL[metric],"count":len(rows),"increase_count":len(up),"decrease_count":len(down),
                        "largest_increases":up[:TOP],"largest_decreases":down[:TOP]}
    return result


def analyze_benchstat(data: Benchstat,effect: Decimal,alpha: Optional[Decimal]=None,
                      trust_p: bool=False,context: Any=None) -> dict[str,Any]:
    threshold,alpha=_options(effect,alpha,trust_p)
    env=assess_environment(context)
    counts: Counter[str]=Counter()
    records=[]
    for pair in data.pairs:
        change,direction=_effect(pair.before,pair.after,threshold)
        adequate=(pair.before_n is not None and pair.after_n is not None and pair.before_n>=MIN_RUNS
                  and pair.after_n>=MIN_RUNS and pair.before_ci is not None and pair.after_ci is not None)
        disposition=_disposition(direction,adequate,env)
        # Benchstat formats P with three decimals. p=0.000 is not exact zero.
        p_upper=None
        if pair.p is not None:
            p_upper=min(Decimal(1),pair.p+Decimal("0.0005"))
        advisory_possible=(trust_p and alpha is not None and p_upper is not None and p_upper<alpha
                           and adequate and env["status"]=="matching_declarations"
                           and pair.delta_state=="producer_reported" and pair.producer_delta is not None)
        if pair.ambiguous:
            disposition="ambiguous_identity"
            change=None
            direction="unavailable"
        elif advisory_possible and direction in ("increase","decrease"):
            disposition="trusted_p_effect_"+direction+"_advisory"
        counts[disposition]+=1
        records.append({"table":pair.table,"csv_record":pair.row,"metric":pair.metric,"unit":CANONICAL[pair.metric],
                        "before":_string(pair.before),"after":_string(pair.after),
                        "before_ci_percent_reported":_string(pair.before_ci),"after_ci_percent_reported":_string(pair.after_ci),
                        "before_samples":pair.before_n,"after_samples":pair.after_n,
                        "reported_p":format(pair.p,".3f") if pair.p is not None else None,
                        "p_rounding_upper_bound":_string(p_upper),
                        "producer_delta_percent":_string(pair.producer_delta),"producer_delta_state":pair.delta_state,
                        "change_percent":_pct(change) if change is not None else None,
                        "direction":direction,"disposition":disposition})
    return {"format":"benchstat","basis":BASIS,"effect_threshold_percent":format(threshold,"f"),
            "trusted_p_opt_in":trust_p,"alpha":_string(alpha),"environment":env,
            "supported_tables":data.supported_tables,"unsupported_tables":data.unsupported_tables,
            "ignored_geomean_rows":data.skipped_geomeans,"records":records,
            "disposition_counts":dict(counts),"metric_rankings":_ranks(records),
            "p_note":"Only supplied native p cells are used. The displayed three-decimal p is rounded, so advisory "
                     "requires p+0.0005 (capped at 1) strictly below alpha. A producer '~' is not zero effect. "
                     "A missing p is not p=0; stderr warnings and statistical assumptions are not captured by CSV."}


def _hrow(item: Evidence) -> dict[str,Any]:
    return {"slot":item.slot,"samples":item.samples,"median_seconds":_string(item.center),
            "sample_stddev_seconds":_string(item.spread),"iqr_seconds":_string(item.iqr),
            "all_exit_codes_zero":item.valid}


def hyperfine_summary(data: Hyperfine) -> dict[str,Any]:
    counts=Counter(item.identity for item in data.entries)
    return {"format":"hyperfine","basis":BASIS,"results":len(data.entries),"total_samples":data.sample_count,
            "duplicate_identity_groups":sum(n>1 for n in counts.values()),
            "records":[_hrow(item) for item in data.entries],
            "iqr_definition":"Linear interpolation at index (n-1)*p, Q3-Q1.",
            "basis_scope":"Exact command label plus parameter map is an opaque identity; equal labels do not prove equal workload."}


def compare_hyperfine(before: Hyperfine,after: Hyperfine,effect: Decimal,context: Any=None) -> dict[str,Any]:
    threshold,_=_options(effect,None,False)
    env=assess_environment(context)
    left: dict[tuple[str,...],list[Evidence]]={}
    right: dict[tuple[str,...],list[Evidence]]={}
    for target,data in ((left,before),(right,after)):
        for item in data.entries:
            target.setdefault(item.identity,[]).append(item)
    records=[]
    ambiguous=[]
    counts: Counter[str]=Counter()
    for key in sorted(set(left)|set(right)):
        a,b=left.get(key,[]),right.get(key,[])
        if len(a)>1 or len(b)>1:
            ambiguous.append({"before_slots":[i.slot for i in a],"after_slots":[i.slot for i in b]})
            counts["ambiguous_identity"]+=1
            continue
        first,second=a[0] if a else None,b[0] if b else None
        change,direction=_effect(first.center if first else None,second.center if second else None,threshold)
        adequate=bool(first and second and first.samples>=MIN_RUNS and second.samples>=MIN_RUNS)
        disposition=_disposition(direction,adequate,env)
        if first is not None and second is not None and (not first.valid or not second.valid):
            disposition="nonzero_exit_samples_inconclusive"
            direction="unavailable"
            change=None
        counts[disposition]+=1
        records.append({"before_slot":first.slot if first else None,"after_slot":second.slot if second else None,
                        "metric":"wall_time_per_run","unit":"s/run","before":_hrow(first) if first else None,
                        "after":_hrow(second) if second else None,"change_percent":_pct(change) if change is not None else None,
                        "direction":direction,"disposition":disposition,"reported_p":None})
    return {"format":"hyperfine","basis":BASIS,"effect_threshold_percent":format(threshold,"f"),
            "environment":env,"before":hyperfine_summary(before),"after":hyperfine_summary(after),
            "ambiguous_identity_groups":ambiguous,"records":records,"disposition_counts":dict(counts),
            "metric_rankings":_ranks(records),"p_note":"Hyperfine JSON supplies wall samples, not p-values. No significance is inferred.",
            "identity_note":"Exact command label plus parameter map; caller must ensure same workload. Unmatched labels are absent only from the supplied list."}


def _threshold(value: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,8})?",value):
        raise InputError("Threshold/alpha must be a bounded decimal number.")
    return _number(_parse_decimal(value))


def render(report: dict[str,Any]) -> str:
    if "disposition_counts" not in report:
        lines=[f"Hyperfine: {report['results']} listed results and {report['total_samples']} saved samples."]
        for r in report["records"][:TOP]:
            lines.append(f"  Result slot {r['slot']}: median {r['median_seconds']} s, IQR {r['iqr_seconds']}, "
                         f"n={r['samples']}, all exits zero: {r['all_exit_codes_zero']}.")
        lines.append(report["basis"])
        return "\n".join(lines)
    lines=[f"{report['format']} repeated-run evidence; effect threshold {report['effect_threshold_percent']}%.",
           f"Declared environment: {report['environment']['status'].replace('_',' ')}.",
           "Outcomes: "+(", ".join(f"{k.replace('_',' ')}={v}" for k,v in sorted(report["disposition_counts"].items())) or "none")]
    if report["format"]=="benchstat":
        lines.append(f"Supported tables: {report['supported_tables']}; unsupported metric tables: {report['unsupported_tables']}.")
    for metric,rank in report["metric_rankings"].items():
        lines.append(f"{metric.replace('_',' ')} ({rank['unit']}):")
        for field,title in (("largest_increases","increase"),("largest_decreases","decrease")):
            for row in rank[field][:5]:
                ref=(f"CSV record {row['csv_record']}" if "csv_record" in row else
                     f"Result {row['before_slot']} -> {row['after_slot']}")
                lines.append(f"  {ref}: {row['change_percent']}% {title}; {row['disposition'].replace('_',' ')}.")
                if "csv_record" in row:
                    lines.append(f"    Recorded {row['before']} -> {row['after']} {row['unit']}; "
                                 f"CI percentages {row['before_ci_percent_reported']} -> {row['after_ci_percent_reported']}; "
                                 f"n={row['before_samples']}+{row['after_samples']}; p={row['reported_p']}.")
                else:
                    old,new=row["before"],row["after"]
                    lines.append(f"    Median {old['median_seconds']} -> {new['median_seconds']} s; "
                                 f"IQR {old['iqr_seconds']} -> {new['iqr_seconds']} s; "
                                 f"n={old['samples']}+{new['samples']}.")
    lines.append(report["p_note"])
    lines.append(report["basis"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]]=None) -> int:
    p=argparse.ArgumentParser(description=__doc__.split("\n\n",1)[0])
    p.add_argument("--format",choices=["benchstat","hyperfine"],required=True)
    p.add_argument("--effect-threshold",metavar="PERCENT")
    p.add_argument("--trust-p-values",action="store_true")
    p.add_argument("--alpha")
    p.add_argument("--environment",metavar="JSON",help="optional matching before/after environment declarations")
    p.add_argument("--json",action="store_true")
    p.add_argument("files",nargs="+",metavar="FILE")
    args=p.parse_args(argv)
    comparison=args.format=="benchstat" or len(args.files)==2
    if (len(args.files) not in (1,2) or args.format=="benchstat" and len(args.files)!=1 or
            comparison!=(args.effect_threshold is not None) or
            args.format=="hyperfine" and (args.trust_p_values or args.alpha is not None) or
            (args.alpha is not None)!=args.trust_p_values or
            args.environment is not None and not comparison or
            (args.files+([args.environment] if args.environment else [])).count("-")>1):
        p.error("benchstat uses one comparison CSV; hyperfine uses one or two JSONs; comparisons require effect threshold; "
                "trust/alpha only together for benchstat; stdin at most once")
    try:
        context=parse_json(read_saved(args.environment)) if args.environment is not None else None
        if args.format=="benchstat":
            report=analyze_benchstat(parse_benchstat(read_saved(args.files[0])),_threshold(args.effect_threshold),
                                     _threshold(args.alpha) if args.alpha is not None else None,args.trust_p_values,context)
        else:
            data=[parse_hyperfine(parse_json(read_saved(path))) for path in args.files]
            report=(compare_hyperfine(data[0],data[1],_threshold(args.effect_threshold),context)
                    if len(data)==2 else hyperfine_summary(data[0]))
        output = json.dumps(report,indent=2,ensure_ascii=True,allow_nan=False) if args.json else render(report)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Repeated-run evidence: Cannot write report output.", file=sys.stderr)
                return 2
        return 0
    except InputError as exc:
        print(f"Repeated-run evidence: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
