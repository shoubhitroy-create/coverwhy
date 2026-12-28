"""Storage and staging receipt arithmetic, no files or devices touched."""
from ._core import boolean, choice, index, integer, nullable, require, rows, shape, token
from .portability import path


def writer_attachments(d,r):
    shape(d,"volumes","attachments")
    volumes=index(rows(d["volumes"],"id","allow_multiple_writers"))
    writers={key:set() for key in volumes}
    for _,row in volumes.values():boolean(row["allow_multiple_writers"])
    for pos,row in enumerate(rows(d["attachments"],"volume","host","mode","active"),1):
        key=token(row["volume"]);host=token(row["host"])
        mode=choice(row["mode"],"ro","rw","unknown");active=nullable(row["active"],boolean)
        if key not in volumes or mode=="unknown" or active is None:r.unknown("volume-or-attachment-mode-unverified",pos)
        elif active and mode=="rw":writers[key].add(host)
    for key,hosts in writers.items():
        pos,row=volumes[key]
        if not row["allow_multiple_writers"] and len(hosts)>1:r.review("multiple-observed-writers-for-exclusive-volume",pos,writers=len(hosts))


def filesystem_headroom(d,r):
    shape(d,"filesystems","allocations")
    fs=index(rows(d["filesystems"],"id","free_bytes","free_inodes"))
    requested={key:[0,0] for key in fs}
    for _,row in fs.values():
        nullable(row["free_bytes"],integer);nullable(row["free_inodes"],integer)
    for pos,row in enumerate(rows(d["allocations"],"filesystem","bytes","inodes"),1):
        key=token(row["filesystem"]);size=integer(row["bytes"]);count=integer(row["inodes"])
        if key not in fs:r.unknown("allocation-filesystem-headroom-unrecorded",pos)
        else:requested[key][0]+=size;requested[key][1]+=count
    for key,(data,inodes) in requested.items():
        pos,row=fs[key]
        for field,value,code in (("free_bytes",data,"bytes"),("free_inodes",inodes,"inodes")):
            free=row[field]
            if free is None:r.unknown(f"filesystem-free-{code}-unrecorded",pos)
            elif value>free:r.review(f"planned-allocation-exceeds-filesystem-free-{code}",pos,requested=value,available=free)


def resize(d,r):
    shape(d,"requested_bytes","block_device_bytes","filesystem_bytes","filesystem_target_bytes")
    want=integer(d["requested_bytes"],1);block=nullable(d["block_device_bytes"],integer)
    fs=nullable(d["filesystem_bytes"],integer);target=integer(d["filesystem_target_bytes"],1, want)
    if block is None or fs is None:r.unknown("resize-layer-size-unverified")
    if block is not None and block<want:r.review("recorded-block-device-not-expanded-to-target")
    if fs is not None and fs<target:r.review("recorded-filesystem-not-expanded-to-explicit-target")
    if fs is not None and block is not None and fs>block:r.unknown("recorded-filesystem-size-exceeds-block-layer")


def mount_identity(d,r):
    shape(d,"expected","observed")
    def collect(value):
        out={}
        for pos,row in enumerate(rows(value,"path","volume"),1):
            key=path(row["path"]);require(key not in out,"Duplicate exact mount-point record.")
            out[key]=(pos,nullable(row["volume"],token))
        return out
    want=collect(d["expected"]);got=collect(d["observed"])
    require(want and all(volume is not None for _,volume in want.values()),"Declare expected mounted volume identities.")
    for key,(pos,volume) in want.items():
        if key not in got or got[key][1] is None:r.unknown("expected-mount-volume-unverified",pos)
        elif got[key][1]!=volume:r.review("observed-mounted-volume-identity-differs",pos)


def inside(a,b):
    return a==b or a.startswith(b+"/")


def copy_overlap(d,r):
    shape(d,"copies")
    copies=[]
    for pos,row in enumerate(rows(d["copies"],"source_realm","source","destination_realm","destination"),1):
        sr=token(row["source_realm"]);source=path(row["source"]);dr=token(row["destination_realm"]);dest=path(row["destination"])
        if sr==dr and (inside(source,dest) or inside(dest,source)):
            r.review("copy-source-destination-lexically-overlap",pos)
        for earlier,a,b,c,e in copies:
            if dr==c and (inside(dest,e) or inside(e,dest)):
                r.review("planned-copy-destinations-overlap",pos,other_row=earlier)
            if dr==a and (inside(dest,b) or inside(b,dest)) or sr==c and (inside(source,e) or inside(e,source)):
                r.review("planned-copy-source-and-other-destination-overlap",pos,other_row=earlier)
        copies.append((pos,sr,source,dr,dest))


def sparse_copy(d,r):
    shape(d,"target_preserves_sparse_extents","available_data_bytes","files")
    preserves=nullable(d["target_preserves_sparse_extents"],boolean);available=integer(d["available_data_bytes"]);total=0
    for pos,row in enumerate(rows(d["files"],"logical_bytes","data_extent_bytes"),1):
        logical=integer(row["logical_bytes"]);extent=nullable(row["data_extent_bytes"],lambda v, logical=logical:integer(v,high=logical))
        if preserves is None or preserves and extent is None:r.unknown("sparse-copy-data-footprint-unverified",pos)
        else:total+=extent if preserves else logical
    r.metrics["known_scenario_copy_data_bytes"]=total
    if total>available:r.review("known_copy_data_bytes_exceed_target_capacity",known=total,available=available)


