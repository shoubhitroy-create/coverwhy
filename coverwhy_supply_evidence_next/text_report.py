"""Bounded human-readable projection of native supply advisory reports.

Only fixed vocabulary, bounded exact numbers, declared status enums and
anonymous record positions are shown. JSON is still the full stable report.
"""

from __future__ import annotations

from typing import Any

MAX_NUMBER = (1 << 53) - 1
DETAIL_LIMIT = 12
ROW_LIMIT = 16

TITLES = {
    "checksums": "Artifact checksum evidence",
    "lfs": "Git LFS materialized-file evidence",
    "depfiles": "Compiler dependency evidence",
    "gitlinks": "Git submodule index evidence",
    "elf-dynamic": "ELF dynamic metadata",
    "pip-receipts": "Python installation vs inspection evidence",
    "node-exports": "Node package export declaration evidence",
    "oci-graph": "OCI selected descriptor graph evidence",
    "oci-overlay": "OCI selected layer visibility evidence",
    "source-map": "Source map coordinate evidence",
    "jar": "JAR selected Java feature evidence",
    "jpms": "Java named-module declaration evidence",
    "pkg-config": "Normal vs static pkg-config evidence",
    "link-map": "GNU linker map evidence",
}

LIMITS = {
    "checksums": "A byte match checks the supplied digest, not the authenticity of the manifest.",
    "lfs": "A pointer match checks explicit local bytes, not LFS storage or a remote object.",
    "depfiles": "Recorded dependency edges do not establish complete rebuild scope or actual execution.",
    "gitlinks": "Recorded index/config entries do not verify checkout state or remote objects.",
    "elf-dynamic": "Recorded dynamic information does not establish runtime library resolution or ABI compatibility.",
    "pip-receipts": "Saved receipts do not verify installed file bytes, resolution or actual source trust.",
    "node-exports": "Literal declarations do not establish file existence, runtime resolution or executed imports.",
    "oci-graph": "Selected bytes and descriptor metadata do not verify registry, signatures or platform execution.",
    "oci-overlay": "The narrow selected layer stack is not an extracted or executed container.",
    "source-map": "Recorded coordinates are not proof of actual source identity or executed stack locations.",
    "jar": "Header and effective-entry evidence do not verify bytecode, signatures or JVM loading.",
    "jpms": "Declared grants and modifiers do not establish actual module readability or reflection access.",
    "pkg-config": "Saved flag tokens do not establish actual static or shared link success.",
    "link-map": "Absent discard records do not prove retained sections or actual runtime memory.",
}

SLOT_HELP = {
    "checksums": "Slots: manifest row or explicit selection ordinal.",
    "lfs": "Slot 1: selected pointer/object.",
    "depfiles": "Slots: saved target rule or selected changed-input ordinal.",
    "gitlinks": "Slots: saved index/config record ordinals.",
    "elf-dynamic": "Slots: saved dynamic-entry ordinal or before/candidate pair.",
    "pip-receipts": "Slots: saved install/inspect distribution record ordinals.",
    "node-exports": "Slots: selected subpath and active-condition group ordinals.",
    "oci-graph": "Slots: descriptor, selected blob or platform-query ordinals.",
    "oci-overlay": "Slots: selected stack/layer or required-file query ordinals.",
    "source-map": "Slots: ordered mapping position, original-source index or lookup query.",
    "jar": "Slots: declared Java target, effective member, provider or selected-entry query.",
    "jpms": "Slots: access query or sorted required-module record ordinal.",
    "pkg-config": "Slots: before/candidate saved receipts.",
    "link-map": "Slots: saved record ordinal within the appropriate native section.",
}

