"""Offline data quality and keyed snapshot diagnostic for explicitly saved CSV files.

No spreadsheet execution, database/network access, repository discovery or
input mutation. Names, identifiers and raw cells never appear in reports.
Declared numerical aggregates are local-only, not anonymization.
"""
from __future__ import annotations

import argparse
import bisect
import contextlib
import csv
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
import errno
import hashlib
import io
import json
from math import gcd
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional

MAX_BYTES = 8 * 1024 * 1024
MAX_SCHEMA_BYTES = 128 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 128
MAX_CELLS = 1_000_000
MAX_CELL = 65_536
MAX_HEADER = 256
MAX_KEYS = 8
MAX_BINS = 20
SCALE = 10**12
MAX_NUMBER = 10**18 * SCALE
MIN_AGGREGATE_COUNT = 3
_NUMBER = re.compile(r"[+-]?(?:[0-9]{1,24}(?:\.[0-9]{0,24})?|\.[0-9]{1,24})(?:[eE][+-]?[0-9]{1,2})?\Z")
_INTEGER = re.compile(r"[+-]?[0-9]{1,24}\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_NUMERIC = {"number", "integer"}
_TYPES = _NUMERIC | {"string", "boolean", "date"}
_BASIS = (
    "Only the two saved files are assessed. Header and key identities and shared-column cell "
    "changes are exact decoded text, not inferred business identity or semantic equivalence. "
    "Empty text alone means missing; spaces and producer-specific null markers are literal. "
    "Declared types and ranges are caller rules, not inferred personal information. Numeric "
    "summaries include parseable values even if out of declared range and exclude missing or "
    "invalid values. No row-level cells, keys, hashes, file paths or header names are emitted. "
    "Opted-in numerical aggregates can still disclose sensitive information; do not publish "
    "them merely because names are hidden. Scope attestation is supplied by the caller; "
    "observed shifts describe saved rows only, not population, correlation or cause."
)


class InputError(ValueError):
    """Static diagnostic that never incorporates input text."""


@dataclass
class Rule:
    name: str
    kind: str
    required: bool
    minimum: Optional[int] = None
    maximum: Optional[int] = None
    distribution: bool = False
    bins: tuple[int, ...] = ()


@dataclass
class Schema:
    rules: dict[str, Rule]
    keys: tuple[str, ...]


@dataclass
class Table:
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]


@dataclass
class Column:
    present: bool = True
    missing: int = 0
    required_missing: int = 0
    invalid_type: int = 0
    out_of_range: int = 0
    valid: int = 0
    numbers: list[int] = field(default_factory=list)


@dataclass
class KeyRecord:
    key: tuple[str, ...]
    row: tuple[str, ...]
    count: int = 1


@dataclass
class KeyIndex:
    available: bool
    reason: str
    records: dict[bytes, KeyRecord] = field(default_factory=dict)
    missing_rows: int = 0
    invalid_rows: int = 0


def _parse_number(value: str, integer: bool = False) -> Optional[int]:
    """Exact scaled integer; reject non-finite, excess precision and extreme values."""
    if len(value)>64 or not (_INTEGER if integer else _NUMBER).fullmatch(value):
        return None
    try:
        decimal = Decimal(value)
    except InvalidOperation:
        return None
    parts = decimal.as_tuple()
    exponent = parts.exponent
    if not isinstance(exponent, int):
        return None
    digits = 0
    for digit in parts.digits:
        digits = digits*10+digit
    if not digits:
        return 0
    shift = exponent+12
    if shift >= 0:
        if shift>30:
            return None
        scaled=digits*10**shift
    else:
        divisor=10**(-shift)
        scaled, remainder=divmod(digits,divisor)
        if remainder:
            return None
    if scaled>MAX_NUMBER:
        return None
    return -scaled if parts.sign else scaled


def _number_text(doubled: int) -> str:
    # Doubled SCALE units can represent an even-count median exactly.
    sign = "-" if doubled < 0 else ""
    whole, frac = divmod(abs(doubled)*5, 10*SCALE)
    return sign+str(whole)+("."+f"{frac:013d}".rstrip("0") if frac else "")


