"""Selected Poppler saved diagnostic output, not a PDF parser or OCR engine."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any
from xml.etree import ElementTree as ET

from .core import Invalid, need, result

MAX_FONTS = 2 * 1024 * 1024
MAX_BBOX = 4 * 1024 * 1024
NS = "{http://www.w3.org/1999/xhtml}"
DOCTYPE = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">'
POSITION = re.compile(r"-?(?:[0-9]{1,7})(?:\.[0-9]{1,9})?")
BOX_FIELDS = {"xMin", "yMin", "xMax", "yMax"}


def pdf_fonts(raw: bytes, complete: bool) -> dict[str, Any]:
    need(0<len(raw)<=MAX_FONTS)
    text=raw.decode("utf-8","strict").replace("\r\n","\n")
    need(not any(ord(c)<32 and c not in "\n\t" for c in text))
    lines=text.splitlines()
    need(2<=len(lines)<=10002 and all(len(s)<=8192 for s in lines))
    need(re.fullmatch(r"name\s+type\s+encoding\s+emb\s+sub\s+uni\s+object ID\s*",lines[0]) is not None)
    need(re.fullmatch(r"-+\s+-+\s+-+\s+-+\s+-+\s+-+\s+-+\s*",lines[1]) is not None)
    ids=set();embedded=unembedded=subsets=no_unicode=0;details: list[dict[str,Any]]=[]
    for slot,line in enumerate(lines[2:],1):
        # Parse fixed trailing columns in one linear split. The leading font
        # family/type/encoding columns may overflow native display widths.
        # Never run a backtracking regex over arbitrary padded font names.
        parts=line.split()
        need(len(parts)>=8)
        emb,sub,uni,object_number,generation=parts[-5:]
        need(all(x in ("yes","no") for x in (emb,sub,uni)))
        need(re.fullmatch(r"[0-9]{1,10}",object_number) is not None and re.fullmatch(r"[0-9]{1,5}",generation) is not None)
        identity=(int(object_number),int(generation));need(identity[0]>0 and identity[1]<=65535 and identity not in ids);ids.add(identity)
        embedded+=emb=="yes";unembedded+=emb=="no";subsets+=sub=="yes";no_unicode+=uni=="no"
        if len(details)<200:
            details.append({"font_slot":slot,"embedding_recorded":emb=="yes","subset_recorded":sub=="yes","explicit_to_unicode_map_recorded":uni=="yes"})
    return result("pdf-font-embedding-evidence","review_observations" if unembedded or no_unicode else "observations_only" if complete and ids else "needs_evidence",
                  {"caller_attests_complete_capture":complete,"listed_fonts":len(ids),"fonts_marked_embedded":embedded,
                   "fonts_marked_not_embedded":unembedded,"fonts_marked_subset":subsets,"fonts_without_explicit_to_unicode_map":no_unicode,
                   "font_slots":details,"omitted_font_slots":len(ids)-len(details)},
                  "Poppler pdffonts records only. Not embedding a standard font may be deliberate; lack of an explicit ToUnicode map does not prove text extraction fails. No actual font substitution, glyph rendering, font licensing, compliance or PDF validation claim.")


def _number(value: Any) -> Decimal:
    need(isinstance(value,str) and POSITION.fullmatch(value) is not None)
    try:
        n=Decimal(value)
    except InvalidOperation:
        raise Invalid("Invalid or unsupported selected artifact evidence.") from None
    need(abs(n)<=Decimal("1000000"))
    return n


def _box(node: ET.Element) -> None:
    need(set(node.attrib)==BOX_FIELDS)
    a,b,c,d=(_number(node.attrib[k]) for k in ("xMin","yMin","xMax","yMax"))
    need(a<=c and b<=d)


def pages(raw: bytes) -> list[tuple[Decimal,Decimal,int]]:
    need(0<len(raw)<=MAX_BBOX)
    text=raw.decode("utf-8-sig","strict").lstrip()
    # Poppler emits this literal fixed XHTML DOCTYPE. Strip it before any XML
    # parse; no DTD, entities, external schema, network or XInclude processing.
    if text.startswith('<?xml version="1.0" encoding="UTF-8"?>'):
        text=text[len('<?xml version="1.0" encoding="UTF-8"?>'):].lstrip()
    if text.startswith(DOCTYPE):
        text=text[len(DOCTYPE):].lstrip()
    need("<!" not in text and "<?" not in text and text.count("<")<=120000)
    try:
        root=ET.fromstring(text)
    except ET.ParseError:
        raise Invalid("Invalid or unsupported selected artifact evidence.") from None
    need(root.tag==NS+"html" and not root.attrib and [c.tag for c in root]==[NS+"head",NS+"body"])
    head,body=root
    need(not head.attrib and not body.attrib and all(x.tag in (NS+"title",NS+"meta") and not len(x) for x in head))
    need(len(body)==1 and body[0].tag==NS+"doc" and not body[0].attrib)
    doc=body[0]
    need(0<len(doc)<=5000)
    output=[];word_total=0
    for page in doc:
        need(page.tag==NS+"page" and set(page.attrib)=={"width","height"})
        w,h=(_number(page.attrib[k]) for k in ("width","height"));need(w>0 and h>0)
        words=0
        for flow in page:
            need(flow.tag==NS+"flow" and not flow.attrib)
            for block in flow:
                need(block.tag==NS+"block");_box(block)
                for line in block:
                    need(line.tag==NS+"line");_box(line)
                    for word in line:
                        need(word.tag==NS+"word" and not len(word));_box(word)
                        word_total+=1;need(word_total<=50000)
                        words+=bool((word.text or "").strip())
        output.append((w,h,words))
    return output


def pdf_text_layer(raw: bytes, other: bytes | None, complete: bool, same_order: bool) -> dict[str, Any]:
    a=pages(raw);b=pages(other) if other is not None else None
    def summary(p: list[tuple[Decimal,Decimal,int]]) -> dict[str, Any]:
        return {"listed_pages":len(p),"pages_without_listed_nonempty_words":sum(n==0 for _,_,n in p),
                "listed_nonempty_words":sum(n for _,_,n in p),
                "page_slots":[{"slot":i,"width_points":format(w,"f"),"height_points":format(h,"f"),"listed_nonempty_words":n}
                              for i,(w,h,n) in enumerate(p[:200],1)],"omitted_page_slots":max(0,len(p)-200)}
    first,second=summary(a),summary(b) if b is not None else None
    comparable=complete and same_order and b is not None and len(a)==len(b)
    page_count_change=len(b)-len(a) if complete and same_order and b is not None else None
    new_empty=restored=changed_dimensions=None
    changed_rows: list[dict[str,Any]]=[];changed_count=0
    if comparable and b is not None:
        new_empty=sum(x[2]>0 and y[2]==0 for x,y in zip(a,b));restored=sum(x[2]==0 and y[2]>0 for x,y in zip(a,b))
        changed_dimensions=sum(x[:2]!=y[:2] for x,y in zip(a,b))
        for i,(x,y) in enumerate(zip(a,b),1):
            if x==y:continue
            changed_count+=1
            if len(changed_rows)<200:
                changed_rows.append({"page_slot":i,"before_listed_nonempty_words":x[2],"after_listed_nonempty_words":y[2],
                                     "recorded_dimensions_changed":x[:2]!=y[:2]})
    status="needs_evidence"
    if b is None:
        status="review_observations" if first["pages_without_listed_nonempty_words"] else "observations_only" if complete else "needs_evidence"
    elif page_count_change or new_empty or changed_dimensions or changed_count:
        status="review_observations"
    elif comparable:
        status="observations_only"
    return result("pdf-text-layer-evidence",status,
                  {"caller_attests_complete_capture":complete,"caller_attests_same_page_order":same_order,
                   "before_or_single":first,"after":second,"listed_page_count_change":page_count_change,
                   "paired_page_slots_comparable":comparable,"paired_pages_with_newly_absent_listed_words":new_empty,
                   "paired_pages_with_newly_listed_words":restored,"paired_pages_with_changed_dimensions":changed_dimensions,
                   "paired_changed_page_slot_count":changed_count if comparable else None,
                   "changed_page_slots":changed_rows if comparable else None,"omitted_changed_page_slots":changed_count-len(changed_rows) if comparable else None},
                  "Poppler pdftotext -bbox-layout supported XHTML word records only. A page without extracted words can contain images, graphics, unrecognized text or intentional blank space. Not visual blankness, OCR correctness, word-content equivalence, clipping, or pagination-identity inference.")
