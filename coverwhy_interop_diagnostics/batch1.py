"""Message/schema interoperability: ten separate concrete saved-evidence checks."""
from __future__ import annotations

from collections import Counter
import re
from typing import Any
from xml.etree import ElementTree as ET

from .core import Review, boolean, choice, digest, index, label, labels, need, num, obj, scalar, seq, text

AVRO = ("null", "boolean", "int", "long", "float", "double", "bytes", "string")
PROMOTIONS = {"int": {"long", "float", "double"}, "long": {"float", "double"},
              "float": {"double"}, "string": {"bytes"}, "bytes": {"string"}}


def _avro_fields(raw: Any) -> tuple[str, dict[str, Any]]:
    # Native primitive-only record schema subset. Refuse aliases, union,
    # nested types/logical types instead of inventing a resolver.
    root = obj(raw, "type", "name", "fields", optional=("namespace",))
    choice(root["type"], ("record",))
    pattern = r"[A-Za-z_][A-Za-z0-9_]*"
    simple = label(root["name"])
    need(all(re.fullmatch(pattern, part, re.ASCII) for part in simple.split(".")))
    namespace = label(root.get("namespace", ""), empty=True)
    need(not namespace or all(re.fullmatch(pattern, part, re.ASCII) for part in namespace.split(".")))
    name = simple if "." in simple or not namespace else namespace + "." + simple

    def field(row: Any) -> tuple[str, tuple[str, bool]]:
        p = obj(row, "name", "type", optional=("default",))
        kind = choice(p["type"], AVRO)
        if "default" in p:
            v = p["default"]
            t, _ = scalar(v)
            allowed = {"null": {"null"}, "boolean": {"bool"}, "int": {"integer"}, "long": {"integer"},
                       "float": {"integer", "decimal"}, "double": {"integer", "decimal"}, "bytes": {"text"}, "string": {"text"}}
            need(t in allowed[kind])
            if kind == "int":
                num(v, -(2**31), 2**31 - 1)
            if kind == "bytes":
                need(all(ord(c) <= 255 for c in v))
        field_name = label(p["name"])
        need(bool(re.fullmatch(pattern, field_name, re.ASCII)))
        return field_name, (kind, "default" in p)
    return name, index(root["fields"], field)


def avro_reader(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "writer", "reader")
    writer_name, writer = _avro_fields(e["writer"])
    reader_name, reader = _avro_fields(e["reader"])
    r.metrics.update(writer_fields=len(writer), reader_fields=len(reader))
    if writer_name != reader_name:
        r.add("record_name_differs", uncertain=True)
        return
    for slot, key in enumerate(sorted(reader), 1):
        expected, default = reader[key]
        if key not in writer:
            if not default:
                r.add("reader_field_missing_without_default", slot, absent=True)
            continue
        observed, _ = writer[key]
        if observed != expected and expected not in PROMOTIONS.get(observed, ()):
            r.add("primitive_type_not_promotable", slot)


PROTO = ("double", "float", "int32", "int64", "uint32", "uint64", "sint32", "sint64", "fixed32",
         "fixed64", "sfixed32", "sfixed64", "bool", "string", "bytes", "enum", "message")


def protobuf_tags(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "before", "after")

    def parse(side: Any) -> tuple[dict[int, tuple[str, str, str]], set[int]]:
        p = obj(side, "fields", "reserved_numbers")
        def field(raw: Any) -> tuple[int, tuple[str, str, str]]:
            row = obj(raw, "number", "name", "type", "cardinality")
            n = num(row["number"], 1, 2**29 - 1)
            need(not 19000 <= n <= 19999)
            return n, (label(row["name"]), choice(row["type"], PROTO),
                       choice(row["cardinality"], ("singular", "optional", "required", "repeated")))
        rows = index(p["fields"], field)
        need(len({v[0] for v in rows.values()}) == len(rows))
        raw_reserved = [num(x, 1, 2**29 - 1) for x in seq(p["reserved_numbers"])]
        need(len(set(raw_reserved)) == len(raw_reserved) and not set(rows) & set(raw_reserved))
        return rows, set(raw_reserved)
    old, old_reserved = parse(e["before"])
    new, new_reserved = parse(e["after"])
    r.metrics.update(before_fields=len(old), after_fields=len(new))
    for slot, number in enumerate(sorted(set(old) | set(new)), 1):
        if number in old and number in new:
            if old[number][0] != new[number][0]:
                r.add("same_tag_different_recorded_name_review_rename_or_reuse", slot)
            if old[number][1:] != new[number][1:]:
                r.add("same_tag_type_or_cardinality_changed", slot)
        elif number in old and number not in new_reserved:
            r.add("removed_tag_not_recorded_reserved", slot, absent=True)
        elif number in old_reserved and number in new:
            r.add("previously_reserved_number_reused", slot)
        elif number in new and new[number][2] == "required":
            r.add("new_required_field", slot)
    old_numbers = {v[0]: k for k, v in old.items()}
    new_numbers = {v[0]: k for k, v in new.items()}
    for slot, name in enumerate(sorted(old_numbers.keys() & new_numbers.keys()), 1):
        if old_numbers[name] != new_numbers[name]:
            r.add("same_field_name_different_tag_number", slot)
    r.metrics["observed_unreserved_removed_tags"] = sum(n not in new and n not in new_reserved for n in old)


