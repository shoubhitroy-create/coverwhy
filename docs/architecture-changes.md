# Source-module architecture regressions (source preview)

When a refactor changes how internal modules depend on each other, a simple size or test-delta report may not identify the architecture change. This offline source preview compares explicitly saved **source-module** graphs (not package-lock, SBOM, or dependency registry graphs), detects observed cyclic components and layer-policy findings, and helps review changed shared modules and possible dependency impact. It does not read or scan source trees, run imports, execute code, infer dynamic relationships, or query package registries.

## 1. Provide a saved graph from your trusted producer

Use a graph exporter or an explicitly prepared graph, and save the same logical module identity convention and source scope before/after. There is no generic language exporter in this module. The [included example](../examples/source-architecture/README.md) uses native `ast.parse` only on controlled synthetic files in the regression test, not a project scanner. It deliberately does not resolve arbitrary Python imports. For a real producer, clearly record unexpected/dynamic/unresolved relationships rather than silently dropping them.

Each graph JSON follows this exact schema:

```json
{
  "schema": "coverwhy-source-graph-v1",
  "scope": {"id": "application-modules", "complete": true},
  "modules": [
    {"id": "app.web", "layer": "presentation"},
    {"id": "app.domain", "layer": "domain"},
    {"id": "app.store", "layer": "storage"},
    {"id": "app.misc", "layer": null}
  ],
  "edges": [
    {"importer": "app.web", "dependency": "app.domain"},
    {"importer": "app.domain", "dependency": "app.store"}
  ],
  "unknown": [
    {"module": "app.misc", "kind": "dynamic", "count": 1},
    {"module": "app.web", "kind": "outside-scope", "count": 3}
  ]
}
```

Each directed edge is **importer → dependency**. Endpoints must be declared modules. A module ID is a portable logical identifier, not a path: at most 16 dot-separated segments, each starting with an ASCII letter or underscore, following characters may include ASCII letters, digits, `_`, `-`; at most 192 characters total. Layers, scope IDs and rule/reason aliases are short portable identifiers (at most 64 characters). Known credential-like labels, free text, traversal paths, slash/backslash path names, wildcards and URLs are rejected rather than printed. Use private logical aliases if actual module names are sensitive or do not fit this subset. Identity is exact and case-sensitive; case-fold collisions are reported, never silently merged. Two edges with the same ordered endpoints or duplicate module IDs are invalid. A self-edge is permitted and is an observed one-node cycle. Unknown layers use `null`.

`scope.complete` is only the producer/user assertion that the internal selected graph is complete. `unknown` explicitly records positive counts per unique module/kind: `dynamic` for unresolved dynamic imports, `unresolved` for unresolved relationships, `outside-scope` for declared noninternal relationships not included in the graph. These are recorded counts, not inferred nodes. Dynamic and unresolved references limit absence claims, even when `scope.complete` is true. Outside-scope references are disclosed separately. Empty graphs are partial. Use the same scope ID and equivalent producer convention for both snapshots; the comparison cannot prove these claims.

## 2. Inspect or compare graph drift

```sh
python -B -m coverwhy_architecture_changes inspect SOURCE_GRAPH.json
python -B -m coverwhy_architecture_changes compare BASE_GRAPH.json HEAD_GRAPH.json --json
```

The comparison reports exact observed node/edge additions/removals, shared module/edge counts, changed declared layer assignments and unknown relationship counts; it never labels a missing module record as deleted code. Changed graph scope or incomplete/unknown references cause `limited-scope-comparison`. Otherwise the result is still only `observed-comparison`, not verified comparable source history. The JSON has `scope.complete_comparable_graph_asserted` (a check of recorded assertions) and `scope.scope_proven: false`.

Cycle reports use deterministic **iterative strongly connected components** (SCCs), not path enumerations, recursive graph traversal or a circular-import classifier. A component is cyclic if it has multiple mutually reachable modules or a self-edge. Comparison distinguishes exact persisting component membership, changed membership overlapping older cyclic nodes, newly observed cyclic components, baseline-only component membership, and modules newly/no longer observed as cyclic. Equal membership does not imply the same individual cycle edges. Expansion/merging/splitting of components may change membership without introducing all-new cycles. Even a newly observed SCC in a graph whose scope is declared complete is not proof of runtime circular-import failure.

The shared-module view uses **fan-in** = number of observed direct importing modules, **fan-out** = number of observed direct dependency modules. A self-edge contributes to both. Exact per-common-module count changes and top observed current fan-in/out hotspots help identify review candidates. Added/removed modules are not treated as a previous/next zero when computing common-module drift. No arbitrary architecture quality score is inferred; a higher count need not be a defect.

## 3. Review explicit layer and source-boundary policy

A separate user-authored policy declares the allowed ordered layer matrix and forbidden exact-or-subtree module boundaries:

