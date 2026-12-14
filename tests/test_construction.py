import copy
import json
import tempfile
import unittest
from pathlib import Path

from scripts import construction


ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "config" / "construction" / "functional_topology.json"
TARGET_IDENTITY = {
    "uname_a": "QNX noname 8.0.0 x86pc x86_64",
    "sysname": "QNX",
    "release": "8.0.0",
    "verified_qnx_8_0": True,
}


def native_fixture(spec, run_id="kp4a-test000000"):
    records = []
    timestamp = 1_000_000
    components = {component["id"]: component for component in spec["components"]}
    mutex_protocol = ("PTHREAD_PRIO_INHERIT"
                      if spec["resources"][0]["priority_protocol"] == "inherit"
                      else "PTHREAD_PRIO_NONE")
    for component_id, component in components.items():
        for event_name in ("WORKER_CREATE", "WORKER_READY", "SCHED_OBSERVED", "WORKER_RELEASED"):
            records.append({
                "schema_version": 2,
                "record_type": "event",
                "run_id": run_id,
                "worker_id": component_id,
                "event": event_name,
                "t_ns": timestamp,
                "requested_priority": component["priority"],
                "actual_priority": component["priority"],
                "policy": component["scheduling_policy"],
                "detail": component["scheduling_policy"] if event_name == "SCHED_OBSERVED" else "ok",
                "value": 0,
                "duration_ns": 0,
            })
            timestamp += 100
    for event_name, worker_id in (
        ("MESSAGE_RECEIVED", "loop_sink"), ("MESSAGE_RECEIVED", "formula_sink"),
        ("MESSAGE_REPLY", "loop_sink"), ("MESSAGE_REPLY", "formula_sink"),
        ("IPC_COMPLETE", "loop_calc"), ("IPC_COMPLETE", "formula_calc"),
    ):
        records.append({
            "schema_version": 2,
            "record_type": "event",
            "run_id": run_id,
            "worker_id": worker_id,
            "event": event_name,
            "t_ns": timestamp,
            "requested_priority": components[worker_id]["priority"],
            "actual_priority": components[worker_id]["priority"],
            "policy": components[worker_id]["scheduling_policy"],
            "detail": "ok",
            "value": 0,
            "duration_ns": 0,
        })
        timestamp += 100
    for event_name, detail, value in (
        ("RESOURCE_CONFIGURED", mutex_protocol, 1),
        ("CHANNELS_CREATED", "loop_result+formula_result", 2),
    ):
        records.append({
            "schema_version": 2,
            "record_type": "event",
            "run_id": run_id,
            "worker_id": "engine",
            "event": event_name,
            "t_ns": timestamp,
            "requested_priority": -1,
            "actual_priority": -1,
            "policy": "SCHED_RR",
            "detail": detail,
            "value": value,
            "duration_ns": 0,
        })
        timestamp += 100
    for component_id in components:
        records.append({
            "schema_version": 2,
            "record_type": "event",
            "run_id": run_id,
            "worker_id": component_id,
            "event": "WORKER_COMPLETE",
            "t_ns": timestamp,
            "requested_priority": components[component_id]["priority"],
            "actual_priority": components[component_id]["priority"],
            "policy": components[component_id]["scheduling_policy"],
            "detail": "ok",
            "value": 0,
            "duration_ns": 0,
        })
        timestamp += 100
    records.append({
        "schema_version": 2,
        "record_type": "event",
        "run_id": run_id,
        "worker_id": "engine",
        "event": "WORKLOAD_COMPLETE",
        "t_ns": timestamp,
        "requested_priority": -1,
        "actual_priority": -1,
        "policy": "UNKNOWN",
        "detail": "ok",
        "value": 6,
        "duration_ns": 0,
    })
    result = {
        "schema_version": 2,
        "record_type": "functional_result",
        "run_id": run_id,
        "range_end": spec["locked_inputs"]["sequence"]["end"],
        "expected": spec["locked_inputs"]["expected_sum"]["value"],
        "iterative": spec["locked_inputs"]["expected_sum"]["value"],
        "formula": spec["locked_inputs"]["expected_sum"]["value"],
        "equivalent": True,
        "worker_count": len(components),
        "endpoint_count": 2,
        "shared_resource": "checksum_slots",
        "event_overflow": False,
    }
    return "\n".join(json.dumps(record) for record in [*records, result])


