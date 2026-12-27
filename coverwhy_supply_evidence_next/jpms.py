"""Review exact saved named-module JDK jar --describe-module declarations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from .common import EvidenceError, Report, bounded_lines, scalar, text

NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*\Z")
HEADER = re.compile(
    r"([^@\s]+)(?:@([^\s]+))? jar:[^\s]+!/module-info\.class(?: (open))?\Z"
)
MODIFIERS = {"transitive", "static", "mandated", "synthetic"}
MAX_QUERIES = 128
Targets = Optional[
    frozenset[str]
]  # None is an unqualified (all consumers) declaration.


def name(value: str) -> str:
    if len(value) > 1024 or not NAME.fullmatch(value):
        raise EvidenceError("unsupported Java module/package/class name")
    return value


def distinct(values: list[str]) -> frozenset[str]:
    result = frozenset(name(value) for value in values)
    if len(result) != len(values) or not result:
        raise EvidenceError("duplicate or empty named module target list")
    return result


@dataclass
class Module:
    module: str
    open: bool
    exports: dict[str, Targets]
    opens: dict[str, Targets]
    requires: dict[str, frozenset[str]]
    uses: set[str]
    provides: dict[str, frozenset[str]]
    packages: set[str]


def parse(raw: bytes) -> Module:
    lines = [line for line in bounded_lines(text(raw)) if line]
    if not lines:
        raise EvidenceError("missing named module description")
    header = HEADER.fullmatch(lines[0])
    if header is None:
        # Automatic modules, multi-release descriptor choice and alternate
        # producer output aren't assumed equivalent to named root modules.
        raise EvidenceError("unsupported native named module header")
    module = Module(name(header[1]), bool(header[3]), {}, {}, {}, set(), {}, set())
    if header[2] is not None:
        scalar(header[2])
    contained: set[str] = set()
    main_class_seen = False
    for line in lines[1:]:
        if len(line) > 4096:
            raise EvidenceError("module declaration line limit")
        fields = line.split()
        if not fields:
            raise EvidenceError("ambiguous whitespace in module description")
        keyword = fields[0]
        if keyword in ("exports", "opens") and len(fields) == 2:
            mapping = module.exports if keyword == "exports" else module.opens
            package = name(fields[1])
            if package in mapping:
                raise EvidenceError("duplicate package access declaration")
            mapping[package] = None
            module.packages.add(package)
        elif (
            keyword == "qualified"
            and len(fields) >= 5
            and fields[1] in ("exports", "opens")
            and fields[3] == "to"
        ):
            mapping = module.exports if fields[1] == "exports" else module.opens
            package = name(fields[2])
            if package in mapping:
                raise EvidenceError("duplicate package access declaration")
            mapping[package] = distinct(fields[4:])
            module.packages.add(package)
        elif keyword == "requires" and len(fields) >= 2:
            required = name(fields[1])
            flags = frozenset(fields[2:])
            if (
                required in module.requires
                or required == module.module
                or flags - MODIFIERS
                or len(flags) != len(fields) - 2
            ):
                raise EvidenceError("ambiguous module requires declaration")
            module.requires[required] = flags
        elif keyword == "uses" and len(fields) == 2:
            service = name(fields[1])
            if service in module.uses:
                raise EvidenceError("duplicate service use")
            module.uses.add(service)
        elif keyword == "provides" and len(fields) >= 4 and fields[2] == "with":
            service = name(fields[1])
            if service in module.provides:
                raise EvidenceError("duplicate service provider declaration")
            module.provides[service] = distinct(fields[3:])
        elif keyword == "contains" and len(fields) == 2:
            package = name(fields[1])
            if package in contained:
                raise EvidenceError("duplicate contained package")
            contained.add(package)
            module.packages.add(package)
        elif keyword == "main-class" and len(fields) == 2:
            # Not part of this declaration-only comparison; a duplicate
            # still makes a native named descriptor structurally ambiguous.
            if main_class_seen:
                raise EvidenceError("duplicate module main class declaration")
            main_class_seen = True
            name(fields[1])
        else:
            raise EvidenceError("unsupported module declaration record")
    if module.open and module.opens:
        raise EvidenceError("contradictory open module declaration")
    # A named non-java.base module descriptor necessarily records its
    # java.base dependency, mandated if implicit. Missing evidence is not
    # proof that the dependency was removed.
    if module.module != "java.base" and "java.base" not in module.requires:
        raise EvidenceError("required java.base descriptor record absent")
    return module


def access(module: Module, package: str, consumer: str) -> tuple[str, str]:
    def state(mapping: dict[str, Targets]) -> str:
        if package not in mapping:
            return "not_declared"
        targets = mapping[package]
        if targets is None:
            return "unqualified"
        if consumer in targets:
            return "qualified_for_selected_consumer"
        return "qualified_for_other_consumers"

    if package not in module.packages:
        return "package_not_observed", "package_not_observed"
    return state(module.exports), "open_module_declared" if module.open else state(
        module.opens
    )


def grants(status: str) -> bool:
    return status in {
        "unqualified",
        "qualified_for_selected_consumer",
        "open_module_declared",
    }


def analyze(a: bytes, b: bytes, queries: list[str], same: bool) -> dict[str, Any]:
    old, new = parse(a), parse(b)
    if len(queries) > MAX_QUERIES or len(set(queries)) != len(queries):
        raise EvidenceError("duplicate or over-limit module access queries")
    r = Report("jpms")
    comparable = same and old.module == new.module
    if not comparable:
        r.add(
            "named_module_comparison_scope_different_or_unattested",
            1,
            2,
            uncertain=True,
        )
    rows = []
    for slot, value in enumerate(queries, 1):
        package, sep, consumer = value.partition("=")
        if not sep:
            raise EvidenceError("expected package=consumer-module")
        package = name(package)
        consumer = name(consumer)
        if consumer in (old.module, new.module):
            raise EvidenceError("query an external named consumer module")
        aexp, aopen = access(old, package, consumer)
        bexp, bopen = access(new, package, consumer)
        rows.append(
            {
                "query_slot": slot,
                "before_export_declaration": aexp,
                "candidate_export_declaration": bexp,
                "before_open_declaration": aopen,
                "candidate_open_declaration": bopen,
            }
        )
        if comparable:
            for mode, previous, candidate in (
                ("export", aexp, bexp),
                ("reflection_open", aopen, bopen),
            ):
                if "package_not_observed" in (previous, candidate):
                    r.add(
                        "queried_package_scope_not_observed_in_both_descriptors",
                        slot,
                        uncertain=True,
                    )
                elif grants(previous) and not grants(candidate):
                    r.add(f"selected_consumer_{mode}_grant_no_longer_declared", slot)
                elif grants(candidate) and not grants(previous):
                    r.add(f"selected_consumer_{mode}_grant_newly_declared", slot)
    if comparable:
        # These are direct declarations and exact modifier sets, not a
        # resolved module graph/readability analysis.
        for mapping_name, old_map, new_map in (
            ("export", old.exports, new.exports),
            ("open", old.opens, new.opens),
        ):
            if old_map != new_map:
                r.add(f"recorded_package_{mapping_name}_declarations_changed", 1, 2)
        if old.open != new.open:
            r.add("recorded_open_module_flag_changed", 1, 2)
        old_slots = {key: slot for slot, key in enumerate(sorted(old.requires), 1)}
        new_slots = {key: slot for slot, key in enumerate(sorted(new.requires), 1)}
        for key in sorted(set(old.requires) | set(new.requires)):
            if key not in old.requires:
                r.add("required_module_declaration_newly_observed", new_slots[key])
            elif key not in new.requires:
                r.add("prior_required_module_declaration_not_observed", old_slots[key])
            elif old.requires[key] != new.requires[key]:
                r.add(
                    "required_module_modifiers_changed", old_slots[key], new_slots[key]
                )
        if old.uses != new.uses or old.provides != new.provides:
            r.add("recorded_module_service_declarations_changed", 1, 2)
    return {
        **r.result(),
        "queries": rows,
        "scope_attested_by_caller": same,
        "module_names_match": old.module == new.module,
        "actual_jvm_readability_or_reflection_verified": False,
    }