def _header(value: Any) -> bool:
    return isinstance(value,str) and bool(value.strip()) and len(value)<=MAX_HEADER and all(
        ord(char)>=32 and ord(char)!=127 and not 0xD800<=ord(char)<=0xDFFF for char in value
    )


def _schema_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any]={}
    for name,value in pairs:
        if name in result:
            raise InputError("Schema has duplicate JSON keys.")
        result[name]=value
    return result


def _bad_json_number(_value: str) -> NoReturn:
    raise InputError("Use decimal strings for schema numeric bounds and bins.")


def _schema_number(value: Any, integer: bool=False) -> int:
    result=_parse_number(value,integer) if isinstance(value,str) else None
    if result is None:
        raise InputError("Schema numeric bound or bin is outside the supported exact range.")
    return result


def parse_schema(raw: bytes) -> Schema:
    if len(raw)>MAX_SCHEMA_BYTES:
        raise InputError("Schema exceeds 128 KiB.")
    # Set a structural cap before JSON parsing and never parse arbitrary numbers.
    depth=0
    quoted=escaped=False
    for byte in raw:
        if quoted:
            if escaped: escaped=False
            elif byte==92: escaped=True
            elif byte==34: quoted=False
        elif byte==34: quoted=True
        elif byte in (91,123):
            depth+=1
            if depth>12:
                raise InputError("Schema exceeds nesting limit.")
        elif byte in (93,125):
            depth-=1
            if depth<0:
                raise InputError("Invalid schema structure.")
    try:
        root=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_schema_pairs,parse_int=_bad_json_number,
                        parse_float=_bad_json_number,parse_constant=_bad_json_number)
    except (UnicodeError,json.JSONDecodeError,RecursionError,OverflowError):
        raise InputError("Expected a valid UTF-8 schema object.") from None
    if not isinstance(root,dict) or set(root)-{"columns","primary_key"}:
        raise InputError("Expected schema columns and optional primary_key.")
    columns=root.get("columns")
    if not isinstance(columns,list) or not 1<=len(columns)<=MAX_COLUMNS:
        raise InputError("Schema must explicitly declare 1–128 columns.")
    rules: dict[str,Rule]={}
    for item in columns:
        if not isinstance(item,dict) or set(item)-{"name","type","required","min","max","distribution","bins"}:
            raise InputError("Invalid declared column object.")
        name=item.get("name")
        kind=item.get("type")
        required=item.get("required",False)
        distribution=item.get("distribution",False)
        if not isinstance(name,str) or not _header(name) or name in rules:
            raise InputError("Schema column names must be unique valid header strings.")
        if not isinstance(kind,str) or kind not in _TYPES or type(required) is not bool or type(distribution) is not bool:
            raise InputError("Invalid column type or boolean setting.")
        if kind not in _NUMERIC and ({"min","max","bins"}&item.keys() or distribution):
            raise InputError("Numeric bounds and distribution require numeric column type.")
        minimum=_schema_number(item["min"],kind=="integer") if "min" in item else None
        maximum=_schema_number(item["max"],kind=="integer") if "max" in item else None
        if minimum is not None and maximum is not None and minimum>maximum:
            raise InputError("Declared minimum exceeds maximum.")
        bins=item.get("bins",[])
        if not isinstance(bins,list) or len(bins)>MAX_BINS or ("bins" in item and not distribution):
            raise InputError("Bins require distribution and at most 20 boundaries.")
        parsed=tuple(_schema_number(v,kind=="integer") for v in bins)
        if any(a>=b for a,b in zip(parsed,parsed[1:])):
            raise InputError("Numeric bin boundaries must be strictly increasing.")
        rules[name]=Rule(name,kind,required,minimum,maximum,distribution,parsed)
    keys=root.get("primary_key",[])
    if not isinstance(keys,list) or len(keys)>MAX_KEYS or any(not isinstance(k,str) or k not in rules for k in keys):
        raise InputError("Primary key must reference up to eight declared columns.")
    if len(set(keys))!=len(keys):
        raise InputError("Primary key columns must be distinct.")
    return Schema(rules,tuple(keys))


