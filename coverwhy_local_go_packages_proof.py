"""Reviewed explicit multi-package Go native execution receipt; source-only."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import time

import coverwhy_go_inventory as inventory
import coverwhy_local_go_run_proof as local
import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_service_preflight as pf
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_git_diff import _Git, acquire_git_diff
from coverwhy_workspace.safeio import directory, validate_root

SCHEMA = "coverwhy-local-go-packages-request-v1"
RESULT = "coverwhy-local-go-packages-receipt-v1"
RUNNER = "go-explicit-packages-native-count-json-v1"
MAX_PACKAGES = 16
MAX_PIN = 64 * 1024
ERROR = "Unusable reviewed multi-package Go native evidence; no trusted-run receipt."
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_need = pf._need


def _producer(raw: dict) -> dict:
    _need(type(raw) is dict and raw.get("runner") == RUNNER)
    local._producer({**raw,"runner":local.RUNNER})
    return raw


def identify(binary: Path, home: Path) -> dict:
    return {**local.identify(binary,home),"runner":RUNNER}


def _dir(relative: str) -> bool:
    return relative == "" or all(_SEGMENT.fullmatch(part) is not None and part.casefold() not in ("vendor","testdata")
                                 for part in relative.split("/"))


def _package_dir(package: str, module: str) -> str:
    _need(type(package) is str and (package == module or package.startswith(module+"/")))
    relative = "" if package == module else package[len(module)+1:]
    _need(package == module or bool(relative));_need(_dir(relative))
    return relative


def _request(data: bytes, digest: str, nonce: str) -> dict:
    _need(pf._sha(data)==pf._hex(digest,pf._DIGEST))
    req=pf._fields(pf._decode(data,MAX_PIN),"schema nonce head module_path module_sha256 producer packages")
    _need(req["schema"]==SCHEMA and req["nonce"]==pf._hex(nonce,pf._DIGEST))
    pf._hex(req["head"],pf._COMMIT);pf._hex(req["module_sha256"],pf._DIGEST);_producer(req["producer"])
    _need(type(req["module_path"]) is str and local._MODULE.fullmatch(req["module_path"]) is not None)
    names=req["packages"]
    _need(type(names) is list and 2<=len(names)<=MAX_PACKAGES and all(type(name) is str and len(name)<=512 for name in names))
    _need(names==sorted(names) and len({name.casefold() for name in names})==len(names))
    for name in names:_package_dir(name,req["module_path"])
    return req


def _source(req: dict, repository: Path, checkout: Path) -> set[str]:
    source=validate_root(repository);git=_Git(source,time.monotonic()+45)
    _,top=git.run("rev-parse","--show-toplevel",reject_stderr=True)
    _need(Path(top.decode("utf-8").strip()).resolve()==source.resolve())
    _,head=git.run("rev-parse","--verify","HEAD^{commit}",reject_stderr=True)
    _need(head.decode("ascii").strip()==req["head"] and not acquire_git_diff(source,mode="working-tree",base="HEAD").text)
    _,untracked=git.run("ls-files","--others","-z",limit=2*1024*1024,reject_stderr=True);_need(not untracked)
    promisor,_=git.run("config","--get-regexp",r"^(remote\..*\.promisor|extensions\.partialclone)$",allowed=(0,1),reject_stderr=True);_need(promisor==1)
    tracked=semantic._materialize(git,req["head"],checkout)
    _need("go.mod" in tracked)
    # Only root module/optional policy text and ordinary Go files in safe
    # root/subdirectory locations. No vendor, nested module, symlinks, embed
    # data, other file types, or source-controlled toolchain config.
    for name in tracked:
        if name in ("go.mod","coverwhy.json"):continue
        path=PurePosixPath(name);parent="" if str(path.parent)=="." else str(path.parent)
        _need(_dir(parent) and local._GO_FILE.fullmatch(path.name) is not None)
    local._module(read_selected_bytes(checkout/"go.mod",local.MAX_MODULE),req)
    for package in req["packages"]:
        folder=_package_dir(package,req["module_path"]);prefix=folder+"/" if folder else ""
        files=[name[len(prefix):] for name in tracked if name.startswith(prefix) and "/" not in name[len(prefix):] and name.endswith(".go")]
        _need(any(name.endswith("_test.go") for name in files) and any(not name.endswith("_test.go") for name in files))
    return tracked


def _event_facts(raw: bytes, req: dict, native: int) -> dict:
    _need(raw.endswith(b"\n") and len(raw)<=local.MAX_EVENTS)
    rows=raw.splitlines(keepends=True);_need(0<len(rows)<=local.MAX_EVENT_ROWS)
    by_package={name:bytearray() for name in req["packages"]};terminals={}
    # Partition actual interleaved package streams by exact native identity;
    # independently validate each original order using the single package
    # validator, and bind aggregate observed process exit to any failed package.
    for row in rows:
        _need(0<len(row)<=256*1024)
        doc=json.loads(row.decode("utf-8"),object_pairs_hook=local._pairs,parse_constant=lambda _: _need(False))
        _need(type(doc) is dict and doc.get("Package") in by_package)
        package=doc["Package"];by_package[package].extend(row)
        if doc.get("Test") is None and doc.get("Action") in ("pass","fail"):
            _need(package not in terminals);terminals[package]=0 if doc["Action"]=="pass" else 1
    _need(set(terminals)==set(by_package) and native==int(any(terminals.values())))
    per={package:local._events(bytes(data),package,terminals[package]) for package,data in by_package.items()}
    return {"observed_packages":len(per),"failed_packages":sum(terminals.values()),
            "observed_test_terminals":sum(row["observed_test_terminals"] for row in per.values()),
            "passed":sum(row["passed"] for row in per.values()),"failed":sum(row["failed"] for row in per.values()),
            "skipped":sum(row["skipped"] for row in per.values()),"packages":per}


def _coverage_facts(raw: bytes, req: dict, tracked=None) -> dict:
    mode,files=inventory._inventory(raw);_need(mode=="count" and bool(files))
    prefix=req["module_path"]+"/";per={name:{"observed_files":0,"covered":0,"measured":0} for name in req["packages"]}
    for raw_path,blocks in files.items():
        _need(raw_path.startswith(prefix));path=raw_path[len(prefix):];p=PurePosixPath(path)
        parent="" if str(p.parent)=="." else str(p.parent)
        _need(path==p.as_posix() and _dir(parent) and local._GO_FILE.fullmatch(p.name) is not None and
              (tracked is None or path in tracked))
        package=req["module_path"]+("/"+parent if parent else "");_need(package in per)
        per[package]["observed_files"]+=1
        per[package]["measured"]+=sum(cell[0] for cell in blocks.values())
        per[package]["covered"]+=sum(cell[0] for cell in blocks.values() if cell[1])
    _need(all(row["measured"]>0 for row in per.values()))
    return {"format":"go","unit":"statements","mode":mode,"observed_files":sum(row["observed_files"] for row in per.values()),
            "covered":sum(row["covered"] for row in per.values()),"measured":sum(row["measured"] for row in per.values()),"packages":per}


def _receipt(req:dict,digest:str,native:int,data:dict,tracked=None)->dict:
    _need(type(native) is int and native in (0,1))
    facts={"coverage":_coverage_facts(data["coverage"],req,tracked),"events":_event_facts(data["native_events"],req,native)}
    return {"schema":RESULT,"request_sha256":digest,"nonce":req["nonce"],"head":req["head"],"module_path":req["module_path"],
            "module_sha256":req["module_sha256"],"producer":req["producer"],"selected_packages":req["packages"],"native_exit":native,"facts":facts,
            "artifacts":{role:local._member(name,data[role]) for role,(name,cap) in local.ARTIFACTS.items()},
            "exclusive_output_directory":True,"local_process_observed":True,"selected_package_terminals_observed":True,
            "native_profile_completeness_proven":False,"all_module_packages_selected_proven":False,"whole_toolchain_attested":False,
            "source_execution_sandboxed":False,"native_junit_generated":False,"remote_identity_authenticated":False,
            "remote_freshness_verified":False,"publisher_authorized":False}


def run(raw:bytes,digest:str,nonce:str,repository:Path,output_parent:Path,binary:Path)->dict:
    _need(os.name=="posix");req=_request(raw,digest,nonce)
    parent=validate_root(output_parent);source=validate_root(repository);name="run-"+nonce;output=parent/name
    _need(source.resolve()!=output.resolve() and source.resolve() not in output.resolve().parents)
    with tempfile.TemporaryDirectory(prefix="cw-reviewed-go-packages.") as temp:
        home=Path(temp).resolve();checkout=home/"source";checkout.mkdir();tracked=_source(req,repository,checkout)
        _need(identify(binary,home)==req["producer"])
        args=["." if not relative else "./"+relative for relative in (_package_dir(name,req["module_path"]) for name in req["packages"])]
        with directory(parent) as opened:
            os.mkdir(name,mode=0o700,dir_fd=opened.fd);original=os.stat(name,dir_fd=opened.fd,follow_symlinks=False)
        native,events,stderr=local._capture([str(binary),"test","-json","-count=1","-covermode=count","-coverprofile="+str(home/"native.out"),*args],
            checkout,local._environment(home,binary),240,local.MAX_EVENTS,local.MAX_STDERR)
        _need(native in (0,1))
        try:
            _need(identify(binary,home)==req["producer"])
            data={"coverage":read_selected_bytes(home/"native.out",local.MAX_COVERAGE),"native_events":events,"stderr":stderr};result=_receipt(req,digest,native,data,tracked)
            with directory(output) as opened:
                _need(os.path.samestat(original,os.fstat(opened.fd)) and not os.listdir(opened.fd))
                for role,(path,cap) in local.ARTIFACTS.items():
                    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=opened.fd)
                    with os.fdopen(fd,"wb") as stream:stream.write(data[role])
                _need(set(os.listdir(opened.fd))=={value[0] for value in local.ARTIFACTS.values()})
                for role,(path,cap) in local.ARTIFACTS.items():_need(opened.read(path,opened.stat(path),cap)==data[role])
            return result
        except (ValueError,RuntimeError,OSError,KeyError,TypeError,AttributeError,IndexError,OverflowError,RecursionError,subprocess.SubprocessError):
            if native:raise local.NativeFailure(ERROR) from None
            raise


def verify(request:Path,request_sha:str,nonce:str,receipt:Path,receipt_sha:str,output_parent:Path,native:int)->dict:
    req=_request(pf._pinned_file(request,request_sha,MAX_PIN),request_sha,nonce)
    provided=pf._decode(pf._pinned_file(receipt,receipt_sha,MAX_PIN),MAX_PIN)
    output=validate_root(output_parent)/("run-"+nonce)
    with directory(output) as opened:
        _need(set(os.listdir(opened.fd))=={value[0] for value in local.ARTIFACTS.values()})
        data={role:opened.read(path,opened.stat(path),cap) for role,(path,cap) in local.ARTIFACTS.items()}
    expected=_receipt(req,request_sha,native,data)
    _need(pf.service.canonical(expected)==pf.service.canonical(provided))
    return {**expected,"schema":"coverwhy-verified-local-go-packages-run-v1","trusted_local_receipt_pin_matched":True,
            "local_process_reexecuted_by_verifier":False,"local_run_receipt_sha256":receipt_sha}


def main()->int:
    parser=EvidenceArgumentParser(description=__doc__);commands=parser.add_subparsers(dest="action",required=True);once=pf.handoff.inventory._Once
    ident,launch,check=(commands.add_parser(value) for value in ("identify","run","verify"))
    for p in (ident,launch):p.add_argument("--go-executable",type=Path,required=True,action=once)
    for p in (launch,check):
        for opt in ("request","output-parent"):p.add_argument("--"+opt,type=Path,required=True,action=once)
        for opt in ("expect-request-sha256","expect-nonce"):p.add_argument("--"+opt,required=True,action=once)
    launch.add_argument("--source-repo",type=Path,required=True,action=once)
    check.add_argument("--receipt",type=Path,required=True,action=once);check.add_argument("--expect-receipt-sha256",required=True,action=once)
    check.add_argument("--expect-native-exit",type=pf._exit,choices=(0,1),required=True,action=once);a=parser.parse_args()
    try:
        if a.action=="identify":
            with tempfile.TemporaryDirectory(prefix="cw-go-packages-identify.") as temp:result=identify(a.go_executable,Path(temp))
        elif a.action=="run":result=run(read_selected_bytes(a.request,MAX_PIN),a.expect_request_sha256,a.expect_nonce,a.source_repo,a.output_parent,a.go_executable)
        else:result=verify(a.request,a.expect_request_sha256,a.expect_nonce,a.receipt,a.expect_receipt_sha256,a.output_parent,a.expect_native_exit)
        return emit_stdout(pf.service.canonical(result).decode("ascii")) or result.get("native_exit",0)
    except local.NativeFailure:
        print(ERROR,file=sys.stderr);return 1
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,AttributeError,IndexError,OverflowError,RecursionError,subprocess.SubprocessError):
        print(ERROR,file=sys.stderr);return getattr(a,"expect_native_exit",None) or 2


if __name__=="__main__":sys.exit(main())
