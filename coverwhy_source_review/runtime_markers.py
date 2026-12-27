"""Written boundary/observability settings, with no execution or live analysis."""
from __future__ import annotations
import ast
from typing import Any
from .core import Evidence, Source, definitions, own_nodes, qualified, shape, unlisted_scopes

# Local lexical spellings only; the actual binding can lie elsewhere.
_PROC = {"subprocess.run","subprocess.call","subprocess.check_call","subprocess.check_output","subprocess.Popen"}
_HTTP = {"requests.get","requests.post","requests.put","requests.patch","requests.delete","requests.request","urllib.request.urlopen"}
_OPEN = {"open","io.open"}

def collect(s: Source, selector) -> Evidence:
    e,rows=definitions(s)
    # A finding outside the listed scopes is unresolved evidence, not a zero.
    # Selectors may themselves add uncertainty; preserve it while tallying
    # observations without a listed owner.
    unlisted=sum(1 for nodes in unlisted_scopes(s,rows) for node in nodes for _ in selector(node,e))
    e.unknown+=unlisted
    for owner,decl in [((),s.tree),*rows]:
        groups: dict[tuple[str, ...], tuple[dict[str, Any], int]] = {}
        for node in own_nodes(decl):
            for finding in selector(node,e):
                key,public=finding
                assert isinstance(key,tuple)
                previous = groups.get(key)
                groups[key] = (public, 1 if previous is None else previous[1] + 1)
        for key,(public,count) in groups.items():
            e.add((*owner,"<observation>",*key),count,{**public,"sites":count},getattr(decl,"lineno",1))
    return e

def settings(node: ast.Call, e: Evidence):
    if any(isinstance(x,ast.Starred) for x in node.args) or any(x.arg is None for x in node.keywords):
        e.unknown+=1
        return None
    values={x.arg:x.value for x in node.keywords}
    if len(values)!=len(node.keywords):
        e.unknown+=1
        return None
    return values

def call_name(n):
    return qualified(n.func) if isinstance(n,ast.Call) else None

def log_levels(s: Source) -> Evidence:
    def scan(n,e):
        name=call_name(n)
        if name and "." in name:
            receiver,level=name.rsplit(".",1)
            if receiver in ("logging","logger","log") and level in ("debug","info","warning","error","critical","exception"):
                yield (level,),{"written_logging_level":level}
    return collect(s,scan)

def exception_causes(s: Source) -> Evidence:
    def scan(n,e):
        if isinstance(n,ast.Raise) and n.exc is not None:
            kind="omitted" if n.cause is None else "explicit_none" if isinstance(n.cause,ast.Constant) and n.cause.value is None else "explicit_expression"
            yield (kind,),{"cause_syntax":kind}
    return collect(s,scan)

def deprecation_warnings(s: Source) -> Evidence:
    def scan(n,e):
        if call_name(n)!="warnings.warn":
            return
        kw=settings(n,e)
        if kw is None:return
        category=kw.get("category",n.args[1] if len(n.args)>1 else None)
        spelling=qualified(category) if category is not None else None
        if spelling in ("DeprecationWarning","PendingDeprecationWarning","FutureWarning"):
            state=kw.get("stacklevel",n.args[2] if len(n.args)>2 else None)
            yield (spelling,shape(state)),{"warning_category_marker":spelling,"stacklevel_written":state is not None}
        elif category is not None and spelling is None:
            e.unknown+=1
    return collect(s,scan)

def timeout_arguments(s: Source) -> Evidence:
    def scan(n,e):
        name=call_name(n)
        if name not in _PROC|_HTTP:return
        kw=settings(n,e)
        if kw is None:return
        # urllib.urlopen(url, data=None, timeout=...) permits positional timeout.
        explicit=kw.get("timeout",n.args[2] if name=="urllib.request.urlopen" and len(n.args)>2 else None)
        # Popen has no timeout constructor keyword; it belongs to communicate/wait.
        if name=="subprocess.Popen":return
        group="subprocess" if name in _PROC else "http_client"
        kind="omitted" if explicit is None else "explicit_none" if isinstance(explicit,ast.Constant) and explicit.value is None else "explicit_expression"
        yield (group,kind,shape(explicit)),{"call_family":group,"timeout_syntax":kind}
    return collect(s,scan)

def subprocess_shell(s: Source) -> Evidence:
    def scan(n,e):
        name=call_name(n)
        if name not in _PROC:return
        kw=settings(n,e)
        if kw is None:return
        value=kw.get("shell")
        if value is None:
            # Positional shell uses Popen-specific argument order, unresolved.
            if len(n.args)>1:
                e.unknown+=1
                return
            state="omitted"
        elif isinstance(value,ast.Constant) and isinstance(value.value,bool):
            state="literal_true" if value.value else "literal_false"
        else:
            state="expression"
        yield (state,),{"shell_keyword":state}
    return collect(s,scan)

def temporary_cleanup(s: Source) -> Evidence:
    def scan(n,e):
        if call_name(n)!="tempfile.NamedTemporaryFile":return
        kw=settings(n,e)
        if kw is None:return
        for field in ("delete","delete_on_close"):
            value=kw.get(field)
            if value is None:
                # Positional cleanup options after multiple positional args not resolved.
                if n.args:e.unknown+=1
                continue
            state="literal_true" if isinstance(value,ast.Constant) and value.value is True else "literal_false" if isinstance(value,ast.Constant) and value.value is False else "expression"
            yield (field,state),{"cleanup_parameter":field,"written_setting":state}
    return collect(s,scan)