def read_saved(path: str,limit: int=MAX_BYTES) -> bytes:
    try:
        if path=="-":
            raw=sys.stdin.buffer.read(limit+1)
        else:
            if not path or "://" in path or path.replace("\\","/").startswith(("//","/??/")):
                raise InputError("Select a local regular file or '-'.")
            old=os.lstat(path)
            if not stat.S_ISREG(old.st_mode) or getattr(old,"st_file_attributes",0)&getattr(
                stat,"FILE_ATTRIBUTE_REPARSE_POINT",0
            ):
                raise InputError("Select a regular file, not a link or device.")
            if old.st_size>limit:
                raise InputError("Selected input exceeds byte limit.")
            flags=os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)
            with os.fdopen(os.open(path,flags),"rb") as handle:
                opened=os.fstat(handle.fileno())
                if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(old,opened):
                    raise InputError("Selected input changed while opening.")
                raw=handle.read(limit+1)
                end=os.fstat(handle.fileno())
                if (opened.st_size,opened.st_mtime_ns,opened.st_ctime_ns)!=(end.st_size,end.st_mtime_ns,end.st_ctime_ns):
                    raise InputError("Selected input changed while reading.")
    except (OSError,ValueError) as exc:
        if isinstance(exc,InputError):
            raise
        raise InputError("Cannot read selected input.") from None
    if len(raw)>limit:
        raise InputError("Selected input exceeds byte limit.")
    return raw


def _check_csv_bounds(text: str) -> None:
    """Lexical guard before csv.reader can allocate an unbounded-width row.

    State: 0 start field, 1 unquoted, 2 quoted, 3 closing quote. CR/LF inside
    quoted fields is preserved, CRLF outside counts as one record. Standard
    csv.reader performs the actual decoding; guard intentionally rejects quotes
    inside unquoted fields rather than interpreting ambiguous producer syntax.
    """
    state=length=records=total_cells=0
    columns=1
    skip_lf=False
    started=False
    for char in text:
        if skip_lf:
            skip_lf=False
            if char=="\n":
                continue
        started=True
        if state==2:
            if char=='"':
                state=3
            else:
                length+=1
        elif state==3 and char=='"':
            state=2
            length+=1
        elif char in (",","\r","\n"):
            if char==",":
                columns+=1
                if columns>MAX_COLUMNS:
                    raise InputError("CSV exceeds 128 columns.")
            else:
                records+=1
                total_cells+=columns
                if records>MAX_ROWS+1 or total_cells>MAX_CELLS:
                    raise InputError("CSV exceeds row or cell limit.")
                columns=1
                started=False
                skip_lf=char=="\r"
            state=length=0
        elif state==3:
            raise InputError("Unexpected text after a quoted CSV field.")
        elif char=='"':
            if state!=0:
                raise InputError("Unexpected quote inside an unquoted CSV field.")
            state=2
        else:
            state=1
            length+=1
        if length>MAX_CELL:
            raise InputError("CSV cell exceeds 65536 characters.")
    if state==2:
        raise InputError("Unclosed quoted CSV field.")
    if started and (records+1>MAX_ROWS+1 or total_cells+columns>MAX_CELLS):
        raise InputError("CSV exceeds row or cell limit.")


