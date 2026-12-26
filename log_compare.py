"""Compare two classifier summaries, not the status or cause of CI failures.

Only pass summaries from log_classify.classify: the category and signature are
classifier-defined labels, not arbitrary fields copied from a log. No excerpts,
line numbers, paths or runner-provided names are copied into the comparison.
"""

import re
from typing import Any, Dict, Tuple


# Allow only bounded printable labels from the classifier. The classifier, not
# this syntax check, is responsible for using static labels for these two fields.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", re.ASCII)
_CATEGORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.()-]{0,95}", re.ASCII)
_STATUSES = ("only_in_candidate", "only_in_base", "count_increased", "count_decreased", "same_count")
_SCOPE = ("The logs do not prove the same jobs or steps ran or were captured. "
          "A signature absent from one input is not evidence that a failure was introduced or fixed.")
_COUNTS = ("Counts are matching log lines, not numbers of failed tests. "
           "Retries, repeated output and different failures can share a signature.")


def _index(summary: Dict[str, Any]) -> Tuple[Dict[Tuple[str, str], int], bool]:
    if not isinstance(summary, dict) or not isinstance(summary.get("clusters"), list):
        raise ValueError("Expected a classifier summary with a clusters list.")
    index = {}
    for row in summary["clusters"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid classifier cluster.")
        category, signature, count = row.get("category"), row.get("signature"), row.get("count")
        if not isinstance(category, str) or not _CATEGORY.fullmatch(category):
            raise ValueError("Invalid classifier category.")
        if not isinstance(signature, str) or not _ID.fullmatch(signature):
            raise ValueError("Invalid classifier signature.")
        if type(count) is not int or count < 1:
            raise ValueError("Expected a positive count for an observed signature.")
        key = (category, signature)
        if key in index:
            # Without line-level provenance two copies may represent the same
            # events. Silently adding them (or last-write-wins) distorts counts.
            raise ValueError("Duplicate classifier cluster.")
        index[key] = count

    if "matched_lines" in summary:
        matched = summary["matched_lines"]
        if type(matched) is not int or matched != sum(index.values()):
            raise ValueError("Classifier counts disagree with matched lines.")
    partial = False
    for flag in ("limited", "truncated", "incomplete"):
        if flag in summary:
            if type(summary[flag]) is not bool:
                raise ValueError("Invalid classifier completeness flag.")
            partial |= summary[flag]
    unseen = summary.get("uninspected_lines", 0)
    if type(unseen) is not int or unseen < 0:
        raise ValueError("Invalid uninspected line count.")
    return index, partial or unseen > 0


def compare(base: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    """Return sorted observational changes, including signatures with equal counts.

    `partial` flags *known* incomplete processing, not whether the original
    CI job is complete. The meaning of an absent signature is always limited
    to the portions supplied and inspected. An empty input is not a passing job.
    """
    before, base_partial = _index(base)
    after, candidate_partial = _index(candidate)
    partial = base_partial or candidate_partial
    counts = dict.fromkeys(_STATUSES, 0)
    changes = []
    for category, signature in sorted(before.keys() | after.keys()):
        key = category, signature
        old, new = before.get(key, 0), after.get(key, 0)
        if not old:
            status = "only_in_candidate"
        elif not new:
            status = "only_in_base"
        elif new > old:
            status = "count_increased"
        elif new < old:
            status = "count_decreased"
        else:
            status = "same_count"
        counts[status] += 1
        changes.append(dict(category=category, signature=signature, base_count=old,
                            candidate_count=new, delta=new - old, status=status))

    limits = [_SCOPE, _COUNTS]
    if partial:
        which = ("Both inputs were" if base_partial and candidate_partial else
                 "The baseline was" if base_partial else "The candidate was")
        limits.insert(0, which + " flagged as incomplete or only partly inspected. "
                      "Zero means not observed in the inspected portion.")
    return dict(changes=changes, counts=counts, scope_verified=False,
                partial=partial, evidence_limits=limits)