def grpc_client(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "client_methods", "server_methods")

    def method(raw: Any) -> tuple[tuple[str, str], tuple[str, str, bool, bool]]:
        p = obj(raw, "service", "method", "request", "response", "client_streaming", "server_streaming")
        return (label(p["service"]), label(p["method"])), (label(p["request"]), label(p["response"]),
                boolean(p["client_streaming"]), boolean(p["server_streaming"]))
    clients, servers = index(e["client_methods"], method), index(e["server_methods"], method)
    r.metrics.update(client_methods=len(clients), server_methods=len(servers))
    for slot, key in enumerate(sorted(clients), 1):
        if key not in servers:
            r.add("client_rpc_unlisted_on_server", slot, absent=True)
        elif clients[key] != servers[key]:
            r.add("rpc_message_identity_or_streaming_differs", slot)


def graphql_selections(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "server_fields", "client_selections")

    def field(raw: Any) -> tuple[Any, Any]:
        p = obj(raw, "parent", "field", "return_type", "arguments", "required_arguments")
        args, required = labels(p["arguments"]), labels(p["required_arguments"])
        need(required <= args)
        return (label(p["parent"]), label(p["field"])), (label(p["return_type"]), args, required)
    server = index(e["server_fields"], field)
    r.metrics["selected_fields"] = len(seq(e["client_selections"]))
    for slot, raw in enumerate(seq(e["client_selections"]), 1):
        p = obj(raw, "parent", "field", "expected_return_type", "supplied_arguments")
        key = label(p["parent"]), label(p["field"])
        expected, supplied = label(p["expected_return_type"]), labels(p["supplied_arguments"])
        match = server.get(key)
        if match is None:
            r.add("selected_field_unlisted", slot, absent=True)
            continue
        returned, args, required = match
        if expected != returned:
            r.add("selected_return_type_changed", slot)
        if supplied - args:
            r.add("supplied_argument_unlisted", slot, absent=True)
        if required - supplied:
            r.add("required_argument_not_supplied", slot)


def xml_namespace(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "xml", "expected_path")
    data = text(e["xml"])
    # The selected document is embedded, never a path. No DTDs, processing
    # instructions (except simple XML declaration), entity declarations,
    # expansion or XInclude are supported.
    stripped = re.sub(r"^\s*<\?xml\s+[^?]{1,200}\?>", "", data, count=1)
    need("<!" not in stripped and "<?" not in stripped)
    parts = tuple(label(x, limit=512) for x in seq(e["expected_path"], 32))
    need(bool(parts))
    try:
        root = ET.fromstring(stripped)
    except (ET.ParseError, ValueError):
        need(False)
        return
    stack: list[tuple[ET.Element, tuple[str, ...]]] = [(root, ())]  # bounded expanded-name paths
    matched = local_only = total = 0
    while stack:
        el, parent = stack.pop()
        path = parent + (el.tag,)
        total += 1
        need(total <= 20000 and len(path) <= 32)
        if path == parts:
            matched += 1
        elif len(path) == len(parts) and tuple(k.rsplit("}", 1)[-1] for k in path) == tuple(k.rsplit("}", 1)[-1] for k in parts):
            local_only += 1
        stack.extend((child, path) for child in el)
    r.metrics.update(elements=total, exact_path_matches=matched, local_name_only_matches=local_only)
    if not matched:
        r.add("expected_expanded_xml_path_unlisted", absent=True)
    if local_only:
        r.add("local_name_path_with_different_namespace")


