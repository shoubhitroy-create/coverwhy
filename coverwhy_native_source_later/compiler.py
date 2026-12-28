"""Saved compiler macro, layout, stack and optimization evidence."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re
from typing import Optional
from .core import IDENT, Report, lf, need, number

_MACRO=re.compile(rb"#define ([A-Za-z_][A-Za-z0-9_]*)(\([^)]*\))?(?: (.*))?")
def macros(raw: bytes) -> dict[bytes,tuple[Optional[bytes],bytes]]:
    out={}
    for row in lf(raw):
        m=_MACRO.fullmatch(row);need(m is not None)
        assert m is not None
        name,args,value=m.groups();need(name not in out)
        out[name]=(args,value or b"")
    return out

def macro_drift(before: bytes,after: bytes,r: Report)->None:
    a,b=macros(before),macros(after);counts:Counter[str]=Counter()
    if not r.scope:
        r.counts={k:None for k in ("only_listed_after","only_listed_before","same_recorded_declaration","recorded_declaration_changed")}
        r.counts.update(before_listed_macros=len(a),after_listed_macros=len(b))
        r.add("macro_pairing_scope_not_attested",unknown=True)
        return
    for slot,key in enumerate(sorted(a.keys()|b.keys()),1):
        x,y=a.get(key),b.get(key)
        if x is None:kind="only_listed_after"
        elif y is None:kind="only_listed_before"
        elif x==y:kind="same_recorded_declaration"
        else:kind="recorded_declaration_changed"
        counts[kind]+=1
        if kind!="same_recorded_declaration":
            r.add(kind,review=True,macro_slot=slot,before_function_like=x[0] is not None if x else None,
                  after_function_like=y[0] is not None if y else None,
                  replacement_changed=x[1]!=y[1] if x and y else None,
                  parameter_syntax_changed=x[0]!=y[0] if x and y else None)
    r.counts={k:counts[k] for k in ("only_listed_after","only_listed_before","same_recorded_declaration","recorded_declaration_changed")}
    r.counts.update(before_listed_macros=len(a),after_listed_macros=len(b))
    if not a or not b:r.add("one_macro_inventory_empty",unknown=True)

_DIE=re.compile(rb"\s*<([0-9]{1,3})><[0-9a-fA-F]+>: Abbrev Number: ([0-9]+)(?: \((DW_TAG_[A-Za-z_]+)\))?\s*")
_ATTR=re.compile(rb"\s*<[0-9a-fA-F]+>\s+DW_AT_([a-z_]+)\s*:\s*(.*)")
_RELEVANT={b"name",b"byte_size",b"alignment",b"data_member_location",b"bit_size",b"bit_offset",b"data_bit_offset",b"declaration"}
@dataclass
class Die:
    depth:int
    tag:bytes
    line:int
    attrs:dict[bytes,bytes]=field(default_factory=dict)
    ambiguous:bool=False

def dwarf_dies(raw:bytes)->list[Die]:
    rows=lf(raw);dies=[];active:Optional[Die]=None
    level=0;have_unit=False;unit_closed=False;pending_header=False
    for line,row in enumerate(rows,1):
        m=_DIE.fullmatch(row)
        if m:
            depth=number(m[1],128);abbrev=number(m[2],10**8)
            if abbrev==0:
                need(have_unit and not unit_closed and depth>0 and m[3] is None)
                if depth==level:
                    # The null entry closes the current sibling list. A
                    # shallower/sibling DIE cannot substitute for this marker.
                    level-=1
                else:
                    # An explicitly empty child list is also possible.
                    need(active is not None and depth==level+1)
                active=None
                if level==0:unit_closed=True
                continue
            need(m[3] is not None)
            if depth==0:
                need((not have_unit or unit_closed) and m[3]==b"DW_TAG_compile_unit")
                level=0;have_unit=True;unit_closed=False;pending_header=False
            else:
                need(have_unit and not unit_closed)
                if depth!=level:
                    need(active is not None and depth==level+1)
                    level=depth
            active=Die(depth,m[3],line);dies.append(active)
            need(len(dies)<=20_000)
        elif (a:=_ATTR.fullmatch(row)) is not None:
            need(active is not None)
            assert active is not None
            key,value=a.groups()
            if key not in _RELEVANT:continue
            if key in active.attrs:active.ambiguous=True
            active.attrs[key]=value
        elif re.match(rb"\s*Compilation Unit @ offset",row):
            need(not pending_header and (not have_unit or unit_closed))
            need(re.fullmatch(rb"\s*Compilation Unit @ offset (?:0x)?[0-9a-fA-F]+:\s*",row) is not None)
            pending_header=True;active=None
        elif b"Abbrev Number:" in row:
            # Do not silently discard a malformed structural record.
            need(False)
    # The supported subset requires complete explicit child-list closure
    # through the CU root; even an otherwise valid last member may be a cut.
    need(not pending_header and (not have_unit or (unit_closed and level==0)))
    return dies

def dwarf_name(raw:Optional[bytes])->Optional[bytes]:
    if raw is None:return None
    m=re.fullmatch(rb"\(string\) (.+)",raw) or re.fullmatch(rb"\((?:strp|line_strp)\) \(offset: 0x[0-9a-fA-F]+\): (.+)",raw)
    if m and IDENT.fullmatch(m[1]) and len(m[1])<=256:return m[1]
    return None

def dwarf_num(raw:Optional[bytes])->Optional[int]:
    if raw is None:return None
    m=re.fullmatch(rb"\((?:data[1248]|udata|sdata|implicit_const)\) (0x[0-9a-fA-F]{1,12}|[0-9]{1,12})",raw)
    if not m:return None
    value=int(m[1],16) if m[1].startswith(b"0x") else int(m[1])
    return value if value<=10**12 else None

@dataclass(frozen=True)
class Layout:
    size:int
    alignment:Optional[int]
    fields:tuple[tuple[bytes,int],...]
    line:int

def layouts(raw:bytes)->tuple[dict[bytes,Layout],set[bytes],int]:
    dies=dwarf_dies(raw);known={};ambiguous=set();unknown=0;seen=set()
    for i,die in enumerate(dies):
        if die.tag!=b"DW_TAG_structure_type":continue
        name=dwarf_name(die.attrs.get(b"name"));size=dwarf_num(die.attrs.get(b"byte_size"));alignment=dwarf_num(die.attrs.get(b"alignment"))
        valid=(not die.ambiguous and name is not None and size is not None and size>0 and b"declaration" not in die.attrs
               and (b"alignment" not in die.attrs or alignment is not None and alignment>0))
        fields=[];members=set()
        for j in range(i+1,len(dies)):
            child=dies[j]
            if child.depth<=die.depth:break
            if child.depth!=die.depth+1:continue
            if child.tag!=b"DW_TAG_member":
                # A nested type/other record layout is not interpreted for this struct.
                valid=False;continue
            member=dwarf_name(child.attrs.get(b"name"));offset=dwarf_num(child.attrs.get(b"data_member_location"))
            if (child.ambiguous or member is None or member in members or offset is None or size is None or offset>=size
                or any(k in child.attrs for k in (b"bit_size",b"bit_offset",b"data_bit_offset",b"declaration"))):
                valid=False;continue
            members.add(member);fields.append((member,offset))
        if name is not None:
            if name in seen:ambiguous.add(name)
            seen.add(name)
        if not valid or name is None or size is None or not fields:
            unknown+=1;continue
        known[name]=Layout(size,alignment,tuple(fields),die.line)
    return known,ambiguous,unknown

def layout_drift(before:bytes,after:bytes,r:Report)->None:
    a,aa,au=layouts(before);b,ba,bu=layouts(after);ambiguous=aa|ba
    if not r.scope:
        r.counts={k:None for k in ("unpaired_record_layouts","paired_layouts","paired_layouts_with_observed_change","paired_layout_alignment_unverified")}
        r.counts.update(before_supported_unique_layouts=len(a.keys()-aa),after_supported_unique_layouts=len(b.keys()-ba),
                        before_unsupported_layouts=au,after_unsupported_layouts=bu,
                        before_ambiguous_names=len(aa),after_ambiguous_names=len(ba))
        r.add("record_layout_pairing_scope_not_attested",unknown=True)
        return
    keys=(a.keys()|b.keys())-ambiguous;counts:Counter[str]=Counter()
    for slot,k in enumerate(sorted(keys),1):
        x,y=a.get(k),b.get(k)
        if x is None or y is None:
            counts["unpaired_record_layouts"]+=1
            r.add("record_layout_only_listed_one_side",unknown=True,record_slot=slot,before_input_line=x.line if x else None,after_input_line=y.line if y else None)
            continue
        counts["paired_layouts"]+=1
        xf,yf=dict(x.fields),dict(y.fields)
        common=xf.keys()&yf.keys()
        changes=sum(xf[f]!=yf[f] for f in common)
        removed=len(xf.keys()-yf.keys());added=len(yf.keys()-xf.keys())
        order=tuple(f for f,_ in x.fields if f in common)!=tuple(f for f,_ in y.fields if f in common)
        align_known=x.alignment is not None and y.alignment is not None
        changed=x.size!=y.size or bool(changes or added or removed or order) or align_known and x.alignment!=y.alignment
        if changed:counts["paired_layouts_with_observed_change"]+=1
        if not align_known:counts["paired_layout_alignment_unverified"]+=1
        if changed or not align_known:
            r.add("paired_record_layout_observations",review=changed,unknown=not align_known,
                record_slot=slot,before_input_line=x.line,after_input_line=y.line,before_size_bytes=x.size,after_size_bytes=y.size,
                before_explicit_alignment=x.alignment,after_explicit_alignment=y.alignment,
                common_members_with_changed_byte_offset=changes,before_only_member_names=removed,after_only_member_names=added,
                common_member_order_changed=order)
    if au or bu or ambiguous or not counts["paired_layouts"]:
        r.add("record_layout_inventory_incomplete_or_ambiguous",unknown=True,before_unsupported=au,after_unsupported=bu,ambiguous_names=len(ambiguous))
    r.counts={k:counts[k] for k in ("unpaired_record_layouts","paired_layouts","paired_layouts_with_observed_change","paired_layout_alignment_unverified")}

_LOCATION=re.compile(rb"(.+?):([1-9][0-9]{0,8}):([1-9][0-9]{0,8}):(.+)")
_STACK_KINDS={b"static":"static",b"dynamic":"dynamic",b"dynamic,bounded":"dynamic_bounded"}
@dataclass(frozen=True)
class Stack:
    estimate:int
    kind:str
    input_line:int

def stack_receipts(raw:bytes)->tuple[dict[tuple[bytes,bytes],Stack],set[tuple[bytes,bytes]]]:
    out={};ambiguous=set()
    for i,row in enumerate(lf(raw),1):
        fields=row.split(b"\t");need(len(fields)==3)
        loc,amount,kind=fields;m=_LOCATION.fullmatch(loc)
        need(m is not None and kind in _STACK_KINDS)
        assert m is not None
        key=(m[1],m[4]);need(len(key[0])<=8192 and len(key[1])<=8192)
        if key in out:ambiguous.add(key)
        out[key]=Stack(number(amount),_STACK_KINDS[kind],i)
    return out,ambiguous

def stack_drift(before:bytes,after:bytes,r:Report)->None:
    a,aa=stack_receipts(before);b,ba=stack_receipts(after);ambiguous=aa|ba;counts:Counter[str]=Counter()
    if not r.scope:
        r.counts={k:None for k in ("unpaired_function_receipts","paired_function_receipts",
                                  "paired_stack_estimate_or_kind_changed","paired_candidate_unbounded_dynamic_kind")}
        r.counts.update(before_unique_function_receipts=len(a.keys()-aa),after_unique_function_receipts=len(b.keys()-ba),
                        before_ambiguous_functions=len(aa),after_ambiguous_functions=len(ba),
                        before_unique_unbounded_dynamic_kind=sum(v.kind=="dynamic" for k,v in a.items() if k not in aa),
                        after_unique_unbounded_dynamic_kind=sum(v.kind=="dynamic" for k,v in b.items() if k not in ba))
        r.add("stack_receipt_pairing_scope_not_attested",unknown=True)
        return
    for slot,k in enumerate(sorted((a.keys()|b.keys())-ambiguous),1):
        x,y=a.get(k),b.get(k)
        if x is None or y is None:
            counts["unpaired_function_receipts"]+=1
            r.add("function_stack_receipt_only_listed_one_side",unknown=True,function_slot=slot,
                  before_input_line=x.input_line if x else None,after_input_line=y.input_line if y else None)
            continue
        counts["paired_function_receipts"]+=1
        changed=x.estimate!=y.estimate or x.kind!=y.kind
        if changed:counts["paired_stack_estimate_or_kind_changed"]+=1
        if y.kind=="dynamic":counts["paired_candidate_unbounded_dynamic_kind"]+=1
        if changed or y.kind=="dynamic":
            r.add("recorded_stack_estimate_or_allocation_kind",review=changed or y.kind=="dynamic",function_slot=slot,
                  before_input_line=x.input_line,after_input_line=y.input_line,before_estimated_bytes=x.estimate,after_estimated_bytes=y.estimate,
                  before_estimate_kind=x.kind,after_estimate_kind=y.kind,
                  comparable_reported_byte_delta=y.estimate-x.estimate if r.scope and (x.kind==y.kind=="static" or x.kind==y.kind=="dynamic_bounded") else None)
    if ambiguous or not counts["paired_function_receipts"]:
        r.add("stack_receipt_identity_or_pairing_unverified",unknown=True,ambiguous_functions=len(ambiguous))
    r.counts={k:counts[k] for k in ("unpaired_function_receipts","paired_function_receipts",
              "paired_stack_estimate_or_kind_changed","paired_candidate_unbounded_dynamic_kind")}

_OPT=re.compile(rb"(.+?):([1-9][0-9]{0,8}):([1-9][0-9]{0,8}): (optimized|missed|note): (.+)")
def optimization(raw:bytes)->tuple[dict[tuple[bytes,bytes,bytes],Counter[str]],int,int,dict[tuple[bytes,bytes,bytes],int]]:
    found:dict[tuple[bytes,bytes,bytes],Counter[str]]={};unsupported=notes=0;lines_at:dict[tuple[bytes,bytes,bytes],int]={}
    for slot,row in enumerate(lf(raw),1):
        m=_OPT.fullmatch(row)
        if m is None:
            if row:unsupported+=1
            continue
        filename,line,col,kind,message=m.groups()
        if kind==b"note":notes+=1;continue
        if b"vectoriz" not in message.lower():
            unsupported+=1;continue
        key=(filename,line,col);lines_at.setdefault(key,slot)
        found.setdefault(key,Counter())[kind.decode("ascii")]+=1
    return found,unsupported,notes,lines_at

def vectorization_drift(before:bytes,after:bytes,r:Report)->None:
    a,au,an,al=optimization(before);b,bu,bn,bl=optimization(after)
    counts:Counter[str]=Counter()
    if r.scope:
        for slot,k in enumerate(sorted(a.keys()|b.keys()),1):
            x,y=a.get(k),b.get(k)
            if x is None or y is None:
                counts["unpaired_locations"]+=1
                r.add("vectorization_location_only_listed_one_side",unknown=True,location_slot=slot,
                      before_input_line=al.get(k),after_input_line=bl.get(k))
            else:
                counts["paired_locations"]+=1
                if x!=y:
                    counts["paired_locations_with_changed_record_categories"]+=1
                    r.add("vectorization_report_category_multiplicity_changed",review=True,location_slot=slot,
                          before_input_line=al[k],after_input_line=bl[k],before_optimized_records=x["optimized"],
                          before_missed_records=x["missed"],after_optimized_records=y["optimized"],after_missed_records=y["missed"])
    if au or bu or not a or not b:r.add("vectorization_receipt_scope_or_unrecognized_rows",unknown=True,before_unrecognized=au,after_unrecognized=bu)
    r.counts={"before_listed_vectorization_locations":len(a),"after_listed_vectorization_locations":len(b),
              "before_note_rows":an,"after_note_rows":bn,
              "before_optimized_record_rows":sum(x["optimized"] for x in a.values()),"after_optimized_record_rows":sum(x["optimized"] for x in b.values()),
              "before_missed_record_rows":sum(x["missed"] for x in a.values()),"after_missed_record_rows":sum(x["missed"] for x in b.values()),
              **{k:counts[k] if r.scope else None for k in ("unpaired_locations","paired_locations","paired_locations_with_changed_record_categories")}}