def parse_csv(raw: bytes) -> Table:
    if len(raw)>MAX_BYTES:
        raise InputError("CSV exceeds 8 MiB.")
    try:
        text=raw.decode("utf-8-sig")
    except UnicodeError:
        raise InputError("Expected UTF-8 CSV, optionally with BOM.") from None
    if "\x00" in text:
        raise InputError("CSV contains a NUL character.")
    _check_csv_bounds(text)
    reader=csv.reader(io.StringIO(text,newline=""),strict=True)
    try:
        first=next(reader,None)
        if not first or any(not _header(name) for name in first) or len(set(first))!=len(first):
            raise InputError("CSV needs unique, nonblank, valid header names.")
        rows=[]
        for row in reader:
            if len(row)!=len(first):
                raise InputError("CSV row width differs from header; no partial result.")
            rows.append(tuple(row))
    except csv.Error:
        raise InputError("Malformed CSV; no partial result.") from None
    return Table(tuple(first),rows)


def _value(rule: Rule,value: str) -> tuple[str,Optional[int]]:
    if value=="":
        return "missing",None
    if rule.kind in _NUMERIC:
        number=_parse_number(value,rule.kind=="integer")
        if number is None:
            return "invalid_type",None
        outside=(rule.minimum is not None and number<rule.minimum or rule.maximum is not None and number>rule.maximum)
        return ("out_of_range" if outside else "valid"),number
    if rule.kind=="boolean":
        return ("valid" if value in ("true","false") else "invalid_type"),None
    if rule.kind=="date":
        if not _DATE.fullmatch(value):
            return "invalid_type",None
        try:
            date.fromisoformat(value)
        except ValueError:
            return "invalid_type",None
    return "valid",None


def _columns(table: Table,schema: Schema) -> dict[str,Column]:
    columns={name:Column() for name in table.header}
    columns.update({name:Column(present=False) for name in schema.rules if name not in columns})
    rules=[schema.rules.get(name) for name in table.header]
    accum=[columns[name] for name in table.header]
    for row in table.rows:
        for value,rule,column in zip(row,rules,accum):
            if rule is None:
                if value=="": column.missing+=1
                continue
            status,number=_value(rule,value)
            if status=="missing":
                column.missing+=1
                column.required_missing+=int(rule.required)
            elif status=="invalid_type":
                column.invalid_type+=1
            elif status=="out_of_range":
                column.out_of_range+=1
            else:
                column.valid+=1
            if rule.distribution and number is not None:
                column.numbers.append(number)
    return columns