```json
{
  "schema": "coverwhy-source-boundaries-v1",
  "layers": ["presentation", "domain", "storage"],
  "allowed_directions": [
    {"importer_layer": "presentation", "dependency_layer": "domain"},
    {"importer_layer": "domain", "dependency_layer": "storage"},
    {"importer_layer": "domain", "dependency_layer": "domain"}
  ],
  "forbidden_boundaries": [
    {"id": "no-web-storage", "importer_prefix": "app.web", "dependency_prefix": "app.store"}
  ],
  "exemptions": [
    {"rule": "no-web-storage", "importer": "app.web.legacy", "dependency": "app.store.old", "reason_id": "known-migration"}
  ]
}
```

```sh
python -B -m coverwhy_architecture_changes compare BASE_GRAPH.json HEAD_GRAPH.json --policy POLICY.json --json
```

All ordered directions between two known declared policy layers **not explicitly allowed** are rule findings, including same-layer directions unless explicitly allowed. An empty layer list means the layer matrix is inactive (boundary-only rules are allowed). Edges with unknown/undeclared layers are unreviewed by that matrix, not passes. Forbidden boundary prefixes match either the exact logical module ID or a dot-delimited subtree (`app.web` matches `app.web` and `app.web.routes`, never `app.webview`). No regular expressions or path patterns. Boundaries whose source or target subtree is not present are counted as missing observed scope. Duplicate rule IDs, duplicate equivalent boundary scopes and duplicate exemptions are rejected.

An exemption names the **exact** rule identity and importer/dependency pair; `layer-direction` is the reserved ID for an explicit layer-matrix finding. A separate boundary rule on the same edge is not thereby exempted. Reason IDs are user-supplied references, not proof the waiver is justified. Exemptions that do not match an observed finding are counted unused. The comparison uses one unchanged explicit policy on both snapshots: the recorded newly observed, persistent and no longer observed **unexempted rule findings** are exact `(rule, importer, dependency)` observations. Overlapping distinct rules can yield multiple findings on one edge, so unique edges with unexempted findings are reported separately. This is not a policy-safety certificate or a build gate.

## 4. Review possible dependency impact or reachability

```sh
python -B -m coverwhy_architecture_changes reach HEAD_GRAPH.json app.store --direction both --local-view --json
```

A forward walk (`--direction dependencies`) follows observed import relationships from a selected root module. A reverse walk (`--direction dependents`) follows observed importers, i.e. a possible static blast radius of changing that module. Up to 16 explicit unique listed roots. The report excludes the root from counts, uses shortest observed path length, splits directly reachable and **transitive-only** modules (not also directly reachable), and records unknown and outside-scope references in the reached set. Unknown internal relationships elsewhere can add reverse paths; absent reachability is not proof that a change is isolated, and neither type of path establishes actual execution. Cycles terminate without recursion. A `reach` result is always `observed-paths-only`.

## Output, privacy and limits

All commands are advisory. JSON `schema: coverwhy-source-architecture-review-v1` has `kind` (`inspect`, `compare`, `reach`), `status`, `advisory_only: true`, observed counts/details, limitations and relevant review suggestions. For compare: `baseline`, `candidate`, `scope`, `modules`, `edges`, `unknown_relationship_changes`, `cycles`, `fan_changes`, optional `policy`. For inspect: `current`, `cycles`, `hotspots`, optional `policy`. For reach: `scope`, `direction`, `roots`. Statuses are `observed-graph`, `partial-scope`, `observed-comparison`, `limited-scope-comparison`, `observed-paths-only`, or `invalid-input`. Exit 0 means an advisory result, including observed cycles or boundary findings. Exit 2 is invalid/unavailable bounded input or output failure, not an architecture gate. Reject unknown schema versions in consumers.

Default output replaces logical module/layer/boundary rule IDs with deterministic report-local ordinals (e.g. `m1`, `l2`, `r1`) consistent across both graphs in a comparison. Ordinals are **not stable across separate results** when the ID set changes. `--local-view` adds reversible explicit logical identifier mappings; reason IDs and raw source text are never exposed. Exact counts summarize all retained observations; detail lists display at most 1,000 rows, with `count` and `omitted`; SCC membership lists cap at 128 displayed members with explicit exact count/omission. Hotspots intentionally show the top ten by each observed degree. A very large or overlapping policy is rejected at work/finding limits rather than silently dropping a violation. Review even aggregate private results before sharing.

Input is explicitly named bounded regular UTF-8 JSON, at most 8 MiB/file, 8,192 logical modules, 60,000 edges, 24,576 unknown-category rows (each count ≤1,000,000), 128 policy layers and boundary rules, 4,096 exact exemptions, 4,000,000 rule-edge/scope-work checks and 100,000 combined exempted/unexempted findings. Duplicate JSON object keys, oversized/noninteger numeric tokens, invalid schemas, and linked/special/private-named paths are rejected. The existing workspace safe-open boundary does not detect every hostile mount or concurrent change; use stable local files. No output files, imports, source discovery, shell/network, automatic refactors or changes are performed. The source-preview interface is separate from any publication or default packaging decision.