# Common first-use workflows need an unambiguous reference even when both
# slots happen to be 1. Fixed labels are safe; user names remain withheld.
SLOT_LABELS = {
    "actual_selected_bytes_disagree_with_manifest": ("Manifest row", "selection"),
    "manifest_artifact_not_explicitly_selected": ("Manifest row",),
    "selected_artifact_not_in_supplied_manifest": ("Selection",),
    "target_records_dependency_on_selected_changed_input": ("Candidate target record",),
    "selected_changed_input_not_in_saved_dependency_edges": (
        "Changed-input selection",
    ),
    "recorded_target_gained_dependency_edges": (
        "Before target record",
        "candidate target record",
    ),
    "recorded_target_lost_dependency_edges": (
        "Before target record",
        "candidate target record",
    ),
    "same_target_dependency_scope_unattested": (
        "Before target record",
        "candidate target record",
    ),
    "candidate_target_not_observed_in_prior_depfile": ("Candidate target record",),
    "prior_target_not_observed_in_candidate_depfile": ("Before target record",),
}


# Every allowed key and label originates in the analyzer implementation, not
# in input metadata. Unknown keys/strings are never printed in text output.
REASONS = {
    "actual_selected_bytes_disagree_with_manifest": "Selected artifact bytes disagree with the expected SHA-256.",
    "manifest_artifact_not_explicitly_selected": "Manifest entries were not explicitly selected for verification.",
    "selected_artifact_not_in_supplied_manifest": "Selections have no matching manifest entry and were not read.",
    "materialized_digest_disagrees_with_pointer": "Selected materialized bytes do not match the pointer digest.",
    "materialized_size_disagrees_with_pointer": "Selected materialized byte count differs from the pointer.",
    "materialized_object_not_explicitly_selected": "No materialized object was explicitly selected.",
    "selected_bytes_are_lfs_pointer_not_materialization": "Selected object bytes are still an LFS pointer, not materialized content.",
    "selected_bytes_resemble_unsupported_lfs_pointer": "Selected object resembles an unsupported pointer; materialization is unknown.",
    "selected_pointer_descriptor_differs": "The selected pointer describes a different digest or size.",
    "candidate_target_not_observed_in_prior_depfile": "Candidate target not observed in the prior depfile.",
    "prior_target_not_observed_in_candidate_depfile": "Prior target not observed in the candidate depfile.",
    "recorded_target_gained_dependency_edges": "Matched target gained recorded dependency edges.",
    "recorded_target_lost_dependency_edges": "Matched target lost recorded dependency edges.",
    "same_target_dependency_scope_unattested": "Comparable dependency capture scope was not attested.",
    "selected_changed_input_not_in_saved_dependency_edges": "Selected changed input not recorded in these dependency edges.",
    "target_records_dependency_on_selected_changed_input": "Target has a recorded dependency on a selected changed input.",
    "dynamic_metadata_comparison_scope_unattested": "Comparable dynamic metadata scope was not attested.",
    "recorded_loader_search_path_declarations_changed": "Recorded RPATH/RUNPATH declarations changed.",
    "recorded_needed_library_entry_not_in_candidate": "Prior NEEDED entry not observed in the candidate table.",
    "recorded_needed_library_entry_not_in_prior": "Candidate NEEDED entry not observed in the prior table.",
    "recorded_needed_library_order_changed": "Recorded NEEDED entry order changed.",
    "recorded_shared_object_name_changed": "Recorded SONAME declaration changed.",
    "candidate_gitlink_path_not_observed_in_prior_index": "Candidate gitlink path not observed in the prior index.",
    "candidate_gitlink_revision_is_unresolved": "Candidate gitlink has unresolved index stages.",
    "exact_gitlink_revision_changed": "Recorded gitlink object revision changed.",
    "gitlink_without_recorded_submodule_mapping": "Recorded gitlink lacks an exact selected mapping.",
    "paired_gitlink_identity_context_unattested": "Paired gitlink object-ID context was not established.",
    "paired_submodule_source_text_unavailable": "Comparable submodule source URL text is unavailable.",
    "previous_gitlink_revision_is_unresolved": "Prior gitlink has unresolved index stages.",
    "prior_gitlink_path_not_observed_in_candidate_index": "Prior gitlink path not observed in the candidate index.",
    "recorded_submodule_source_url_text_changed": "Recorded submodule source URL text changed.",
    "submodule_mapping_has_unresolved_git_index_stages": "Mapping has unresolved index stages.",
    "submodule_mapping_without_recorded_stage_zero_gitlink": "Mapping lacks a recorded stage-zero gitlink.",
    "submodule_mapping_without_recorded_url": "Mapping has no recorded source URL.",
    "expected_direct_url_metadata_not_recorded": "Expected direct-install metadata was not recorded in inspection.",
    "fresh_target_requested_marker_evidence_unavailable": "Requested-package marker evidence is unavailable for the declared fresh target.",
    "install_inspect_context_different_or_unattested": "Installation and inspection context differs or was not attested.",
    "installed_distribution_not_in_supplied_plan_receipt": "Inspected package was not in the supplied installation receipt.",
    "non_direct_planned_archive_not_proven_by_inspect_metadata": "Inspection does not establish the planned non-direct archive origin.",
    "planned_distribution_not_in_supplied_inspect_receipt": "Planned package not observed in the supplied inspection.",
    "recorded_archive_sha256_pair_unavailable": "Recorded archive SHA-256 comparison is unavailable.",
    "recorded_direct_archive_sha256_differs": "Recorded direct archive SHA-256 differs.",
    "recorded_direct_directory_editable_mode_differs": "Recorded direct directory editable mode differs.",
    "recorded_direct_origin_kinds_differ": "Recorded direct source kinds differ.",
    "recorded_direct_origin_subdirectory_differs": "Recorded direct source subdirectory differs.",
    "recorded_direct_origin_url_text_differs": "Recorded direct source URL text differs.",
    "recorded_direct_vcs_revision_differs": "Recorded direct VCS revision differs.",
    "recorded_planned_and_installed_version_text_differs": "Planned and inspected package version text differs.",
    "recorded_requested_marker_differs_from_planned_flag": "Recorded requested-package marker differs from the plan.",
    "candidate_condition_group_comparison_incomplete": "Candidate export condition comparison is incomplete.",
    "candidate_literal_export_mapping_newly_observed": "Literal export mapping newly recorded for the selected condition group.",
    "candidate_literal_export_targets_diverge_across_condition_groups": "Candidate selects different literal targets across declared condition groups.",
    "literal_export_target_changed_under_same_conditions": "Literal export target changed under the same declared conditions.",
    "package_export_comparison_scope_unattested_or_different_name": "Package identity or scope was not established as comparable.",
    "prior_literal_export_mapping_not_observed_for_selected_conditions": "Prior literal export mapping is not observed for the selected conditions.",
    "unsupported_export_selection_on_one_or_both_sides": "Literal export selection is unsupported on one or both sides.",
    "compressed_layer_diff_id_not_verified_without_decompression": "Compressed layer DiffID was not verified (no decompression).",
    "config_rootfs_diff_id_count_differs_from_manifest_layer_count": "Config DiffID count differs from manifest layer count.",
    "embedded_descriptor_data_not_verified": "Embedded descriptor content was not verified.",
    "index_platform_annotation_conflicts_with_selected_config": "Index platform metadata conflicts with selected config metadata.",
    "index_platform_annotation_unavailable_for_config": "Index platform metadata is unavailable for the config.",
    "manifest_is_not_supported_oci_image_configuration": "Selected manifest is not a supported OCI image configuration.",
    "multiple_direct_manifest_descriptors_match_platform": "Several direct manifest records match a requested platform.",
    "non_direct_image_manifest_descriptor_not_traversed": "Non-direct or unsupported manifest record was not traversed.",
    "platform_variant_relation_not_established": "Recorded platform variant comparison is not established.",
    "referenced_descriptor_blob_not_explicitly_selected": "Referenced blob was not explicitly selected.",
    "required_platform_declaration_not_observed_in_selected_index": "Requested platform declaration not observed in the selected index.",
    "selected_blob_bytes_do_not_match_descriptor_digest_or_size": "Selected blob bytes disagree with the descriptor digest or size.",
    "selected_blob_not_reached_by_supported_descriptors": "Selected blob was not reached through supported descriptor records.",
    "uncompressed_layer_descriptor_disagrees_with_ordered_config_diff_id": "Uncompressed layer digest differs from its ordered config DiffID.",
    "unsupported_oci_layer_media_not_verified": "Unsupported layer media was not verified.",
    "candidate_stack_visible_regular_file_paths_newly_observed": "Selected candidate stack has newly observed regular-file paths.",
    "layer_stack_comparison_scope_unattested": "Comparable layer-stack scope was not attested.",
    "prior_visible_regular_file_paths_not_present_in_candidate_stack": "Previously visible regular-file paths are not observed in the selected candidate stack.",
    "required_file_masked_by_recorded_selected_whiteout": "A selected required file is masked by recorded whiteout evidence.",
    "required_file_not_visible_in_selected_layer_stack": "A required file is not visible in the selected stack.",
    "whiteout_masks_observed_lower_layer_paths": "Whiteout entry masks observed lower-layer paths.",
    "whiteout_target_not_present_in_supplied_lower_layers": "Whiteout target was not observed in selected lower layers.",
    "generated_text_not_explicitly_selected_for_bounds_check": "Generated text not explicitly selected for coordinate bounds.",
    "mapping_generated_coordinate_outside_selected_text": "Mapping coordinate falls outside selected generated text.",
    "mapping_original_coordinate_outside_embedded_text": "Recorded original coordinate falls outside embedded text.",
    "mapping_original_coordinate_outside_selected_text": "Recorded original coordinate falls outside selected original text.",
    "multiple_distinct_mappings_at_same_generated_position": "Multiple distinct mapping entries share a generated position.",
    "new_generated_mapping_positions_observed_in_candidate": "Candidate has newly recorded generated mapping positions.",
    "paired_generated_positions_have_ambiguous_mapping": "Paired generated positions contain ambiguous mappings.",
    "paired_generated_positions_have_changed_recorded_mapping": "Paired generated positions have different recorded mappings.",
    "prior_generated_mapping_positions_not_observed_in_candidate": "Prior generated mapping positions not observed in the candidate.",
    "query_outside_selected_generated_text": "Requested coordinate outside selected generated text.",
    "referenced_original_text_not_available_for_bounds_check": "Referenced original text is unavailable for bounds checking.",
    "selected_original_text_differs_from_embedded_sources_content": "Selected original text differs from embedded source content.",
    "source_map_coordinate_comparison_scope_unattested": "Comparable generated-coordinate scope was not attested.",
    "candidate_effective_jar_member_new_for_declared_release": "Candidate effective member newly recorded for a declared Java feature.",
    "declared_service_provider_class_not_in_selected_effective_jar": "Declared provider class not observed in the selected effective JAR.",
    "effective_class_header_invalid_or_unsupported": "Effective class header is invalid or unsupported.",
    "effective_class_header_major_exceeds_declared_java_release": "Effective class header major exceeds the declared Java feature.",
    "effective_preview_class_requires_different_java_release": "Recorded preview class header requires a different Java feature.",
    "effective_preview_class_requires_preview_setting_not_attested": "Preview class setting was not attested.",
    "jar_comparison_scope_unattested": "Comparable JAR scope was not attested.",
    "manifest_launcher_class_not_in_selected_effective_jar": "Declared launcher class not observed in selected effective JAR.",
    "prior_effective_jar_member_not_in_candidate_for_declared_release": "Prior effective member not observed in candidate for declared Java feature.",
    "selected_effective_jar_member_bytes_changed": "Selected effective member bytes changed.",
    "selected_multi_release_member_version_changed": "Selected multi-release member version changed.",
    "versioned_entries_present_without_multi_release_true_flag": "Versioned entries present without recorded Multi-Release true.",
    "versioned_meta_inf_entries_outside_supported_runtime_view": "Versioned META-INF entries outside the supported runtime view.",
    "named_module_comparison_scope_different_or_unattested": "Named module identity or comparison scope was not established.",
    "prior_required_module_declaration_not_observed": "Prior required module declaration not observed.",
    "queried_package_scope_not_observed_in_both_descriptors": "Queried package not observed in both descriptors.",
    "recorded_module_service_declarations_changed": "Recorded module service declarations changed.",
    "recorded_open_module_flag_changed": "Recorded open-module flag changed.",
    "required_module_declaration_newly_observed": "Required module declaration newly observed.",
    "required_module_modifiers_changed": "Recorded direct module requirement modifiers changed.",
    "recorded_package_export_declarations_changed": "Recorded package export declarations changed.",
    "recorded_package_open_declarations_changed": "Recorded package open declarations changed.",
    "selected_consumer_export_grant_newly_declared": "Selected consumer newly has a literal export grant declaration.",
    "selected_consumer_export_grant_no_longer_declared": "Selected consumer's prior literal export grant is not declared.",
    "selected_consumer_reflection_open_grant_newly_declared": "Selected consumer newly has a declared deep-reflection open grant.",
    "selected_consumer_reflection_open_grant_no_longer_declared": "Selected consumer's prior declared deep-reflection open grant is absent.",
    "candidate_static_only_link_flag_occurrences_newly_observed": "Candidate has newly observed static-only flag occurrences.",
    "pkg_config_comparison_scope_different_or_unattested": "Comparable pkg-config package/context scope was not established.",
    "prior_static_only_link_flag_occurrences_not_in_candidate": "Prior static-only flag occurrences not observed in candidate.",
    "recorded_normal_link_flag_sequence_changed": "Recorded normal link flag sequence changed.",
    "recorded_private_requirement_clauses_changed": "Recorded private requirement clauses changed.",
    "recorded_public_requirement_clauses_changed": "Recorded public requirement clauses changed.",
    "recorded_static_link_flag_sequence_changed": "Recorded static link flag sequence changed.",
    "recorded_static_link_flags_changed_while_normal_unchanged": "Static link flags changed while normal flags stayed the same.",
    "linker_map_scope_unattested": "Comparable linker-map scope was not attested.",
}
# Generated only from fixed developer-defined route names, not report values.
for _mode, _label in (
    ("archive_inclusion", "archive inclusion"),
    ("as_needed_inclusion", "as-needed inclusion"),
    ("discarded_section", "discarded input-section"),
):
    REASONS[f"{_mode}_record_section_unavailable_on_one_or_both_sides"] = (
        f"The {_label} record section is unavailable on one or both sides."
    )
    REASONS[f"prior_{_mode}_record_not_observed_in_candidate"] = (
        f"Prior {_label} record not observed in candidate."
    )
    REASONS[f"candidate_{_mode}_record_newly_observed"] = (
        f"Candidate {_label} record newly observed."
    )

