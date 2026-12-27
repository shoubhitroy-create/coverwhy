"""Format-level interoperability across explicit saved data snippets."""
from __future__ import annotations

import base64
import binascii
import csv
from datetime import date, datetime
import hashlib
import io
import re
from typing import Any
from urllib.parse import unquote_plus, unquote

from .core import InputError, Review, boolean, choice, digest, label, need, num, obj, scalar, seq, text


def _bytes(value:Any, variant:str="standard", cap:int=65536)->bytes:
    s=text(value,4*((cap+2)//3)+4)
    try:
        raw=base64.b64decode(s.encode("ascii"),altchars=b"-_" if variant=="url-safe" else None,validate=True)
    except (ValueError,UnicodeError,binascii.Error):
        raise InputError("malformed bounded base64 bytes") from None
    need(len(raw)<=cap)
    # Exact padded canonical form; neither alternate alphabet nor trailing
    # nonzero unused bits is silently accepted.
    canonical=(base64.urlsafe_b64encode(raw) if variant=="url-safe" else base64.b64encode(raw)).decode("ascii")
    need(canonical==s)
    return raw


def encoded_text(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    rows=seq(e["pairs"],256);r.metrics["byte_text_pairs"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"encoding","base64_bytes","expected_text")
        enc=choice(p["encoding"],("utf-8","utf-16-le","utf-16-be","latin-1"))
        data=_bytes(p["base64_bytes"]);expected=text(p["expected_text"])
        try:actual=data.decode(enc,errors="strict")
        except UnicodeDecodeError:
            r.add("saved_bytes_invalid_in_declared_encoding",slot);continue
        if actual!=expected:r.add("decoded_text_differs_from_expected_codepoints",slot)


def endian_field(e:dict[str,Any],r:Review)->None:
    e=obj(e,"samples")
    rows=seq(e["samples"],512);r.metrics["numeric_field_samples"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"base64_bytes","byte_order","signed","expected_decimal_integer")
        data=_bytes(p["base64_bytes"],cap=8)
        need(len(data) in (1,2,4,8))
        byte_order=choice(p["byte_order"],("little","big"))
        expected=label(p["expected_decimal_integer"],limit=22)
        need(bool(re.fullmatch(r"-?(?:0|[1-9][0-9]{0,19})",expected)))
        value=int.from_bytes(data,byteorder="little" if byte_order=="little" else "big",signed=boolean(p["signed"]))
        if value!=int(expected):
            r.add("declared_endianness_or_signedness_decodes_different_integer",slot)


def csv_dialect(e:dict[str,Any],r:Review)->None:
    e=obj(e,"sample","producer_dialect","consumer_dialect")
    sample=text(e["sample"],65536)
    def dialect(raw:Any):
        p=obj(raw,"delimiter","quotechar","doublequote","skipinitialspace")
        delimiter=choice(p["delimiter"],(",",";","\t","|"));quote=choice(p["quotechar"],('"',"'"))
        return delimiter,quote,boolean(p["doublequote"]),boolean(p["skipinitialspace"])
    def parsed(d):
        delimit,quote,double,skip=d
        try:
            rows=list(csv.reader(io.StringIO(sample,newline=""),delimiter=delimit,quotechar=quote,
                                 doublequote=double,skipinitialspace=skip,strict=True))
            need(len(rows)<=2000 and sum(len(v) for v in rows)<=20000)
            return rows
        except csv.Error:
            return None
    a,b=parsed(dialect(e["producer_dialect"])),parsed(dialect(e["consumer_dialect"]))
    if a is None:r.add("sample_unreadable_under_declared_producer_dialect")
    if b is None:r.add("sample_unreadable_under_declared_consumer_dialect")
    if a is not None and b is not None:
        r.metrics.update(producer_rows=len(a),consumer_rows=len(b))
        if a!=b:
            r.add("parsed_cell_matrix_differs_under_declared_csv_dialects")


DATE_FORMATS={"year-month-day":"%Y-%m-%d","day-month-year":"%d/%m/%Y",
              "month-day-year":"%m/%d/%Y","year-compact":"%Y%m%d"}


def date_dialect(e:dict[str,Any],r:Review)->None:
    e=obj(e,"producer_format","consumer_format","values")
    a,b=(choice(e[k],tuple(DATE_FORMATS)) for k in ("producer_format","consumer_format"))
    dates=seq(e["values"]);r.metrics["date_tokens"]=len(dates)
    for slot,raw in enumerate(dates,1):
        s=label(raw,limit=10)
        parsed: list[date | None] = []
        for name in (a,b):
            try:
                pattern=DATE_FORMATS[name];value=datetime.strptime(s,pattern).date()
                # Explicit fixed-width representation: no locale heuristics,
                # short fields, partial dates or ambiguous two-digit years.
                y,m,d=value.year,value.month,value.day
                canonical={"year-month-day":f"{y:04}-{m:02}-{d:02}","day-month-year":f"{d:02}/{m:02}/{y:04}",
                           "month-day-year":f"{m:02}/{d:02}/{y:04}","year-compact":f"{y:04}{m:02}{d:02}"}
                need(canonical[name]==s)
                parsed.append(value)
            except (ValueError,InputError):parsed.append(None)
        if parsed[0] is None or parsed[1] is None:
            r.add("date_token_not_supported_by_both_declared_formats",slot)
        elif parsed[0]!=parsed[1]:r.add("same_date_token_resolves_to_different_date",slot)


def base64_integrity(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"],256);r.metrics["binary_export_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"alphabet","encoded","expected_sha256")
        alphabet=choice(p["alphabet"],("standard","url-safe"))
        expected=digest(p["expected_sha256"])
        try:data=_bytes(p["encoded"],alphabet)
        except InputError:
            r.add("saved_base64_not_canonical_for_declared_alphabet",slot);continue
        if hashlib.sha256(data).hexdigest()!=expected:r.add("decoded_binary_fingerprint_differs_from_declared_source",slot)


def field_capacity(e:dict[str,Any],r:Review)->None:
    e=obj(e,"length_unit","maximum","values")
    unit=choice(e["length_unit"],("utf8-bytes","codepoints","utf16-code-units"))
    cap=num(e["maximum"],0,131072)
    values=seq(e["values"],1024);r.metrics["sample_values"]=len(values)
    for slot,v in enumerate(values,1):
        s=text(v,65536)
        length=len(s.encode("utf-8")) if unit=="utf8-bytes" else len(s.encode("utf-16-le"))//2 if unit=="utf16-code-units" else len(s)
        if length>cap:r.add("text_value_exceeds_declared_consumer_length_unit_capacity",slot)


def json_integer_transport(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    rows=seq(e["pairs"]);r.metrics["integer_transport_pairs"]=len(rows)
    def integer_text(raw:Any)->int:
        value=label(raw,limit=80)
        need(bool(re.fullmatch(r"-?(?:0|[1-9][0-9]{0,63})",value)))
        return int(value)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"sent_lexeme","received_lexeme","consumer_domain")
        a,b=integer_text(p["sent_lexeme"]),integer_text(p["received_lexeme"])
        domain=choice(p["consumer_domain"],("binary64-safe-integer","signed64","unsigned64","arbitrary"))
        intervals={"binary64-safe-integer":(-(2**53-1),2**53-1),"signed64":(-2**63,2**63-1),"unsigned64":(0,2**64-1)}
        if domain in intervals:
            low,high=intervals[domain]
            if not low<=a<=high:r.add("sent_integer_outside_declared_consumer_exact_domain",slot)
        if a!=b:r.add("received_integer_differs_from_sent_exact_lexeme",slot)


def json_pointer_mapping(e:dict[str,Any],r:Review)->None:
    e=obj(e,"document","expected_extractions")
    rows=seq(e["expected_extractions"]);r.metrics["declared_pointer_extractions"]=len(rows)
    missing=object()
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"pointer","expected_scalar")
        pointer=label(p["pointer"],limit=1024,empty=True)
        need(pointer=="" or pointer.startswith("/"))
        segments=pointer.split("/")[1:] if pointer else []
        need(len(segments)<=64 and all(not re.search(r"~(?![01])",x) for x in segments))
        current=e["document"]
        for encoded in segments:
            segment=encoded.replace("~1","/").replace("~0","~")
            if isinstance(current,dict):
                current=current.get(segment,missing)
            elif isinstance(current,list) and re.fullmatch(r"0|[1-9][0-9]{0,8}",segment):
                pos=int(segment)
                current=current[pos] if pos<len(current) else missing
            else:current=missing
            if current is missing:break
        expected=scalar(p["expected_scalar"])
        if current is missing:r.add("json_pointer_does_not_resolve_in_selected_document",slot,absent=True)
        elif isinstance(current,(dict,list)):r.add("json_pointer_resolves_to_nonscalar",slot)
        elif scalar(current)!=expected:r.add("json_pointer_resolves_to_different_typed_scalar",slot)


def line_framing(e:dict[str,Any],r:Review)->None:
    e=obj(e,"base64_bytes","delimiter","expected_records","require_final_delimiter")
    data=_bytes(e["base64_bytes"])
    sep=b"\n" if choice(e["delimiter"],("LF","CRLF"))=="LF" else b"\r\n"
    expected=num(e["expected_records"],0,65536)
    require_final=boolean(e["require_final_delimiter"])
    n=data.count(sep)+int(bool(data) and not data.endswith(sep))
    r.metrics.update(expected_record_frames=expected,observed_record_frames=n)
    if n!=expected:r.add("record_frame_count_differs_under_declared_line_separator")
    if require_final and data and not data.endswith(sep):r.add("final_required_record_delimiter_missing")
    residual=data.replace(sep,b"")
    if b"\r" in residual or b"\n" in residual:r.add("unexpected_line_break_bytes_under_declared_framing")


def percent_encoding(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    rows=seq(e["pairs"],1024);r.metrics["percent_encoding_pairs"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"encoding_mode","encoded","expected_decoded")
        mode=choice(p["encoding_mode"],("uri-component","form-component"))
        encoded=text(p["encoded"],8192);expected=text(p["expected_decoded"],8192)
        if re.search(r"%(?![0-9a-fA-F]{2})",encoded):
            r.add("malformed_percent_escape_in_saved_component",slot);continue
        try:
            actual=(unquote_plus if mode=="form-component" else unquote)(encoded,encoding="utf-8",errors="strict")
        except UnicodeDecodeError:
            r.add("percent_decoded_bytes_not_valid_utf8",slot);continue
        if actual!=expected:r.add("component_decodes_differently_under_declared_percent_encoding_mode",slot)


WORKFLOWS={"encoded-text":encoded_text,"endian-field":endian_field,"csv-dialect":csv_dialect,
           "date-dialect":date_dialect,"base64-integrity":base64_integrity,"field-capacity":field_capacity,
           "json-integer-transport":json_integer_transport,"json-pointer-mapping":json_pointer_mapping,
           "line-framing":line_framing,"percent-encoding":percent_encoding}
