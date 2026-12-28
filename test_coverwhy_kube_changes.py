"""Synthetic rendered-manifest fixtures; never use a cluster."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_kube_changes as kube


def resource(kind="ConfigMap", api="v1", name="sample", namespace="fixture", **fields):
    meta = {"name": name}
    if namespace is not None:
        meta["namespace"] = namespace
    return {"apiVersion": api, "kind": kind, "metadata": meta, **fields}


def workload(kind="Deployment", namespace="fixture", *, container=None, pod=None, api="apps/v1", **spec_fields):
    container = {"name": "main", "image": "example.test/app:1.0", **(container or {})}
    return resource(kind, api, namespace=namespace,
                    spec={"selector": {"matchLabels": {"app": "fixture"}},
                          "template": {"spec": {"containers": [container], **(pod or {})}}, **spec_fields})


def service(spec):
    return resource("Service", spec=spec)


def report(before, after):
    return kube.compare_snapshots(kube.parse_snapshot(json.dumps(before)), kube.parse_snapshot(json.dumps(after)))


def row(before, after):
    return report(before, after)["changes"][0]


class KubeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name, "base.json")
        self.head = Path(tmp.name, "head.json")

    def run_cli(self, before, after, *options):
        self.base.write_text(json.dumps(before), encoding="utf-8")
        self.head.write_text(json.dumps(after), encoding="utf-8")
        return subprocess.run([sys.executable, "-m", "coverwhy_kube_changes", "compare",
                               str(self.base), str(self.head), *options], capture_output=True, check=False)

    def test_resource_identity_and_list_variants(self):
        old = [resource(name="a"), resource(name="b"), resource(name="same")]
        new = {"apiVersion": "v1", "kind": "List", "items": [
            resource(name="b", data={"k": "changed"}), resource(name="c"), resource(name="same")]}
        result = report(old, new)
        self.assertEqual({k: result["counts"][k] for k in ("added", "removed", "changed", "unchanged")},
                         {"added": 1, "removed": 1, "changed": 1, "unchanged": 1})
        self.assertEqual([r["status"] for r in result["changes"]], ["removed", "changed", "added"])
        self.assertEqual(report(resource(), [resource()])["counts"]["unchanged"], 1)

    def test_reordering_list_objects_not_changes(self):
        a, b = resource(name="a"), resource(name="b")
        self.assertEqual(report([a, b], [b, a])["counts"]["unchanged"], 2)

    def test_duplicate_identities_and_json_keys_rejected(self):
        with self.assertRaisesRegex(kube.ManifestInputError, "duplicate rendered"):
            report([resource(), resource()], [])
        with self.assertRaisesRegex(kube.ManifestInputError, "duplicate JSON"):
            kube.parse_snapshot('{"apiVersion":"v1","apiVersion":"v1"}')

    def test_unknown_namespace_not_default(self):
        a, b = resource(namespace=None), resource(namespace=None, data={"key": "new"})
        result = report(a, b)
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertEqual(result["base"]["scope_counts"], {"namespace_unresolved": 1})
        result = report(a, resource(namespace="default"))
        self.assertEqual(result["counts"]["ambiguous_base_only"], 1)
        self.assertEqual(result["counts"]["ambiguous_candidate_only"], 1)
        self.assertEqual(result["counts"]["removed"], 0)
        self.assertEqual(len(result["ambiguous_identity_groups"]), 1)

    def test_omitted_namespace_overlap_with_exact_matched_record_is_inconclusive(self):
        omitted = resource(name="same", namespace=None)
        explicit = resource(name="same", namespace="default")
        unrelated = resource(name="unrelated", namespace="default")
        result = report([omitted, explicit, unrelated], [explicit])
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["counts"]["ambiguous_base_only"], 1)
        self.assertEqual(result["counts"]["unchanged"], 1)
        self.assertEqual(result["counts"]["removed"], 1)  # unrelated exact record
        self.assertEqual(result["ambiguous_identity_groups"], [
            {"kind": "possible_namespace_alias_in_snapshot", "base_records": [1, 2], "candidate_records": [1]}])
        got = self.run_cli([omitted, explicit], [explicit], "--json")
        self.assertEqual(got.returncode, 0)
        decoded = json.loads(got.stdout)
        self.assertEqual(decoded["status"], "inconclusive")
        self.assertEqual(decoded["counts"]["removed"], 0)
        self.assertEqual(decoded["counts"]["ambiguous_base_only"], 1)
        self.assertNotIn('"default"', got.stdout.decode())

    def test_candidate_only_namespace_overlap_not_two_confirmed_additions(self):
        values = [resource(name="same", namespace=None), resource(name="same", namespace="fixture")]
        result = report([], values)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["counts"]["added"], 0)
        self.assertEqual(result["counts"]["ambiguous_candidate_only"], 2)
        self.assertEqual(result["ambiguous_identity_groups"][0]["base_records"], [])
        # Distinct explicit namespace records are not assumed overlapping.
        result = report([], [resource(name="same", namespace="one"), resource(name="same", namespace="two")])
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["counts"]["added"], 2)

    def test_explicit_namespace_changes_distinct_identity(self):
        result = report(resource(namespace="one"), resource(namespace="two"))
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["counts"]["removed"], 1)

    def test_api_version_transition_not_auto_matched(self):
        result = report(resource("Thing", "test.example/v1"), resource("Thing", "test.example/v2"))
        self.assertEqual(result["counts"]["ambiguous_base_only"], 1)
        self.assertEqual(result["counts"]["ambiguous_candidate_only"], 1)
        self.assertEqual(result["candidate"]["scope_counts"], {"custom_scope_unverified": 1})

    def test_builtin_cluster_scope_and_custom_unknown(self):
        result = report([], [resource("Namespace", namespace=None),
                             resource("CustomKind", "private.example/v1", namespace=None)])
        self.assertEqual(result["candidate"]["scope_counts"],
                         {"known_cluster_scope": 1, "custom_scope_and_namespace_unverified": 1})
        with self.assertRaisesRegex(kube.ManifestInputError, "cluster-scoped"):
            report([], resource("Namespace"))

    def test_partial_list_and_missing_identity_rejected(self):
        for value in ({"apiVersion": "v1", "kind": "List", "items": [resource()], "metadata": {"continue": "private"}},
                      {"apiVersion": "v1", "kind": "List", "items": [resource()], "metadata": {"remainingItemCount": 5}},
                      {"apiVersion": "v1", "kind": "List", "items": {}},
                      {"apiVersion": "v1", "kind": "PodList", "items": []},
                      {"apiVersion": "v1", "kind": "Secret", "metadata": {"generateName": "x-"}}):
            with self.subTest(value=value), self.assertRaises(kube.ManifestInputError):
                report([], value)

    def test_deployment_selector_candidate_not_raw_selectors(self):
        left = workload()
        right = workload(selector={"matchLabels": {"secret-label": "secret-value"}})
        result = report(left, right)
        self.assertEqual(result["explicit_immutable_candidate_count"], 1)
        self.assertEqual(result["changes"][0]["immutable_field_candidates"],
                         [{"field": "spec.selector", "observation": "recorded_value_changed"}])
        self.assertNotIn("secret-", json.dumps(result))

    def test_statefulset_selected_immutable_candidates(self):
        left = workload("StatefulSet", serviceName="private-a", podManagementPolicy="OrderedReady",
                        volumeClaimTemplates=[{"metadata": {"name": "secret"}, "spec": {"x": "private"}}])
        right = workload("StatefulSet", serviceName="private-b", podManagementPolicy="Parallel",
                         volumeClaimTemplates=[])
        hints = row(left, right)["immutable_field_candidates"]
        self.assertEqual({h["field"] for h in hints},
                         {"spec.serviceName", "spec.podManagementPolicy", "spec.volumeClaimTemplates"})

    def test_pod_template_update_not_immutable_selector(self):
        before = workload("StatefulSet")
        after = workload("StatefulSet", container={"image": "example.test/app:2.0"})
        self.assertEqual(report(before, after)["explicit_immutable_candidate_count"], 0)

    def test_service_primary_ip_family_and_secondary_exception(self):
        a = service({"type": "ClusterIP", "clusterIP": "10.0.0.1", "clusterIPs": ["10.0.0.1"],
                     "ipFamilies": ["IPv4"]})
        b = service({"type": "ClusterIP", "clusterIP": "10.0.0.1", "clusterIPs": ["10.0.0.1", "fd00::1"],
                     "ipFamilies": ["IPv4", "IPv6"]})
        self.assertEqual(row(a, b)["immutable_field_candidates"], [])
        c = service({"type": "ClusterIP", "clusterIP": "fd00::2", "ipFamilies": ["IPv6"]})
        result = report(a, c)
        self.assertEqual(result["explicit_immutable_candidate_count"], 2)
        self.assertNotIn("10.0.0.1", json.dumps(result))
        self.assertNotIn("fd00::2", json.dumps(result))

    def test_service_external_name_transition_and_unknown_default(self):
        a = service({"type": "ClusterIP", "clusterIP": "10.0.0.1"})
        b = service({"type": "ExternalName", "externalName": "private.example"})
        result = report(a, b)
        self.assertEqual(result["explicit_immutable_candidate_count"], 0)
        self.assertEqual(result["changes"][0]["immutable_field_candidates"][0]["observation"],
                         "external_name_transition_exception")
        c, d = service({"clusterIP": "10.0.0.1"}), service({"clusterIP": "10.0.0.2"})
        result = report(c, d)
        self.assertEqual(result["immutable_review_hint_count"], 1)
        self.assertEqual(result["changes"][0]["immutable_field_candidates"][0]["observation"],
                         "service_type_or_defaulting_uncertain")

    def test_service_conflicting_primary_rejected_even_if_unchanged(self):
        a = service({"clusterIP": "10.0.0.1", "clusterIPs": ["10.0.0.2"]})
        with self.assertRaisesRegex(kube.ManifestInputError, "disagree"):
            report(a, a)

    def test_resource_quantity_directions_and_exact_equivalence(self):
        a = workload(container={"resources": {"requests": {"cpu": "500m", "memory": "256Mi"},
                                               "limits": {"cpu": "1", "memory": "1Gi", "example.test/gpu": "1"}}})
        b = workload(container={"resources": {"requests": {"cpu": "0.5", "memory": "512Mi"},
                                               "limits": {"cpu": "750m", "memory": "1024Mi", "example.test/gpu": "2"}}})
        c = row(a, b)["container_changes"][0]
        self.assertEqual(c["requests"]["quantity_changes"]["cpu"], "same_numeric_quantity_different_spelling")
        self.assertEqual(c["requests"]["quantity_changes"]["memory"], "increased")
        self.assertEqual(c["limits"]["quantity_changes"]["cpu"], "decreased")
        self.assertEqual(c["limits"]["quantity_changes"]["memory"], "same_numeric_quantity_different_spelling")
        self.assertEqual(c["limits"]["other_resource_fields_changed"], 1)
        self.assertNotIn("example.test/gpu", json.dumps(c))

    def test_quantity_missing_unsupported_zero_and_exponent(self):
        for a, b, status in (("1e3", "1k", "same_numeric_quantity_different_spelling"),
                             ("0", "1m", "increased"), ("1E90", "2", "uncomparable_change"),
                             ("-1", "1", "uncomparable_change"),
                             (kube._MISSING, "0", "declaration_added"), ("1", kube._MISSING, "declaration_removed")):
            with self.subTest(a=a, b=b):
                self.assertEqual(kube._quantity_change(a, b), status)

    def test_pod_resource_changes_separate_from_container_resources(self):
        a = workload(pod={"resources": {"requests": {"memory": "1Gi"}}})
        b = workload(pod={"resources": {"requests": {"memory": "2Gi"}}})
        change = row(a, b)
        self.assertEqual(change["container_changes"], [])
        self.assertEqual(change["pod_resource_changes"]["requests"]["quantity_changes"]["memory"], "increased")

    def test_container_identity_roles_and_reorder(self):
        a = workload(pod={"containers": [{"name": "x", "image": "local/app:a"}, {"name": "y", "image": "local/app:b"}]})
        b = workload(pod={"containers": [{"name": "y", "image": "local/app:b"}, {"name": "x", "image": "local/app:c"}]})
        rows = row(a, b)["container_changes"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["base"]["record"], 1)
        self.assertEqual(rows[0]["candidate"]["record"], 2)
        a = workload(pod={"initContainers": [{"name": "init", "image": "local/app:old"}]})
        b = workload(pod={"initContainers": [{"name": "init", "image": "local/app:new"}]})
        self.assertEqual(row(a, b)["container_changes"][0]["candidate"]["role"], "init_container")

    def test_image_pin_digest_changes_and_tag_warnings(self):
        digest_a = "sha256:" + "a" * 64
        digest_b = "sha256:" + "b" * 64
        for old, new, change, pin in (
            ("local/app:1", "local/app@"+digest_a, "digest_pin_added", "sha256_digest"),
            ("local/app@"+digest_a, "local/app@"+digest_b, "digest_changed", "sha256_digest"),
            ("local/app:1@"+digest_a, "local/app:2@"+digest_a, "same_digest_different_reference", "sha256_digest"),
            ("local/app@"+digest_a, "local/app", "digest_pin_removed", "implicit_latest"),
            ("privatehost:5000/app:one", "privatehost:5000/app:latest", "mutable_tag_reference_changed", "explicit_latest"),
        ):
            with self.subTest(change=change):
                result = report(workload(container={"image": old}), workload(container={"image": new}))
                c = result["changes"][0]["container_changes"][0]
                self.assertEqual(c["image_change"], change)
                self.assertEqual(c["candidate"]["image_reference_kind"], pin)
                self.assertNotIn(old, json.dumps(result))
                self.assertNotIn(new, json.dumps(result))

    def test_unchanged_tag_only_reference_still_has_warning(self):
        a = workload(container={"image": "local/app:1"})
        result = report(a, a)
        warning = result["candidate"]["unpinned_or_unrecognized_image_records"][0]
        self.assertEqual(warning["image_reference_kind"], "mutable_tag")
        self.assertEqual(result["counts"]["unchanged"], 1)

    def test_security_context_inheritance_override_and_missing(self):
        a = workload(container={"securityContext": {"privileged": True}},
                     pod={"securityContext": {"runAsNonRoot": True}})
        b = workload(container={"securityContext": {"privileged": False, "runAsNonRoot": False,
                                                    "readOnlyRootFilesystem": True}})
        c = row(a, b)["container_changes"][0]
        self.assertEqual(c["base"]["security_flags"]["runAsNonRoot"], True)
        self.assertEqual(c["base"]["security_flag_sources"]["runAsNonRoot"], "explicit_pod_inheritance")
        self.assertIsNone(c["base"]["security_flags"]["readOnlyRootFilesystem"])
        self.assertFalse(c["candidate"]["security_flags"]["runAsNonRoot"])
        self.assertEqual(c["candidate"]["security_flag_sources"]["runAsNonRoot"], "explicit_container")
        self.assertEqual(set(c["security_fields_changed"]), {"privileged", "runAsNonRoot", "readOnlyRootFilesystem"})

    def test_security_false_distinguished_from_missing(self):
        result = report(workload(container={"securityContext": {"privileged": False}}), workload())
        c = result["changes"][0]["container_changes"][0]
        self.assertEqual(c["security_fields_changed"], ["privileged"])
        self.assertIsNone(c["candidate"]["security_flags"]["privileged"])
        self.assertEqual(result["candidate"]["security_flag_unrecorded_counts"]["privileged"], 1)

    def test_configmap_secret_changes_no_payload_keys_values_or_hashes(self):
        a = resource("Secret", immutable=True, data={"PRIVATE_KEY": "PRIVATE_VALUE"})
        b = resource("Secret", immutable=False, stringData={"OTHER_KEY": "OTHER_VALUE"})
        result = report(a, b)
        self.assertEqual(result["explicit_immutable_candidate_count"], 2)
        self.assertTrue(result["changes"][0]["private_configuration"]["payload_representation_changed"])
        self.assertNotIn("PRIVATE_", json.dumps(result))
        self.assertNotIn("OTHER_", json.dumps(result))
        a = resource("ConfigMap", data={"k": "x"}, binaryData={"q": "YWJj"})
        b = resource("ConfigMap", data={"k": "x"}, binaryData={"q": "YWJk"})
        self.assertTrue(row(a, b)["private_configuration"]["payload_representation_changed"])

    def test_unknown_kind_never_analyzed_as_builtin(self):
        a = workload(api="private.example/v1")
        b = workload(api="private.example/v1", selector={"matchLabels": {"app": "changed"}})
        result = report(a, b)
        self.assertEqual(result["explicit_immutable_candidate_count"], 0)
        self.assertEqual(result["changes"][0]["candidate"]["recognized_kind"], "other")
        self.assertNotIn("private.example", json.dumps(result))

    def test_malformed_targeted_fields_fail_closed(self):
        for bad in (workload(pod={"containers": [{}]}),
                    workload(pod={"containers": [{"name": "dup"}, {"name": "dup"}]}),
                    workload(container={"securityContext": {"runAsNonRoot": "true"}}),
                    workload(container={"resources": {"limits": {"cpu": True}}}),
                    workload(selector="not-an-object"),
                    resource("Secret", data={"secret": {"nested": "bad"}})):
            with self.subTest(bad=bad), self.assertRaises(kube.ManifestInputError):
                report([], bad)

    def test_bounds_invalid_json_and_depth(self):
        for text in ("apiVersion: v1", '{"v":NaN}', '{"x":'+"["*100+"0"+"]"*100+"}",
                     '{"x":'+"9"*500+"}", '{"x":1e5000}'):
            with self.subTest(size=len(text)), self.assertRaises(kube.ManifestInputError):
                kube.parse_snapshot(text)
        with patch.object(kube, "MAX_RESOURCES", 1), self.assertRaises(kube.ManifestInputError):
            report([], [resource(name="a"), resource(name="b")])
        with patch.object(kube, "MAX_CONTAINERS", 1), self.assertRaises(kube.ManifestInputError):
            report([], workload(pod={"containers": [{"name": "a"}, {"name": "b"}]}))

    def test_preflight_bounds_before_json_allocation_and_ignores_quoted_structure(self):
        content = json.dumps([resource(data={"x": '[[[[[{:\"quoted"}]]]]]'})])
        snapshot = kube.parse_snapshot(content)
        self.assertEqual(len(snapshot.entries), 1)
        with patch.object(kube, "MAX_NODES", 10), patch.object(kube.json, "loads", side_effect=AssertionError("not decoded")):
            with self.assertRaisesRegex(kube.ManifestInputError, "structural"):
                kube.parse_snapshot("[" + ",".join("0" for _ in range(30)) + "]")

    def test_non_targeted_raw_object_change_explicit(self):
        a = workload(container={"env": [{"name": "SECRET", "value": "old"}]})
        b = workload(container={"env": [{"name": "SECRET", "value": "new"}]})
        result = row(a, b)
        self.assertTrue(result["no_targeted_difference_observed"])
        self.assertEqual(result["container_changes"], [])
        self.assertNotIn("SECRET", json.dumps(result))

    def assert_other(self, before, after, expected):
        snapshot = report(before, after)
        self.assertEqual("Other rendered difference outside targeted checks." in kube._text(snapshot), expected)
        self.assertEqual(snapshot["changes"][0]["other_rendered_difference"], expected)

    def test_itemised_change_does_not_hide_an_unrelated_one(self):
        image = {"image": "example.test/app:1.1"}
        old = workload(replicas=3)
        self.assert_other(old, workload(container=image, replicas=3), False)
        self.assert_other(old, workload(container=image, replicas=0), True)
        self.assert_other(old, workload(container={**image, "env": [{"name": "A", "value": "b"}]}, replicas=3), True)
        self.assert_other(old, workload(container={**image, "securityContext": {"runAsUser": 0}}, replicas=3), True)
        for pod in ({"hostNetwork": True}, {"securityContext": {"fsGroup": 1}}):
            with self.subTest(pod=pod):
                self.assert_other(old, workload(container=image, pod=pod, replicas=3), True)

    def test_itemised_fields_alone_are_not_an_other_difference(self):
        def res(cpu, **more):
            return {"resources": {"requests": {"cpu": cpu, **more}}}
        for name, a, b in (
            ("equal quantity", workload(container=res("1000m")), workload(container=res("1"))),
            ("quantity", workload(container=res("1")), workload(container=res("2"))),
            ("resources added", workload(), workload(container=res("1"))),
            ("pod resources", workload(), workload(pod=res("1"))),
            ("flags", workload(), workload(container={"securityContext": {"privileged": True}})),
            ("inherited flag", workload(pod={"securityContext": {"runAsNonRoot": True}}), workload()),
            ("selector", workload(), workload(selector={"matchLabels": {"app": "other"}})),
            ("container added", workload(pod={"containers": [{"name": "a", "image": "x:1"}]}),
             workload(pod={"containers": [{"name": "b", "image": "x:1"}, {"name": "a", "image": "x:1"}]})),
            ("init added", workload(), workload(pod={"initContainers": [{"name": "i", "image": "x:1"}]})),
        ):
            with self.subTest(name=name):
                self.assert_other(a, b, False)
                self.assert_other(b, a, False)

    def test_fields_the_rows_do_not_show_remain_an_other_difference(self):
        image = {"image": "example.test/app:1.1"}
        names = [{"name": n, "image": "x:1"} for n in ("a", "b")]
        bumped = [{**item, "image": "x:2"} for item in names]
        for name, a, b in (
            ("container order", workload(pod={"containers": names}), workload(pod={"containers": bumped[::-1]})),
            ("extended resource", workload(), workload(
                container={**image, "resources": {"limits": {"example.test/gpu": "1"}}})),
            ("resource claims", workload(), workload(container={**image, "resources": {"claims": [{"name": "c"}]}})),
            ("overridden pod flag", workload(container={"securityContext": {"runAsNonRoot": True}}),
             workload(container={**image, "securityContext": {"runAsNonRoot": True}},
                      pod={"securityContext": {"runAsNonRoot": False}})),
            ("selector plus labels", workload(), workload(selector={"matchLabels": {"app": "x"}}, minReadySeconds=5)),
        ):
            with self.subTest(name=name):
                self.assert_other(a, b, True)

    def test_other_difference_for_configuration_service_and_custom_kinds(self):
        self.assert_other(resource(data={"k": "a"}), resource(data={"k": "b"}), False)
        self.assert_other(resource("Secret", type="Opaque", data={"k": "YQ=="}),
                          resource("Secret", type="Opaque", data={"k": "Yg=="}), False)
        self.assert_other(resource("Secret", type="Opaque", data={"k": "YQ=="}),
                          resource("Secret", type="example.test/other", data={"k": "Yg=="}), True)
        one = {"type": "ClusterIP", "clusterIP": "10.0.0.1", "clusterIPs": ["10.0.0.1", "fd00::1"]}
        two = {"type": "ClusterIP", "clusterIP": "10.0.0.2", "clusterIPs": ["10.0.0.2", "fd00::1"]}
        self.assert_other(service(one), service(two), False)
        self.assert_other(service(one), service({**two, "clusterIPs": ["10.0.0.2", "fd00::2"]}), True)
        self.assert_other(service(one), service({**two, "sessionAffinity": "ClientIP"}), True)
        self.assert_other(resource("Widget", "example.test/v1", spec={"a": 1}),
                          resource("Widget", "example.test/v1", spec={"a": 2}), True)
        self.assertFalse(report([], [workload()])["changes"][0]["other_rendered_difference"])

    def test_cli_output_no_raw_private_values(self):
        a = workload(container={"name": "PRIVATECONTAINER", "image": "private.registry.test/repo:one",
                                "securityContext": {"privileged": True},
                                "env": [{"name": "PRIVATE_ENV", "value": "PRIVATE_VALUE"}]},
                     selector={"matchLabels": {"SECRET_LABEL": "SECRET_VALUE"}})
        b = copy.deepcopy(a)
        b["spec"]["selector"] = {"matchLabels": {"SECRET_LABEL": "NEW_SECRET"}}
        b["spec"]["template"]["spec"]["containers"][0]["image"] = "private.registry.test/repo:two"
        a["metadata"]["name"] = b["metadata"]["name"] = "PRIVATE-NAME"
        for options in ((), ("--json",)):
            run = self.run_cli(a, b, *options)
            self.assertEqual(run.returncode, 0)
            for value in (b"PRIVATE", b"SECRET", b"private.registry"):
                self.assertNotIn(value, run.stdout + run.stderr)

    def test_cli_malformed_inconclusive(self):
        run = self.run_cli({}, resource(), "--json")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["status"], "inconclusive")

    def test_regular_file_open_no_referenced_files(self):
        self.base.write_text(json.dumps(resource(data={"ref": "/tmp/private"})))
        with patch.object(kube.os, "open", wraps=kube.os.open) as spy:
            kube.read_snapshot(str(self.base))
            self.assertEqual(spy.call_count, 1)

    def test_symlink_rejected(self):
        self.base.write_text(json.dumps(resource()))
        try:
            self.head.symlink_to(self.base)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(kube.ManifestInputError, "regular"):
            kube.read_snapshot(str(self.head))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs")
    def test_fifo_rejected_without_open(self):
        os.mkfifo(self.base)
        with patch.object(kube.os, "open", side_effect=AssertionError("not opened")):
            with self.assertRaisesRegex(kube.ManifestInputError, "regular"):
                kube.read_snapshot(str(self.base))

    def test_examples_through_cli(self):
        root = Path(__file__).parent / "examples" / "kube-changes"
        run = subprocess.run([sys.executable, "-m", "coverwhy_kube_changes", "compare",
                              str(root / "base.json"), str(root / "candidate.json"), "--json"],
                             capture_output=True, check=False)
        self.assertEqual(run.returncode, 0)
        result = json.loads(run.stdout)
        self.assertEqual(result["counts"]["changed"], 3)
        self.assertEqual(result["explicit_immutable_candidate_count"], 2)


if __name__ == "__main__":
    unittest.main()
