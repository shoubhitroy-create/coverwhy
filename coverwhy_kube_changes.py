"""Offline comparison of saved rendered Kubernetes JSON manifests, never a deploy gate."""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 8 * 1024 * 1024
MAX_NODES = 300_000
MAX_DEPTH = 64
MAX_RESOURCES = 10_000
MAX_CONTAINERS = 20_000
MAX_POD_CONTAINERS = 512
_MISSING = object()
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_API = re.compile(r"(?:[a-z0-9][a-z0-9.-]{0,252}/)?v[0-9]{1,4}(?:(?:alpha|beta)[0-9]{1,4})?\Z")
_KIND = re.compile(r"[A-Za-z][A-Za-z0-9]{0,127}\Z")
_NAMESPACE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_QUANTITY = re.compile(r"([+]?(?:[0-9]{1,18}(?:\.[0-9]{0,18})?|\.[0-9]{1,18}))"
                       r"(Ki|Mi|Gi|Ti|Pi|Ei|n|u|m|k|M|G|T|P|E|[eE][+-]?[0-9]{1,2})?\Z", re.ASCII)
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
_IMAGE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,2047}\Z", re.ASCII)
_DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z", re.ASCII)
_WORKLOADS = {
    ("v1", "Pod"): ("spec",),
    ("apps/v1", "Deployment"): ("spec", "template", "spec"),
    ("apps/v1", "StatefulSet"): ("spec", "template", "spec"),
    ("apps/v1", "DaemonSet"): ("spec", "template", "spec"),
    ("apps/v1", "ReplicaSet"): ("spec", "template", "spec"),
    ("batch/v1", "Job"): ("spec", "template", "spec"),
    ("batch/v1", "CronJob"): ("spec", "jobTemplate", "spec", "template", "spec"),
    ("v1", "ReplicationController"): ("spec", "template", "spec"),
}
_NAMESPACED = set(_WORKLOADS) | {
    ("v1", "Service"), ("v1", "Secret"), ("v1", "ConfigMap"),
    ("v1", "PersistentVolumeClaim"), ("v1", "ServiceAccount"),
    ("networking.k8s.io/v1", "NetworkPolicy"), ("networking.k8s.io/v1", "Ingress"),
    ("rbac.authorization.k8s.io/v1", "Role"), ("rbac.authorization.k8s.io/v1", "RoleBinding"),
    ("autoscaling/v2", "HorizontalPodAutoscaler"), ("policy/v1", "PodDisruptionBudget"),
}
_CLUSTER = {
    ("v1", "Namespace"), ("v1", "Node"), ("v1", "PersistentVolume"),
    ("rbac.authorization.k8s.io/v1", "ClusterRole"), ("rbac.authorization.k8s.io/v1", "ClusterRoleBinding"),
    ("storage.k8s.io/v1", "StorageClass"), ("apiextensions.k8s.io/v1", "CustomResourceDefinition"),
}
_SCOPE_KEYS = ("privileged", "runAsNonRoot", "readOnlyRootFilesystem", "allowPrivilegeEscalation")
_ROLES = (("containers", "container"), ("initContainers", "init_container"), ("ephemeralContainers", "ephemeral_container"))
_RESOURCES = ("cpu", "memory", "ephemeral-storage")
_IMMUTABLE = {
    ("apps/v1", "Deployment"): ("selector",),
    ("apps/v1", "DaemonSet"): ("selector",),
    ("apps/v1", "StatefulSet"): ("selector", "serviceName", "volumeClaimTemplates", "podManagementPolicy"),
}
_LIMITS = [
    "Rendered object records only. No live cluster, admission, defaulting, release ownership, apply or runtime behavior was checked.",
    "Exact apiVersion/kind/namespace/name matching is not server-side identity resolution. Omitted namespaces and unknown scopes remain unresolved.",
    "Changed immutable-field candidates are observed rendered differences, not proof that an update will fail or force replacement.",
    "Image tags can move; digest syntax does not establish availability, signatures, provenance or content safety.",
    "Resource quantities and security flags describe declarations, not scheduling, effective runtime privileges, policy compliance or vulnerabilities.",
    "Report uses ordinal references and fixed categories; review even these private counts before sharing. Raw identifiers/data are withheld.",
]

Identity = tuple[str, str, Optional[str], str]


class ManifestInputError(ValueError):
    """Curated error safe to display without raw manifest content."""


@dataclass(frozen=True)
class Container:
    role: str
    record: int
    name: str = field(repr=False)
    image: Optional[str] = field(repr=False)
    image_pin: str
    digest: Optional[str] = field(repr=False)
    requests: dict[str, Any] = field(repr=False)
    limits: dict[str, Any] = field(repr=False)
    flags: dict[str, Optional[bool]]
    flag_source: dict[str, str]