def message_channels(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "publishers", "subscriptions")

    def endpoints(raw: Any) -> tuple[str, str]:
        p = obj(raw, "channel", "schema")
        channel = label(p["channel"])
        need(not any(c in channel for c in ("*", "#", "+", "{", "}")))
        return channel, label(p["schema"])
    providers: dict[str, set[str]] = {}
    for raw in seq(e["publishers"]):
        channel, schema = endpoints(raw)
        providers.setdefault(channel, set()).add(schema)
    subscriptions = [endpoints(raw) for raw in seq(e["subscriptions"])]
    r.metrics.update(published_channels=len(providers), subscriptions=len(subscriptions))
    for slot, (channel, schema) in enumerate(subscriptions, 1):
        if channel not in providers:
            r.add("subscription_channel_no_declared_publisher", slot, absent=True)
        elif providers[channel] != {schema}:
            r.add("published_schema_set_not_exact_subscription_schema", slot)


def registry_identity(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "source_registry", "destination_registry", "copied_messages")

    def record(raw: Any) -> tuple[int, str]:
        p = obj(raw, "id", "fingerprint")
        return num(p["id"], 0, 2**31 - 1), digest(p["fingerprint"])
    source = index(e["source_registry"], record)
    destination = index(e["destination_registry"], record)
    ids = [num(k, 0, 2**31 - 1) for k in seq(e["copied_messages"])]
    r.metrics.update(copied_message_id_observations=len(ids), unique_ids=len(set(ids)))
    for slot, key in enumerate(sorted(set(ids)), 1):
        if key not in source or key not in destination:
            r.add("copied_schema_id_unlisted_in_selected_registry", slot, absent=True)
        elif source[key] != destination[key]:
            r.add("same_schema_id_different_recorded_fingerprint", slot)


def enum_consumers(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "producer_values", "consumer_decoders")

    def consumer(raw: Any) -> tuple[str, tuple[set[str], str]]:
        p = obj(raw, "id", "recognized_values", "unknown_behavior")
        return label(p["id"]), (labels(p["recognized_values"]),
                choice(p["unknown_behavior"], ("reject", "preserve", "fallback", "unknown")))
    values = labels(e["producer_values"])
    consumers = index(e["consumer_decoders"], consumer)
    r.metrics.update(producer_values=len(values), consumer_decoders=len(consumers))
    for slot, key in enumerate(sorted(consumers), 1):
        accepted, behavior = consumers[key]
        if values - accepted:
            if behavior == "reject":
                r.add("producer_values_not_recognized_by_rejecting_decoder", slot)
            elif behavior in ("fallback", "unknown"):
                r.add("producer_values_use_fallback_or_unknown_behavior", slot, uncertain=True)


def event_router(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "events", "routes")
    types = labels(e["events"])
    routes: Counter[str] = Counter()
    for item in seq(e["routes"]):
        p = obj(item, "event_type", "handler")
        routes[label(p["event_type"])] += 1
        label(p["handler"])
    r.metrics.update(event_types=len(types), route_declarations=sum(routes.values()))
    for slot, k in enumerate(sorted(types), 1):
        if not routes[k]:
            r.add("event_discriminator_no_declared_handler", slot, absent=True)
        elif routes[k] > 1:
            r.add("event_discriminator_multiple_declarations", slot)


def fixed_layout(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "frame_bytes", "fields")
    frame = num(e["frame_bytes"], 1, 2**31 - 1)
    def field(raw: Any) -> tuple[str, tuple[int, int]]:
        p = obj(raw, "name", "offset", "width")
        return label(p["name"]), (num(p["offset"], 0, 2**31 - 1), num(p["width"], 1, 2**31 - 1))
    data = index(e["fields"], field)
    intervals = sorted((offset, offset + width, i) for i, (name, (offset, width)) in enumerate(sorted(data.items()), 1))
    end = 0
    r.metrics.update(declared_fields=len(data), frame_bytes=frame)
    for lo, hi, slot in intervals:
        if hi > frame:
            r.add("declared_field_extends_beyond_frame", slot)
        if lo < end:
            r.add("declared_field_byte_range_overlaps_another_field", slot)
        end = max(end, hi)


WORKFLOWS = {
    "avro-reader": avro_reader, "protobuf-tags": protobuf_tags, "grpc-client": grpc_client,
    "graphql-selections": graphql_selections, "xml-namespace": xml_namespace, "message-channels": message_channels,
    "registry-identity": registry_identity, "enum-consumers": enum_consumers, "event-router": event_router,
    "fixed-layout": fixed_layout,
}