def open_mode(n,e):
    kw=settings(n,e)
    if kw is None:return None,None
    mode=kw.get("mode",n.args[1] if len(n.args)>1 else None)
    if mode is None:return "r",kw
    if isinstance(mode,ast.Constant) and isinstance(mode.value,str) and 1<=len(mode.value)<=4:
        raw=mode.value
        if all(x in "rwaxbt+" for x in raw) and len(set(raw))==len(raw) and sum(x in raw for x in "rwax")==1 and not ("b" in raw and "t" in raw):
            return raw,kw
    e.unknown+=1
    return None,None

def file_encoding(s: Source) -> Evidence:
    def scan(n,e):
        if call_name(n) not in _OPEN:return
        mode,kw=open_mode(n,e)
        if mode is None or "b" in mode:return
        explicit=kw.get("encoding",n.args[3] if len(n.args)>3 else None)
        state="omitted" if explicit is None else "explicit_none" if isinstance(explicit,ast.Constant) and explicit.value is None else "explicit_expression"
        yield (state,shape(explicit)),{"text_encoding_syntax":state}
    return collect(s,scan)

def write_modes(s: Source) -> Evidence:
    def scan(n,e):
        if call_name(n) not in _OPEN:return
        mode,_=open_mode(n,e)
        if mode is None:return
        access="truncate" if "w" in mode else "append" if "a" in mode else "exclusive_create" if "x" in mode else "read_update" if "+" in mode else "read"
        yield (access,"+" in mode,"b" in mode),{"written_access_marker":access,"update_marker":"+" in mode,"binary_marker":"b" in mode}
    # Key comparison expects strings only; convert private booleans to tokens.
    def string_scan(n,e):
        for key,public in scan(n,e):yield tuple(str(x) for x in key),public
    return collect(s,string_scan)

def json_emitter(s: Source) -> Evidence:
    selected={"sort_keys","allow_nan","ensure_ascii","indent","separators","default","skipkeys"}
    def scan(n,e):
        if call_name(n) not in ("json.dump","json.dumps"):return
        kw=settings(n,e)
        if kw is None:return
        for field in sorted(selected.intersection(kw)):
            yield (field,shape(kw[field])),{"serialization_option":field,"explicit_expression":True}
    return collect(s,scan)

def timezone_markers(s: Source) -> Evidence:
    def scan(n,e):
        name=call_name(n)
        if name not in {"datetime.datetime.now","datetime.now","datetime.datetime.fromtimestamp","datetime.fromtimestamp","datetime.datetime.utcnow","datetime.utcnow","datetime.datetime.utcfromtimestamp","datetime.utcfromtimestamp"}:return
        kw=settings(n,e)
        if kw is None:return
        method=name.rsplit(".",1)[-1]
        if method.startswith("utc"):
            yield ("utc_legacy",),{"timezone_call_marker":"utc_legacy"}
        else:
            i=1 if method=="fromtimestamp" else 0
            tz=kw.get("tz",n.args[i] if len(n.args)>i else None)
            state="omitted" if tz is None else "explicit_none" if isinstance(tz,ast.Constant) and tz.value is None else "explicit_expression"
            yield (method,state,shape(tz)),{"timezone_call_marker":method,"timezone_argument":state}
    return collect(s,scan)

WORKFLOWS={
 "logging-level-sites":("Did written severity-level logging call sites change?",log_levels,"Direct logging/logger/log method spellings only; no actual logger binding, filtering or emitted log evidence."),
 "exception-cause-syntax":("Did written raise-cause syntax change, including explicit from None?",exception_causes,"Static syntax only; no exception execution, traceback or causal inference."),
 "deprecation-warning-sites":("Did written deprecation-warning calls or stacklevel expressions change?",deprecation_warnings,"Direct warnings.warn category spelling only; not evidence of an actual warning or library deprecation."),
 "timeout-arguments":("Did direct written HTTP/subprocess timeout argument expressions change?",timeout_arguments,"Limited qualified spellings and explicit argument syntax; omitted timeout is not proof of no timeout."),
 "subprocess-shell-keyword":("Did direct written subprocess shell keyword markers change?",subprocess_shell,"Qualified subprocess call spellings only, dynamic/positional settings unresolved; no commands executed or safety claim."),
 "temporary-cleanup-markers":("Did written NamedTemporaryFile cleanup keyword markers change?",temporary_cleanup,"Direct tempfile spelling only; no actual file cleanup or leak verification."),
 "text-file-encoding":("Did direct written text open encoding arguments change?",file_encoding,"Recognized open/io.open spelling and literal valid text mode only; implicit locale and runtime binding unresolved."),
 "file-access-mode":("Did written file open access-mode markers change?",write_modes,"Literal supported mode syntax only; no files opened or read/written by analyzer beyond selected source inputs."),
 "json-emitter-options":("Did explicit written JSON serialization option expressions change?",json_emitter,"Recognized json.dump/dumps keyword spelling only; no serialization or runtime output inference."),
 "datetime-timezone-markers":("Did written datetime timezone-argument markers change?",timezone_markers,"Selected qualified spellings and explicit tz expressions only; no datetime evaluation or timezone guarantee."),
}
