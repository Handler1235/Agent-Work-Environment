"""Exercise the usage CLI against bounded synthetic provider evidence."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "usage" / "awe_usage.py"
SECRET = "DUMMY_AUTHORIZATION_PRIVATE_TEXT"
REQUEST = "original-private-test-request"
THREAD = "original-private-thread"


def json_file(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False).encode())
    return path


def event_lines(path, *entries):
    path.write_bytes(b"".join(json.dumps(row, ensure_ascii=False).encode() + b"\n" for row in entries))
    return path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="awe-usage-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def run_cli(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", str(CLI), "--state-root", str(self.root), *map(str, args)],
                                capture_output=True, check=False, timeout=30)
        self.assertEqual(result.returncode, 0 if success else 2, result.stderr)
        return json.loads(result.stdout)

    def collect(self, *args):
        return self.run_cli("collect", "--project", "engineering", "--origin", "synthetic", *args)

    def task(self, suffix, version):
        root = self.root / "tasks"
        work = "work-" + suffix * 32
        home = root / work
        home.mkdir(parents=True)
        path = json_file(home / "task.json", {"schema": "awe.task/v2", "work_id": work,
                        "task_state_root": str(root), "installation_version": version,
                        "installation_id": "test-install", "binding_sha256": suffix * 64,
                        "goal": SECRET})
        refs = home / "provider-references"
        refs.mkdir()
        json_file(refs / "receipt.json", {"provider": "web.node", "work_id": work, "ids": {"request_id": REQUEST},
                   "receipt": SECRET, "installation_id": "test-install", "installation_version": version,
                   "binding_sha256": suffix * 64})
        return path

    def test_append_preserves_pending_and_never_persists_payloads(self):
        task = self.task("a", "version-a")
        pending = json_file(self.root / "pending.json", {"id": REQUEST, "op": "exec", "phase": "QUEUED",
                                                        "updated_at": "2026-11-28T10:00:00Z", "result": None})
        later = json_file(self.root / "later.json", {"id": REQUEST, "op": "exec", "phase": "TERMINAL",
                   "updated_at": "2026-11-28T10:00:01Z", "result": {"request_id": REQUEST, "op": "exec",
                   "status": "OK", "timing": {"execution_ms": 12.5},
                   "data": {"operation": {"effect": "POSTCONDITION_OBSERVED"}, "user_data": SECRET}}})
        verification = json_file(self.root / "verify.json", {"schema": "awe.usage-observation/v1", "provider": "web",
                   "phase": "verification", "operation": "exec", "original_request_id": REQUEST,
                   "verification_status": "VERIFIED", "raw_result": SECRET})
        resolve = json_file(self.root / "resolve.json", {"schema": "awe.usage-observation/v1", "provider": "awe",
                   "phase": "resolved", "operation": "resolve", "raw_result": SECRET})
        self.assertEqual(self.collect("--task", task, "--web-receipt", pending)["inserted"], 2)
        before = sha(later)
        result = self.collect("--task", task, "--web-receipt", later, "--observation", verification,
                              "--observation", resolve)
        self.assertEqual(result["inserted"], 3)
        self.assertEqual(sha(later), before)
        copy = self.root / "copy.json"
        copy.write_bytes(later.read_bytes())
        self.assertEqual(self.collect("--task", task, "--web-receipt", copy)["inserted"], 0)
        report = self.run_cli("report", "--events")
        self.assertEqual(report["unique_execution_records"], 1)
        self.assertEqual(report["observed_tool_calls"][0]["count"], 1)
        self.assertEqual(report["observation_status"]["effect"], {"UNKNOWN": 1, "POSTCONDITION_OBSERVED": 1})
        self.assertEqual(report["observation_status"]["verification"], {"VERIFIED": 1})
        self.assertEqual(report["phase_counts"]["resolved"], 1)
        self.assertEqual({row["execution_status"] for row in report["events"] if row["phase"] == "execution"},
                         {"PENDING", "SUCCEEDED"})
        self.assertEqual(self.run_cli("report", "--capability", "web.exec", "--from", "2026-11-28T10:00:01Z",
                                       "--to", "2026-11-28T10:00:02Z")["unique_execution_records"], 1)
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertNotIn(REQUEST, json.dumps(report))
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_codex_late_terminal_token_scopes_and_blocked_calls(self):
        cmd = {"id": "item_1", "type": "command_execution", "command": SECRET}
        events = [{"type": "thread.started", "thread_id": THREAD}, {"type": "turn.started"},
                  {"type": "item.started", "item": cmd}]
        path = event_lines(self.root / "run.jsonl", *events)
        self.collect("--codex-events", path, "--session", "run-one")
        events.extend([
            {"type": "item.completed", "item": {**cmd, "exit_code": 0, "aggregated_output": SECRET}},
            {"type": "item.completed", "item": {"id": "item_2", "type": "command_execution", "exit_code": -1,
                "aggregated_output": "Failed to create unified exec process: app runtime provisioning service is unavailable; refusing helper fallback"}},
            {"type": "turn.completed", "usage": {"input_tokens": 20, "cached_input_tokens": 8, "output_tokens": 3}},
        ])
        event_lines(path, *events)
        self.assertEqual(self.collect("--codex-events", path, "--session", "run-one")["inserted"], 3)
        self.assertEqual(self.collect("--codex-events", path, "--session", "run-one")["inserted"], 0)
        independent = event_lines(self.root / "resume.jsonl", *events)
        self.collect("--codex-events", independent, "--session", "run-two")
        summary = json_file(self.root / "host-run.json", {"threads": [THREAD], "terminal": True, "exit_code": 0,
                                                        "wall_seconds": 0.12, "stdout": SECRET})
        self.collect("--codex-run", summary, "--session", "run-two")
        report = self.run_cli("report")
        self.assertEqual(report["observed_tool_calls"][0]["count"], 2)
        self.assertEqual(report["unique_turns"], 2)
        self.assertEqual(report["session_wall_ms"]["synthetic"]["p95"], 120)
        self.assertEqual(report["errors"], {"BLOCKED_RUNTIME_PROVISIONING": 2})
        self.assertEqual(report["token_usage"]["synthetic"]["input_tokens"]["observed_total"], 40)
        self.assertEqual(report["token_usage"]["synthetic"]["cached_input_tokens"]["observed_total"], 16)
        self.assertIsNone(report["token_usage"]["synthetic"]["reasoning_output_tokens"]["observed_total"])
        self.assertEqual(len(report["repeated_observations"]), 1)

    def test_native_cancel_and_missing_evidence_do_not_imply_no_use(self):
        windows = event_lines(self.root / "windows.jsonl", {"command": "act", "instance": "instance",
                             "request": {"request_id": "win", "text": SECRET}, "response": {
                                 "request_id": "win", "op": "act", "status": "CANCELED",
                                 "data": {"effect": "NOT_OBSERVED"}},
                             "cli_ms": 8, "stdout_bytes": 19, "stderr": SECRET})
        file = json_file(self.root / "tool.json", {"status": "OK", "command": "copy",
                                                  "source": {"path": SECRET}, "data": {"text": SECRET}})
        empty = event_lines(self.root / "empty.jsonl")
        lost = self.root / "does-not-exist.json"
        receipt = json_file(self.root / "web.json", {"request_id": "web", "op": "exec", "status": "ACTION_FAILED",
                                                    "data": {"dispatch": "NOT_SENT"}})
        result = self.collect("--windows-events", windows, "--file-receipt", file,
                              "--codex-events", empty, "--web-receipt", lost, "--web-receipt", receipt)
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(result["gaps"], 2)
        report = self.run_cli("report")
        self.assertEqual(report["coverage"]["gaps"], 2)
        self.assertEqual(report["execution_status_by_origin"]["synthetic"],
                         {"CANCELED": 1, "FAILED": 1, "SUCCEEDED": 1})
        self.assertIn("NOT_SENT", report["observation_status"]["effect"])
        self.assertEqual(report["duration_ms"][0]["scope"], "cli_wall")

    def test_concurrent_writers_and_scoped_versions(self):
        task = self.task("a", "version-a")
        other = self.task("b", "version-b")
        receipt = json_file(self.root / "web.json", {"request_id": REQUEST, "op": "query", "status": "OK",
                                                    "timing": {"execution_ms": 5}})
        with ThreadPoolExecutor(max_workers=5) as pool:
            pending = [pool.submit(self.collect, "--task", task, "--web-receipt", receipt) for _ in range(5)]
            counts = [future.result() for future in pending]
        self.assertEqual(sum(item["inserted"] for item in counts), 2)
        self.collect("--task", other, "--web-receipt", receipt)
        self.run_cli("collect", "--project", "second-project", "--origin", "historical",
                     "--task", task, "--web-receipt", receipt)
        report = self.run_cli("report", "--project", "engineering", "--version", "version-b", "--events")
        self.assertEqual(report["unique_execution_records"], 1)
        self.assertTrue(all(row["work_id"] == other.parent.name for row in report["events"]))
        self.assertEqual(self.run_cli("report", "--origin", "historical")["unique_execution_records"], 1)
        self.assertEqual(self.run_cli("report")["unique_execution_records"], 3)

    def test_export_contains_aggregates_and_handles_corruption(self):
        path = json_file(self.root / "receipt.json", {"request_id": REQUEST, "op": "exec", "status": "OK"})
        self.collect("--web-receipt", path)
        self.run_cli("feedback", "--project", "engineering", "--category", "docs", "--note", "Local engine note")
        self.run_cli("feedback", "--project", "engineering", "--category", "gap", "--note",
                     "Authorization: DUMMY_TOKEN", success=False)
        (self.root / "usage" / "events" / ("0" * 64 + ".json")).write_bytes(b"damaged entry")
        private = self.run_cli("report")
        self.assertEqual(private["coverage"]["corrupt_records"], 1)
        self.assertIn("Local engine note", json.dumps(private))
        export = self.run_cli("export")
        self.assertEqual(export["feedback_categories"], {"docs": 1})
        self.assertEqual(export["coverage"]["corrupt_records"], 1)
        for marker in ("Local engine note", "engineering", "event_id", "source_digest", REQUEST, SECRET):
            self.assertNotIn(marker, json.dumps(export))
        self.assertEqual(self.run_cli("export", "--project", "missing")["observations"], 0)
        target = self.root / "report.md"
        process = subprocess.run([sys.executable, "-B", str(CLI), "--state-root", str(self.root), "export",
                                  "--format", "markdown", "--output", str(target)], capture_output=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("| synthetic | web | exec | 1 |", target.read_text(encoding="utf-8"))

    def test_storage_failure_leaves_original_receipt_and_does_not_replay(self):
        original = json_file(self.root / "web.json", {"request_id": REQUEST, "op": "exec", "status": "OK",
                                                     "command": "create prohibited replay marker"})
        before = sha(original)
        (self.root / "usage").write_bytes(b"this is not a directory")
        result = self.run_cli("collect", "--project", "engineering", "--web-receipt", original, success=False)
        self.assertEqual(result["status"], "USAGE_ERROR")
        self.assertEqual(sha(original), before)
        self.assertEqual((self.root / "usage").read_bytes(), b"this is not a directory")
        self.assertFalse((self.root / "replay-marker").exists())


    def test_task_adoption_cohort_and_late_closeout(self):
        use_evidence = json_file(self.root / "used.json", {"independent_oracle": SECRET})
        other_evidence = json_file(self.root / "other.json", {"route": "another-tool"})
        cohort = ("--project", "engineering", "--origin", "synthetic")
        report = ("task-report", *cohort)
        self.assertEqual(self.run_cli(*report)["adoption"]["lower"], None)
        self.run_cli("task-close", *cohort, "--id", "missing", success=False)
        for key in ("used-sample", "other-sample", "unresolved"):
            first = self.run_cli("task-start", *cohort, "--id", key)
            again = self.run_cli("task-start", *cohort, "--id", key)
            self.assertTrue(first["inserted"])
            self.assertFalse(again["inserted"])
            self.assertEqual(first["task_ref"], again["task_ref"])
        self.run_cli("task-start", "--project", "other-project", "--id", "used-sample")
        self.run_cli("task-close", *cohort, "--id", "unresolved", "--usage", "not-used", success=False)
        self.run_cli("task-close", *cohort, "--id", "used-sample")
        close = ("task-close", *cohort, "--id", "used-sample", "--usage", "used",
                 "--verification", "verified", "--evidence", use_evidence)
        self.assertTrue(self.run_cli(*close)["inserted"])
        self.assertFalse(self.run_cli(*close)["inserted"])
        self.run_cli("task-close", *cohort, "--id", "other-sample", "--usage", "not-used",
                     "--evidence", other_evidence)
        result = self.run_cli(*report)
        self.assertEqual((result["total"], result["used"], result["not_used"], result["unknown"]), (3, 1, 1, 1))
        self.assertEqual(result["adoption"], {"lower": 1 / 3, "upper": 2 / 3, "determinate_coverage": 2 / 3})
        self.assertEqual(result["used_task_verification"], {"verified": 1, "failed": 0, "unknown": 0})
        used = next(row for row in result["tasks"] if row["usage"] == "used")
        self.assertEqual({note["usage"] for note in used["closeouts"]}, {"used", "unknown"})
        self.assertIn(sha(use_evidence), {note["evidence_sha256"] for note in used["closeouts"]})
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertNotIn("used-sample", json.dumps(result))
        self.assertEqual(self.run_cli(*report, "--to", "2000-01-01")["total"], 0)
        self.assertEqual(self.run_cli("task-report")["total"], 1)
        self.assertEqual(self.run_cli("export")["observations"], 0)

    def test_task_conflicts_and_corrupt_record_remain_uncertain(self):
        cohort = ("--project", "engineering", "--origin", "synthetic")
        intake = ("task-start", *cohort, "--id", "one")
        evidence = json_file(self.root / "evidence.json", {"oracle": "synthetic"})
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.run_cli(*intake), range(4)))
        self.assertEqual(sum(result["inserted"] for result in results), 1)
        for usage in ("used", "not-used"):
            self.run_cli("task-close", *cohort, "--id", "one", "--usage", usage, "--evidence", evidence)
        report = self.run_cli("task-report", *cohort)
        self.assertEqual(report["unknown"], 1)
        self.assertTrue(report["tasks"][0]["conflicting_use_evidence"])
        self.assertEqual(report["adoption"]["lower"], 0)
        (self.root / "usage" / "tasks" / ("f" * 64 + ".json")).write_bytes(b"{")
        report = self.run_cli("task-report", *cohort)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["corrupt_records"], 1)
        self.assertIsNone(report["adoption"]["upper"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
