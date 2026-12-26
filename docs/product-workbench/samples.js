/* Generated deterministic synthetic examples; not live project data. */
globalThis.CW_WORKBENCH_SAMPLES = {
  "compare": {
    "advisory_only": true,
    "base_line_count": 3,
    "base_uninspected_lines": 0,
    "candidate_line_count": 3,
    "candidate_uninspected_lines": 0,
    "comparison": {
      "changes": [
        {
          "base_count": 1,
          "base_line_numbers": [
            2
          ],
          "candidate_count": 0,
          "candidate_line_numbers": [],
          "category": "dependency",
          "delta": -1,
          "signature": "python.missing_module",
          "status": "only_in_base"
        },
        {
          "base_count": 1,
          "base_line_numbers": [
            3
          ],
          "candidate_count": 1,
          "candidate_line_numbers": [
            3
          ],
          "category": "exit",
          "delta": 0,
          "signature": "process.nonzero_exit",
          "status": "same_count"
        },
        {
          "base_count": 0,
          "base_line_numbers": [],
          "candidate_count": 1,
          "candidate_line_numbers": [
            2
          ],
          "category": "timeout",
          "delta": 1,
          "signature": "npm.timeout",
          "status": "only_in_candidate"
        }
      ],
      "counts": {
        "count_decreased": 0,
        "count_increased": 0,
        "only_in_base": 1,
        "only_in_candidate": 1,
        "same_count": 1
      },
      "evidence_limits": [
        "The logs do not prove the same jobs or steps ran or were captured. A signature absent from one input is not evidence that a failure was introduced or fixed.",
        "Counts are matching log lines, not numbers of failed tests. Retries, repeated output and different failures can share a signature."
      ],
      "partial": false,
      "scope_verified": false
    },
    "comparison_note": "'Only in candidate' and 'only in base' refer to these logs, not to confirmed new or fixed defects. Compare the same job, steps, options and logging level.",
    "interpretation": "This describes patterns printed in the supplied log, not the job outcome or a root cause. Unrecognized, redacted or absent lines can hide relevant evidence.",
    "mode": "compare",
    "privacy": "This report omits log text, file paths and step names. Review the counts, categories, line numbers and timings before sharing. Keep the original logs private.",
    "schema_version": 1
  },
  "config": {
    "advisory_only": true,
    "counts": {
      "alias_collision": 1,
      "allowed_values_not_declared": 1,
      "allowed_values_unknown": 1,
      "allowed_values_violates": 1,
      "canonical_present": 3,
      "default_differs": 2,
      "default_unknown": 1,
      "deprecated_present": 1,
      "literal_evidence_explicit_non_sensitive_literal": 2,
      "literal_evidence_unknown_alias_collision": 1,
      "literal_evidence_withheld_sensitive_or_unclassified": 1,
      "nonempty_not_required": 2,
      "nonempty_unknown": 1,
      "replacement_present": 1,
      "required_missing": 1,
      "type_matches": 2,
      "type_unknown": 1,
      "undeclared_template_key": 1
    },
    "kind": "template_check",
    "limits": [
      "Compares an explicit declaration, not code defaults, runtime behavior, or a live environment.",
      "Only explicitly non-sensitive literal examples are compared. Other values are not interpreted.",
      "Alias presence does not establish runtime precedence; no default gate.",
      "Names, values and paths are withheld. Slots are local to this report."
    ],
    "observed_key_slots": 6,
    "omitted": 0,
    "rows": [
      {
        "presence": "required_missing",
        "required": true,
        "slot": 1
      },
      {
        "checks": {
          "allowed_values": "violates",
          "default": "differs",
          "literal_evidence": "explicit_non_sensitive_literal",
          "nonempty": "not_required",
          "type": "matches"
        },
        "presence": "canonical_present",
        "required": false,
        "slot": 2
      },
      {
        "checks": {
          "allowed_values": "unknown",
          "default": "unknown",
          "literal_evidence": "withheld_sensitive_or_unclassified",
          "nonempty": "unknown",
          "type": "unknown"
        },
        "deprecated_present": true,
        "presence": "canonical_present",
        "replacement_declared": true,
        "replacement_present": true,
        "required": false,
        "slot": 3
      },
      {
        "checks": {
          "allowed_values": "not_declared",
          "default": "differs",
          "literal_evidence": "explicit_non_sensitive_literal",
          "nonempty": "not_required",
          "type": "matches"
        },
        "presence": "canonical_present",
        "required": true,
        "slot": 4
      },
      {
        "presence": "undeclared_template_key",
        "slot": 5
      },
      {
        "checks": {
          "literal_evidence": "unknown_alias_collision"
        },
        "presence": "alias_collision",
        "required": false,
        "slot": 6
      }
    ],
    "schema": "coverwhy-config-contract-report-v1",
    "scope_basis": "caller_selected_example",
    "selected_keys_not_observed": 0,
    "source": "dotenv_example",
    "status": "checked_declared_evidence"
  },
  "first": {
    "advisory_only": true,
    "interpretation": "This describes patterns printed in the supplied log, not the job outcome or a root cause. Unrecognized, redacted or absent lines can hide relevant evidence.",
    "line_count": 3,
    "mode": "diagnose",
    "privacy": "This report omits log text, file paths and step names. Review the counts, categories, line numbers and timings before sharing. Keep the original logs private.",
    "schema_version": 1,
    "signals": {
      "clusters": [
        {
          "category": "dependency",
          "count": 1,
          "description": "Python reported a module it could not import.",
          "line_numbers": [
            2
          ],
          "signature": "python.missing_module"
        },
        {
          "category": "exit",
          "count": 1,
          "description": "The runner reported a nonzero process exit code.",
          "line_numbers": [
            3
          ],
          "signature": "process.nonzero_exit"
        }
      ],
      "limited": false,
      "matched_lines": 2,
      "uninspected_lines": 0,
      "unmatched_lines": 1
    },
    "timing": {
      "basis": "Single ordered job only. Group durations are elapsed wall time between log markers, not active work or guaranteed workflow-step durations. Groups may overlap; do not sum them. Producer totals are printed durations. Only recognized evidence is ranked.",
      "counts": {
        "group_intervals": 0,
        "producer_totals": 0,
        "unclosed_groups": 0
      },
      "issues": {
        "no_recognized_duration_evidence": {
          "count": 1,
          "example_lines": []
        }
      },
      "observations": [],
      "omitted_observations": 0,
      "status": "unavailable"
    }
  },
  "second": {
    "advisory_only": true,
    "interpretation": "This describes patterns printed in the supplied log, not the job outcome or a root cause. Unrecognized, redacted or absent lines can hide relevant evidence.",
    "line_count": 3,
    "mode": "diagnose",
    "privacy": "This report omits log text, file paths and step names. Review the counts, categories, line numbers and timings before sharing. Keep the original logs private.",
    "schema_version": 1,
    "signals": {
      "clusters": [
        {
          "category": "timeout",
          "count": 1,
          "description": "npm reported a connection timeout code.",
          "line_numbers": [
            2
          ],
          "signature": "npm.timeout"
        },
        {
          "category": "exit",
          "count": 1,
          "description": "The runner reported a nonzero process exit code.",
          "line_numbers": [
            3
          ],
          "signature": "process.nonzero_exit"
        }
      ],
      "limited": false,
      "matched_lines": 2,
      "uninspected_lines": 0,
      "unmatched_lines": 1
    },
    "timing": {
      "basis": "Single ordered job only. Group durations are elapsed wall time between log markers, not active work or guaranteed workflow-step durations. Groups may overlap; do not sum them. Producer totals are printed durations. Only recognized evidence is ranked.",
      "counts": {
        "group_intervals": 0,
        "producer_totals": 0,
        "unclosed_groups": 0
      },
      "issues": {
        "no_recognized_duration_evidence": {
          "count": 1,
          "example_lines": []
        }
      },
      "observations": [],
      "omitted_observations": 0,
      "status": "unavailable"
    }
  }
};
