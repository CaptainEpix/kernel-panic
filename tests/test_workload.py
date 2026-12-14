import copy
import json
import tempfile
from threading import Event
import unittest
from pathlib import Path
from unittest import mock

from scripts import phase0, workload

from scripts.workload import (
    WorkloadCancelled,
    WorkloadError,
    _ensure_native_build,
    _native_command,
    _pairs_without_duplicates,
    _cleanup_remote_trial,
    _probe_live_ipc_server,
    _retrieve_remote_trial_logs,
    _wait_for_process,
    aggregate_trials,
    evaluate,
    load_spec,
    parse_event_lines,
    run_native,
    validate_spec,
)


ROOT = Path(__file__).resolve().parents[1]
WORKLOAD_CONFIGS = ROOT / "config" / "workloads"
FIXTURES = Path(__file__).parent / "fixtures"


def synthetic_events(spec, fixture):
    timestamp = fixture["start_ns"]
    events = []
    order = fixture["completion_order"]
    worker_by_id = {worker["id"]: worker for worker in spec["workers"]}
    for worker_id in order:
        worker = worker_by_id[worker_id]
        for event_name in ("WORKER_CREATE", "WORKER_READY", "SCHED_OBSERVED", "CPU_START"):
            events.append({
                "schema_version": 1,
                "run_id": fixture["run_id"],
                "worker_id": worker_id,
                "event": event_name,
                "t_ns": timestamp,
                "requested_priority": worker["priority"],
                "actual_priority": worker["priority"],
                "policy": worker["scheduling_policy"],
                "detail": "fixture",
            })
            timestamp += 10
        for event_name in ("CPU_COMPLETE", "WORKER_COMPLETE"):
            events.append({
                "schema_version": 1,
                "run_id": fixture["run_id"],
                "worker_id": worker_id,
                "event": event_name,
                "t_ns": timestamp,
                "requested_priority": worker["priority"],
                "actual_priority": worker["priority"],
                "policy": worker["scheduling_policy"],
                "detail": "ok",
            })
            timestamp += 10
    events.append({
        "schema_version": 1,
        "run_id": fixture["run_id"],
        "worker_id": "engine",
        "event": "WORKLOAD_COMPLETE",
        "t_ns": timestamp,
        "requested_priority": -1,
        "actual_priority": 10,
        "policy": "SCHED_FIFO",
        "detail": "ok",
    })
    return events


class WorkloadSpecTests(unittest.TestCase):
    def test_all_reference_configurations_validate(self):
        for path in sorted(WORKLOAD_CONFIGS.glob("*.json")):
            with self.subTest(path=path.name):
                self.assertEqual(load_spec(path)["schema_version"], 1)

    def test_strictly_rejects_unknown_fields_unsafe_priorities_and_unknown_operations(self):
        spec = load_spec(WORKLOAD_CONFIGS / "scheduling_priority.json")
        extra_field = copy.deepcopy(spec)
        extra_field["shell"] = "not allowed"
        unsafe_priority = copy.deepcopy(spec)
        unsafe_priority["workers"][0]["priority"] = 63
        unknown_operation = copy.deepcopy(spec)
        unknown_operation["workers"][0]["operations"][0]["op"] = "execute"
        for invalid in (extra_field, unsafe_priority, unknown_operation):
            with self.subTest(invalid=invalid):
                with self.assertRaises(WorkloadError):
                    validate_spec(invalid)

    def test_rejects_duplicate_json_object_keys(self):
        with self.assertRaises(ValueError):
            json.loads('{"schema_version":1,"schema_version":1}',
                       object_pairs_hook=_pairs_without_duplicates)

    def test_rejects_boolean_duration_duplicate_ids_and_dependency_cycle(self):
        base = load_spec(WORKLOAD_CONFIGS / "scheduling_priority.json")
        bad_duration = copy.deepcopy(base)
        bad_duration["duration_limit_ms"] = True
        duplicate = copy.deepcopy(base)
        duplicate["workers"][1]["id"] = duplicate["workers"][0]["id"]
        cyclic = copy.deepcopy(base)
        cyclic["workers"][0]["depends_on"] = [cyclic["workers"][1]["id"]]
        cyclic["workers"][1]["depends_on"] = [cyclic["workers"][0]["id"]]
        for invalid in (bad_duration, duplicate, cyclic):
            with self.subTest(invalid=invalid):
                with self.assertRaises(WorkloadError):
                    validate_spec(invalid)

    def test_native_command_contains_only_validated_declarative_values(self):
        spec = load_spec(WORKLOAD_CONFIGS / "scheduling_priority.json")
        command = _native_command(spec, "run-01")
        self.assertEqual(command[0], "schedule")
        self.assertIn("worker_high", command)
        self.assertNotIn("sh", command)


class WorkloadEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.spec = load_spec(WORKLOAD_CONFIGS / "scheduling_priority.json")

    def test_pass_fixture_is_evaluated_from_observed_events(self):
        fixture = json.loads((FIXTURES / "evaluation_pass.json").read_text(encoding="utf-8"))
        result = evaluate(self.spec, synthetic_events(self.spec, fixture))
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["execution_validity"], "VALID")
        self.assertEqual(result["puzzle_satisfaction"], "SATISFIED")
        self.assertIsNotNone(result["performance_metrics"]["elapsed_ns"])

    def test_fail_fixture_does_not_pass_from_configuration_alone(self):
        fixture = json.loads((FIXTURES / "evaluation_fail.json").read_text(encoding="utf-8"))
        result = evaluate(self.spec, synthetic_events(self.spec, fixture))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["puzzle_satisfaction"], "NOT_SATISFIED")
        order_result = next(item for item in result["objectives"]
                            if item["type"] == "completion_order")
        self.assertFalse(order_result["passed"])
        self.assertEqual(evaluate(self.spec, [])["status"], "INCONCLUSIVE")

    def test_distinguishes_infrastructure_error_and_incomplete_telemetry(self):
        infra = evaluate(self.spec, [], "target unreachable")
        incomplete = evaluate(self.spec, synthetic_events(self.spec, {
            "run_id": "fixture-partial", "completion_order": ["worker_high"],
            "start_ns": 1000000000,
        }))
        self.assertEqual(infra["status"], "INFRASTRUCTURE_ERROR")
        self.assertEqual(incomplete["status"], "INCONCLUSIVE")

    def test_complete_execution_error_fails_objective_without_becoming_inconclusive(self):
        fixture = json.loads((FIXTURES / "evaluation_pass.json").read_text(encoding="utf-8"))
        events = synthetic_events(self.spec, fixture)
        events.insert(-1, {
            "schema_version": 1,
            "run_id": fixture["run_id"],
            "worker_id": "worker_low",
            "event": "WORKER_ERROR",
            "t_ns": fixture["start_ns"] + 100,
            "requested_priority": 20,
            "actual_priority": 20,
            "policy": "SCHED_FIFO",
            "detail": "injected_fixture_error",
        })
        result = evaluate(self.spec, events)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["execution_validity"], "INVALID")
        self.assertFalse(next(item for item in result["objectives"]
                              if item["type"] == "no_unexpected_errors")["passed"])

    def test_rejects_malformed_and_wrong_run_telemetry(self):
        with self.assertRaises(WorkloadError):
            parse_event_lines('{"bad":]\n')
        valid = synthetic_events(self.spec, json.loads(
            (FIXTURES / "evaluation_pass.json").read_text(encoding="utf-8")))
        with self.assertRaises(WorkloadError):
            parse_event_lines("\n".join(json.dumps(event) for event in valid), "other-run")

    def test_aggregate_reports_each_outcome_separately(self):
        statuses = ["PASS", "FAIL", "INCONCLUSIVE", "INFRASTRUCTURE_ERROR"]
        results = [{"status": status, "performance_metrics": {"elapsed_ns": 100 + index}}
                   for index, status in enumerate(statuses)]
        summary = aggregate_trials(results)
        self.assertEqual(summary["trial_count"], 4)
        self.assertEqual(summary["counts"], {status: 1 for status in sorted(statuses)})


