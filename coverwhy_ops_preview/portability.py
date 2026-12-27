"""Caller-supplied portable workspace/checkout contracts; no filesystem scanning."""
import posixpath
import re
import unicodedata

from ._core import boolean, choice, digest, distinct, integer, nullable, pair_map, require, rows, shape, token


def path(value):
    require(type(value) is str and 1<=len(value)<=1024 and not value.startswith("/") and "\\" not in value,
            "Expected an explicit slash-separated relative logical path.")
    require(all(part not in ("",".","..") for part in value.split("/")) and
            not any(unicodedata.category(c) in ("Cc","Cs","Cf") for c in value),
            "Logical path contains ambiguous components or control characters.")
    return value


def path_collision(d,r):
    shape(d,"paths","case_insensitive","normalize_nfc")
    entries=d["paths"];distinct(entries,path)
    case=boolean(d["case_insensitive"]);nfc=boolean(d["normalize_nfc"])
    seen={}
    for pos,item in enumerate(entries,1):
        key=unicodedata.normalize("NFC",item) if nfc else item
        key=key.casefold() if case else key
        if key in seen:r.review("portable-logical-path-collision",pos,other_row=seen[key])
        else:seen[key]=pos


def windows_components(d,r):
    shape(d,"paths")
    items=d["paths"];distinct(items,path)
    reserved=re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$",re.I)
    for pos,item in enumerate(items,1):
        for component in item.split("/"):
            if component.endswith((".", " ")) or reserved.fullmatch(component.split(".")[0].rstrip(" ")):
                r.review("windows-component-reserved-or-trailing-dot-space",pos)
            if any(c in '<>:"|?*' for c in component):r.review("windows-component-forbidden-character",pos)


def path_budget(d,r):
    shape(d,"paths","base_utf16_units","max_full_utf16_units","max_component_utf16_units")
    items=d["paths"];distinct(items,path)
    base=integer(d["base_utf16_units"]);limit=integer(d["max_full_utf16_units"],1);component=integer(d["max_component_utf16_units"],1)
    units=lambda v:len(v.encode("utf-16-le"))//2
    for pos,item in enumerate(items,1):
        full=base+1+units(item)
        if full>limit:r.review("projected-full-path-over-declared-budget",pos,units=full,budget=limit)
        longest=max(map(units,item.split("/")))
        if longest>component:r.review("component-over-declared-unit-budget",pos,units=longest,budget=component)


def symlink_target(v):
    require(type(v) is str and 1<=len(v)<=1024 and "\\" not in v and not any(unicodedata.category(c) in ("Cc","Cs","Cf") for c in v),
            "Only bounded slash-separated link target metadata is supported.")
    return v


def relocation(d,r):
    shape(d,"entries")
    table={}
    for pos,row in enumerate(rows(d["entries"],"path","kind","link_target"),1):
        item=path(row["path"]);kind=choice(row["kind"],"file","directory","symlink")
        target=nullable(row["link_target"],symlink_target)
        require((kind=="symlink")==(target is not None) and item not in table,"Invalid or duplicate staged path metadata.")
        table[item]=(pos,kind,target)
    for start,(pos,kind,_target) in table.items():
        if kind!="symlink":continue
        current=start;seen=set()
        while current in table and table[current][1]=="symlink":
            if current in seen:r.review("relocation-link-cycle",pos);break
            seen.add(current);destination=table[current][2]
            if destination.startswith("/") or ":" in destination.split("/")[0]:
                r.review("relocation-absolute-link-target",pos);break
            next_path=posixpath.normpath(posixpath.join(posixpath.dirname(current),destination))
            if next_path==".." or next_path.startswith("../"):
                r.review("relocation-link-escapes-staged-root",pos);break
            if next_path not in table:
                r.unknown("relocation-link-endpoint-not-in-exact-inventory",pos);break
            current=next_path


def scripts(d,r):
    shape(d,"scripts")
    for pos,row in enumerate(rows(d["scripts"],"path","execute_bit","shebang","line_endings","encoding"),1):
        path(row["path"]);bit=nullable(row["execute_bit"],boolean);bang=nullable(row["shebang"],boolean)
        ends=choice(row["line_endings"],"lf","crlf","mixed","unknown");encoding=choice(row["encoding"],"utf8","utf8-bom","other","unknown")
        if bit is False:r.review("posix-script-missing-execute-bit",pos)
        elif bit is None:r.unknown("posix-script-execute-bit-unverified",pos)
        if bang is False:r.review("posix-direct-script-missing-shebang",pos)
        elif bang is None:r.unknown("posix-shebang-unverified",pos)
        if ends in ("crlf","mixed") or encoding=="utf8-bom":r.review("script-shebang-byte-format-needs-review",pos)
        elif ends=="unknown" or encoding in ("unknown","other"):r.unknown("script-launch-format-unverified",pos)


