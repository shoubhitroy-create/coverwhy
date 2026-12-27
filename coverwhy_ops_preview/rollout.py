"""Saved rollout and service deployment evidence, not a controller."""
from ._core import (boolean, choice, digest, distinct, index, integer, interval,
                    nullable, overlap, pair_map, require, rows, shape, token)


def convergence(d, r):
    shape(d, "desired_generation", "observed_generation", "desired_replicas", "observed_replicas", "ready_replicas")
    goal = integer(d["desired_generation"])
    want = integer(d["desired_replicas"])
    got = nullable(d["observed_generation"], integer)
    actual = nullable(d["observed_replicas"], integer)
    ready = nullable(d["ready_replicas"], integer)
    require(ready is None or actual is None or ready <= actual, "Ready replicas cannot exceed observed replicas.")
    if got is None or actual is None or ready is None:
        r.unknown("rollout-observation-missing")
    if got is not None and got != goal:
        r.review("observed-generation-differs")
    if actual is not None and actual != want:
        r.review("replica-target-not-converged", target=want, observed=actual)
    if ready is not None and ready < want:
        r.review("ready-replicas-below-target", target=want, observed=ready)


def promotion(d, r):
    shape(d, "artifact_digest", "required_targets", "receipts")
    expected = digest(d["artifact_digest"])
    targets = distinct(d["required_targets"])
    require(targets, "At least one required target.")
    receipts = index(rows(d["receipts"], "id", "digest", "state"))
    r.metrics["required_targets"] = len(targets)
    for key, (pos, row) in receipts.items():
        state = choice(row["state"], "observed", "pending", "failed")
        got = nullable(row["digest"], digest)
        if key not in targets:
            r.unknown("unexpected-target-receipt", pos)
        elif state == "failed":
            r.review("promotion-reported-failed", pos)
        elif state != "observed" or got is None:
            r.unknown("promotion-content-unverified", pos)
        elif got != expected:
            r.review("promotion-content-mismatch", pos)
    if targets - receipts.keys():
        r.unknown("required-target-receipts-missing", count=len(targets - receipts.keys()))


def disruption(d, r):
    shape(d, "observed_ready", "planned_removals", "required_ready", "max_unavailable", "already_unavailable")
    healthy, removal, floor, budget, unavailable = (integer(d[k], high=1000000) for k in
        ("observed_ready", "planned_removals", "required_ready", "max_unavailable", "already_unavailable"))
    require(removal <= healthy, "Cannot remove more ready replicas than observed.")
    remaining = healthy - removal
    r.metrics.update({"remaining_ready_if_removed": remaining, "unavailable_if_removed": unavailable + removal})
    if remaining < floor:
        r.review("ready-floor-exceeded", required=floor, remaining=remaining)
    if unavailable + removal > budget:
        r.review("disruption-budget-exceeded", max_unavailable=budget, projected=unavailable + removal)


def traffic(d, r):
    shape(d, "planned", "observed", "tolerance_basis_points")
    p = index(rows(d["planned"], "id", "weight_bp"))
    a = index(rows(d["observed"], "id", "weight_bp"))
    tol = integer(d["tolerance_basis_points"], high=10000)
    for group in (p, a):
        for _, row in group.values():
            integer(row["weight_bp"], high=10000)
    require(sum(row["weight_bp"] for _, row in p.values()) == 10000, "Planned weights must sum to 10000 basis points.")
    if sum(row["weight_bp"] for _, row in a.values()) != 10000:
        r.unknown("observed-weights-do-not-sum-to-full-traffic")
    for key, (pos, row) in p.items():
        if key not in a:
            r.unknown("planned-target-not-observed", pos)
        else:
            diff = abs(row["weight_bp"] - a[key][1]["weight_bp"])
            if diff > tol:
                r.review("traffic-split-outside-tolerance", pos, planned=row["weight_bp"], observed=a[key][1]["weight_bp"])
    for key, (pos, _) in a.items():
        if key not in p:
            r.review("unexpected-traffic-target", pos)


def rollback(d, r):
    shape(d, "target_digest", "artifact_available", "target_schema", "current_schema", "compatible_pairs", "rollback_receipt", "rollback_outcome")
    target = digest(d["target_digest"])
    schema, current = token(d["target_schema"]), token(d["current_schema"])
    available = nullable(d["artifact_available"], boolean)
    pairs = pair_map(rows(d["compatible_pairs"], "from", "to"), "from", "to")
    recorded = nullable(d["rollback_receipt"], digest)
    outcome = choice(d["rollback_outcome"], "pass", "fail", "unknown")
    if available is False:
        r.review("rollback-artifact-unavailable")
    elif available is None:
        r.unknown("rollback-artifact-availability-unverified")
    if schema != current and (current, schema) not in pairs:
        r.unknown("rollback-schema-transition-not-attested")
    if recorded is None:
        r.unknown("rollback-exercise-not-attested")
    elif recorded != target:
        r.review("rollback-receipt-artifact-mismatch")
    elif outcome == "fail":
        r.review("rollback-exercise-failed")
    elif outcome != "pass":
        r.unknown("rollback-exercise-outcome-unverified")