NODE_STATES = {
    "mapped_to_literal_target": "Literal target recorded",
    "not_mapped": "No literal mapping recorded",
    "explicitly_null": "Explicit null mapping",
    "unsupported": "Unsupported selection",
}
MAP_STATES = {
    "query_outside_selected_generated_text": "Query outside selected generated text",
    "no_preceding_mapping_recorded": "No preceding mapping recorded",
    "ambiguous_preceding_mapping": "Ambiguous preceding mapping",
    "explicit_generated_only_segment": "Generated-only segment",
    "recorded_preceding_mapping": "Recorded preceding mapping",
    "recorded_original_coordinate_outside_available_text": "Original coordinate outside available text",
    "preceding_generated_coordinate_outside_selected_text": "Preceding coordinate outside selected generated text",
}
JPMS_STATES = {
    "not_declared": "Not declared",
    "unqualified": "Unqualified declaration",
    "qualified_for_selected_consumer": "Qualified for selected consumer",
    "qualified_for_other_consumers": "Qualified for other consumers",
    "open_module_declared": "Open module declared",
    "package_not_observed": "Package not observed",
}


def number(value: Any) -> int | None:
    if type(value) is int and 0 <= value <= MAX_NUMBER:
        return value
    return None


def display(value: Any) -> str:
    n = number(value)
    return f"{n:,}" if n is not None else "not established"


