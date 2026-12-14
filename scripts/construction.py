"""Validate and run the bounded Phase 4A native construction prototype."""

from __future__ import annotations

import argparse
import json
import shlex
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from . import phase0, workload
except ImportError:  # Running as `python scripts/construction.py`.
    import phase0
    import workload


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "config" / "construction" / "functional_topology.json"
NATIVE_SOURCE = ROOT / "native" / "construction_prototype.c"
NATIVE_BINARY = ROOT / "build" / "construction_prototype"
ARTIFACT_ROOT = ROOT / "artifacts" / "phase4a" / "runs"
MAX_SPEC_BYTES = 32768
MAX_COMPONENTS = 8
MAX_OPERATIONS = 8
SAFE_PRIORITY = (10, 50)
LOCKED_SEQUENCE = {"id": "integer_sequence", "start": 1, "end": 2_000_000}
LOCKED_EXPECTED_SUM = {"id": "locked_total", "value": 2_000_001_000_000}
PROTOTYPE_COMPONENTS = (
    "loop_calc", "formula_calc", "loop_sink", "formula_sink", "verifier", "observer",
)
OPERATION_KEYS = {
    "sum_range": {"op", "input_id", "output_id"},
    "arithmetic_series_sum": {"op", "input_id", "output_id"},
    "ipc_send": {"op", "endpoint_id", "value_id"},
    "ipc_receive": {"op", "endpoint_id", "output_id"},
    "ipc_reply": {"op", "endpoint_id"},
    "mutex_lock": {"op", "resource_id"},
    "mutex_unlock": {"op", "resource_id"},
    "store_result": {"op", "value_id", "slot_id"},
    "compare_outputs": {"op", "left_id", "right_id", "expected_id"},
    "bounded_work": {"op", "units"},
}
OBJECTIVE_KEYS = {
    "functional_outputs": {"type", "outputs", "expected_input_id"},
    "all_components_complete": {"type"},
    "all_messages_replied": {"type"},
    "no_unexpected_errors": {"type"},
    "completion_order": {"type", "components"},
}


class ConstructionError(Exception):
    """An expected prototype validation, execution, or infrastructure failure."""

    def __init__(self, message: str, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _exact_keys(value: Any, keys: set[str], context: str) -> None:
    if not isinstance(value, dict):
        raise ConstructionError(f"{context} must be an object")
    missing, extra = keys - value.keys(), value.keys() - keys
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(sorted(missing)))
        if extra:
            parts.append("unknown " + ", ".join(sorted(extra)))
        raise ConstructionError(f"{context}: {'; '.join(parts)}")


