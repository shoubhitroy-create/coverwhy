# What changed in this rendered Kubernetes release?

Compare two deliberately saved, already rendered Kubernetes JSON manifests
before reviewing a release. The diagnostic recognizes particular workload
changes, immutable-field candidates and image-reference safety cues. It does
not render charts, validate all Kubernetes schemas, call a cluster, run
kubectl or Helm, approve a deployment, calculate security vulnerabilities or
predict an outage.

```console
python -m coverwhy_kube_changes compare examples/kube-changes/base.json examples/kube-changes/candidate.json
python -m coverwhy_kube_changes compare examples/kube-changes/base.json examples/kube-changes/candidate.json --json
```

The included hand-authored examples show a Deployment selector and immutable
ConfigMap payload representation change, increased declared workload
resources, a tag-only image change and a changed explicit non-root flag.
Their Service adds a secondary IP without changing its primary IP. These
are synthetic JSON examples, not live resources or evidence that a cluster
would accept or reject them.

## Input and matching

Supply two already rendered JSON objects, arrays of resource objects, or a
generic `apiVersion: v1`, `kind: List` JSON wrapper. Render charts/export from
your existing trusted workflow first. YAML, templating, multi-document JSON,
typed/nested Lists, pagination markers, unnamed/generated-name resources and
implicit file discovery are unsupported. No extra files are read. JSON must
be a local regular UTF-8 file (optional BOM); final symlinks/devices and
remote URLs are rejected. An explicitly selected file may reside on an
OS-mounted filesystem.

Use matching release, chart, values, namespace and environment scopes.
Records are keyed by exact apiVersion/kind/namespace/name and duplicate
identities are rejected rather than merged. Rendered order of top-level
resources does not matter. A known cluster-scoped type must not specify a
namespace. Missing namespaces for known namespaced resources remain unknown,
not implicitly `default`; unknown custom-resource scopes are not guessed.
Possible same-group apiVersion or unresolved namespace transitions are
reported separately from ordinary additions/removals rather than matched
across versions/scopes. If one snapshot contains the same API version, kind
and name with an omitted namespace and an explicit namespace, possible
overlapping identities are marked inconclusive, even when an exact key is
also present in the other snapshot. This suppresses ordinary addition/removal
counts for those ambiguous unmatched records without assuming any default
namespace. Exact rendered matches and unrelated records are still observations;
this is not server-side identity or schema validation.

The tool compares exact rendered object structure: object-key order is
ignored, lists remain order-sensitive, explicit/omitted defaults may differ,
and type differences count. Even status or unmodeled metadata differences
can appear as a changed rendered record. A record can change outside the
selected diagnostics; this is surfaced as an untargeted difference. No
server-side canonicalization or live state/release-ownership verification
is performed.

Per snapshot: 8 MiB text, maximum nesting depth 64, 300,000 JSON value nodes
(with preallocation guard), 10,000 resources, 20,000 containers, 512
containers per workload and bounded quantity fields. Malformed/oversized
inputs are inconclusive errors, not silently truncated. Whole raw manifests
reside privately in memory while comparing, never in report output.

## Review immutable-field candidates

For built-in `apps/v1` Deployment/DaemonSet selector and StatefulSet
selector, serviceName, volumeClaimTemplates, podManagementPolicy, an observed
difference merits review against the live object and cluster version.
Presence/omission differences are marked uncertain since defaulting,
apply ownership, webhook mutation or representation-only differences can
change what is actually sent. These checks do not assert server rejection
or replacement. Similar names on custom resources are not checked using
these built-in rules.

For core v1 Services, the explicitly recorded primary cluster IP and primary
IP family are compared. Secondary dual-stack addition/removal is not itself
called immutable. Transitions to/from ExternalName have documented
exceptions and are labeled separately; absent Service type/defaulting is
uncertain. Only explicit observed candidate differences are counted in the
explicit immutable hint total.

