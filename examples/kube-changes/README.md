# Synthetic rendered-manifest examples

These illustrative JSON Lists were hand-authored using documented Kubernetes
fields. Helm/kubectl did not render or apply them, and no cluster was contacted.

Run:

```console
python -m coverwhy_kube_changes compare examples/kube-changes/base.json examples/kube-changes/candidate.json
```

Expect three changed resource records, two explicit immutable-field review
hints, workload request increases, a mutable-tag image change, and an
explicit runAsNonRoot flag change. The secondary Service IP addition does
not itself count as an immutable primary-IP difference. No names, paths,
images, selectors or configuration contents are emitted.

See [the manifest guide](../../docs/kube-manifest-changes.md) for exact
interpretation and limits.