def pair(value: Any) -> str:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return "not established"
    return display(value[0]) + " -> " + display(value[1])


def yes_no(value: Any) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "not established"


def state(value: Any, choices: dict[str, str]) -> str:
    return (
        choices.get(value, "not established")
        if isinstance(value, str)
        else "not established"
    )


def field(report: dict[str, Any], key: str) -> str:
    return display(report.get(key))


def observation_count(report: dict[str, Any], code: str) -> str:
    counts = report.get("counts")
    if not isinstance(counts, dict):
        return "not established"
    return display(counts.get(code, 0))


def label_counts(report: dict[str, Any], *fields: tuple[str, str]) -> list[str]:
    return [label + ": " + field(report, key) for label, key in fields]


def label_pairs(report: dict[str, Any], *fields: tuple[str, str]) -> list[str]:
    return [
        label + " (before -> candidate): " + pair(report.get(key))
        for label, key in fields
    ]


def rows(report: dict[str, Any], key: str) -> tuple[list[dict[str, Any]], int]:
    value = report.get(key)
    if not isinstance(value, list):
        return [], 0
    return [item for item in value[:ROW_LIMIT] if isinstance(item, dict)], max(
        0, len(value) - ROW_LIMIT
    )


def version(value: Any) -> str:
    if type(value) is int and value == 0:
        return "base entry"
    n = number(value)
    if n is not None:
        return "version " + display(n)
    return "not observed"


