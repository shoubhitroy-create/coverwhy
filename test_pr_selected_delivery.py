"""Native local semantic guard receipts and independent selected-target controls."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_pr_selected_delivery as delivery
import coverwhy_pr_simulated_publisher as publisher
import test_pr_simulated_publisher as native
import test_pr_service_preflight as fixture

ROOT = Path(__file__).resolve().parent


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


@unittest.skipUnless(os.name == "posix" and fixture.NODE and fixture.GIT and fixture.WHEEL_BIN,
                     "requires POSIX, genuine Node/Git and trusted published wheel")
class NativeSelectedDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # No shared fixture class mutation or retained replay shortcuts.
        adapter_class = type("SelectedDeliveryNativeFixture", (native.NativePublisher,), {})
        adapter_class.native_class_setup()
        cls.addClassCleanup(adapter_class.doClassCleanups)
        adapter = adapter_class()
        cls.addClassCleanup(adapter.doCleanups)
        cls.inputs = {}
        for name, label, number, comment in (("old", "restored", fixture.RUN, []),
                ("late", "restored", fixture.RUN + 1, None), ("current", "low", fixture.RUN + 2, None)):
            p = adapter.make_input(label, number, comment)
            p["query"] = p["intent"].parent / "query.json"
            p["intent_doc"] = json.loads(p["intent"].read_bytes())
            p["selection"] = {"schema": delivery.SCHEMA, "state": "open", "observed_at": "2026-01-02T00:00:00Z",
                              **{k: p["intent_doc"][k] for k in delivery.IDENTITY.split()},
                              "intent_sha256": sha(p["intent"].read_bytes()),
                              **{k: p["intent_doc"][k] for k in ("query_sha256", "evidence_sha256")}}
            cls.inputs[name] = p
        # The selected current head is a controlled different commit; the old
        # and late plans share a head but have genuinely different run IDs.
        assert cls.inputs["old"]["selection"]["head"] != cls.inputs["current"]["selection"]["head"]
        assert cls.inputs["old"]["selection"]["head"] == cls.inputs["late"]["selection"]["head"]
        saved = os.environ.get("CW_SELECTED_DELIVERY_RECEIPTS")
        if saved:
            root = Path(saved)
            root.mkdir(parents=True, exist_ok=True)
            for name, p in cls.inputs.items():
                folder = root / name; folder.mkdir()
                for key in ("guard", "intent", "query", "check", "comment"):
                    if p[key] is not None:
                        (folder / (key + ".json")).write_bytes(p[key].read_bytes())
                (folder / "guard.sha256").write_text(p["pin"] + "\n")
                (folder / "selection.json").write_bytes(publisher.canonical(p["selection"]))
                (folder / "selection.sha256").write_text(sha((folder / "selection.json").read_bytes()) + "\n")
                case = p["intent"].parent
                for filename in ("handoff.json", "replay.json", "semantic-receipt.json", "evidence.json"):
                    (folder / filename).write_bytes((case / filename).read_bytes())
                for subdir in ("spool", "baseline-raw"):
                    target = folder / subdir; target.mkdir()
                    for file in (case / subdir).iterdir():
                        if file.is_file(): (target / file.name).write_bytes(file.read_bytes())

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name); self.counter = 0

    def run_preview(self, selector, plan, rc, *, mutate=None, stale_pin=False, query=None, guard_pin=None):
        selected = copy.deepcopy(self.inputs[selector]["selection"])
        original = publisher.canonical(selected)
        if mutate: mutate(selected)
        path = self.root / f"selection-{self.counter}.json"; self.counter += 1
        path.write_bytes(publisher.canonical(selected)); self.assertTrue(path.is_file())
        p = self.inputs[plan]
        args = [sys.executable, "-B", "-m", "coverwhy_pr_selected_delivery", "--selection", path,
                "--expect-selection-sha256", sha(original if stale_pin else path.read_bytes()),
                "--guard", p["guard"], "--expect-guard-sha256", guard_pin or p["pin"], "--intent", p["intent"],
                "--query", query or p["query"], "--check", p["check"]]
        if p["comment"]:args += ["--comment", p["comment"]]
        done = subprocess.run(list(map(str,args)),cwd=ROOT,capture_output=True,timeout=30)
        self.assertEqual(done.returncode,rc,done.stderr)
        self.save("preview",done)
        if rc == 2:
            self.assertFalse(done.stdout); self.assertEqual(done.stderr.decode().strip(),delivery.ERROR)
            return None
        self.assertFalse(done.stderr)
        result=json.loads(done.stdout); self.assertTrue(result["selected_target_matches"])
        self.assertTrue(result["selected_query_matches"])
        for k in ("identity_authenticated","remote_freshness_verified","publisher_authorized","network_used","journal_read_or_written"):
            self.assertIs(result[k],False)
        return result

    def save(self, name, done):
        saved=os.environ.get("CW_SELECTED_DELIVERY_RECEIPTS")
        if saved:
            folder=Path(saved)/self._testMethodName/f"{self.counter:02}-{name}"
            folder.mkdir(parents=True,exist_ok=True)
            (folder/"stdout.json").write_bytes(done.stdout);(folder/"stderr.txt").write_bytes(done.stderr)
            (folder/"exit.txt").write_text(str(done.returncode)+"\n")

    def test_red_before_simulator_can_accept_unselected_old_plan_green_after_refusal(self):
        p=self.inputs["old"]; journal=self.root/"mock";journal.mkdir()
        publisher.init(journal)
        args=[sys.executable,"-B","-m","coverwhy_pr_simulated_publisher","apply","--journal-dir",journal,
              "--guard",p["guard"],"--expect-guard-sha256",p["pin"],"--intent",p["intent"],"--check",p["check"],"--comment",p["comment"]]
        old=subprocess.run(list(map(str,args)),cwd=ROOT,capture_output=True,timeout=30)
        self.assertEqual(old.returncode,0,old.stderr);self.save("red-before-simulator",old)
        obj=json.loads(old.stdout);self.assertEqual(obj["result"],"simulated_effects_recorded")
        self.assertEqual(obj["receipts"]["check"]["response"]["head_sha"],p["selection"]["head"])
        self.assertNotEqual(p["selection"]["head"],self.inputs["current"]["selection"]["head"])
        before={f:(journal/f).read_bytes() for f in (publisher.JOURNAL,publisher.MOCK)}
        self.run_preview("current","old",2)
        self.run_preview("late","old",2)
        # Preserve exact old receipt pins even while the independently selected
        # target points to the genuine different current head or newer same-head run.
        self.run_preview("old", "old", 2, mutate=lambda x: x.update(
            head=self.inputs["current"]["selection"]["head"], run_number=self.inputs["current"]["selection"]["run_number"]))
        self.run_preview("old", "old", 2, mutate=lambda x: x.update(
            run_number=self.inputs["late"]["selection"]["run_number"]))
        self.assertEqual(before,{f:(journal/f).read_bytes() for f in before})
        saved=os.environ.get("CW_SELECTED_DELIVERY_RECEIPTS")
        if saved:
            for f in before:(Path(saved)/("red-before-"+f)).write_bytes(before[f])
        print("Actual prior simulator accepted locally coherent old plan; new selected-state preview blocked changed head and late same-head attempt without journal change",flush=True)

    def test_honest_selected_success_and_failure(self):
        result=self.run_preview("old","old",0)
        self.assertEqual(result["check_conclusion"],"success")
        self.assertEqual(result["service_gate"],"passed")
        p=self.inputs["old"]
        self.assertEqual(result["plan_sha256"],publisher.digest(publisher.prepare(p["guard"],p["pin"],p["intent"],p["check"],p["comment"])))
        self.assertEqual(result["service_query_sha256"],sha(p["query"].read_bytes()))
        failed=self.run_preview("current","current",1)
        self.assertEqual(failed["check_conclusion"],"failure")
        self.assertNotEqual(failed["service_gate"],"passed")
        self.assertEqual(failed["exit_code"],1)

    def test_explicit_target_fields_pins_and_time_fail_closed(self):
        for key,value in (("state","closed"),("head","1"*40),("base","2"*40),("run_number",999),
                          ("run_attempt",2),("workflow_id",999),("repository","other/private"),
                          ("project","other"),("branch","other"),("author_id",True),
                          ("query_sha256","3"*64),("evidence_sha256","4"*64),("intent_sha256","5"*64),
                          ("observed_at","2025-12-31T00:00:00Z")):
            with self.subTest(key=key): self.run_preview("old","old",2,mutate=lambda x:x.update({key:value}))
        self.run_preview("old","old",2,mutate=lambda x:x.update(observed_at="2026-01-03T00:00:00Z"),stale_pin=True)
        self.run_preview("old","old",2,guard_pin="6"*64)
        self.run_preview("old","old",2,query=self.inputs["late"]["query"])
        self.run_preview("old","old",2,mutate=lambda x:x.update(extra=True))