For v1 Secret/ConfigMap, a recorded immutable flag and changed payload
representation or attempts to unset the recorded immutable state are
review hints. No Secret/ConfigMap values, keys, encoded data, hashes,
names, sizes or plaintext are printed. The report only exposes existence/
change booleans and immutable flags, not proof of actual content rotation
(e.g. `stringData` merging or equivalent encoded representations).

References: [Deployment selector](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/),
[upstream workload update validation](https://github.com/kubernetes/kubernetes/blob/master/pkg/apis/apps/validation/validation.go),
[Service API](https://kubernetes.io/docs/reference/kubernetes-api/core/service-v1/),
[dual stack](https://kubernetes.io/docs/concepts/services-networking/dual-stack/),
[ConfigMap immutability](https://kubernetes.io/docs/concepts/configuration/configmap/)
and [Secret immutability](https://kubernetes.io/docs/concepts/configuration/secret/).

## Workload requests, limits, images and security flags

Supports explicit Pod specs in core v1 Pod/ReplicationController, apps/v1
Deployment/StatefulSet/DaemonSet/ReplicaSet, and batch/v1 Job/CronJob.
Containers are paired by role and name in the same matched rendered resource;
normal/init/ephemeral roles remain distinct. Duplicate names are rejected.
Container record numbers refer to the one-based position **within that
role's array**, not global string names. A changed role/identity is
added/removed, not assumed same container.

CPU, memory and ephemeral-storage requests/limits use a bounded exact
rational quantity subset (decimal, binary and bounded scientific suffixes).
It distinguishes numerical increase/decrease, equal quantities with different
spellings, added/removed declarations and uncomparable representations.
Kubernetes can round/canonicalize quantities or default them, so this is not
effective allocation or API validation. Other resource keys are withheld;
only the count of changed unmodeled entries is returned. Pod-level resource
declarations are reported separately, not summed with container requests.
Missing requests/limits are not treated as zero.

Image references are compared privately, distinguishing recognized SHA-256
digest pin changes, same recorded digest with a different reference,
pin addition/removal and tag-only changes. Tag-only (including explicit and
implicit latest) and unrecognized/missing references are separately visible
even on unchanged workloads. Digest syntax is not repository validity, a
signature, provenance verification, image availability or safety. No
registry lookup or image pull is performed.

For privileged, runAsNonRoot, readOnlyRootFilesystem and
allowPrivilegeEscalation, compare only explicit flags. runAsNonRoot inherits
an explicit Pod flag when not overridden by the container. Missing
declarations are null/unknown, not false or a vulnerability finding.
Actual privileges depend on runtime, image, cluster policy and other
configuration outside this diagnostic.

References: [resource management](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/),
[image tags/digests](https://kubernetes.io/docs/concepts/containers/images/),
[Pod API](https://kubernetes.io/docs/reference/kubernetes-api/core/pod-v1/)
and [security contexts](https://kubernetes.io/docs/tasks/configure-pod-container/security-context/).

## Privacy, outputs and advisory status

Output contains only counts, fixed categories, selected explicit booleans,
numeric record references, and numeric direction/status enums. No manifest
paths, object/namespace names, arbitrary kind/API group strings, container
names, raw image references/digests, selectors, annotation values, Secret or
ConfigMap data are copied. Even these counts can be sensitive; review the
report locally before sharing. A record ordinal is the one-based object
position in the explicit supplied object/array/List, not a line number or
actual Kubernetes identity. JSON includes all bounded data; text limits the
number of displayed changed resources and container details.

The command exits 0 on a completed advisory comparison, regardless of any
observed warnings. It exits 2 on invalid/unsupported input (JSON error status
`inconclusive`). No result authorizes deployment. It is not a default gate.

Programmatic entrypoints: `read_snapshot(path)`, `compare_snapshots(base,
candidate)`, and `main(argv=None)`. Snapshot objects retain private raw
metadata internally; never serialize them. Only the comparison dictionary
is intended as output.

No native Helm or kubectl executable was present during development. The
fixtures are explicitly synthetic, based on official documented JSON fields;
live admission and native render interoperability were not verified.