@dataclass(frozen=True)
class Resource:
    record: int
    identity: Identity = field(repr=False)
    scope: str
    kind: str
    obj: dict[str, Any] = field(repr=False)
    containers: Optional[dict[tuple[str, str], Container]] = field(repr=False)
    pod_resources: Optional[dict[str, Any]] = field(repr=False)


@dataclass(frozen=True)
class Snapshot:
    entries: dict[Identity, Resource] = field(repr=False)


def _read(path: str) -> str:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise ManifestInputError("select a local JSON manifest file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise ManifestInputError("select a regular manifest, not a link or device")
        if before.st_size > MAX_BYTES:
            raise ManifestInputError("manifest exceeds the input size limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise ManifestInputError("manifest changed while opening")
            raw = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise ManifestInputError("manifest changed while reading")
    except ManifestInputError:
        raise
    except (ValueError, OSError):
        raise ManifestInputError("cannot read manifest; check local path and permissions") from None
    if len(raw) > MAX_BYTES:
        raise ManifestInputError("manifest exceeds the input size limit")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ManifestInputError("manifest must be UTF-8 JSON") from None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ManifestInputError("manifest contains duplicate JSON object keys")
        obj[key] = value
    return obj


def _constant(_: str) -> None:
    raise ManifestInputError("manifest contains a non-JSON number")


def _integer(text: str) -> int:
    if len(text) > 128:
        raise ManifestInputError("manifest numeric field exceeds its length limit")
    return int(text)


def _decimal(text: str) -> Decimal:
    if len(text) > 128:
        raise ManifestInputError("manifest numeric field exceeds its length limit")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ManifestInputError("manifest numeric field is unsupported") from None
    if not value.is_finite() or abs(value.adjusted()) > 1_000:
        raise ManifestInputError("manifest number exceeds its supported exponent range")
    return value


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestInputError("manifest has a malformed object field")
    return value


def _optional_obj(obj: dict[str, Any], key: str) -> dict[str, Any]:
    value = obj.get(key)
    return {} if value is None else _object(value)


def _preflight(text: str) -> None:
    # Bound gross JSON structure before json.loads allocates a giant list of
    # tiny objects. Quoted data (including Secret values) is not structural.
    depth = markers = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            markers += 1
        elif char in "]}":
            depth -= 1
        elif char in ",:":
            markers += 1
        if depth < 0 or depth > MAX_DEPTH or markers > 2 * MAX_NODES:
            raise ManifestInputError("manifest exceeds its structural limits or is malformed")


def _bounded_tree(value: Any) -> None:
    stack = [(value, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise ManifestInputError("manifest exceeds the structural size/depth limit")
        if isinstance(node, (dict, list)):
            if len(node) + len(stack) + count > MAX_NODES:
                raise ManifestInputError("manifest exceeds the structural size/depth limit")
            children = node.values() if isinstance(node, dict) else node
            stack.extend((v, depth + 1) for v in children)


def _same(a: Any, b: Any) -> bool:
    # JSON structure equality is type-aware (True is not the number 1).
    # Keys are order independent; list order remains an observed difference.
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return bool(a == b)


def _path(obj: dict[str, Any], keys: tuple[str, ...]) -> Any:
    value: Any = obj
    for key in keys:
        if not isinstance(value, dict):
            raise ManifestInputError("manifest has a malformed selected object field")
        if key not in value or value[key] is None:
            return _MISSING
        value = value[key]
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 253 or value in {".", ".."} or any(
        ord(c) < 33 or c in "/\\\x7f" or 0xd800 <= ord(c) <= 0xdfff for c in value
    ):
        raise ManifestInputError("manifest requires an explicit valid resource or container name")
    return value


def _flag(obj: dict[str, Any], key: str) -> Optional[bool]:
    value = obj.get(key)
    if value is not None and type(value) is not bool:
        raise ManifestInputError("manifest has an invalid security or immutability flag")
    return value


def _image(value: Any) -> tuple[Optional[str], str, Optional[str]]:
    if value is None:
        return None, "not_recorded", None
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ManifestInputError("manifest has an invalid image field")
    name, sep, digest = value.partition("@")
    if not _IMAGE_NAME.fullmatch(name) or "//" in name or "://" in name or name.endswith("/"):
        return value, "unrecognized", None
    tail = name.rsplit("/", 1)[-1]
    repository, has_tag, tag = tail.partition(":")
    if not repository or has_tag and not _TAG.fullmatch(tag):
        return value, "unrecognized", None
    if sep:
        if not _DIGEST.fullmatch(digest):
            return value, "unrecognized", None
        return value, "sha256_digest", digest
    return value, ("implicit_latest" if not has_tag else ("explicit_latest" if tag == "latest" else "mutable_tag")), None


def _resource_map(resources: dict[str, Any], key: str) -> dict[str, Any]:
    obj = _optional_obj(resources, key)
    if len(obj) > 512 or any(type(v) not in (str, int, Decimal) for v in obj.values()):
        raise ManifestInputError("manifest has an invalid or oversized resource quantity map")
    if any(isinstance(v, str) and len(v) > 128 for v in obj.values()):
        raise ManifestInputError("manifest has an oversized resource quantity")
    return obj


def _containers(obj: dict[str, Any], path: tuple[str, ...]) -> tuple[dict[tuple[str, str], Container], dict[str, Any]]:
    pod = _path(obj, path)
    if pod is _MISSING:
        raise ManifestInputError("known workload is missing its rendered Pod spec")
    spec = _object(pod)
    pod_context = _optional_obj(spec, "securityContext")
    pod_nonroot = _flag(pod_context, "runAsNonRoot")
    pod_resources = _optional_obj(spec, "resources")
    _resource_map(pod_resources, "requests")
    _resource_map(pod_resources, "limits")
    entries = {}
    names = set()
    for field_name, role in _ROLES:
        raw = spec.get(field_name, [])
        if raw is None:
            raw = []
        if not isinstance(raw, list) or len(raw) > MAX_POD_CONTAINERS:
            raise ManifestInputError("known workload has a malformed or oversized container list")
        for number, item in enumerate(raw, 1):
            container = _object(item)
            name = _name(container.get("name"))
            if name in names:
                raise ManifestInputError("known workload has duplicate container identities")
            names.add(name)
            image, pin, digest = _image(container.get("image"))
            sec = _optional_obj(container, "securityContext")
            flags = {}
            sources = {}
            for flag in _SCOPE_KEYS:
                found = _flag(sec, flag)
                if found is not None:
                    source = "explicit_container"
                elif flag == "runAsNonRoot" and pod_nonroot is not None:
                    found, source = pod_nonroot, "explicit_pod_inheritance"
                else:
                    source = "not_recorded"
                flags[flag], sources[flag] = found, source
            resources = _optional_obj(container, "resources")
            entries[(role, name)] = Container(role, number, name, image, pin, digest,
                                               _resource_map(resources, "requests"),
                                               _resource_map(resources, "limits"), flags, sources)
    if not entries or len(entries) > MAX_POD_CONTAINERS:
        raise ManifestInputError("known workload has no containers or exceeds its container limit")
    return entries, pod_resources


def _record(item: Any, number: int) -> Resource:
    obj = _object(item)
    api, kind = obj.get("apiVersion"), obj.get("kind")
    if not isinstance(api, str) or not _API.fullmatch(api) or not isinstance(kind, str) or not _KIND.fullmatch(kind):
        raise ManifestInputError(f"record {number} lacks a supported apiVersion/kind identity")
    if kind.endswith("List") and "items" in obj:
        raise ManifestInputError("nested or typed resource Lists are unsupported")
    meta = _object(obj.get("metadata"))
    name = _name(meta.get("name"))
    namespace = meta.get("namespace")
    if namespace == "":
        namespace = None
    if namespace is not None and (not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace)):
        raise ManifestInputError("manifest has an invalid explicit namespace")
    pair = (api, kind)
    if pair in _CLUSTER:
        if namespace is not None:
            raise ManifestInputError("known cluster-scoped resource specifies a namespace")
        scope = "known_cluster_scope"
    elif pair in _NAMESPACED:
        scope = "explicit_namespace" if namespace is not None else "namespace_unresolved"
    else:
        scope = "custom_scope_unverified" if namespace is not None else "custom_scope_and_namespace_unverified"
    containers, pod_resources = _containers(obj, _WORKLOADS[pair]) if pair in _WORKLOADS else (None, None)
    for key in _IMMUTABLE.get(pair, ()):
        selected = _path(obj, ("spec", key))
        if selected is _MISSING:
            continue
        if key == "selector":
            _object(selected)
        elif key == "volumeClaimTemplates":
            if not isinstance(selected, list) or any(not isinstance(item, dict) for item in selected):
                raise ManifestInputError("StatefulSet has a malformed volumeClaimTemplates field")
        elif not isinstance(selected, str):
            raise ManifestInputError("StatefulSet has a malformed immutable-field candidate")
    if pair == ("v1", "Service"):
        spec = _optional_obj(obj, "spec")
        _service_type(spec)
        ip, family = _service_primary(spec)
        if spec.get("type") == "ExternalName" and (ip is not _MISSING or family is not _MISSING):
            raise ManifestInputError("ExternalName Service has contradictory explicit cluster IP metadata")
    if pair in {("v1", "Secret"), ("v1", "ConfigMap")}:
        _flag(obj, "immutable")
        for key in ("data", "stringData", "binaryData"):
            if obj.get(key) is not None:
                values = _object(obj[key])
                if any(not isinstance(value, str) for value in values.values()):
                    raise ManifestInputError("configuration/secret payload is not a string map")
    return Resource(number, (api, kind, namespace, name), scope,
                    kind if pair in _NAMESPACED or pair in _CLUSTER else "other",
                    obj, containers, pod_resources)


def parse_snapshot(text: str) -> Snapshot:
    if len(text) > MAX_BYTES:
        raise ManifestInputError("manifest exceeds the input size limit")
    try:
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise ManifestInputError("manifest exceeds the input size limit")
        _preflight(text)
        parsed = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant,
                            parse_int=_integer, parse_float=_decimal)
    except ManifestInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise ManifestInputError("invalid rendered JSON manifest; YAML is unsupported") from None
    _bounded_tree(parsed)
    if isinstance(parsed, dict) and parsed.get("kind") == "List":
        if parsed.get("apiVersion") != "v1" or not isinstance(parsed.get("items"), list):
            raise ManifestInputError("malformed v1 List manifest")
        meta = _optional_obj(parsed, "metadata")
        if meta.get("continue") or meta.get("remainingItemCount"):
            raise ManifestInputError("partial paginated resource List is unsupported")
        records = parsed["items"]
    elif isinstance(parsed, list):
        records = parsed
    elif isinstance(parsed, dict):
        records = [parsed]
    else:
        raise ManifestInputError("select a rendered JSON object, array, or v1 List")
    if len(records) > MAX_RESOURCES:
        raise ManifestInputError("manifest exceeds the resource record limit")
    entries: dict[Identity, Resource] = {}
    total_containers = 0
    for number, item in enumerate(records, 1):
        resource = _record(item, number)
        if resource.identity in entries:
            raise ManifestInputError("duplicate rendered resource identities; namespace may be unresolved")
        entries[resource.identity] = resource
        total_containers += len(resource.containers or {})
        if total_containers > MAX_CONTAINERS:
            raise ManifestInputError("manifest exceeds the container record limit")
    return Snapshot(entries)


def read_snapshot(path: str) -> Snapshot:
    return parse_snapshot(_read(path))


def _quantity(value: Any) -> Optional[Fraction]:
    if type(value) not in (str, int, Decimal):
        return None
    match = _QUANTITY.fullmatch(str(value))
    if not match:
        return None
    number = Fraction(Decimal(match[1]))
    suffix = match[2] or ""
    pow10 = {"": 0, "n": -9, "u": -6, "m": -3, "k": 3, "M": 6, "G": 9, "T": 12, "P": 15, "E": 18}
    pow2 = {"Ki": 10, "Mi": 20, "Gi": 30, "Ti": 40, "Pi": 50, "Ei": 60}
    if suffix in pow10:
        exponent = pow10[suffix]
    elif suffix in pow2:
        return number * 2 ** pow2[suffix]
    else:
        exponent = int(suffix[1:])
        if abs(exponent) > 18:
            return None
    return number * Fraction(10) ** exponent


def _quantity_change(old: Any, new: Any) -> str:
    if old is _MISSING:
        return "not_recorded" if new is _MISSING else "declaration_added"
    if new is _MISSING:
        return "declaration_removed"
    left, right = _quantity(old), _quantity(new)
    if left is None or right is None:
        return "same_uncomparable_representation" if _same(old, new) else "uncomparable_change"
    if left == right:
        return "same" if _same(old, new) else "same_numeric_quantity_different_spelling"
    return "increased" if left < right else "decreased"


def _resource_changes(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    explicit = {name: _quantity_change(a.get(name, _MISSING), b.get(name, _MISSING)) for name in _RESOURCES}
    other = sum(not _same(a.get(key, _MISSING), b.get(key, _MISSING))
                for key in a.keys() | b.keys() if key not in _RESOURCES)
    return {"quantity_changes": explicit, "other_resource_fields_changed": other}


def _container_view(item: Optional[Container]) -> Optional[dict[str, Any]]:
    if item is None:
        return None
    return {"role": item.role, "record": item.record, "image_reference_kind": item.image_pin,
            "security_flags": item.flags, "security_flag_sources": item.flag_source}


def _image_change(a: Container, b: Container) -> str:
    if a.image == b.image:
        return "same_recorded_reference"
    if a.image_pin == "not_recorded" or b.image_pin == "not_recorded":
        return "image_declaration_changed"
    if "unrecognized" in (a.image_pin, b.image_pin):
        return "uncomparable_reference_change"
    if a.digest and b.digest:
        return "same_digest_different_reference" if a.digest == b.digest else "digest_changed"
    if a.digest:
        return "digest_pin_removed"
    if b.digest:
        return "digest_pin_added"
    return "mutable_tag_reference_changed"


def _container_changes(a: Optional[dict[tuple[str, str], Container]],
                       b: Optional[dict[tuple[str, str], Container]]) -> list[dict[str, Any]]:
    old, new = a or {}, b or {}
    rows = []
    for key in list(old) + [key for key in new if key not in old]:
        left, right = old.get(key), new.get(key)
        if left is None or right is None:
            status = "added" if left is None else "removed"
            # Report declarations of newly added containers and removed ones without
            # labeling those as a numerical increase/decrease over an absent object.
            requests = _resource_changes(left.requests if left else {}, right.requests if right else {})
            limits = _resource_changes(left.limits if left else {}, right.limits if right else {})
            image_change = "container_" + status
            flags_changed = None
        else:
            status = "matched"
            requests = _resource_changes(left.requests, right.requests)
            limits = _resource_changes(left.limits, right.limits)
            image_change = _image_change(left, right)
            flags_changed = [flag for flag in _SCOPE_KEYS
                             if (left.flags[flag], left.flag_source[flag]) != (right.flags[flag], right.flag_source[flag])]
            if (image_change == "same_recorded_reference" and not flags_changed
                and _same(left.requests, right.requests) and _same(left.limits, right.limits)):
                continue
        rows.append({"status": status, "base": _container_view(left), "candidate": _container_view(right),
                     "image_change": image_change, "requests": requests, "limits": limits,
                     "security_fields_changed": flags_changed})
    return rows


def _candidate_field(old: Any, new: Any, field_name: str) -> Optional[dict[str, str]]:
    if _same(old, new):
        return None
    return {"field": field_name, "observation": "presence_or_defaulting_uncertain"
            if old is _MISSING or new is _MISSING else "recorded_value_changed"}


def _service_type(spec: dict[str, Any]) -> Optional[str]:
    value = spec.get("type")
    if value is not None and value not in ("ClusterIP", "NodePort", "LoadBalancer", "ExternalName"):
        raise ManifestInputError("Service has an unsupported type")
    return value


def _service_primary(spec: dict[str, Any]) -> tuple[Any, Any]:
    primary = spec.get("clusterIP")
    if primary is not None and not isinstance(primary, str):
        raise ManifestInputError("Service clusterIP has an invalid type")
    ips = spec.get("clusterIPs")
    if ips is not None:
        if not isinstance(ips, list) or len(ips) > 2 or any(not isinstance(ip, str) or not ip for ip in ips):
            raise ManifestInputError("Service clusterIPs has an invalid type")
        if ips:
            if primary and primary != ips[0]:
                raise ManifestInputError("Service primary IP declarations disagree")
            primary = ips[0]
    families = spec.get("ipFamilies")
    if families is not None and (not isinstance(families, list) or len(families) > 2 or
                                 any(f not in ("IPv4", "IPv6") for f in families)):
        raise ManifestInputError("Service ipFamilies contains unsupported values")
    return primary or _MISSING, families[0] if families else _MISSING


def _immutable(a: Resource, b: Resource) -> list[dict[str, str]]:
    api, kind, _, _ = a.identity
    pair = (api, kind)
    out = []
    for name in _IMMUTABLE.get(pair, ()):
        observed = _candidate_field(_path(a.obj, ("spec", name)), _path(b.obj, ("spec", name)), "spec." + name)
        if observed:
            out.append(observed)
    if pair == ("v1", "Service"):
        left, right = _optional_obj(a.obj, "spec"), _optional_obj(b.obj, "spec")
        lt, rt = _service_type(left), _service_type(right)
        li, lf = _service_primary(left)
        ri, rf = _service_primary(right)
        for old, new, label in ((li, ri, "spec.primaryClusterIP"), (lf, rf, "spec.primaryIPFamily")):
            observed = _candidate_field(old, new, label)
            if observed:
                if (lt == "ExternalName") != (rt == "ExternalName"):
                    observed["observation"] = "external_name_transition_exception"
                elif lt is None or rt is None:
                    observed["observation"] = "service_type_or_defaulting_uncertain"
                out.append(observed)
    if pair in {("v1", "Secret"), ("v1", "ConfigMap")} and _flag(a.obj, "immutable") is True:
        if _payload_changed(a, b):
            out.append({"field": "immutable_configuration_payload", "observation": "recorded_representation_changed"})
        if _flag(b.obj, "immutable") is not True:
            out.append({"field": "immutable", "observation": "presence_or_defaulting_uncertain"
                        if _flag(b.obj, "immutable") is None else "recorded_value_changed"})
    return out


def _payload_changed(a: Resource, b: Resource) -> bool:
    keys = ("data", "stringData") if a.kind == "Secret" else ("data", "binaryData")
    return any(not _same(a.obj.get(key, _MISSING), b.obj.get(key, _MISSING)) for key in keys)


def _private_config(a: Resource, b: Resource) -> Optional[dict[str, Any]]:
    if a.identity[:2] not in {("v1", "Secret"), ("v1", "ConfigMap")}:
        return None
    return {
        "metadata_changed": not _same(a.obj["metadata"], b.obj["metadata"]),
        "payload_representation_changed": _payload_changed(a, b),
        "immutable_flag_before": _flag(a.obj, "immutable"), "immutable_flag_after": _flag(b.obj, "immutable"),
    }


def _view(resource: Optional[Resource]) -> Optional[dict[str, Any]]:
    if resource is None:
        return None
    return {"record": resource.record, "recognized_kind": resource.kind, "scope": resource.scope}


def _group(key: Identity) -> str:
    return key[0].rsplit("/", 1)[0] if "/" in key[0] else ""


def _ambiguities(base: Snapshot, candidate: Snapshot) -> list[dict[str, Any]]:
    left_groups: dict[tuple[str, str, str], list[Resource]] = {}
    right_groups: dict[tuple[str, str, str], list[Resource]] = {}
    for snapshot, other, groups in ((base, candidate, left_groups), (candidate, base, right_groups)):
        for key, resource in snapshot.entries.items():
            if key not in other.entries:
                groups.setdefault((_group(key), key[1], key[3]), []).append(resource)
    out = []
    # Count group-level possible transitions to avoid quadratic candidate pairs.
    for group_key in left_groups.keys() & right_groups.keys():
        left, right = left_groups[group_key], right_groups[group_key]
        ls = {r.identity[2] for r in left}
        rs = {r.identity[2] for r in right}
        same_ns = ls & rs
        unresolved = (None in ls or None in rs) and not all(r.scope == "known_cluster_scope" for r in left + right)
        if unresolved or same_ns:
            out.append({"kind": "possible_namespace_or_api_version_transition",
                        "base_records": sorted(r.record for r in left), "candidate_records": sorted(r.record for r in right)})
    return sorted(out, key=lambda row: row["base_records"][0])


def _namespace_overlaps(base: Snapshot, candidate: Snapshot) -> list[dict[str, Any]]:
    """Detect possible alias records within a snapshot without defaulting namespaces.

    Across-version transitions among unmatched records are handled separately.
    This check is limited to an exact API version, kind and name with both an
    omitted and at least one explicit namespace on the same supplied side.
    """
    sides: list[dict[tuple[str, str, str], list[Resource]]] = [{}, {}]
    aliases: set[tuple[str, str, str]] = set()
    for i, snapshot in enumerate((base, candidate)):
        for key, resource in snapshot.entries.items():
            sides[i].setdefault((key[0], key[1], key[3]), []).append(resource)
        for group, records in sides[i].items():
            spaces = {r.identity[2] for r in records}
            if None in spaces and len(spaces) > 1:
                aliases.add(group)
    result = []
    for alias_key in sorted(aliases):
        left, right = sides[0].get(alias_key, []), sides[1].get(alias_key, [])
        result.append({"kind": "possible_namespace_alias_in_snapshot",
                       "base_records": sorted(r.record for r in left),
                       "candidate_records": sorted(r.record for r in right)})
    return result


def _summary(snapshot: Snapshot) -> dict[str, Any]:
    scope_counts: dict[str, int] = {}
    images: dict[str, int] = {}
    flag_unrecorded = dict.fromkeys(_SCOPE_KEYS, 0)
    warnings = []
    quantity_uncomparable = 0
    for item in snapshot.entries.values():
        scope_counts[item.scope] = scope_counts.get(item.scope, 0) + 1
        for c in (item.containers or {}).values():
            images[c.image_pin] = images.get(c.image_pin, 0) + 1
            for flag in _SCOPE_KEYS:
                flag_unrecorded[flag] += int(c.flags[flag] is None)
            for group in (c.requests, c.limits):
                quantity_uncomparable += sum(_quantity(group[k]) is None for k in _RESOURCES if k in group)
            if c.image_pin != "sha256_digest":
                warnings.append({"resource_record": item.record, "container_role": c.role,
                                 "container_record": c.record, "image_reference_kind": c.image_pin})
    return {"resource_records": len(snapshot.entries), "scope_counts": scope_counts,
            "image_reference_counts": images, "security_flag_unrecorded_counts": flag_unrecorded,
            "uncomparable_container_quantity_fields": quantity_uncomparable,
            "unpinned_or_unrecognized_image_records": warnings}


def _drop_empty(obj: dict[str, Any], key: str) -> None:
    if not obj.get(key):
        obj.pop(key, None)


def _strip_resources(owner: dict[str, Any]) -> None:
    # Only the named quantities are itemised; extended resources and claims are not.
    resources = owner.get("resources") or {}
    for key in ("requests", "limits"):
        for name in _RESOURCES:
            (resources.get(key) or {}).pop(name, None)
        _drop_empty(resources, key)
    _drop_empty(owner, "resources")


def _untargeted(resource: Resource, other: Resource, immutability: list[dict[str, str]],
                containers: list[dict[str, Any]]) -> dict[str, Any]:
    """Private copy without the fields that this row already itemises."""
    obj = copy.deepcopy(resource.obj)
    pair = resource.identity[:2]
    reported = {item["field"] for item in immutability}
    spec = obj.get("spec")
    if isinstance(spec, dict):
        for name in _IMMUTABLE.get(pair, ()):
            if "spec." + name in reported:
                spec.pop(name, None)
        # Only the primary address/family is itemised; secondary entries stay.
        if "spec.primaryClusterIP" in reported:
            spec.pop("clusterIP", None)
            spec["clusterIPs"] = (spec.get("clusterIPs") or [])[1:]
            _drop_empty(spec, "clusterIPs")
        if "spec.primaryIPFamily" in reported:
            spec["ipFamilies"] = (spec.get("ipFamilies") or [])[1:]
            _drop_empty(spec, "ipFamilies")
    if pair in {("v1", "Secret"), ("v1", "ConfigMap")}:
        for key in ("metadata", "immutable", "data", "stringData" if resource.kind == "Secret" else "binaryData"):
            obj.pop(key, None)
    if resource.containers is None or other.containers is None:
        return obj
    pod = _path(obj, _WORKLOADS[pair])
    _strip_resources(pod)
    inherited = any("explicit_pod_inheritance" in (side["security_flag_sources"]["runAsNonRoot"]
                                                   for side in (row["base"], row["candidate"]))
                    for row in containers if "runAsNonRoot" in (row["security_fields_changed"] or ()))
    if inherited:
        (pod.get("securityContext") or {}).pop("runAsNonRoot", None)
        _drop_empty(pod, "securityContext")
    for key, role in _ROLES:
        # Added and removed containers have rows of their own.
        pod[key] = [item for item in pod.get(key) or [] if (role, item["name"]) in other.containers]
        _drop_empty(pod, key)
        for item in pod.get(key, []):
            item.pop("image", None)
            _strip_resources(item)
            for flag in _SCOPE_KEYS:
                (item.get("securityContext") or {}).pop(flag, None)
            _drop_empty(item, "securityContext")
    return obj


def compare_snapshots(base: Snapshot, candidate: Snapshot) -> dict[str, Any]:
    ambiguous_groups = _ambiguities(base, candidate)
    overlap_groups = _namespace_overlaps(base, candidate)
    ambiguous_groups.extend(overlap_groups)
    amb_base = {n for group in ambiguous_groups for n in group["base_records"]}
    amb_head = {n for group in ambiguous_groups for n in group["candidate_records"]}
    counts = dict.fromkeys(("added", "removed", "changed", "unchanged", "ambiguous_base_only",
                            "ambiguous_candidate_only"), 0)
    rows = []
    immutable_count = review_count = 0
    for key in list(base.entries) + [key for key in candidate.entries if key not in base.entries]:
        a, b = base.entries.get(key), candidate.entries.get(key)
        if a is None:
            assert b is not None
            status = "ambiguous_candidate_only" if b.record in amb_head else "added"
        elif b is None:
            status = "ambiguous_base_only" if a.record in amb_base else "removed"
        else:
            status = "unchanged" if _same(a.obj, b.obj) else "changed"
        counts[status] += 1
        if status == "unchanged":
            continue
        immutability = _immutable(a, b) if a and b else []
        review_count += len(immutability)
        immutable_count += sum(r["observation"] in ("recorded_value_changed", "recorded_representation_changed")
                               for r in immutability)
        pod = None
        if (a and a.pod_resources is not None) or (b and b.pod_resources is not None):
            old, new = a.pod_resources or {} if a else {}, b.pod_resources or {} if b else {}
            if not _same(old, new):
                pod = {"requests": _resource_changes(_resource_map(old, "requests"), _resource_map(new, "requests")),
                       "limits": _resource_changes(_resource_map(old, "limits"), _resource_map(new, "limits"))}
        containers = _container_changes(a.containers if a else None, b.containers if b else None)
        private = _private_config(a, b) if a and b else None
        private_changed = private is not None and (
            private["metadata_changed"] or private["payload_representation_changed"]
            or private["immutable_flag_before"] != private["immutable_flag_after"]
        )
        rows.append({"status": status, "base": _view(a), "candidate": _view(b),
                     "immutable_field_candidates": immutability, "container_changes": containers,
                     "pod_resource_changes": pod, "private_configuration": private,
                     "other_rendered_difference": bool(a and b and not _same(
                         _untargeted(a, b, immutability, containers), _untargeted(b, a, immutability, containers))),
                     "no_targeted_difference_observed": (
                         status == "changed" and not immutability and not containers and pod is None and not private_changed
                     )})
    return {"schema_version": 1, "status": "inconclusive" if overlap_groups else "observed",
            "advisory_only": True, "scope_verified": False,
            "base": _summary(base), "candidate": _summary(candidate), "counts": counts,
            "explicit_immutable_candidate_count": immutable_count, "immutable_review_hint_count": review_count,
            "ambiguous_identity_groups": ambiguous_groups,
            "changes": rows, "limits": _LIMITS}


def _text(report: dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [
        f"Rendered resource records: {report['base']['resource_records']} -> {report['candidate']['resource_records']}.",
        ", ".join(f"{value} {key}" for key, value in counts.items()) + ".",
        f"Explicit immutable-field candidates: {report['explicit_immutable_candidate_count']} "
        f"({report['immutable_review_hint_count']} total review hints, including uncertainty/exception cases).",
        f"Possible namespace/API-version transition or overlap groups: {len(report['ambiguous_identity_groups'])}.",
        f"Candidate container image references without a recognized SHA-256 digest: "
        f"{len(report['candidate']['unpinned_or_unrecognized_image_records'])}.",
        "Candidate namespace/scope counts: " + ", ".join(
            f"{key}={value}" for key, value in sorted(report["candidate"]["scope_counts"].items())) + ".",
        f"Candidate quantity declarations outside the numeric comparison subset: "
        f"{report['candidate']['uncomparable_container_quantity_fields']}.",
        "Candidate unknown security flag declarations: " + ", ".join(
            f"{key}={value}" for key, value in report["candidate"]["security_flag_unrecorded_counts"].items()) + ".",
    ]
    if report["status"] == "inconclusive":
        lines.append("INCONCLUSIVE: omitted and explicit namespace records may overlap in a supplied snapshot; "
                     "exact rendered records do not establish distinct server identities.")
    for row in report["changes"][:20]:
        a, b = row["base"], row["candidate"]
        lines.append(f"- Base #{a['record'] if a else '-'} -> candidate #{b['record'] if b else '-'}: "
                     f"{row['status']} ({(b or a)['recognized_kind']}).")
        for item in row["immutable_field_candidates"]:
            lines.append(f"  {item['field']}: {item['observation']}.")
        for c in row["container_changes"][:3]:
            before, after = c["base"], c["candidate"]
            lines.append(f"  {(after or before)['role']} #{(after or before)['record']}: {c['image_change']}; "
                         f"security flag changes: {len(c['security_fields_changed'] or [])}.")
            for flag in c["security_fields_changed"] or []:
                prior = before["security_flags"][flag] if before else None
                current = after["security_flags"][flag] if after else None
                prior_source = before["security_flag_sources"][flag] if before else "not_recorded"
                current_source = after["security_flag_sources"][flag] if after else "not_recorded"
                lines.append(f"  {flag}: {prior if prior is not None else 'unknown'} ({prior_source}) -> "
                             f"{current if current is not None else 'unknown'} ({current_source}).")
            for key in ("requests", "limits"):
                changes = [(k, v) for k, v in c[key]["quantity_changes"].items() if v not in ("same", "not_recorded")]
                if changes:
                    lines.append(f"  {key}: " + ", ".join(f"{k} {v}" for k, v in changes) + ".")
        if len(row["container_changes"]) > 3:
            lines.append("  More container changes in the JSON report.")
        if row["pod_resource_changes"] is not None:
            for key in ("requests", "limits"):
                changes = [(k, v) for k, v in row["pod_resource_changes"][key]["quantity_changes"].items()
                           if v not in ("same", "not_recorded")]
                if changes:
                    lines.append(f"  Pod {key}: " + ", ".join(f"{k} {v}" for k, v in changes) + ".")
        if row["no_targeted_difference_observed"] or row["other_rendered_difference"]:
            lines.append("  Other rendered difference outside targeted checks.")
        if row["private_configuration"] is not None:
            lines.append("  Private configuration metadata/payload representation changed: "
                         f"{row['private_configuration']['metadata_changed']}/"
                         f"{row['private_configuration']['payload_representation_changed']}.")
    if len(report["changes"]) > 20:
        lines.append("Showing first 20 resource changes. JSON contains bounded details; no raw manifest values.")
    lines.extend(report["limits"])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's default message can include a private input path or value.
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-kube-changes: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("compare", help="compare two explicit rendered JSON manifests")
    command.add_argument("base")
    command.add_argument("candidate")
    command.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = compare_snapshots(read_snapshot(args.base), read_snapshot(args.candidate))
    except ManifestInputError as exc:
        if args.json:
            print(json.dumps({"schema_version": 1, "status": "inconclusive", "error": str(exc), "advisory_only": True}))
        else:
            print(f"coverwhy-kube-changes: INCONCLUSIVE: {exc}", file=sys.stderr)
        return 2
    try:
        print(json.dumps(report, ensure_ascii=True, indent=2) if args.json else _text(report))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