def summary(mode: str, report: dict[str, Any]) -> list[str]:
    if mode == "checksums":
        return [
            "Exact SHA-256 matches: "
            + field(report, "exact_digest_matches")
            + " out of "
            + field(report, "selected_artifacts")
            + " selected artifacts.",
            "Digest mismatches: "
            + observation_count(report, "actual_selected_bytes_disagree_with_manifest")
            + "; unselected manifest entries: "
            + observation_count(report, "manifest_artifact_not_explicitly_selected")
            + "; selections without a manifest entry: "
            + observation_count(report, "selected_artifact_not_in_supplied_manifest")
            + ".",
            *label_counts(
                report,
                ("Manifest entries", "manifest_rows"),
                ("Actual selected bytes read", "read_bytes"),
            ),
        ]
    if mode == "lfs":
        match = report.get("digest_and_size_match")
        outcome = (
            "Selected bytes match the supplied pointer's recorded SHA-256 and size."
            if match is True
            else "Selected bytes do not match the supplied pointer's digest or size."
            if match is False
            else "Materialized-content match is not established."
        )
        return [
            outcome,
            *label_counts(
                report,
                ("Pointer-declared bytes", "pointer_declared_bytes"),
                ("Actual materialized bytes observed", "actual_object_bytes"),
            ),
        ]
    if mode == "depfiles":
        return label_counts(
            report,
            ("Candidate target records", "candidate_targets"),
            ("Candidate direct dependency edges", "candidate_dependency_edges"),
            ("Explicitly selected changed inputs", "selected_changed_inputs"),
        )
    if mode == "gitlinks":
        return label_counts(
            report,
            ("Stage-zero gitlinks", "stage_zero_gitlinks"),
            ("Recorded submodule mappings", "recorded_mappings"),
            ("Unresolved index paths", "unresolved_index_paths"),
        )
    if mode == "elf-dynamic":
        return label_pairs(
            report, ("NEEDED entry occurrences", "recorded_needed_counts")
        )
    if mode == "pip-receipts":
        return [
            *label_counts(
                report,
                ("Planned distribution records", "planned_records"),
                ("Inspected distribution records", "installed_records"),
            ),
            "Recorded environment marker maps equal: "
            + yes_no(report.get("environment_markers_equal")),
            "Fresh target attested by caller: "
            + yes_no(report.get("fresh_target_attested")),
        ]
    if mode == "node-exports":
        shown, omitted = rows(report, "queries")
        return [
            *[
                f"Subpath slot {display(row.get('subpath_slot'))}, condition slot {display(row.get('condition_slot'))}: "
                + state(row.get("before_status"), NODE_STATES)
                + " -> "
                + state(row.get("candidate_status"), NODE_STATES)
                for row in shown
            ],
            *(
                [f"Additional query rows not displayed: {display(omitted)}."]
                if omitted
                else []
            ),
        ]
    if mode == "oci-graph":
        return label_counts(
            report,
            ("Recorded direct index descriptors", "recorded_direct_index_descriptors"),
            ("Explicitly selected blobs", "selected_blobs"),
            ("Actual selected blob bytes read", "actually_read_blob_bytes"),
            ("Requested platform queries", "required_platform_queries"),
        )
    if mode == "oci-overlay":
        return label_counts(
            report,
            ("Before visible regular files", "before_visible_regular_files"),
            ("Candidate visible regular files", "candidate_visible_regular_files"),
            (
                "Candidate regular files observed masked at some layer",
                "candidate_observed_masked_regular_files",
            ),
        )
    if mode == "source-map":
        lines = label_counts(
            report,
            ("Raw mapping segments", "raw_mapping_segments"),
            ("Unique generated positions", "unique_generated_positions"),
            ("Explicit generated-only positions", "explicit_generated_only_positions"),
            ("Ambiguous positions", "positions_with_ambiguous_mapping"),
            ("Recorded source entries", "source_records"),
            ("Selected originals", "selected_original_records"),
            (
                "Embedded-only originals bounds-checked",
                "embedded_only_bounds_checked_records",
            ),
            (
                "Out-of-range generated coordinates",
                "generated_coordinate_outside_count",
            ),
            (
                "Out-of-range original-coordinate observations",
                "original_coordinate_outside_count",
            ),
            ("Paired changed generated positions", "paired_changed_positions"),
        )
        shown, omitted = rows(report, "lookup")
        for row in shown:
            line = (
                f"Lookup slot {display(row.get('query_slot'))} at zero-based {display(row.get('generated_line'))}:{display(row.get('generated_column'))}: "
                + state(row.get("status"), MAP_STATES)
            )
            if number(row.get("source_slot")) is not None:
                line += f"; source slot {display(row.get('source_slot'))}, recorded original {display(row.get('recorded_original_line'))}:{display(row.get('recorded_original_column'))}"
            if row.get("cross_line_predecessor") is True:
                line += "; preceding segment on an earlier line"
            if row.get("selected_embedded_text_conflict") is True:
                line += "; selected source text conflicts with embedded text"
            lines.append(line)
        if omitted:
            lines.append(f"Additional lookup rows not displayed: {display(omitted)}.")
        return lines
    if mode == "jar":
        lines = [
            "Multi-Release true recorded: "
            + yes_no(report.get("multi_release_true_recorded")),
            *label_counts(
                report, ("Physical versioned members", "physical_versioned_members")
            ),
            "Preview-enabled setting attested by caller: "
            + yes_no(report.get("preview_enabled_attested_by_caller")),
        ]
        targets, _ = rows(report, "declared_targets")
        for row in targets:
            lines.append(
                f"Declared Java {display(row.get('declared_java_release'))}: {display(row.get('effective_members'))} effective entries, "
                f"{display(row.get('class_headers_inspected'))} class headers, {display(row.get('newer_class_major_headers'))} newer than declared feature, "
                f"{display(row.get('malformed_or_unknown_class_headers'))} malformed/unknown, {display(row.get('provider_classes_not_observed_in_selected_jar'))} declared providers not observed."
            )
        shown, omitted = rows(report, "queries")
        for row in shown:
            line = f"Java target slot {display(row.get('release_slot'))}, entry slot {display(row.get('query_slot'))}: "
            if "before_recorded" in row:
                line += version(row.get("before_selected_version")) + " -> "
            lines.append(line + version(row.get("candidate_selected_version")))
        if omitted:
            lines.append(f"Additional entry queries not displayed: {display(omitted)}.")
        return lines
    if mode == "jpms":
        lines = [
            "Recorded named module identities match: "
            + yes_no(report.get("module_names_match"))
        ]
        shown, omitted = rows(report, "queries")
        for row in shown:
            lines.append(
                f"Access query slot {display(row.get('query_slot'))}: exports "
                + state(row.get("before_export_declaration"), JPMS_STATES)
                + " -> "
                + state(row.get("candidate_export_declaration"), JPMS_STATES)
                + "; opens "
                + state(row.get("before_open_declaration"), JPMS_STATES)
                + " -> "
                + state(row.get("candidate_open_declaration"), JPMS_STATES)
            )
        if omitted:
            lines.append(
                f"Additional access queries not displayed: {display(omitted)}."
            )
        return lines
    if mode == "pkg-config":
        return label_pairs(
            report,
            ("Normal link flag tokens", "normal_flag_counts"),
            ("Static link flag tokens", "static_flag_counts"),
            ("Public requirement clauses", "public_requirement_counts"),
            ("Private requirement clauses", "private_requirement_counts"),
        )
    if mode == "link-map":
        return label_pairs(
            report,
            ("Archive inclusion records", "archive_inclusion_record_counts"),
            ("As-needed inclusion records", "as_needed_inclusion_record_counts"),
            ("Discarded input-section records", "discarded_section_record_counts"),
            ("Recorded discarded input bytes", "recorded_discarded_section_bytes"),
        )
    return []