class ConstructionSpecTests(unittest.TestCase):
    def setUp(self):
        self.spec = construction.load_spec(SPEC_PATH)

    def test_reference_topology_is_bounded_and_native_runner_supported(self):
        self.assertEqual(len(self.spec["components"]), 6)
        self.assertEqual(len(self.spec["endpoints"]), 2)
        self.assertEqual(len(self.spec["resources"]), 1)

    def test_rejects_unknown_fields_unsafe_priorities_and_unknown_operations(self):
        invalid_specs = []
        unknown_field = copy.deepcopy(self.spec)
        unknown_field["shell"] = "not allowed"
        invalid_specs.append(unknown_field)
        unsafe_priority = copy.deepcopy(self.spec)
        unsafe_priority["components"][0]["priority"] = 51
        invalid_specs.append(unsafe_priority)
        unknown_operation = copy.deepcopy(self.spec)
        unknown_operation["components"][0]["operations"][0]["op"] = "execute_source"
        invalid_specs.append(unknown_operation)
        malformed_list = copy.deepcopy(self.spec)
        malformed_list["components"][0]["start_after"] = [{}]
        invalid_specs.append(malformed_list)
        for invalid in invalid_specs:
            with self.subTest(invalid=invalid):
                with self.assertRaises(construction.ConstructionError):
                    construction.validate_spec(invalid)

    def test_rejects_modified_locked_inputs_and_native_topology(self):
        changed_input = copy.deepcopy(self.spec)
        changed_input["locked_inputs"]["sequence"]["end"] += 1
        with self.assertRaises(construction.ConstructionError):
            construction.validate_spec(changed_input)
        altered_operation = copy.deepcopy(self.spec)
        altered_operation["components"][0]["operations"][0]["output_id"] = "untrusted_result"
        with self.assertRaises(construction.ConstructionError):
            construction.validate_spec(altered_operation)
        changed_connection = copy.deepcopy(self.spec)
        changed_connection["endpoints"][0]["server"] = "formula_sink"
        with self.assertRaises(construction.ConstructionError):
            construction.validate_spec(changed_connection)

    def test_rejects_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "duplicate.json"
            path.write_text('{"schema_version":2,"schema_version":2}', encoding="utf-8")
            with self.assertRaises(construction.ConstructionError):
                construction.load_spec(path)

    def test_rejects_dependency_cycles(self):
        cyclic = copy.deepcopy(self.spec)
        cyclic["components"][0]["start_after"] = ["formula_calc"]
        cyclic["components"][1]["start_after"] = ["loop_calc"]
        with self.assertRaisesRegex(construction.ConstructionError, "acyclic"):
            construction.validate_spec(cyclic)


class ConstructionEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.spec = construction.load_spec(SPEC_PATH)

    def test_only_complete_observed_native_evidence_passes(self):
        output = native_fixture(self.spec)
        result = construction.evaluate_native_output(
            self.spec, "kp4a-test000000", output, TARGET_IDENTITY)
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["objectives"][0]["passed"])

    def test_mutex_protocol_is_checked_against_native_configuration_event(self):
        no_inherit = copy.deepcopy(self.spec)
        no_inherit["workload_id"] = "checksum_noinherit"
        no_inherit["resources"][0]["priority_protocol"] = "none"
        no_inherit = construction.validate_spec(no_inherit)
        result = construction.evaluate_native_output(
            no_inherit, "kp4a-test000000", native_fixture(no_inherit), TARGET_IDENTITY)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["observed_mutex_protocol"], "PTHREAD_PRIO_NONE")

    def test_functional_mismatch_fails_without_incomplete_execution(self):
        output = native_fixture(self.spec)
        records = [json.loads(line) for line in output.splitlines()]
        records[-1]["formula"] -= 1
        result = construction.evaluate_native_output(
            self.spec, "kp4a-test000000",
            "\n".join(json.dumps(record) for record in records), TARGET_IDENTITY)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["execution_validity"], "VALID")
        self.assertFalse(result["objectives"][0]["passed"])

    def test_incomplete_telemetry_is_inconclusive(self):
        output = native_fixture(self.spec)
        records = [json.loads(line) for line in output.splitlines()]
        records = [record for record in records
                   if not (record.get("event") == "WORKER_COMPLETE" and
                           record.get("worker_id") == "observer")]
        result = construction.evaluate_native_output(
            self.spec, "kp4a-test000000",
            "\n".join(json.dumps(record) for record in records), TARGET_IDENTITY)
        self.assertEqual(result["status"], "INCONCLUSIVE")
        self.assertEqual(result["execution_validity"], "INCOMPLETE")

    def test_malformed_native_event_is_rejected_as_incomplete_evidence(self):
        records = [json.loads(line) for line in native_fixture(self.spec).splitlines()]
        records[0]["t_ns"] = "not-a-monotonic-timestamp"
        with self.assertRaises(construction.ConstructionError) as raised:
            construction.evaluate_native_output(
                self.spec, "kp4a-test000000",
                "\n".join(json.dumps(record) for record in records), TARGET_IDENTITY)
        self.assertEqual(raised.exception.exit_code, 3)


if __name__ == "__main__":
    unittest.main()