def _integer(value: Any, minimum: int, maximum: int, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ConstructionError(f"{context} must be an integer from {minimum} to {maximum}")
    return value


def _identifier(value: Any, context: str) -> str:
    if not isinstance(value, str) or not workload.IDENTIFIER.fullmatch(value):
        raise ConstructionError(f"{context} must be a safe identifier")
    return value


def load_spec(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_SPEC_BYTES:
            raise ConstructionError(f"system workload exceeds {MAX_SPEC_BYTES} bytes")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_without_duplicates)
    except ConstructionError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as error:
        raise ConstructionError(f"cannot load system workload: {error}") from error
    return validate_spec(value)


def _check_dependency_graph(components: dict[str, dict[str, Any]]) -> None:
    active: set[str] = set()
    complete: set[str] = set()

    def visit(component_id: str) -> None:
        if component_id in active:
            raise ConstructionError("component start dependencies must be acyclic")
        if component_id in complete:
            return
        active.add(component_id)
        for dependency in components[component_id]["start_after"]:
            if dependency not in components:
                raise ConstructionError(f"unknown start dependency {dependency!r}")
            if dependency == component_id:
                raise ConstructionError("a component cannot depend on itself")
            visit(dependency)
        active.remove(component_id)
        complete.add(component_id)

    for component_id in components:
        visit(component_id)


def validate_spec(value: Any) -> dict[str, Any]:
    top_keys = {"schema_version", "workload_id", "duration_limit_ms", "locked_inputs",
                "components", "endpoints", "resources", "objectives"}
    _exact_keys(value, top_keys, "system workload")
    if value["schema_version"] != 2 or isinstance(value["schema_version"], bool):
        raise ConstructionError("schema_version must equal 2")
    _identifier(value["workload_id"], "workload_id")
    _integer(value["duration_limit_ms"], 100, 20000, "duration_limit_ms")

    locked = value["locked_inputs"]
    _exact_keys(locked, {"sequence", "expected_sum"}, "locked_inputs")
    _exact_keys(locked["sequence"], {"id", "start", "end"}, "locked_inputs.sequence")
    _identifier(locked["sequence"]["id"], "locked sequence id")
    start = _integer(locked["sequence"]["start"], 0, 1_000_000, "sequence.start")
    end = _integer(locked["sequence"]["end"], max(1, start), 5_000_000, "sequence.end")
    _exact_keys(locked["expected_sum"], {"id", "value"}, "locked_inputs.expected_sum")
    _identifier(locked["expected_sum"]["id"], "expected_sum.id")
    expected = _integer(locked["expected_sum"]["value"], 0, 9_223_372_036_854_775_807,
                        "expected_sum.value")
    if expected != ((start + end) * (end - start + 1)) // 2:
        raise ConstructionError("locked expected_sum does not match the locked sequence")

    component_values = value["components"]
    if not isinstance(component_values, list) or not 2 <= len(component_values) <= MAX_COMPONENTS:
        raise ConstructionError(f"components must contain 2..{MAX_COMPONENTS} entries")
    components: dict[str, dict[str, Any]] = {}
    output_producers: set[str] = set()
    for index, component in enumerate(component_values):
        context = f"components[{index}]"
        _exact_keys(component, {"id", "kind", "priority", "scheduling_policy",
                                 "start_after", "operations"}, context)
        component_id = _identifier(component["id"], context + ".id")
        if component_id in components:
            raise ConstructionError(f"duplicate component id {component_id!r}")
        if not isinstance(component["kind"], str) or component["kind"] not in {"thread", "process"}:
            raise ConstructionError(f"{context}.kind is unsupported")
        _integer(component["priority"], *SAFE_PRIORITY, context + ".priority")
        if not isinstance(component["scheduling_policy"], str) or \
                component["scheduling_policy"] not in {"SCHED_FIFO", "SCHED_RR"}:
            raise ConstructionError(f"{context}.scheduling_policy is unsupported")
        dependencies = component["start_after"]
        if not isinstance(dependencies, list):
            raise ConstructionError(f"{context}.start_after must be an array")
        for dependency in dependencies:
            _identifier(dependency, context + ".start_after item")
        if len(set(dependencies)) != len(dependencies):
            raise ConstructionError(f"{context}.start_after must be a unique array")
        operations = component["operations"]
        if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
            raise ConstructionError(f"{context}.operations must contain 1..{MAX_OPERATIONS} entries")
        for operation_index, operation in enumerate(operations):
            op_context = f"{context}.operations[{operation_index}]"
            if not isinstance(operation, dict) or not isinstance(operation.get("op"), str):
                raise ConstructionError(f"{op_context} must name a supported operation")
            operation_type = operation["op"]
            if operation_type not in OPERATION_KEYS:
                raise ConstructionError(f"{op_context} uses unsupported operation {operation_type!r}")
            _exact_keys(operation, OPERATION_KEYS[operation_type], op_context)
            for key, item in operation.items():
                if key.endswith("_id") or key in {"slot_id", "value_id", "left_id", "right_id"}:
                    _identifier(item, op_context + "." + key)
            if operation_type in {"sum_range", "arithmetic_series_sum"}:
                if operation["input_id"] != locked["sequence"]["id"]:
                    raise ConstructionError(f"{op_context} references an unknown locked input")
                output_id = _identifier(operation["output_id"], op_context + ".output_id")
                if output_id in output_producers:
                    raise ConstructionError(f"duplicate output id {output_id!r}")
                output_producers.add(output_id)
            if operation_type == "ipc_receive":
                output_id = _identifier(operation["output_id"], op_context + ".output_id")
                if output_id in output_producers:
                    raise ConstructionError(f"duplicate output id {output_id!r}")
                output_producers.add(output_id)
            if operation_type == "bounded_work":
                _integer(operation["units"], 1, 2_000_000, op_context + ".units")
        components[component_id] = component
    _check_dependency_graph(components)

    endpoint_values = value["endpoints"]
    if not isinstance(endpoint_values, list) or not 1 <= len(endpoint_values) <= 8:
        raise ConstructionError("endpoints must contain 1..8 entries")
    endpoints: dict[str, dict[str, Any]] = {}
    for index, endpoint in enumerate(endpoint_values):
        context = f"endpoints[{index}]"
        _exact_keys(endpoint, {"id", "transport", "server", "clients"}, context)
        endpoint_id = _identifier(endpoint["id"], context + ".id")
        if endpoint_id in endpoints:
            raise ConstructionError(f"duplicate endpoint id {endpoint_id!r}")
        if not isinstance(endpoint["transport"], str) or endpoint["transport"] != "qnx_msg":
            raise ConstructionError(f"{context}.transport is unsupported")
        server = _identifier(endpoint["server"], context + ".server")
        clients = endpoint["clients"]
        if server not in components or not isinstance(clients, list) or not clients:
            raise ConstructionError(f"{context} must reference a server and at least one client")
        for client in clients:
            _identifier(client, context + ".clients item")
        if len(set(clients)) != len(clients) or server in clients:
            raise ConstructionError(f"{context}.clients must be unique and exclude its server")
        if any(client not in components for client in clients):
            raise ConstructionError(f"{context}.clients references an unknown component")
        endpoints[endpoint_id] = endpoint

    resource_values = value["resources"]
    if not isinstance(resource_values, list) or len(resource_values) > 4:
        raise ConstructionError("resources must contain at most four entries")
    resources: dict[str, dict[str, Any]] = {}
    for index, resource in enumerate(resource_values):
        context = f"resources[{index}]"
        _exact_keys(resource, {"id", "kind", "priority_protocol"}, context)
        resource_id = _identifier(resource["id"], context + ".id")
        if resource_id in resources or not isinstance(resource["kind"], str) or resource["kind"] != "mutex":
            raise ConstructionError(f"{context} has a duplicate id or unsupported resource kind")
        if not isinstance(resource["priority_protocol"], str) or \
                resource["priority_protocol"] not in {"none", "inherit"}:
            raise ConstructionError(f"{context}.priority_protocol is unsupported")
        resources[resource_id] = resource

    all_ids = [value["workload_id"], locked["sequence"]["id"], locked["expected_sum"]["id"],
               *components, *endpoints, *resources]
    if len(all_ids) != len(set(all_ids)):
        raise ConstructionError("workload, input, component, endpoint, and resource identifiers must be unique")

    for component_id, component in components.items():
        for operation in component["operations"]:
            operation_type = operation["op"]
            if operation_type in {"ipc_send", "ipc_receive", "ipc_reply"}:
                endpoint = endpoints.get(operation["endpoint_id"])
                if endpoint is None:
                    raise ConstructionError(f"{component_id} references an unknown endpoint")
                if operation_type == "ipc_send" and component_id not in endpoint["clients"]:
                    raise ConstructionError(f"{component_id} is not a client of {endpoint['id']}")
                if operation_type != "ipc_send" and component_id != endpoint["server"]:
                    raise ConstructionError(f"{component_id} is not the server of {endpoint['id']}")
            if operation_type in {"mutex_lock", "mutex_unlock"} and \
                    operation["resource_id"] not in resources:
                raise ConstructionError(f"{component_id} references an unknown mutex")
            if operation_type == "store_result" and operation["value_id"] not in output_producers:
                raise ConstructionError(f"{component_id} stores an unknown output")
            if operation_type == "compare_outputs":
                if any(output_id not in output_producers
                       for output_id in (operation["left_id"], operation["right_id"])):
                    raise ConstructionError(f"{component_id} compares an unknown output")
                if operation["expected_id"] != locked["expected_sum"]["id"]:
                    raise ConstructionError(f"{component_id} references an unknown locked expected value")

    objectives = value["objectives"]
    if not isinstance(objectives, list) or not 1 <= len(objectives) <= 12:
        raise ConstructionError("objectives must contain 1..12 entries")
    for index, objective in enumerate(objectives):
        context = f"objectives[{index}]"
        if not isinstance(objective, dict) or not isinstance(objective.get("type"), str) or \
                objective.get("type") not in OBJECTIVE_KEYS:
            raise ConstructionError(f"{context} has an unsupported objective type")
        _exact_keys(objective, OBJECTIVE_KEYS[objective["type"]], context)
        if objective["type"] == "functional_outputs":
            outputs = objective["outputs"]
            if not isinstance(outputs, list):
                raise ConstructionError(f"{context}.outputs must be an array")
            for output in outputs:
                _identifier(output, context + ".outputs item")
            if (len(outputs) < 2 or len(outputs) > 4 or len(set(outputs)) != len(outputs) or
                    any(output not in output_producers for output in outputs) or
                    objective["expected_input_id"] != locked["expected_sum"]["id"]):
                raise ConstructionError(f"{context} references invalid functional outputs")
        if objective["type"] == "completion_order":
            order = objective["components"]
            if not isinstance(order, list):
                raise ConstructionError(f"{context}.components must be an array")
            for item in order:
                _identifier(item, context + ".components item")
            if len(order) < 2 or len(set(order)) != len(order) or \
                    any(item not in components for item in order):
                raise ConstructionError(f"{context}.components references an invalid completion order")

    _validate_native_prototype(value)
    return value


def _validate_native_prototype(spec: dict[str, Any]) -> None:
    """Limit this first native runner to the topology actually implemented in C."""
    if spec["locked_inputs"]["sequence"] != LOCKED_SEQUENCE or \
            spec["locked_inputs"]["expected_sum"] != LOCKED_EXPECTED_SUM:
        raise ConstructionError("prototype locked input and expected output are trusted and immutable")
    components = {component["id"]: component for component in spec["components"]}
    if set(components) != set(PROTOTYPE_COMPONENTS):
        raise ConstructionError("this feasibility runner accepts only its six-component prototype topology")
    for component_id, component in components.items():
        if component["kind"] != "thread" or component["start_after"]:
            raise ConstructionError("the native prototype currently supports synchronized threads without extra dependencies")
    policies = {component["scheduling_policy"] for component in components.values()}
    if len(policies) != 1:
        raise ConstructionError("the current native prototype requires one common scheduling policy")
    expected_operations = {
        "loop_calc": [
            {"op": "sum_range", "input_id": "integer_sequence", "output_id": "loop_value"},
            {"op": "ipc_send", "endpoint_id": "loop_result", "value_id": "loop_value"},
        ],
        "formula_calc": [
            {"op": "arithmetic_series_sum", "input_id": "integer_sequence", "output_id": "formula_value"},
            {"op": "ipc_send", "endpoint_id": "formula_result", "value_id": "formula_value"},
        ],
        "loop_sink": [
            {"op": "ipc_receive", "endpoint_id": "loop_result", "output_id": "loop_received"},
            {"op": "mutex_lock", "resource_id": "checksum_slots"},
            {"op": "store_result", "value_id": "loop_received", "slot_id": "loop"},
            {"op": "mutex_unlock", "resource_id": "checksum_slots"},
            {"op": "ipc_reply", "endpoint_id": "loop_result"},
        ],
        "formula_sink": [
            {"op": "ipc_receive", "endpoint_id": "formula_result", "output_id": "formula_received"},
            {"op": "mutex_lock", "resource_id": "checksum_slots"},
            {"op": "store_result", "value_id": "formula_received", "slot_id": "formula"},
            {"op": "mutex_unlock", "resource_id": "checksum_slots"},
            {"op": "ipc_reply", "endpoint_id": "formula_result"},
        ],
        "verifier": [
            {"op": "compare_outputs", "left_id": "loop_received", "right_id": "formula_received",
             "expected_id": "locked_total"},
        ],
        "observer": [{"op": "bounded_work", "units": 50000}],
    }
    for component_id, expected in expected_operations.items():
        if components[component_id]["operations"] != expected:
            raise ConstructionError(f"{component_id} does not match the supported native operation sequence")
    endpoints = {endpoint["id"]: endpoint for endpoint in spec["endpoints"]}
    if endpoints != {
        "loop_result": {"id": "loop_result", "transport": "qnx_msg", "server": "loop_sink", "clients": ["loop_calc"]},
        "formula_result": {"id": "formula_result", "transport": "qnx_msg", "server": "formula_sink", "clients": ["formula_calc"]},
    }:
        raise ConstructionError("the native prototype requires its two declared QNX message endpoints")
    resources = spec["resources"]
    if len(resources) != 1 or resources[0]["id"] != "checksum_slots" or resources[0]["kind"] != "mutex":
        raise ConstructionError("the native prototype requires its checksum_slots mutex")
    if [(item["type"], item.get("outputs")) for item in spec["objectives"]] != [
            ("functional_outputs", ["loop_received", "formula_received"]),
            ("all_components_complete", None),
            ("all_messages_replied", None),
            ("no_unexpected_errors", None)]:
        raise ConstructionError("the native prototype objectives are locked to functional, completion, and IPC evidence")


def _parse_native_output(output: str, expected_run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    events: list[dict[str, Any]] = []
    functional_result: dict[str, Any] | None = None
    for line_number, line in enumerate(output.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise ConstructionError(f"native JSONL line {line_number} is malformed", 3) from error
        if not isinstance(record, dict) or record.get("run_id") != expected_run_id:
            raise ConstructionError(f"native record on line {line_number} has an invalid run id", 3)
        if record.get("schema_version") != 2:
            raise ConstructionError(f"native record on line {line_number} has an unsupported schema", 3)
        if record.get("record_type") == "event":
            required = {"worker_id", "event", "t_ns", "requested_priority", "actual_priority",
                        "policy", "detail", "value", "duration_ns"}
            if required - record.keys():
                raise ConstructionError(f"native event on line {line_number} is incomplete", 3)
            if (not isinstance(record["worker_id"], str) or
                    not workload.IDENTIFIER.fullmatch(record["worker_id"]) or
                    not isinstance(record["event"], str) or not record["event"] or
                    not isinstance(record["policy"], str) or not isinstance(record["detail"], str)):
                raise ConstructionError(f"native event on line {line_number} has invalid text fields", 3)
            for numeric in ("t_ns", "requested_priority", "actual_priority", "value", "duration_ns"):
                if not isinstance(record[numeric], int) or isinstance(record[numeric], bool):
                    raise ConstructionError(f"native event on line {line_number} has invalid {numeric}", 3)
            if record["t_ns"] <= 0 or record["value"] < 0 or record["duration_ns"] < 0:
                raise ConstructionError(f"native event on line {line_number} has invalid measurement", 3)
            events.append(record)
        elif record.get("record_type") == "functional_result":
            if functional_result is not None:
                raise ConstructionError("native output contains multiple functional result records", 3)
            functional_result = record
        else:
            raise ConstructionError(f"native record on line {line_number} has an unknown type", 3)
    return events, functional_result


def _contains_native_start(output: str) -> bool:
    for line in output.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("record_type") == "event" and \
                record.get("event") == "WORKLOAD_START":
            return True
    return False


def evaluate_native_output(spec: dict[str, Any], run_id: str, output: str,
                           target_identity: dict[str, Any]) -> dict[str, Any]:
    events, result = _parse_native_output(output, run_id)
    component_ids = {component["id"] for component in spec["components"]}
    components = {component["id"]: component for component in spec["components"]}
    by_event: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_event.setdefault(event["event"], []).append(event)
    completed = {event["worker_id"] for event in by_event.get("WORKER_COMPLETE", [])
                 if event.get("detail") == "ok"}
    created = {event["worker_id"] for event in by_event.get("WORKER_CREATE", [])}
    ready = {event["worker_id"] for event in by_event.get("WORKER_READY", [])}
    released = {event["worker_id"] for event in by_event.get("WORKER_RELEASED", [])}
    expected_protocol = spec["resources"][0]["priority_protocol"]
    expected_protocol_name = "PTHREAD_PRIO_INHERIT" if expected_protocol == "inherit" else "PTHREAD_PRIO_NONE"
    resource_configured = [event for event in by_event.get("RESOURCE_CONFIGURED", [])
                           if event.get("detail") == expected_protocol_name and event.get("value") == 1]
    channels_created = [event for event in by_event.get("CHANNELS_CREATED", [])
                        if event.get("detail") == "loop_result+formula_result" and event.get("value") == 2]
    observed_priority = {
        event["worker_id"] for event in by_event.get("SCHED_OBSERVED", [])
        if event.get("worker_id") in components and
        event.get("requested_priority") == components[event["worker_id"]]["priority"] and
        event.get("actual_priority") == components[event["worker_id"]]["priority"] and
        event.get("policy") == components[event["worker_id"]]["scheduling_policy"] and
        event.get("detail") == components[event["worker_id"]]["scheduling_policy"]
    }
    complete_evidence = (
        created == component_ids and ready == component_ids and released == component_ids and
        observed_priority == component_ids and completed == component_ids and
        len(resource_configured) == 1 and len(channels_created) == 1 and
        len(by_event.get("WORKLOAD_COMPLETE", [])) == 1 and result is not None and
        target_identity.get("verified_qnx_8_0") is True
    )
    no_errors = not by_event.get("WORKER_ERROR") and not by_event.get("FUNCTION_FAIL") and \
        all(event.get("detail") == "ok" for event in by_event.get("WORKLOAD_COMPLETE", []))
    message_replies = len(by_event.get("MESSAGE_RECEIVED", [])) == 2 and \
        len(by_event.get("MESSAGE_REPLY", [])) == 2 and \
        len(by_event.get("IPC_COMPLETE", [])) == 2
    expected_value = spec["locked_inputs"]["expected_sum"]["value"]
    functional_pass = result is not None and result.get("range_end") == spec["locked_inputs"]["sequence"]["end"] and \
        result.get("expected") == expected_value and result.get("iterative") == expected_value and \
        result.get("formula") == expected_value and result.get("equivalent") is True and \
        result.get("worker_count") == len(component_ids) and result.get("endpoint_count") == 2 and \
        result.get("shared_resource") == "checksum_slots" and result.get("event_overflow") is False
    objectives = [
        {"type": "functional_outputs", "passed": functional_pass,
         "observed": None if result is None else {
             "expected": result.get("expected"), "iterative": result.get("iterative"),
             "formula": result.get("formula"), "equivalent": result.get("equivalent")}},
        {"type": "all_components_complete", "passed": completed == component_ids,
         "completed": sorted(completed), "expected": sorted(component_ids)},
        {"type": "all_messages_replied", "passed": message_replies,
         "receives": len(by_event.get("MESSAGE_RECEIVED", [])),
         "replies": len(by_event.get("MESSAGE_REPLY", [])),
         "client_completions": len(by_event.get("IPC_COMPLETE", []))},
        {"type": "no_unexpected_errors", "passed": no_errors,
         "error_events": len(by_event.get("WORKER_ERROR", [])) +
                         len(by_event.get("FUNCTION_FAIL", []))},
    ]
    if not complete_evidence:
        status, validity = "INCONCLUSIVE", "INCOMPLETE"
    elif all(item["passed"] for item in objectives):
        status, validity = "PASS", "VALID"
    else:
        status, validity = "FAIL", "VALID"
    cpu_durations = {
        event["worker_id"]: event["duration_ns"]
        for event in by_event.get("CPU_COMPLETE", [])
        if event.get("worker_id") in {"loop_calc", "formula_calc"}
    }
    return {
        "status": status,
        "execution_validity": validity,
        "puzzle_satisfaction": "SATISFIED" if status == "PASS" else
                               "NOT_SATISFIED" if status == "FAIL" else "INCONCLUSIVE",
        "native_execution": bool(events) and target_identity.get("verified_qnx_8_0") is True,
        "target_identity": target_identity,
        "objectives": objectives,
        "event_count": len(events),
        "worker_completion_order": [event["worker_id"] for event in sorted(
            by_event.get("WORKER_COMPLETE", []), key=lambda event: event["t_ns"])],
        "worker_events": events,
        "observed_mutex_protocol": resource_configured[0]["detail"] if resource_configured else None,
        "native_channel_count": channels_created[0]["value"] if channels_created else 0,
        "performance_metrics": {
            "iterative_arithmetic_units": spec["locked_inputs"]["sequence"]["end"] -
                                          spec["locked_inputs"]["sequence"]["start"] + 1,
            "formula_arithmetic_units": 3,
            "cpu_duration_ns": cpu_durations,
            "functional_result": result,
        },
        "incomplete_reasons": [] if complete_evidence else ["native topology evidence is incomplete"],
    }


def build_native(config: dict[str, Any]) -> dict[str, Any]:
    compiler = phase0.compiler_or_fail(config)
    if not NATIVE_SOURCE.is_file():
        raise ConstructionError("native construction prototype source is missing")
    NATIVE_BINARY.parent.mkdir(parents=True, exist_ok=True)
    result = phase0.run_qnx_compiler(config, NATIVE_SOURCE, NATIVE_BINARY, timeout=120)
    if result.returncode != 0 or not NATIVE_BINARY.is_file():
        raise ConstructionError(f"QNX qcc could not build the construction prototype: {(result.stdout + result.stderr).strip()}", 4)
    return {"compiler": compiler, "binary": str(NATIVE_BINARY), "target": "gcc_ntox86_64"}


def _run_trial(spec: dict[str, Any], config: dict[str, Any], trial_number: int,
               timeout_ms: int, test_stall_ms: int) -> dict[str, Any]:
    run_id = "kp4a-" + uuid.uuid4().hex[:12]
    local_dir = ARTIFACT_ROOT / run_id
    local_dir.mkdir(parents=True, exist_ok=False)
    phase0.write_text(local_dir / "workload_plan.json",
                      json.dumps(spec, indent=2, sort_keys=True) + "\n")
    stage: dict[str, float] = {"target_identity_check_ms": 0.0, "deployment_ms": 0.0,
                               "native_execution_ms": 0.0, "cleanup_ms": 0.0}
    target_identity: dict[str, Any] | None = None
    destination = identity = known_hosts = None
    remote_root = remote_trial = None
    remote_created = False
    cleanup_status: dict[str, str] = {"workload.pid": "absent", "client.pid": "absent",
                                      "server.pid": "absent"}
    cleanup_error: str | None = None
    native_output = ""
    error_message: str | None = None
    status = "INFRASTRUCTURE_ERROR"
    process_started = False
    command_limit = phase0.command_timeout(config)
    try:
        host, user, identity, known_hosts = phase0.require_target_config(config)
        destination = phase0.target_destination(config, host, user)
        phase0.ensure_vmware_target_started(config)
        started = time.perf_counter()
        target_identity, identity_log = phase0.wait_for_target_identity(
            destination, identity, known_hosts, command_limit,
            phase0.target_ready_timeout(config))
        stage["target_identity_check_ms"] = round((time.perf_counter() - started) * 1000, 3)
        phase0.write_text(local_dir / "target_identity.log", identity_log)

        base = phase0.safe_remote_base(config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
        remote_root = f"{base}/construction-{run_id}"
        remote_trial = f"{remote_root}/trial-001"
        started = time.perf_counter()
        workload._remote_command(destination, identity, known_hosts,
                                 f"mkdir -p {shlex.quote(remote_root)} {shlex.quote(remote_trial)}",
                                 command_limit)
        remote_created = True
        phase0.scp_upload_many([NATIVE_BINARY], destination, identity, known_hosts,
                               remote_root, max(command_limit, 30))
        workload._remote_command(destination, identity, known_hosts,
                                 f"chmod 700 {shlex.quote(remote_root + '/construction_prototype')}",
                                 command_limit)
        stage["deployment_ms"] = round((time.perf_counter() - started) * 1000, 3)

        components = {component["id"]: component for component in spec["components"]}
        priorities = [str(components[component_id]["priority"]) for component_id in PROTOTYPE_COMPONENTS]
        policy = components[PROTOTYPE_COMPONENTS[0]]["scheduling_policy"].removeprefix("SCHED_")
        protocol = spec["resources"][0]["priority_protocol"]
        args = [run_id, *priorities, policy, protocol, str(test_stall_ms)]
        child = ("exec ../construction_prototype " + " ".join(shlex.quote(argument) for argument in args) +
                 " > events.jsonl 2> stderr.log < /dev/null")
        started = time.perf_counter()
        workload._start_detached(destination, identity, known_hosts, remote_trial,
                                 child, command_limit)
        process_started = True
        try:
            native_output = workload._wait_for_process(
                destination, identity, known_hosts, remote_trial,
                "workload.pid", "events.jsonl", run_id,
                max(0.1, timeout_ms / 1000), command_limit)
            status = "PASS"
        except workload.WorkloadError as error:
            if error.exit_code == 3:
                error_message = str(error)
                status = "INCONCLUSIVE"
                native_output = workload._read_remote_file(
                    destination, identity, known_hosts, remote_trial, "events.jsonl", command_limit)
                if native_output == "__MISSING__":
                    native_output = ""
            else:
                raise
        stage["native_execution_ms"] = round((time.perf_counter() - started) * 1000, 3)
        if native_output:
            phase0.write_text(local_dir / "native_output.jsonl", native_output.rstrip() + "\n")
        stderr = workload._read_remote_file(destination, identity, known_hosts,
                                            remote_trial, "stderr.log", command_limit)
        if stderr not in {"__MISSING__", ""}:
            phase0.write_text(local_dir / "native_stderr.log", stderr + "\n")
        if status != "INCONCLUSIVE":
            evaluated = evaluate_native_output(spec, run_id, native_output, target_identity)
            status = evaluated["status"]
        else:
            evaluated = {
                "status": status, "execution_validity": "INCOMPLETE",
                "puzzle_satisfaction": "INCONCLUSIVE", "native_execution": bool(target_identity),
                "target_identity": target_identity, "objectives": [], "event_count": 0,
                "worker_completion_order": [], "worker_events": [],
                "performance_metrics": {}, "incomplete_reasons": [error_message or "native deadline expired"],
            }
    except (phase0.Phase0Error, workload.WorkloadError, ConstructionError) as error:
        error_message = str(error)
        if isinstance(error, phase0.Phase0Error) or getattr(error, "exit_code", 2) == 4:
            status = "INFRASTRUCTURE_ERROR"
        elif isinstance(error, ConstructionError) and error.exit_code == 3:
            status = "INCONCLUSIVE"
        else:
            status = "FAIL"
        evaluated = {
            "status": status,
            "execution_validity": "NOT_RUN" if target_identity is None else "INCOMPLETE",
            "puzzle_satisfaction": "INCONCLUSIVE" if status == "INCONCLUSIVE" else "NOT_EVALUATED",
            "native_execution": bool(process_started and target_identity),
            "target_identity": target_identity,
            "objectives": [], "event_count": 0, "worker_completion_order": [],
            "worker_events": [], "performance_metrics": {},
            "incomplete_reasons": [error_message],
        }
    finally:
        cleanup_started = time.perf_counter()
        if remote_created and destination and identity:
            try:
                cleanup_status = workload._cleanup_remote_trial(
                    destination, identity, known_hosts, remote_trial, run_id, command_limit)
                if remote_root:
                    workload._remote_command(destination, identity, known_hosts,
                                             f"rm -rf {shlex.quote(remote_root)}", command_limit)
            except (phase0.Phase0Error, workload.WorkloadError) as cleanup_failure:
                cleanup_error = str(cleanup_failure)
        stage["cleanup_ms"] = round((time.perf_counter() - cleanup_started) * 1000, 3)
    cleanup_verified = cleanup_error is None and all(
        value in {"absent", "terminated", "stale_pid"} for value in cleanup_status.values())
    if not cleanup_verified:
        evaluated.update({"status": "INFRASTRUCTURE_ERROR", "execution_validity": "NOT_RUN",
                          "puzzle_satisfaction": "NOT_EVALUATED"})
        status = "INFRASTRUCTURE_ERROR"
    result = {
        "result_schema_version": 1,
        "run_id": run_id,
        "workload_id": spec["workload_id"],
        "trial": trial_number,
        "status": status,
        **evaluated,
        "cleanup_verified": cleanup_verified,
        "cleanup_status": cleanup_status,
        "cleanup_error": cleanup_error,
        "error": error_message,
        "stage_timings_ms": stage,
        "native_execution": bool(target_identity and target_identity.get("verified_qnx_8_0") and
                                   _contains_native_start(native_output)),
    }
    phase0.write_text(local_dir / "cleanup.json",
                      json.dumps({"status": cleanup_status, "verified": cleanup_verified,
                                  "error": cleanup_error}, indent=2, sort_keys=True) + "\n")
    phase0.write_text(local_dir / "result.json",
                      json.dumps(result, indent=2, sort_keys=True) + "\n")
    result["artifact_directory"] = str(local_dir.relative_to(ROOT))
    return result


def run_native(spec: dict[str, Any], config_path: Path, trials: int,
               timeout_ms: int | None = None, test_stall_ms: int = 0) -> dict[str, Any]:
    _integer(trials, 1, 20, "trials")
    deadline_ms = spec["duration_limit_ms"] if timeout_ms is None else \
        _integer(timeout_ms, 100, 30000, "timeout_ms")
    _integer(test_stall_ms, 0, 15000, "test_stall_ms")
    config = phase0.load_config(config_path)
    build_started = time.perf_counter()
    build = build_native(config)
    build_ms = round((time.perf_counter() - build_started) * 1000, 3)
    batch_id = "batch-" + uuid.uuid4().hex[:12]
    output_dir = ARTIFACT_ROOT / batch_id
    output_dir.mkdir(parents=True, exist_ok=False)
    results = [_run_trial(spec, config, number, deadline_ms, test_stall_ms)
               for number in range(1, trials + 1)]
    counts = {status: sum(item["status"] == status for item in results)
              for status in ("PASS", "FAIL", "INCONCLUSIVE", "INFRASTRUCTURE_ERROR")}
    elapsed = [item["stage_timings_ms"]["native_execution_ms"] for item in results
               if item["stage_timings_ms"]["native_execution_ms"] > 0]
    summary = {
        "result_schema_version": 1,
        "batch_id": batch_id,
        "workload_id": spec["workload_id"],
        "native_build": build,
        "native_build_ms": build_ms,
        "target_identity_verified_per_trial": all(
            (item.get("target_identity") or {}).get("verified_qnx_8_0") is True for item in results),
        "trial_count": trials,
        "counts": counts,
        "execution_latency_ms": {
            "min": round(min(elapsed), 3) if elapsed else None,
            "median": round(statistics.median(elapsed), 3) if elapsed else None,
            "max": round(max(elapsed), 3) if elapsed else None,
        },
        "trials": results,
    }
    phase0.write_text(output_dir / "result.json",
                      json.dumps(summary, indent=2, sort_keys=True) + "\n")
    summary["artifact_directory"] = str(output_dir.relative_to(ROOT))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    validate_parser = subparsers.add_parser("validate", help="strictly validate a v2 topology specimen")
    validate_parser.add_argument("spec", type=Path, nargs="?", default=DEFAULT_SPEC)
    build_parser = subparsers.add_parser("build", help="cross-compile the native QNX prototype")
    build_parser.add_argument("--config", type=Path, default=phase0.DEFAULT_CONFIG)
    run_parser = subparsers.add_parser("run", help="execute the supported topology on native QNX")
    run_parser.add_argument("spec", type=Path, nargs="?", default=DEFAULT_SPEC)
    run_parser.add_argument("--config", type=Path, default=phase0.DEFAULT_CONFIG)
    run_parser.add_argument("--trials", type=int, default=1)
    run_parser.add_argument("--timeout-ms", type=int)
    run_parser.add_argument("--test-stall-ms", type=int, default=0,
                            help="test-only native delay for external timeout/cleanup verification")
    args = parser.parse_args(argv)
    try:
        if args.action == "validate":
            spec = load_spec(args.spec)
            print(json.dumps({"valid": True, "workload_id": spec["workload_id"],
                              "components": len(spec["components"]),
                              "endpoints": len(spec["endpoints"]),
                              "resources": len(spec["resources"]),
                              "native_runner_support": "six-thread functional topology"}, sort_keys=True))
            return 0
        if args.action == "build":
            print(json.dumps(build_native(phase0.load_config(args.config)), indent=2, sort_keys=True))
            return 0
        spec = load_spec(args.spec)
        summary = run_native(spec, args.config, args.trials,
                             args.timeout_ms, args.test_stall_ms)
        print(json.dumps(summary, indent=2, sort_keys=True))
        counts = summary["counts"]
        if counts["INFRASTRUCTURE_ERROR"]:
            return 4
        if counts["FAIL"]:
            return 1
        if counts["INCONCLUSIVE"]:
            return 3
        return 0
    except (ConstructionError, phase0.Phase0Error, workload.WorkloadError) as error:
        print(f"construction prototype: {error}", file=sys.stderr)
        return getattr(error, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())