class NativeRunnerSafetyTests(unittest.TestCase):
    def test_build_cache_reuses_only_an_unchanged_source_fingerprint(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as temporary:
            workspace = Path(temporary)
            source = workspace / "engine.c"
            header = workspace / "protocol.h"
            compiler = workspace / "qcc.exe"
            output_dir = workspace / "build"
            cache_file = workspace / "native-build.json"
            source.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            header.write_text("#define PROTOCOL_VERSION 1\n", encoding="utf-8")
            compiler.write_bytes(b"compiler placeholder")

            def fake_build(_config):
                output_dir.mkdir(exist_ok=True)
                (output_dir / "engine").write_bytes(b"native executable")

            with mock.patch.object(phase0, "compiler_or_fail", return_value=str(compiler)), \
                    mock.patch.object(phase0, "build", side_effect=fake_build) as build:
                self.assertFalse(_ensure_native_build(
                    {}, cache_file, (source, header), output_dir))
                self.assertTrue(_ensure_native_build(
                    {}, cache_file, (source, header), output_dir))
                (output_dir / "engine").write_bytes(b"altered executable")
                self.assertFalse(_ensure_native_build(
                    {}, cache_file, (source, header), output_dir))
                source.write_text("int main(void) { return 1; }\n", encoding="utf-8")
                self.assertFalse(_ensure_native_build(
                    {}, cache_file, (source, header), output_dir))

            self.assertEqual(build.call_count, 3)

    def test_cancelled_native_run_is_inconclusive_and_cleans_only_run_pids(self):
        spec = load_spec(WORKLOAD_CONFIGS / "scheduling_priority.json")
        cancellation = Event()
        cleanup_calls = []

        def cancel_during_collection(*args):
            args[-2].set()
            raise WorkloadCancelled("test cancellation", 3)

        def fake_cleanup(*args):
            cleanup_calls.append(args[3:])
            return {"workload.pid": "terminated", "client.pid": "absent",
                    "server.pid": "absent"}

        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as temporary:
            output_root = Path(temporary)
            with mock.patch.object(workload, "ROOT", output_root), \
                    mock.patch.object(workload, "_ensure_native_build", return_value=True), \
                    mock.patch.object(workload, "_collect_trial", side_effect=cancel_during_collection), \
                    mock.patch.object(workload, "_remote_command", return_value=""), \
                    mock.patch.object(workload, "_cleanup_remote_trial", side_effect=fake_cleanup), \
                    mock.patch.object(workload, "_retrieve_remote_trial_logs", return_value={
                        "events.jsonl": None, "stderr.log": None,
                        "server.log": "READY pid=4321 chid=1", "client.log": None,
                        "server.ready": "4321 1"}), \
                    mock.patch.object(phase0, "load_config", return_value={
                        "remote_base_dir": "/tmp/kernel-panic-test"}), \
                    mock.patch.object(phase0, "require_target_config",
                                      return_value=("qnx-target", "tester", "identity", None)), \
                    mock.patch.object(phase0, "wait_for_target_identity",
                                      return_value=({"sysname": "QNX", "release": "8.0.0",
                                                     "uname_a": "QNX test-target 8.0.0",
                                                     "verified_qnx_8_0": True}, "verified")), \
                    mock.patch.object(phase0, "command_timeout", return_value=5), \
                    mock.patch.object(phase0, "scp_upload_many"):
                result = run_native(spec, Path("unused-config.json"), 1, cancellation)
            cleanup_log = json.loads((output_root / "artifacts" / "workloads" /
                                      result["run_id"] / "cleanup.log").read_text(encoding="utf-8"))

        self.assertTrue(result["cancelled"])
        self.assertTrue(result["cleanup_verified"])
        self.assertIsNone(result["infrastructure_error"])
        self.assertEqual(result["trials"][-1]["status"], "INCONCLUSIVE")
        self.assertTrue(result["trials"][-1]["native_execution"])
        self.assertTrue(result["trials"][-1]["target_identity"]["verified_qnx_8_0"])
        self.assertEqual(result["trials"][-1]["execution_validity"], "INCOMPLETE")
        self.assertGreaterEqual(len(cleanup_calls), 1)
        self.assertTrue(all(call[1].startswith("r") for call in cleanup_calls))
        self.assertTrue(any(item.get("source") == "cancel_watchdog" and
                            item.get("pid_file") == "workload.pid" and
                            item.get("action") == "terminated"
                            for item in cleanup_log["actions"]))

    def test_wait_loop_honors_an_already_requested_cancel(self):
        cancellation = Event()
        cancellation.set()
        with mock.patch.object(workload, "_read_remote_file") as read_file:
            with self.assertRaises(WorkloadCancelled):
                _wait_for_process("target", "identity", None, "/tmp/run", "workload.pid",
                                  "events.jsonl", "run-id", 1, 5, cancellation)
        read_file.assert_not_called()

    def test_ipc_live_probe_is_run_scoped_and_rejects_untrusted_identifiers(self):
        with mock.patch.object(workload, "_remote_command", return_value="LIVE 4321\n") as remote:
            self.assertEqual(_probe_live_ipc_server(
                "target", "identity", None, "/tmp/workload-r123/trial-001", "r123-001", 5), "4321")
        command = remote.call_args.args[3]
        self.assertIn("server.ready", command)
        self.assertIn("pidin -p", command)
        self.assertIn("r123-001", command)
        self.assertNotIn("kill -STOP", command)

        with mock.patch.object(workload, "_remote_command", return_value="LIVE 4321\n") as remote:
            self.assertEqual(_probe_live_ipc_server(
                "target", "identity", None, "/tmp/workload-r123/trial-001", "r123-001", 5,
                suspend_for_cancel=True), "4321")
        self.assertIn("kill -STOP", remote.call_args.args[3])

        with mock.patch.object(workload, "_remote_command") as remote:
            with self.assertRaises(WorkloadError):
                _probe_live_ipc_server(
                    "target", "identity", None, "/tmp/workload", "id;killall", 5)
        remote.assert_not_called()

    def test_batch_cleanup_is_pid_and_run_id_scoped(self):
        response = "workload.pid=terminated\nclient.pid=absent\nserver.pid=stale_pid\n"
        with mock.patch.object(workload, "_remote_command", return_value=response) as remote:
            actions = _cleanup_remote_trial(
                "target", "identity", None, "/tmp/workload-r123/trial-001", "r123-001", 5)
        self.assertEqual(actions, {"workload.pid": "terminated", "client.pid": "absent",
                                   "server.pid": "stale_pid"})
        self.assertEqual(remote.call_count, 1)
        command = remote.call_args.args[3]
        self.assertIn("pidin -p", command)
        self.assertIn("kill -TERM", command)
        self.assertIn("kill -CONT", command)
        self.assertIn("kill -KILL", command)
        self.assertIn("r123-001", command)
        self.assertNotIn("killall", command)

        with mock.patch.object(workload, "_remote_command") as remote:
            with self.assertRaises(WorkloadError):
                _cleanup_remote_trial(
                    "target", "identity", None, "/tmp/workload", "id;killall", 5)
        remote.assert_not_called()

    def test_batched_log_retrieval_preserves_content_and_missing_files(self):
        response = (
            "__KP_LOG_BEGIN_events.jsonl__\n{\"event\":\"CPU_START\"}\n\n"
            "__KP_LOG_END_events.jsonl__\n"
            "__KP_LOG_BEGIN_stderr.log__\n__KP_MISSING__\n__KP_LOG_END_stderr.log__\n"
            "__KP_LOG_BEGIN_server.log__\nserver output\n\n__KP_LOG_END_server.log__\n"
            "__KP_LOG_BEGIN_client.log__\n__KP_MISSING__\n__KP_LOG_END_client.log__\n"
            "__KP_LOG_BEGIN_server.ready__\n__KP_MISSING__\n__KP_LOG_END_server.ready__\n"
        )
        with mock.patch.object(workload, "_remote_command", return_value=response) as remote:
            logs = _retrieve_remote_trial_logs(
                "target", "identity", None, "/tmp/workload-r123/trial-001", 5)
        self.assertEqual(logs["events.jsonl"], '{"event":"CPU_START"}\n')
        self.assertIsNone(logs["stderr.log"])
        self.assertEqual(logs["server.log"], "server output\n")
        self.assertEqual(remote.call_count, 1)


if __name__ == "__main__":
    unittest.main()