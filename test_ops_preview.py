"""Every catalog workflow must have three real CLI outcomes, not just a name."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_ops_preview.__main__ import REGISTRY

ROOT = Path(__file__).resolve().parent


class OperationsPreviewTests(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_ops_preview", *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=20)

    def test_all_workflows_have_real_positive_negative_and_invalid_cli_results(self):
        fixture = ROOT / "examples/ops-preview"
        for key in REGISTRY:
            with self.subTest(key=key):
                good = self.invoke(key, fixture / f"{key}.ok.json")
                bad = self.invoke(key, fixture / f"{key}.review.json")
                invalid = self.invoke(key, fixture / "wrong-schema.json")
                self.assertEqual(good.returncode, 0, good.stderr)
                self.assertEqual(bad.returncode, 0, bad.stderr)
                self.assertEqual(invalid.returncode, 2, invalid.stdout)
                self.assertEqual(invalid.stdout, "")
                a, b = json.loads(good.stdout), json.loads(bad.stdout)
                self.assertEqual(a["status"], "no-recorded-mismatch")
                expected = json.loads((fixture / f"{key}.review-expectation.json").read_text())
                self.assertEqual(b["status"], expected["status"])
                self.assertIn(expected["code"], [f["code"] for f in b["findings"]])
                for result in (a,b):
                    self.assertTrue(result["advisory_only"])
                    self.assertNotIn("PrivateFixture", json.dumps(result))

    def test_strict_loader_and_no_raw_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "receipt.json"
            content = (
                '{"schema":"coverwhy-ops-rollout-convergence-v1","schema":"PrivateFixture"}',
                '{"schema":"coverwhy-ops-rollout-convergence-v1","desired_generation":NaN}',
                '{"schema":"coverwhy-ops-rollout-convergence-v1","desired_generation":1.0}',
                '{"schema":"coverwhy-ops-rollout-convergence-v1","desired_generation":999999999999999999999999}',
                '['*40 + '0'+']'*40,
                '\x00',
                ' '*524289,
            )
            for value in content:
                path.write_text(value, encoding="utf-8")
                result = self.invoke("rollout-convergence", path)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                self.assertNotIn("PrivateFixture", result.stderr)
                self.assertNotIn(str(path), result.stderr)
            path.write_text("{}", encoding="utf-8")
            linked = Path(tmp).resolve() / "linked.json"
            try:
                os.link(path, linked)
            except OSError:
                pass
            else:
                self.assertEqual(self.invoke("rollout-convergence", linked).returncode, 2)
        bad = self.invoke("PrivateFixture")
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("PrivateFixture", bad.stderr)

    def test_catalog_has_only_implemented_examples(self):
        data = json.loads(self.invoke("catalog").stdout)
        self.assertEqual([x["id"] for x in data["workflows"]], list(REGISTRY))
        self.assertEqual(len(set(REGISTRY)), len(REGISTRY))

    def test_rollout_specific_adversarial_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow, InputError
        def evaluate(key, **fields):
            return check_workflow(REGISTRY, key, {"schema":f"coverwhy-ops-{key}-v1", **fields})
        r = evaluate("deployment-prerequisites", stages=[
            {"id":"a","requires":["b"],"state":"succeeded"},
            {"id":"b","requires":["a"],"state":"succeeded"}])
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["uncertain"], 2)
        with self.assertRaises(InputError):
            evaluate("rollout-convergence", desired_generation=1, observed_generation=1,
                     desired_replicas=3, observed_replicas=3, ready_replicas=4)
        r = evaluate("rollout-convergence", desired_generation=1, observed_generation=None,
                     desired_replicas=3, observed_replicas=3, ready_replicas=None)
        self.assertEqual(r["status"], "inconclusive")
        with self.assertRaises(InputError):
            evaluate("traffic-split", planned=[{"id":"a","weight_bp":5000}], observed=[], tolerance_basis_points=0)
        r = evaluate("change-windows", start=10, end=20, target="a",
                     approved_windows=[{"target":"a","start":0,"end":20}],
                     freezes=[{"target":"a","start":20,"end":30}])
        self.assertEqual(r["status"], "no-recorded-mismatch")

    def test_recovery_specific_adversarial_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key, **fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("backup-dataset-scope",required_datasets=["a"],captured_datasets=[],inventory_complete=False)
        self.assertEqual(a["status"],"inconclusive")
        b=evaluate("replica-checkpoint-gap",source_epoch="epoch1",source_position=100,
                   replica_epoch="epoch2",replica_position=80,max_gap=10)
        self.assertEqual(b["status"],"inconclusive")
        self.assertNotIn("same_epoch_recorded_position_gap",b["metrics"])
        c=evaluate("backup-retention-review",as_of=100,minimum_age_seconds=50,
                   records=[{"id":"a","created":0,"deletion_planned":False,"hold":"active"}])
        self.assertEqual(c["status"],"no-recorded-mismatch")
        d=evaluate("restore-reconciliation",expected=[{"id":"a","records":100,"partitions":["p"]}],
                   restored=[{"id":"a","records":10,"partitions":["p"]}],same_count_definition=False)
        self.assertEqual(d["status"],"inconclusive")

    def test_service_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("oncall-window-coverage",start=0,end=100,coverage=[
            {"start":0,"end":70,"confirmed":True},{"start":40,"end":100,"confirmed":True}])
        self.assertEqual(a["metrics"]["uncovered_by_confirmed_intervals_seconds"],0)
        b=evaluate("connection-drain-removal",removal_time=100,drain_deadline=90,
                   observations=[{"time":99,"active_connections":0}])
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("escalation-chain",entrypoints=["a"],routes=[{"id":"a","next":"b","human_ack_route":False}])
        self.assertEqual(c["status"],"inconclusive")

    def test_network_exact_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("longest-prefix-route-review",routes=[
            {"realm":"r","cidr":"192.0.2.0/24","next_hop":"a"},{"realm":"r","cidr":"192.0.2.0/24","next_hop":"b"}],
            expectations=[{"realm":"r","address":"192.0.2.1","expected_next_hop":"a"}])
        self.assertEqual(a["status"],"inconclusive")
        b=evaluate("certificate-literal-name-coverage",required_names=["EXAMPLE.TEST."],
                   observed_literal_sans=["example.test"],inventory_complete=True)
        self.assertEqual(b["status"],"no-recorded-mismatch")
        c=evaluate("socket-binding-conflicts",bindings=[
            {"host":"h","address":"::","port":443,"protocol":"tcp","dual_stack_wildcard":True},
            {"host":"h","address":"192.0.2.1","port":443,"protocol":"tcp","dual_stack_wildcard":False}])
        self.assertEqual(c["status"],"review-needed")

    def test_portability_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("portable-path-collision",paths=["src/a","src/A"],case_insensitive=False,normalize_nfc=True)
        self.assertEqual(a["status"],"no-recorded-mismatch")
        b=evaluate("workspace-mount-write-contract",mounts=[{"path":"work/out","mode":"rw"}],
                   write_requirements=[{"path":"work/outside/file"}])
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("workspace-posix-mode-access",effective_uid=0,effective_gids=[],simple_mode_only=True,
                   files=[{"path":"file","owner_uid":0,"group_gid":0,"mode":0,"required":"read"}])
        self.assertEqual(c["status"],"inconclusive")
        d=evaluate("certificate-cutover-window",cutover=150,minimum_overlap=30,old_not_before=190,
                   old_not_after=210,new_not_before=100,new_not_after=900)
        self.assertEqual(d["status"],"review-needed")
        self.assertEqual(d["metrics"]["declared_validity_overlap_seconds"],20)

    def test_messaging_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("consumer-checkpoint-receipts",epoch="e",checkpoint_epoch="e",committed_through=10,
                   processed_ranges=[{"start":0,"end":8},{"start":3,"end":10}])
        self.assertEqual(a["metrics"]["committed_offsets_without_processing_receipt"],0)
        b=evaluate("partition-delivery-order",records=[{"epoch":"a","partition":"p","sequence":8},{"epoch":"b","partition":"p","sequence":0}])
        self.assertEqual(b["status"],"no-recorded-mismatch")
        c=evaluate("queue-depth-accounting",same_scope=False,begin=1,end=20,enqueued=0,acknowledged=0,expired=0,dead_lettered=0)
        self.assertEqual(c["status"],"inconclusive")

    def test_capacity_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("replica-throughput-scenario",required_rate=90,observed_per_replica_rate=30,
                   max_replicas=4,headroom_bp=1,same_workload=True)
        self.assertEqual(a["metrics"]["linear_scenario_required_replicas"],4)
        b=evaluate("rate-bucket-scenario",capacity=2,initial_tokens=1,refill_per_second=0,initial_time=0,
                   requests=[{"time":0,"cost":3},{"time":0,"cost":1}])
        self.assertEqual(b["counts"]["review"],1)
        self.assertEqual(b["metrics"]["remaining_scenario_tokens"],0)
        c=evaluate("quota-reservation-headroom",quotas=[{"id":"q","unit":"mib","limit":1000,"used":100}],
                   planned=[{"quota":"q","unit":"bytes","additional":1000000}])
        self.assertEqual(c["status"],"inconclusive")

    def test_lifecycle_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("canary-failure-fraction-policy",same_scope=True,minimum_events_per_arm=10,
                   allowed_increase_bp=0,baseline={"events":100,"failures":1},candidate={"events":200,"failures":2})
        self.assertEqual(a["status"],"no-recorded-mismatch")
        b=evaluate("canary-failure-fraction-policy",same_scope=True,minimum_events_per_arm=100,
                   allowed_increase_bp=0,baseline={"events":100,"failures":1},candidate={"events":2,"failures":2})
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("change-signoff-receipt-quorum",change_digest="sha256:"+"a"*64,as_of=100,
                   minimum_distinct_reviewers=1,role_requirements=[{"id":"qa","minimum_reviewers":1}],
                   receipts=[{"role":"qa","reviewer":"person","change_digest":"sha256:"+"a"*64,"recorded_at":0,"expires_at":100,"decision":"approved"}])
        self.assertEqual(c["status"],"inconclusive")

    def test_storage_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("staged-copy-path-overlap",copies=[{"source_realm":"a","source":"x",
                  "destination_realm":"b","destination":"x"}])
        self.assertEqual(a["status"],"no-recorded-mismatch")
        b=evaluate("object-current-version-visibility",objects=[{"id":"obj","expected_visibility":"visible",
                  "versions":[{"id":"v","current":False,"kind":"data"}]}])
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("hardlink-copy-expansion",preserve_hardlink_groups=True,files=[
                  {"path":"a","group":"g","data_bytes":100},{"path":"b","group":"g","data_bytes":100}])
        self.assertEqual(c["metrics"]["known_copy_data_bytes"],100)

    def test_operations_boundaries(self):
        from coverwhy_ops_preview._core import check_workflow, InputError
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("write-authority-handoff",start=0,end=20,authority_intervals=[
            {"writer":"a","start":0,"end":10,"confirmed":True},{"writer":"b","start":10,"end":20,"confirmed":True}])
        self.assertEqual(a["status"],"no-recorded-mismatch")
        b=evaluate("transaction-freeze-window-review",start=100,end=200,transactions=[
            {"id":"a","opened":90,"closed":None,"write_capable":True}])
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("operation-plan-effect-reconciliation",same_change_scope=False,
                   planned=[{"resource":"a","effect":"mount"}],observed=[{"resource":"b","effect":"mount","outcome":"applied"}])
        self.assertEqual(c["status"],"inconclusive")
        with self.assertRaises(InputError):
            evaluate("hardlink-copy-expansion",preserve_hardlink_groups=False,
                files=[{"path":"a","group":"g","data_bytes":10},{"path":"a","group":"g","data_bytes":10}])

    def test_actual_local_hardlink_metadata_receipt(self):
        # Native filesystem producer of a controlled fixture. Analyzer still
        # reads only the explicit normalized receipt, never the test's files.
        from coverwhy_ops_preview._core import check_workflow
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);a=root/"a";b=root/"b";a.write_bytes(b"example")
            try:
                os.link(a,b)
            except OSError:
                self.skipTest("hardlinks unavailable in this test environment")
            first,second=a.stat(),b.stat()
            self.assertTrue(os.path.samestat(first,second))
            data={"schema":"coverwhy-ops-hardlink-copy-expansion-v1","preserve_hardlink_groups":True,
                  "files":[{"path":"a","group":"group","data_bytes":first.st_size},
                           {"path":"b","group":"group","data_bytes":second.st_size}]}
            actual=check_workflow(REGISTRY,"hardlink-copy-expansion",data)
            self.assertEqual(actual["metrics"]["known_copy_data_bytes"],first.st_size)
            data["preserve_hardlink_groups"]=False
            actual=check_workflow(REGISTRY,"hardlink-copy-expansion",data)
            self.assertEqual(actual["metrics"]["known_copy_data_bytes"],first.st_size+second.st_size)

    def test_confirmed_uncertainty_corrections(self):
        from coverwhy_ops_preview._core import check_workflow, InputError
        def evaluate(key,**fields):
            return check_workflow(REGISTRY,key,{"schema":f"coverwhy-ops-{key}-v1",**fields})
        a=evaluate("scheduled-run-slot-coverage",expected_slots=[100],observed=[
            {"slot":100,"started":101,"status":"unknown"}],tolerance_seconds=2,as_of=110)
        self.assertEqual(a["status"],"inconclusive")
        b=evaluate("delivery-attempt-budget",maximum_attempts=3,records=[{"message":"m","attempt":1,"outcome":"unknown"}])
        self.assertEqual(b["status"],"inconclusive")
        c=evaluate("connection-drain-removal",removal_time=80,drain_deadline=90,observations=[{"time":80,"active_connections":0}])
        self.assertEqual(c["status"],"no-recorded-mismatch")
        d=evaluate("connection-drain-removal",removal_time=100,drain_deadline=90,observations=[{"time":90,"active_connections":1},{"time":100,"active_connections":0}])
        self.assertIn("connections-still-active-at-declared-drain-deadline", [f["code"] for f in d["findings"]])
        e=evaluate("connection-drain-removal",removal_time=100,drain_deadline=90,observations=[{"time":100,"active_connections":0}])
        self.assertEqual(e["status"],"inconclusive")
        with self.assertRaises(InputError):
            evaluate("dns-view-consistency",expected=["192.0.2.1"],required_views=["v"],
                     observations=[{"id":"v","addresses":["192.0.2.1"],"status":"negative"}])
        digest="sha256:"+"a"*64
        f=evaluate("operator-role-separation-receipts",change_digest=digest,separate_request_review_execute=True,
                   receipts=[{"role":"requester","actor":"a","change_digest":digest},
                             {"role":"reviewer","actor":"a","change_digest":digest},
                             {"role":"reviewer","actor":"b","change_digest":digest},
                             {"role":"executor","actor":"c","change_digest":digest}])
        self.assertEqual(f["status"],"inconclusive")