def mount_paths(d,r):
    shape(d,"mounts","write_requirements")
    mounts={}
    for row in rows(d["mounts"],"path","mode"):
        mount=path(row["path"]);require(mount not in mounts,"Duplicate mount path.")
        mounts[mount]=choice(row["mode"],"ro","rw","unknown")
    for pos,row in enumerate(rows(d["write_requirements"],"path"),1):
        req=path(row["path"])
        eligible=[p for p in mounts if req==p or req.startswith(p+"/")]
        if not eligible:r.unknown("write-path-mount-unrecorded",pos);continue
        mode=mounts[max(eligible,key=len)]
        if mode=="ro":r.review("write-required-under-recorded-readonly-mount",pos)
        elif mode=="unknown":r.unknown("write-path-mount-mode-unverified",pos)


def path_order(d,r):
    shape(d,"search_order","commands","inventory")
    order=d["search_order"];distinct(order)
    require(order,"Declare ordered search directories.")
    commands=rows(d["commands"],"name","expected_digest")
    lookup=pair_map(rows(d["inventory"],"directory","name","state","digest"),"directory","name")
    for _,row in lookup.values():choice(row["state"],"executable","absent","unknown","not-executable");nullable(row["digest"],digest)
    for pos,row in enumerate(commands,1):
        name=token(row["name"]);want=digest(row["expected_digest"])
        uncertain=False
        for directory in order:
            item=lookup.get((directory,name))
            if item is None or item[1]["state"]=="unknown":uncertain=True;continue
            if item[1]["state"]=="executable":
                if uncertain or item[1]["digest"] is None:r.unknown("path-resolution-shadowing-unverified",pos)
                elif item[1]["digest"]!=want:r.review("first-recorded-executable-differs-from-expected",pos)
                break
        else:r.unknown("command-executable-not-resolved-from-inventory",pos)


def posix_permissions(d,r):
    shape(d,"effective_uid","effective_gids","files","simple_mode_only")
    uid=integer(d["effective_uid"]);gids=distinct(d["effective_gids"],integer);simple=boolean(d["simple_mode_only"])
    for pos,row in enumerate(rows(d["files"],"path","owner_uid","group_gid","mode","required"),1):
        path(row["path"]);owner=integer(row["owner_uid"]);group=integer(row["group_gid"]);mode=integer(row["mode"],high=0o777)
        wanted=choice(row["required"],"read","write","execute")
        if uid==0 or not simple:r.unknown("effective-access-outside-simple-nonroot-mode-model",pos);continue
        shift=6 if uid==owner else 3 if group in gids else 0
        bit={"read":4,"write":2,"execute":1}[wanted]
        if not (mode>>shift)&bit:r.review("required-mode-bit-not-set-for-effective-identity",pos)


def sparse_selection(d,r):
    shape(d,"included_prefixes","required_paths")
    included=distinct(d["included_prefixes"],path)
    required=d["required_paths"];distinct(required,path)
    require(required,"Declare at least one required source path.")
    for pos,p in enumerate(required,1):
        if not any(p==pref or p.startswith(pref+"/") for pref in included):
            r.review("required-file-outside-declared-sparse-prefixes",pos)


def newline_policy(d,r):
    shape(d,"files")
    for pos,row in enumerate(rows(d["files"],"path","declared_eol","observed_eol","text"),1):
        path(row["path"]);want=choice(row["declared_eol"],"lf","crlf","any")
        actual=choice(row["observed_eol"],"lf","crlf","mixed","none","unknown");text=nullable(row["text"],boolean)
        if text is None:r.unknown("text-classification-unverified",pos)
        elif text and want!="any":
            if actual=="unknown":r.unknown("text-line-endings-unrecorded",pos)
            elif actual not in (want,"none"):r.review("checkout-text-line-ending-policy-differs",pos)


WORKFLOWS={
 "portable-path-collision":("Would distinct saved logical names collide under the declared case/normalization policy?",path_collision),
 "windows-path-component-review":("Do saved logical components include known Windows reserved/trailing/forbidden forms?",windows_components),
 "portable-path-length-budget":("Do projected full paths or components exceed supplied UTF-16 unit limits?",path_budget),
 "staged-link-relocation":("Do exact saved symlink endpoints stay in the staged inventory without cycles or lexical escape?",relocation),
 "posix-script-launch-metadata":("Do saved direct-script flags and byte-format metadata satisfy basic POSIX launch expectations?",scripts),
 "workspace-mount-write-contract":("Are declared write paths beneath a recorded read-only or unknown longest mount?",mount_paths),
 "environment-command-resolution":("Does the first explicitly observed executable match the expected digest under declared search order?",path_order),
 "workspace-posix-mode-access":("Under a simple nonroot permission-bit model, is the required mode bit recorded?",posix_permissions),
 "sparse-source-selection":("Are all explicitly required source paths included by declared literal sparse prefixes?",sparse_selection),
 "checkout-newline-contract":("Do observed text line endings match the declared checkout policy?",newline_policy),
}
