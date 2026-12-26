# Synthetic Python source-module graph demo

These graphs were generated with Python's native `ast.parse` from a small, explicitly enumerated synthetic source fixture in `test_coverwhy_architecture_changes.py`. The test helper visits only listed fixture files and reads lexical `Import` / `ImportFrom` nodes. It does **not** import, execute or scan a real project, resolve dynamic imports, or provide a production-language graph exporter. One fixture contains a top-level exception that would fail if run. Both graphs declare the same synthetic internal scope; an `os` import is explicitly recorded outside that scope. The policy is a synthetic developer-authored rule set.

From the trusted CoverWhy source checkout:

```sh
python -B -m coverwhy_architecture_changes compare examples/source-architecture/base.synthetic.json examples/source-architecture/head.synthetic.json --policy examples/source-architecture/policy.synthetic.json --json
python -B -m coverwhy_architecture_changes reach examples/source-architecture/head.synthetic.json pkg.data --local-view --json
```

Expected exact recorded observations:

- Modules: 4 → 4, one only in the baseline and one only in the candidate.
- Directed edges: 3 → 5, three newly observed relationships, one no longer observed, two shared.
- One candidate cyclic component of three modules, absent as a cyclic component in the baseline.
- Three newly observed unexempted findings across **two unique edges**; one exact layer-direction exemption, which does not exempt a separate boundary rule on the same edge.
- Starting from `pkg.data`, dependencies include one direct and one transitive-only observed module. Reverse dependents include two direct and one transitive-only observed module.

These are observations about the supplied static graph and rules, not proof of runtime circular-import failures, safe changes, or deleted code. The example intentionally distinguishes module counts, edge records, rule findings and unique affected edges. `--local-view` reveals private logical IDs only when explicitly selected; no raw source or source paths are shown. No policy result is a default failure gate.