def endpoint(d, r):
    shape(d, "routes", "listeners")
    routes = rows(d["routes"], "target", "port", "protocol")
    require(routes, "At least one route must be declared.")
    listeners = pair_map(rows(d["listeners"], "target", "slot", "port", "protocol"), "target", "slot")
    observed = {}
    for _, listener in listeners.values():
        target = token(listener["target"])
        observed.setdefault(target, set()).add((integer(listener["port"], 1, 65535),
                                                choice(listener["protocol"], "tcp", "udp")))
    for pos, row in enumerate(routes, 1):
        target = token(row["target"])
        wanted = (integer(row["port"], 1, 65535), choice(row["protocol"], "tcp", "udp"))
        if target not in observed:
            r.unknown("route-target-listener-not-observed", pos)
        elif wanted not in observed[target]:
            r.review("route-listener-port-or-protocol-mismatch", pos)


def references(d, r):
    shape(d, "required", "observed")
    req = index(rows(d["required"], "id", "version"))
    require(req, "At least one required reference must be declared.")
    obs = index(rows(d["observed"], "id", "version", "available"))
    for _, row in req.values():
        token(row["version"])
    for _, row in obs.values():
        nullable(row["version"], token)
        nullable(row["available"], boolean)
    for key, (pos, row) in req.items():
        item = obs.get(key)
        if item is None or item[1]["available"] is None:
            r.unknown("reference-availability-unverified", pos)
        elif item[1]["available"] is False:
            r.review("required-reference-unavailable", pos)
        elif item[1]["version"] is None:
            r.unknown("reference-version-unverified", pos)
        elif item[1]["version"] != row["version"]:
            r.review("deployed-reference-version-mismatch", pos)


def prerequisites(d, r):
    shape(d, "stages")
    stages = index(rows(d["stages"], "id", "requires", "state"))
    require(stages, "At least one deployment stage must be declared.")
    graph = {}
    for key, (_, row) in stages.items():
        graph[key] = distinct(row["requires"])
        choice(row["state"], "not-started", "running", "failed", "succeeded", "unknown")
    # Bounded Kahn topological elimination. Cyclic members (and their dependent
    # unresolved stages) are kept uncertain rather than labeled executable.
    unresolved = set(stages)
    while True:
        ready = {name for name in unresolved if not graph[name].intersection(unresolved)}
        if not ready:
            break
        unresolved -= ready
    for key, (pos, row) in stages.items():
        if key in unresolved:
            r.unknown("cyclic-or-cycle-dependent-prerequisites", pos)
        for dep in graph[key]:
            if dep not in stages:
                r.unknown("prerequisite-stage-not-observed", pos)
            elif stages[dep][1]["state"] in ("failed", "not-started") and row["state"] in ("running", "succeeded"):
                r.review("progressing-stage-current-prerequisite-not-succeeded", pos)
            elif stages[dep][1]["state"] != "succeeded":
                r.unknown("prerequisite-not-confirmed", pos)


def probes(d, r):
    shape(d, "artifact_digest", "required_checks", "receipts")
    want = digest(d["artifact_digest"])
    checks = distinct(d["required_checks"])
    require(checks, "At least one smoke check must be declared.")
    obs = index(rows(d["receipts"], "id", "artifact_digest", "outcome"))
    for key, (pos, row) in obs.items():
        got = nullable(row["artifact_digest"], digest)
        state = choice(row["outcome"], "pass", "fail", "not-run", "unknown")
        if key not in checks:
            continue
        if got != want or state in ("not-run", "unknown"):
            r.unknown("probe-not-current-or-not-executed", pos)
        elif state == "fail":
            r.review("current-probe-failed", pos)
    if checks - obs.keys():
        r.unknown("required-probes-missing", count=len(checks - obs.keys()))


def change_window(d, r):
    shape(d, "start", "end", "target", "approved_windows", "freezes")
    plan = interval(d["start"], d["end"])
    target = token(d["target"])
    approved = rows(d["approved_windows"], "target", "start", "end")
    freezes = rows(d["freezes"], "target", "start", "end")
    allowed = []
    for row in approved:
        span = interval(row["start"], row["end"])
        if token(row["target"]) == target:
            allowed.append(span)
    if not any(a <= plan[0] < plan[1] <= b for a,b in allowed):
        r.review("planned-change-not-contained-in-approved-window")
    for pos, row in enumerate(freezes, 1):
        span = interval(row["start"], row["end"])
        if token(row["target"]) == target and overlap(plan, span):
            r.review("planned-change-overlaps-declared-freeze", pos)


WORKFLOWS = {
    "rollout-convergence": ("Does the recorded rollout match its generation and ready replica target?", convergence),
    "promotion-content": ("Did every required promotion target report the same intended artifact?", promotion),
    "disruption-budget": ("Would the explicitly planned removals breach the stated ready floor or unavailable budget?", disruption),
    "traffic-split": ("Do measured traffic weights match the declared split within tolerance?", traffic),
    "rollback-evidence": ("Is the exact rollback artifact available and its schema transition/exercise evidenced?", rollback),
    "route-listeners": ("Do recorded route targets expose the declared port and transport?", endpoint),
    "deployed-references": ("Are required deployed reference versions present and available without exposing values?", references),
    "deployment-prerequisites": ("Do currently progressing or completed stages have recorded succeeded prerequisites?", prerequisites),
    "artifact-smoke-probes": ("Are required smoke-check receipts tied to the intended artifact?", probes),
    "change-windows": ("Does the planned change fit an approved window without a freeze conflict?", change_window),
}