def _distribution_stats(numbers: list[int],rule: Rule) -> tuple[dict[str,Any],dict[str,int]]:
    count=len(numbers)
    result: dict[str,Any]={"parseable_count":count,"summary":None,"bins":None}
    if count<MIN_AGGREGATE_COUNT:
        result["reason"]="fewer_than_three_parseable_values"
        return result,{}
    ordered=sorted(numbers)
    median=2*ordered[count//2] if count%2 else ordered[count//2-1]+ordered[count//2]
    stats={"minimum":2*ordered[0],"maximum":2*ordered[-1],"median":median,"sum":2*sum(ordered)}
    result["summary"]={k:_number_text(v) for k,v in stats.items()}
    if rule.bins:
        counts=[0]*(len(rule.bins)+1)
        for number in numbers:
            counts[bisect.bisect_right(rule.bins,number)]+=1
        result["bins"]={"boundaries":[_number_text(2*v) for v in rule.bins],"counts":counts}
    return result,stats


def _column_report(column: Column,rule: Optional[Rule],rows: int) -> tuple[dict[str,Any],dict[str,int]]:
    report: dict[str,Any]={"present":column.present,"rows_observed":rows if column.present else 0,
                          "missing":column.missing if column.present else None,
                          "missing_fraction":({"numerator":column.missing,"denominator":rows}
                                              if column.present and rows else None),
                          "required_missing":None,"invalid_type":None,"out_of_range":None,"valid":None,
                          "distribution":None}
    if rule is None or not column.present:
        return report,{}
    report.update(required_missing=column.required_missing,invalid_type=column.invalid_type,
                  out_of_range=column.out_of_range,valid=column.valid)
    if rule.distribution:
        report["distribution"],stats=_distribution_stats(column.numbers,rule)
        report["distribution"]["excluded_missing_or_invalid"]=column.missing+column.invalid_type
        report["distribution"]["out_of_range_values_included"]=column.out_of_range
        report["distribution"]["completeness"]=(
            "all_observed_values_parseable" if not(column.missing or column.invalid_type)
            else "partial_parseable_values_only")
        return report,stats
    return report,{}


def _key_digest(key: tuple[str,...],salt: bytes) -> bytes:
    digest=hashlib.blake2b(key=salt,digest_size=32)
    for value in key:
        encoded=value.encode("utf-8")
        digest.update(len(encoded).to_bytes(4,"big"))
        digest.update(encoded)
    return digest.digest()


def _key_index(table: Table,schema: Schema,salt: bytes) -> KeyIndex:
    if not schema.keys:
        return KeyIndex(False,"no_declared_primary_key")
    if any(name not in table.header for name in schema.keys):
        return KeyIndex(False,"declared_key_column_absent")
    positions=[table.header.index(name) for name in schema.keys]
    rules=[schema.rules[name] for name in schema.keys]
    result=KeyIndex(True,"")
    for row in table.rows:
        key=tuple(row[pos] for pos in positions)
        if "" in key:
            result.missing_rows+=1
            continue
        if any(_value(rule,value)[0]!="valid" for rule,value in zip(rules,key)):
            result.invalid_rows+=1
            continue
        digest=_key_digest(key,salt)
        record=result.records.get(digest)
        if record is None:
            result.records[digest]=KeyRecord(key,row)
        else:
            if record.key!=key:
                raise InputError("Private key digest collision; keyed comparison unavailable.")
            record.count+=1
    return result


def _key_report(index: KeyIndex) -> dict[str,Any]:
    if not index.available:
        return {"available":False,"reason":index.reason}
    duplicates=[r.count for r in index.records.values() if r.count>1]
    return {"available":True,"distinct_valid_keys":len(index.records),
            "unique_key_rows":len(index.records)-len(duplicates),
            "duplicate_key_groups":len(duplicates),"rows_with_duplicate_keys":sum(duplicates),
            "excess_duplicate_rows":sum(n-1 for n in duplicates),
            "missing_key_rows":index.missing_rows,"invalid_key_rows":index.invalid_rows}


def _slots(a: Table,b: Optional[Table],schema: Schema) -> list[str]:
    return list(dict.fromkeys((*a.header,*(b.header if b is not None else ()),*schema.rules)))


def _snapshot(table: Table,schema: Schema,index: KeyIndex) -> dict[str,Any]:
    present=set(table.header)
    return {"rows":len(table.rows),"columns":len(table.header),
            "undeclared_columns":sum(name not in schema.rules for name in present),
            "absent_declared_columns":sum(name not in present for name in schema.rules),
            "absent_required_columns":sum(rule.required and name not in present for name,rule in schema.rules.items()),
            "primary_key":_key_report(index)}


def summarize(table: Table,schema: Schema) -> dict[str,Any]:
    index=_key_index(table,schema,os.urandom(32))
    columns=_columns(table,schema)
    declared={name:i+1 for i,name in enumerate(schema.rules)}
    result=[]
    for i,name in enumerate(_slots(table,None,schema),1):
        rule=schema.rules.get(name)
        report,_=_column_report(columns[name],rule,len(table.rows))
        result.append({"slot":i,"input_position":table.header.index(name)+1 if name in table.header else None,
                       "schema_position":declared.get(name),"declared_type":rule.kind if rule else None,
                       "required":rule.required if rule else None,**report})
    return {"mode":"snapshot","snapshot":_snapshot(table,schema,index),"column_quality":result,"basis":_BASIS}


def _key_comparison(a: Table,b: Table,left: KeyIndex,right: KeyIndex,
                    shared: list[str]) -> tuple[dict[str,Any],dict[str,int]]:
    if not left.available or not right.available:
        return {"available":False,"before_reason":left.reason or None,"after_reason":right.reason or None},{}
    # Treat all duplicate groups on EITHER side as ambiguous: their keys are
    # never counted as matched, added or removed, even if unique on the other.
    akeys=set(left.records)
    bkeys=set(right.records)
    ambiguous={key for key in akeys|bkeys if (
        (key in left.records and left.records[key].count>1) or
        (key in right.records and right.records[key].count>1)
    )}
    shared_keys=akeys&bkeys-ambiguous
    added=bkeys-akeys-ambiguous
    removed=akeys-bkeys-ambiguous
    a_positions=[a.header.index(name) for name in shared]
    b_positions=[b.header.index(name) for name in shared]
    per_column=dict.fromkeys(shared,0)
    changed=0
    for digest in shared_keys:
        old=left.records[digest]
        new=right.records[digest]
        if old.key!=new.key:
            raise InputError("Private key digest collision; keyed comparison unavailable.")
        differences=[name for name,i,j in zip(shared,a_positions,b_positions) if old.row[i]!=new.row[j]]
        if differences: changed+=1
        for name in differences: per_column[name]+=1
    # Also verify cross-snapshot key equality in groups excluded for ambiguity.
    for digest in ambiguous&akeys&bkeys:
        if left.records[digest].key!=right.records[digest].key:
            raise InputError("Private key digest collision; keyed comparison unavailable.")
    ambiguous_a=sum(left.records[k].count for k in ambiguous&akeys)
    ambiguous_b=sum(right.records[k].count for k in ambiguous&bkeys)
    before_unclassified=left.missing_rows+left.invalid_rows+ambiguous_a
    after_unclassified=right.missing_rows+right.invalid_rows+ambiguous_b
    return {"available":True,"matched_unique_records":len(shared_keys),
            "added_unique_records":len(added),"removed_unique_records":len(removed),
            "changed_on_shared_columns":changed,"equal_on_shared_columns":len(shared_keys)-changed,
            "shared_columns_compared":len(shared),"ambiguous_key_groups_either_snapshot":len(ambiguous),
            "before_rows_in_ambiguous_groups":ambiguous_a,"after_rows_in_ambiguous_groups":ambiguous_b,
            "before_unclassified_rows":before_unclassified,"after_unclassified_rows":after_unclassified,
            "before_accounted_rows":len(shared_keys)+len(removed)+before_unclassified,
            "after_accounted_rows":len(shared_keys)+len(added)+after_unclassified,
            "completeness":"all_rows_classified" if not(before_unclassified or after_unclassified) else "partial_missing_invalid_or_duplicate_keys"},per_column


def compare(a: Table,b: Table,schema: Schema,confirm_comparable_scope: bool=False) -> dict[str,Any]:
    salt=os.urandom(32)
    left=_key_index(a,schema,salt)
    right=_key_index(b,schema,salt)
    ac=_columns(a,schema); bc=_columns(b,schema)
    shared=[name for name in a.header if name in b.header]
    key_data,key_columns=_key_comparison(a,b,left,right,shared)
    declared={name:i+1 for i,name in enumerate(schema.rules)}
    slots=[]
    for i,name in enumerate(_slots(a,b,schema),1):
        av=ac.get(name,Column(present=False)); bv=bc.get(name,Column(present=False))
        rule=schema.rules.get(name)
        ar,astats=_column_report(av,rule,len(a.rows))
        br,bstats=_column_report(bv,rule,len(b.rows))
        comparable_distribution=bool(astats and bstats)
        shift={k:_number_text(bstats[k]-v) for k,v in astats.items()} if comparable_distribution else None
        count_deltas={k:br[k]-ar[k] if ar[k] is not None and br[k] is not None else None
                      for k in ("missing","required_missing","invalid_type","out_of_range","valid")}
        missing_delta=None
        ma=ar["missing_fraction"]; mb=br["missing_fraction"]
        if ma is not None and mb is not None:
            numerator=mb["numerator"]*ma["denominator"]-ma["numerator"]*mb["denominator"]
            denominator=ma["denominator"]*mb["denominator"]
            divisor=gcd(numerator,denominator)
            missing_delta={"numerator":numerator//divisor,"denominator":denominator//divisor}
        ad=ar["distribution"]; bd=br["distribution"]
        numeric_count_delta=bin_count_deltas=None
        if ad is not None and bd is not None:
            numeric_count_delta=bd["parseable_count"]-ad["parseable_count"]
            if ad["bins"] is not None and bd["bins"] is not None:
                bin_count_deltas=[y-x for x,y in zip(ad["bins"]["counts"],bd["bins"]["counts"])]
        slots.append({"slot":i,"before_position":a.header.index(name)+1 if av.present else None,
                      "after_position":b.header.index(name)+1 if bv.present else None,
                      "schema_position":declared.get(name),"declared_type":rule.kind if rule else None,
                      "required":rule.required if rule else None,"before":ar,"after":br,
                      "observed_count_deltas":count_deltas,"observed_missing_fraction_delta":missing_delta,
                      "matched_records_with_changed_text":key_columns.get(name),
                      "observed_numeric_deltas":shift,"observed_numeric_count_delta":numeric_count_delta,
                      "observed_bin_count_deltas":bin_count_deltas,
                      "numeric_scope_status":("caller_attested_scope_not_verified" if confirm_comparable_scope else
                                              "scope_unverified_descriptive_only") if comparable_distribution else None})
    a_report=_snapshot(a,schema,left); b_report=_snapshot(b,schema,right)
    added_columns=len(set(b.header)-set(a.header))
    removed_columns=len(set(a.header)-set(b.header))
    return {"mode":"comparison","before":a_report,"after":b_report,"row_count_delta":len(b.rows)-len(a.rows),
            "schema_changes":{"added_columns":added_columns,"removed_columns":removed_columns,
                              "shared_columns":len(shared),"relative_shared_header_order_changed":
                              shared!=[name for name in b.header if name in a.header],
                              "same_header_set":not(added_columns or removed_columns)},
            "keyed_records":key_data,"column_quality":slots,
            "scope_status":"caller_attested_scope_not_verified" if confirm_comparable_scope else
            "scope_unverified_descriptive_only","basis":_BASIS}


def _render(report: dict[str,Any]) -> str:
    lines=["CSV data quality (saved evidence, private column slots)"]
    if report["mode"]=="comparison":
        lines.append(f"Rows: {report['before']['rows']} -> {report['after']['rows']} ({report['row_count_delta']:+d})")
        changes=report["schema_changes"]
        lines.append(f"Columns: {changes['added_columns']} added, {changes['removed_columns']} removed; "
                     f"shared order changed: {changes['relative_shared_header_order_changed']}.")
        key=report["keyed_records"]
        if key["available"]:
            lines.append(f"Unique keyed records: {key['matched_unique_records']} matched, "
                         f"{key['added_unique_records']} added, {key['removed_unique_records']} removed; "
                         f"{key['changed_on_shared_columns']} changed on shared columns.")
            lines.append(f"Unclassified rows: {key['before_unclassified_rows']} -> {key['after_unclassified_rows']} "
                         "(missing/invalid/duplicate keys; no guessed matches).")
        else:
            lines.append("Keyed comparison unavailable: no usable declared key in both files.")
        lines.append(f"Scope: {report['scope_status'].replace('_',' ')}.")
    else:
        snap=report["snapshot"]
        lines.append(f"Rows: {snap['rows']}; columns: {snap['columns']}; absent required: {snap['absent_required_columns']}.")
        key=snap["primary_key"]
        if key["available"]:
            lines.append(f"Key quality: {key['duplicate_key_groups']} duplicate groups "
                         f"({key['rows_with_duplicate_keys']} rows), {key['missing_key_rows']} missing, "
                         f"{key['invalid_key_rows']} invalid.")
        else:
            lines.append("Primary key unavailable.")
    for column in report["column_quality"]:
        prefix=f"Column slot {column['slot']} (schema position {column['schema_position'] or '-'})"
        snapshots=[column["before"],column["after"]] if report["mode"]=="comparison" else [column]
        for which,record in zip(("before","after") if len(snapshots)==2 else ("saved",),snapshots):
            if not record["present"]:
                lines.append(f"{prefix} {which}: absent.")
                continue
            detail=f"missing {record['missing']} of {record['rows_observed']}"
            if record["valid"] is not None:
                detail+=f", invalid type {record['invalid_type']}, out of range {record['out_of_range']}, required missing {record['required_missing']}"
            lines.append(f"{prefix} {which}: {detail}.")
            if record["distribution"] is not None:
                dist=record["distribution"]
                stats=dist["summary"]
                if stats is None:
                    lines.append(f"  Numerical summary suppressed ({dist['parseable_count']} parseable values; minimum 3).")
                else:
                    lines.append(f"  Numeric count {dist['parseable_count']}; min {stats['minimum']}; "
                                 f"median {stats['median']}; max {stats['maximum']}; sum {stats['sum']}.")
                    if dist["bins"] is not None:
                        lines.append(f"  Ordered bin counts: {dist['bins']['counts']}.")
                lines.append(f"  Numeric exclusions (missing/invalid): {dist['excluded_missing_or_invalid']}; "
                             f"out-of-range values included: {dist['out_of_range_values_included']}.")
        if report["mode"]=="comparison":
            if column["matched_records_with_changed_text"] is not None:
                lines.append(f"  Matched records with changed text: {column['matched_records_with_changed_text']}.")
            delta=column["observed_numeric_deltas"]
            if delta:
                lines.append(f"  Observed numeric delta: median {delta['median']}; sum {delta['sum']}.")
    lines.append(report["basis"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError,OSError,ValueError):
        return False


def _broken_stdout_error(error: OSError,pipe: bool) -> bool:
    return (isinstance(error,BrokenPipeError) or error.errno==errno.EPIPE or os.name=="nt" and pipe and (
        error.errno==errno.EINVAL or getattr(error,"winerror",None) in (109,232,233)))


def _discard_failed_stdout() -> None:
    old=sys.stdout
    sink=open(os.devnull,"w",encoding="utf-8")
    with contextlib.suppress(AttributeError,OSError,ValueError):
        os.dup2(sink.fileno(),old.fileno())
    with contextlib.suppress(OSError,ValueError):
        old.flush()
    sys.stdout=sink
    if sys.__stdout__ is old:
        sys.__stdout__=sink  # type: ignore[misc]  # preserve live sink after failed buffered stdout
    with contextlib.suppress(OSError,ValueError):
        old.close()


class _Parser(argparse.ArgumentParser):
    def error(self,message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2,"coverwhy-data-changes: invalid arguments; see --help.\n")


def main(argv: Optional[list[str]]=None) -> int:
    parser=_Parser(description=__doc__.split("\n\n",1)[0])
    parser.add_argument("files",nargs="+",metavar="CSV")
    parser.add_argument("--schema",required=True,metavar="JSON")
    parser.add_argument("--confirm-comparable-scope",action="store_true")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args(argv)
    if not 1<=len(args.files)<=2 or args.files.count("-")+(args.schema=="-")>1 or (
        len(args.files)==1 and args.confirm_comparable_scope):
        parser.error("select one/two CSV snapshots and schema, at most one stdin")
    try:
        schema=parse_schema(read_saved(args.schema,MAX_SCHEMA_BYTES))
        tables=[parse_csv(read_saved(path)) for path in args.files]
        report=summarize(tables[0],schema) if len(tables)==1 else compare(tables[0],tables[1],schema,args.confirm_comparable_scope)
        output=json.dumps(report,indent=2,ensure_ascii=True,allow_nan=False) if args.json else _render(report)
        pipe=_stdout_is_pipe()
        try:
            print(output,flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc,pipe):
                print("CSV data evidence: Cannot write report output.",file=sys.stderr)
                return 2
        return 0
    except InputError as exc:
        print(f"CSV data evidence: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