def hardlink_copy(d,r):
    shape(d,"preserve_hardlink_groups","files")
    preserve=boolean(d["preserve_hardlink_groups"]);groups={};total=0;count=0;seen=set()
    for pos,row in enumerate(rows(d["files"],"path","group","data_bytes"),1):
        name=path(row["path"]);require(name not in seen,"Duplicate copy path.");seen.add(name)
        group=nullable(row["group"],token);size=integer(row["data_bytes"]);count+=1
        if group is not None:
            if group in groups:
                if groups[group]!=size:r.unknown("hardlink-group-size-contradiction",pos);continue
                if preserve:continue
            groups[group]=size
        total+=size
    r.metrics.update({"known_copy_data_bytes":total,"file_entries":count})
    if not preserve and count>len({g for g in groups}) and any(row["group"] is not None for row in d["files"]):
        members={}
        for row in d["files"]:
            if row["group"] is not None:members[row["group"]]=members.get(row["group"],0)+1
        if any(v>1 for v in members.values()):r.review("recorded-hardlink-groups-expand-when-copied-independently")


def object_visibility(d,r):
    shape(d,"objects")
    for pos,row in index(rows(d["objects"],"id","expected_visibility","versions")).values():
        want=choice(row["expected_visibility"],"visible","hidden")
        versions=index(rows(row["versions"],"id","current","kind"))
        cur=[]
        for _,item in versions.values():
            if boolean(item["current"]):cur.append(choice(item["kind"],"data","delete-marker"))
            else:choice(item["kind"],"data","delete-marker")
        if len(cur)!=1:r.unknown("object-current-version-not-uniquely-recorded",pos)
        elif (cur[0]=="data")!=(want=="visible"):r.review("current-object-version-visibility-differs",pos)


def shard_moves(d,r):
    shape(d,"nodes","shards","moves")
    nodes=index(rows(d["nodes"],"id","capacity_bytes","occupied_bytes"))
    shards=index(rows(d["shards"],"id","node","bytes"))
    for _,row in nodes.values():integer(row["capacity_bytes"]);integer(row["occupied_bytes"])
    for _,row in shards.values():token(row["node"]);integer(row["bytes"])
    incoming={key:0 for key in nodes};outgoing={key:0 for key in nodes};seen=set()
    for pos,row in enumerate(rows(d["moves"],"shard","destination"),1):
        shard=token(row["shard"]);dest=token(row["destination"])
        require(shard not in seen,"A shard may be moved once in this scenario.");seen.add(shard)
        if shard not in shards or dest not in nodes:r.unknown("planned-shard-or-destination-unrecorded",pos);continue
        source=shards[shard][1]["node"];size=shards[shard][1]["bytes"]
        if source not in nodes:r.unknown("planned-shard-source-unrecorded",pos);continue
        require(source!=dest,"A planned shard move must target a different node.")
        incoming[dest]+=size;outgoing[source]+=size
    for key,(pos,row) in nodes.items():
        occupied=row["occupied_bytes"];limit=row["capacity_bytes"]
        if outgoing[key]>occupied:r.unknown("planned-outgoing-shards-exceed-recorded-occupancy",pos)
        peak=occupied+incoming[key]
        if peak>limit:r.review("copy-before-remove-peak-over-storage-capacity",pos,peak=peak,capacity=limit)
        if occupied+incoming[key]-outgoing[key]>limit:r.review("post-move-occupancy-over-storage-capacity",pos)


def alignment(d,r):
    shape(d,"alignment_bytes","extents")
    align=integer(d["alignment_bytes"],1)
    for pos,row in enumerate(rows(d["extents"],"offset_bytes","length_bytes"),1):
        offset=integer(row["offset_bytes"]);length=integer(row["length_bytes"],1)
        if offset%align:r.review("extent-start-not-aligned-to-declared-unit",pos)
        if length%align:r.review("extent-length-not-aligned-to-declared-unit",pos)


WORKFLOWS={
 "volume-exclusive-writer-receipts":("Do known active write attachments violate an explicit single-writer volume policy?",writer_attachments),
 "filesystem-byte-inode-headroom":("Do planned allocations exceed recorded free filesystem bytes or inodes?",filesystem_headroom),
 "storage-resize-layer-reconciliation":("Do observed block and filesystem sizes meet their separate declared resize targets?",resize),
 "mounted-volume-identity":("Does each exact mount point show its expected persistent volume identity?",mount_identity),
 "staged-copy-path-overlap":("Do proposed lexical source/destination paths overlap within a declared storage realm?",copy_overlap),
 "sparse-copy-data-footprint":("Would the known data extent/logical byte scenario exceed the target copy capacity?",sparse_copy),
 "hardlink-copy-expansion":("Would independently copying explicitly shared hardlink groups expand their data footprint?",hardlink_copy),
 "object-current-version-visibility":("Does the unique saved current object version or delete marker match expected visibility?",object_visibility),
 "shard-move-storage-headroom":("Could a copy-before-remove shard movement exceed recorded node storage capacity?",shard_moves),
 "storage-extent-alignment":("Do supplied storage extent offsets and lengths align to the declared allocation unit?",alignment),
}