def render(report: dict[str, Any]) -> str:
    mode = report.get("mode")
    if not isinstance(mode, str) or mode not in TITLES:
        return (
            "Unsupported native supply text projection. No pass or completeness claim."
        )
    lines = [
        TITLES[mode],
        "Observations from selected saved evidence only.",
        *summary(mode, report),
    ]
    if "scope_attested_by_caller" in report:
        lines.append(
            "Comparable scope attested by caller: "
            + yes_no(report.get("scope_attested_by_caller"))
        )
    counts = report.get("counts")
    lines.append("Review observations:")
    displayed = 0
    if isinstance(counts, dict):
        for code, label in sorted(REASONS.items()):
            count = number(counts.get(code))
            if count:
                lines.append(f"  {display(count)} - {label}")
                displayed += 1
        unrecognized = len(counts) - sum(code in counts for code in REASONS)
        invalid_known = sum(
            code in counts and number(counts[code]) is None for code in REASONS
        )
        if invalid_known:
            lines.append(
                "  Some supported observation counts are not established: "
                + display(invalid_known)
                + "."
            )
        if unrecognized > 0:
            lines.append(
                "  Unsupported observation categories omitted: "
                + display(unrecognized)
                + "."
            )
        elif not displayed and not invalid_known:
            lines.append("  None reported within the selected supported evidence.")
    else:
        lines.append("  Observation counts not established.")
    lines.append(
        "Inconclusive observation records: " + field(report, "inconclusive_records")
    )
    raw_findings = report.get("findings")
    valid = 0
    if isinstance(raw_findings, list) and raw_findings:
        lines.extend(["Anonymous evidence references:", SLOT_HELP[mode]])
        for row in raw_findings[:DETAIL_LIMIT]:
            if not isinstance(row, dict):
                continue
            detail_code = row.get("code")
            slots = row.get("slots")
            detail_label = (
                REASONS.get(detail_code) if isinstance(detail_code, str) else None
            )
            if (
                detail_label is None
                or not isinstance(slots, list)
                or len(slots) > 5
                or any(number(slot) is None for slot in slots)
            ):
                continue
            labels = (
                SLOT_LABELS.get(detail_code) if isinstance(detail_code, str) else None
            )
            if labels is not None and len(labels) == len(slots):
                reference = ", ".join(
                    role + " " + display(slot) for role, slot in zip(labels, slots)
                )
            else:
                reference = "Slot " + ", ".join(display(slot) for slot in slots)
            lines.append(
                "  "
                + reference
                + (": not established - " if row.get("uncertain") is True else ": ")
                + detail_label
            )
            valid += 1
        undisplayed = len(raw_findings) - valid
        omitted = number(report.get("omitted_details"))
        if undisplayed or omitted:
            lines.append(
                "  Additional recorded details not displayed: "
                + display(undisplayed + (omitted or 0))
                + ". Use --json for full bounded evidence."
            )
    lines.append(LIMITS[mode])
    lines.append(
        "No findings is not a pass; selected scope and trust are not independently established."
    )
    return "\n".join(lines)
