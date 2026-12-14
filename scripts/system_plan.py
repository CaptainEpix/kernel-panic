"""Compose, validate, execute, and evaluate bounded Phase 4B QNX system plans."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import statistics
import sys
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:
    from . import game, phase0, workload
except ImportError:  # Running as `python scripts/system_plan.py`.
    import game
    import phase0
    import workload


ROOT = Path(__file__).resolve().parents[1]
PUZZLE_DIR = ROOT / "config" / "puzzles_v2"
PUZZLE_PATH = PUZZLE_DIR / "assignment_01_batch_ledger.json"
SOLUTION_DIR = ROOT / "config" / "solutions_v2"
NATIVE_SOURCE = ROOT / "native" / "system_executor_v2.c"
NATIVE_BINARY = ROOT / "build" / "system_executor_v2"
ARTIFACT_ROOT = ROOT / "artifacts" / "phase4b" / "runs"
PROGRESS_PATH = Path(os.environ.get(
    "KERNEL_PANIC_GAME_V2_PROGRESS", ROOT / ".local" / "game_v2" / "progress.json"))
LOCAL_SOLUTION_DIR = Path(os.environ.get(
    "KERNEL_PANIC_GAME_V2_SOLUTIONS", ROOT / ".local" / "game_v2" / "solutions"))
RECOVERY_PATH = Path(os.environ.get(
    "KERNEL_PANIC_GAME_V2_RECOVERY", ROOT / ".local" / "game_v2" / "recovered_runs.json"))
PENDING_RUNS_PATH = Path(os.environ.get(
    "KERNEL_PANIC_GAME_V2_PENDING_RUNS", ROOT / ".local" / "game_v2" / "pending_runs.json"))
RECORDS_PATH = Path(os.environ.get(
    "KERNEL_PANIC_GAME_V2_RECORDS", ROOT / ".local" / "game_v2" / "optimization_records.json"))
MAX_SOLUTION_BYTES = 32768
MAX_PLAN_BYTES = 32768
MAX_WORKERS = 8
MAX_ENDPOINTS = 8
MAX_RESOURCES = 4
MAX_SHARED_SLOTS = 32
MAX_OPERATIONS_PER_WORKER = 16
MAX_TOTAL_OPERATIONS = 64
MAX_EVENTS = 2048
MAX_DURATION_MS = 20000
MAX_INPUT_END = 1_000_000
MAX_WORK_UNITS = 200_000
FIELD_CONTRACT_START = 7
FINALE_ASSIGNMENT_ID = "harbor_exchange"
MAX_CAMPAIGN_ORDER = 99
PREFLIGHT_TIMEOUT_SECONDS = 150
VMWARE_START_TIMEOUT_SECONDS = 45
ID_PATTERN = workload.IDENTIFIER

OPERATION_KEYS = {
    "load_input": {"op", "input_id", "field", "output_id"},
    "sum_range": {"op", "input_id", "output_id"},
    "arithmetic_series_sum": {"op", "input_id", "output_id"},
    "add_values": {"op", "left_id", "right_id", "output_id"},
    "bounded_work": {"op", "units"},
    "ipc_send": {"op", "endpoint_id", "value_id"},
    "ipc_receive": {"op", "endpoint_id", "output_id"},
    "ipc_reply": {"op", "endpoint_id"},
    "mutex_lock": {"op", "resource_id"},
    "mutex_unlock": {"op", "resource_id"},
    "shared_add": {"op", "resource_id", "slot_id", "value_id"},
    "shared_load": {"op", "resource_id", "slot_id", "output_id"},
    "publish_output": {"op", "output_id", "value_id"},
}
EVENT_NAMES = {
    "WORKLOAD_START", "RESOURCE_CONFIGURED", "CHANNEL_CREATED", "WORKER_CREATE",
    "WORKER_READY", "SCHED_OBSERVED", "WORKER_RELEASED", "DEPENDENCY_WAIT",
    "OP_START", "OP_COMPLETE", "CPU_START", "CPU_COMPLETE", "RESOURCE_UPDATE", "MUTEX_ATTEMPT",
    "MUTEX_ACQUIRED", "MUTEX_RELEASED", "IPC_SEND_ATTEMPT", "MESSAGE_RECEIVED",
    "MESSAGE_REPLY", "IPC_COMPLETE", "FUNCTIONAL_OUTPUT", "WORKER_COMPLETE",
    "WORKER_ERROR", "OPERATION_ERROR", "WORKLOAD_COMPLETE",
}
RESULT_STATUSES = {"PASS", "FAIL", "INCONCLUSIVE", "INFRASTRUCTURE_ERROR"}


@contextmanager
def _native_execution_lock() -> Iterator[None]:
    """Serialize native v2 work and exact-ID recovery for the same local registry."""
    path = PENDING_RUNS_PATH.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SystemPlanError("Another v2 native operation owns the local run registry.", 4) from error
        # Closing the descriptor releases the lock, including after host process exit.
        yield


def _require_clear_run_registry() -> None:
    runs = pending_remote_runs()
    if runs:
        raise SystemPlanError(f"Unverified QNX run {runs[0]} blocks native work; recover that exact run first.", 4)


def _is_generated_run_id(run_id: Any) -> bool:
    return (isinstance(run_id, str) and len(run_id) == 17 and run_id.startswith("kp4b-") and
            all(character in "0123456789abcdef" for character in run_id[5:]))


def pending_remote_runs() -> list[str]:
    if not PENDING_RUNS_PATH.is_file():
        return []
    document = load_json(PENDING_RUNS_PATH, 32768)
    _exact(document, {"schema_version", "run_ids"}, "pending native runs")
    run_ids = document["run_ids"]
    if document["schema_version"] != 1 or not isinstance(run_ids, list) or len(run_ids) > 16 or \
            any(not _is_generated_run_id(run_id) for run_id in run_ids) or len(set(run_ids)) != len(run_ids):
        raise SystemPlanError("pending native-run registry is invalid; inspect the target before retrying", 4)
    return run_ids


def mark_remote_run_pending(run_id: str) -> None:
    if not _is_generated_run_id(run_id):
        raise SystemPlanError("pending registry requires a generated v2 run identifier")
    run_ids = pending_remote_runs()
    if run_id not in run_ids:
        if len(run_ids) >= 16:
            raise SystemPlanError("pending native-run registry is full; recover outstanding runs first", 4)
        run_ids.append(run_id)
    phase0.write_json_state(PENDING_RUNS_PATH, {"schema_version": 1, "run_ids": run_ids})


def clear_remote_run_pending(run_id: str) -> None:
    run_ids = pending_remote_runs()
    if run_id not in run_ids:
        return
    run_ids.remove(run_id)
    phase0.write_json_state(PENDING_RUNS_PATH, {"schema_version": 1, "run_ids": run_ids})


def _remove_remote_run(destination: str, identity: str, known_hosts: str | None,
                       remote_root: str, timeout: int) -> None:
    root = shlex.quote(remote_root)
    workload._remote_command(destination, identity, known_hosts,
                             f"rm -rf {root} && test ! -e {root}", timeout)


class SystemPlanError(Exception):
    """Expected composition, validation, execution, or infrastructure failure."""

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


def _exact(value: Any, keys: set[str], context: str) -> None:
    if not isinstance(value, dict):
        raise SystemPlanError(f"{context} must be an object")
    missing, extra = keys - value.keys(), value.keys() - keys
    if missing or extra:
        errors = []
        if missing:
            errors.append("missing " + ", ".join(sorted(missing)))
        if extra:
            errors.append("unknown " + ", ".join(sorted(extra)))
        raise SystemPlanError(f"{context}: {'; '.join(errors)}")


def _integer(value: Any, low: int, high: int, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise SystemPlanError(f"{context} must be an integer from {low} to {high}")
    return value


def _id(value: Any, context: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise SystemPlanError(f"{context} must be a safe identifier")
    return value


def load_json(path: Path, maximum: int = MAX_SOLUTION_BYTES) -> Any:
    try:
        with path.open("rb") as stream:
            raw = stream.read(maximum + 1)
        if len(raw) > maximum:
            raise SystemPlanError(f"{path.name} exceeds {maximum} bytes")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_without_duplicates)
    except SystemPlanError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError,
            RecursionError) as error:
        raise SystemPlanError(f"cannot load {path.name}: {error}") from error


def load_assignment(path: Path = PUZZLE_PATH) -> dict[str, Any]:
    assignment = load_json(path)
    optional = {"objective_summary", "prerequisites", "contract_revision", "draft_operation_limit"}.intersection(
        assignment) if isinstance(assignment, dict) else set()
    _exact(assignment, {"schema_version", "assignment_id", "campaign_order", "customer", "initial_solution_id", "title", "briefing",
                        "engineering_context", "requirements", "input_cases", "budget",
                        "allowed_operations", "mandatory_objectives", "certification_trials"} | optional,
           "trusted assignment")
    if assignment["schema_version"] != 1 or isinstance(assignment["schema_version"], bool):
        raise SystemPlanError("assignment schema_version must equal 1")
    _id(assignment["assignment_id"], "assignment_id")
    _id(assignment["initial_solution_id"], "initial_solution_id")
    _integer(assignment["campaign_order"], 4, MAX_CAMPAIGN_ORDER, "assignment.campaign_order")
    if "contract_revision" in assignment:
        _integer(assignment["contract_revision"], 2, 99, "contract_revision")
    for key in ("customer", "title", "briefing", "engineering_context"):
        if not isinstance(assignment[key], str) or not assignment[key].strip():
            raise SystemPlanError(f"assignment {key} must be non-empty text")
    if len(assignment["customer"]) > 80:
        raise SystemPlanError("assignment customer must not exceed 80 characters")
    if "objective_summary" in assignment and (
            not isinstance(assignment["objective_summary"], str) or
            not 1 <= len(assignment["objective_summary"].strip()) <= 160):
        raise SystemPlanError("assignment objective_summary must be 1..160 characters of text")
    if "prerequisites" in assignment:
        prerequisites = assignment["prerequisites"]
        if assignment["campaign_order"] < FIELD_CONTRACT_START or not isinstance(prerequisites, list):
            raise SystemPlanError("only field contracts support explicit prerequisites")
        for prerequisite in prerequisites:
            _id(prerequisite, "field contract prerequisite")
        if len(prerequisites) > 8 or len(set(prerequisites)) != len(prerequisites):
            raise SystemPlanError("field contract prerequisites must contain no more than eight distinct IDs")
    budget = assignment["budget"]
    _exact(budget, {"max_components", "max_endpoints", "max_resources", "max_shared_slots", "max_operations_per_worker",
                    "max_total_operations", "max_events", "duration_limit_ms"}, "assignment budget")
    bounds = {"max_components": (1, MAX_WORKERS), "max_endpoints": (0, MAX_ENDPOINTS),
              "max_resources": (0, MAX_RESOURCES), "max_shared_slots": (0, MAX_SHARED_SLOTS),
              "max_operations_per_worker": (1, MAX_OPERATIONS_PER_WORKER),
              "max_total_operations": (1, MAX_TOTAL_OPERATIONS),
              "max_events": (32, MAX_EVENTS), "duration_limit_ms": (100, MAX_DURATION_MS)}
    for name, (low, high) in bounds.items():
        _integer(budget[name], low, high, f"assignment budget.{name}")
    if "draft_operation_limit" in assignment:
        _integer(assignment["draft_operation_limit"], budget["max_total_operations"],
                 MAX_TOTAL_OPERATIONS, "draft_operation_limit")
    _integer(assignment["certification_trials"], 1, 20, "certification_trials")
    if not isinstance(assignment["allowed_operations"], list) or not assignment["allowed_operations"] or \
            any(not isinstance(operation, str) for operation in assignment["allowed_operations"]):
        raise SystemPlanError("allowed_operations must be a non-empty array")
    if len(set(assignment["allowed_operations"])) != len(assignment["allowed_operations"]):
        raise SystemPlanError("allowed_operations must be unique")
    if any(operation not in OPERATION_KEYS for operation in assignment["allowed_operations"]):
        raise SystemPlanError("assignment names an unsupported operation")
    cases = assignment["input_cases"]
    if not isinstance(cases, list) or not 2 <= len(cases) <= 8:
        raise SystemPlanError("assignment must have 2..8 trusted input cases")
    case_ids: set[str] = set()
    for case_index, case in enumerate(cases):
        _exact(case, {"id", "inputs", "expected_outputs"}, f"input_cases[{case_index}]")
        case_id = _id(case["id"], f"input_cases[{case_index}].id")
        if case_id in case_ids:
            raise SystemPlanError("trusted case IDs must be unique")
        case_ids.add(case_id)
        if not isinstance(case["inputs"], list) or not 1 <= len(case["inputs"]) <= 8:
            raise SystemPlanError(f"case {case_id} must have 1..8 trusted inputs")
        input_ids: set[str] = set()
        for input_index, input_item in enumerate(case["inputs"]):
            _exact(input_item, {"id", "start", "end"}, f"case {case_id}.inputs[{input_index}]")
            input_id = _id(input_item["id"], "trusted input id")
            if input_id in input_ids:
                raise SystemPlanError(f"case {case_id} has duplicate input IDs")
            input_ids.add(input_id)
            start = _integer(input_item["start"], 0, MAX_INPUT_END, f"{input_id}.start")
            end = _integer(input_item["end"], start, MAX_INPUT_END, f"{input_id}.end")
            _checked_range_sum(start, end, input_id)
        expected = case["expected_outputs"]
        if not isinstance(expected, dict) or not expected:
            raise SystemPlanError(f"case {case_id}.expected_outputs must be a non-empty object")
        for output_id, output_value in expected.items():
            _id(output_id, f"case {case_id} expected output id")
            _integer(output_value, 0, 9_223_372_036_854_775_807,
                     f"case {case_id}.{output_id}")
    objectives = assignment["mandatory_objectives"]
    if not isinstance(objectives, list) or not objectives:
        raise SystemPlanError("mandatory_objectives must be a non-empty array")
    for index, objective in enumerate(objectives):
        if not isinstance(objective, dict) or not isinstance(objective.get("type"), str) or objective.get("type") not in {
                "functional_outputs", "all_workers_complete", "all_messages_replied",
                "completion_order", "no_unexpected_errors", "serialized_contributions",
                "message_routes", "input_calculations_before_output", "output_order", "audit_snapshot"}:
            raise SystemPlanError(f"mandatory_objectives[{index}] has unsupported type")
        expected_keys = ({"type", "outputs"} if objective["type"] == "functional_outputs" else
                         {"type", "components"} if objective["type"] == "completion_order" else
                         {"type", "outputs", "aggregate_output"}
                         if objective["type"] in {"serialized_contributions", "message_routes"} else
                         {"type", "inputs", "output"}
                         if objective["type"] == "input_calculations_before_output" else
                         {"type", "audit_output", "snapshot_input", "reports"}
                         if objective["type"] == "audit_snapshot" else
                         {"type", "groups"} if objective["type"] == "output_order" else
                         {"type"})
        if objective["type"] in {"serialized_contributions", "message_routes"} and "require_provenance" in objective:
            expected_keys.add("require_provenance")
            if objective["require_provenance"] is not True:
                raise SystemPlanError("require_provenance must be true when present")
        _exact(objective, expected_keys, f"mandatory_objectives[{index}]")
        if objective["type"] == "functional_outputs":
            if not isinstance(objective["outputs"], list) or not objective["outputs"]:
                raise SystemPlanError("functional_outputs objective requires output identifiers")
            for output_id in objective["outputs"]:
                _id(output_id, "objective output id")
            if len(set(objective["outputs"])) != len(objective["outputs"]):
                raise SystemPlanError("functional_outputs IDs must be unique")
        if objective["type"] == "completion_order":
            order = objective["components"]
            if not isinstance(order, list) or len(order) < 2:
                raise SystemPlanError("completion_order requires unique component IDs")
            for component_id in order:
                _id(component_id, "completion_order component")
            if len(set(order)) != len(order):
                raise SystemPlanError("completion_order requires unique component IDs")
        if objective["type"] == "output_order":
            groups = objective["groups"]
            if (not isinstance(groups, list) or not 2 <= len(groups) <= 16 or
                    any(not isinstance(group, list) or not 1 <= len(group) <= 16 for group in groups)):
                raise SystemPlanError("output_order requires two or more non-empty groups")
            identifiers = [_id(value, "output_order output") for group in groups for value in group]
            if len(set(identifiers)) != len(identifiers) or any(
                    not set(identifiers).issubset(case["expected_outputs"]) for case in cases):
                raise SystemPlanError("output_order groups must reference distinct trusted outputs in every case")
        if objective["type"] == "input_calculations_before_output":
            inputs = objective["inputs"]
            if not isinstance(inputs, list) or len(inputs) < 2:
                raise SystemPlanError("input_calculations_before_output requires at least two inputs")
            for input_id in inputs:
                _id(input_id, "input_calculations_before_output input")
            if len(set(inputs)) != len(inputs):
                raise SystemPlanError("input_calculations_before_output inputs must be unique")
            output_id = _id(objective["output"], "input_calculations_before_output output")
            for case in cases:
                case_inputs = {item["id"] for item in case["inputs"]}
                if not set(inputs).issubset(case_inputs) or output_id not in case["expected_outputs"]:
                    raise SystemPlanError(
                        "input calculation objective must reference trusted case inputs and outputs")
        if objective["type"] == "audit_snapshot":
            audit = _id(objective["audit_output"], "audit snapshot release output")
            snapshot = _id(objective["snapshot_input"], "audit snapshot input")
            reports = objective["reports"]
            if not isinstance(reports, dict) or not 2 <= len(reports) <= MAX_WORKERS - 1 or audit in reports:
                raise SystemPlanError("audit_snapshot requires distinct release and report outputs")
            for output_id, input_id in reports.items():
                _id(output_id, "audit snapshot report output")
                _id(input_id, "audit snapshot report input")
            if snapshot in reports.values() or any(
                    not ({audit} | set(reports)).issubset(case["expected_outputs"]) or
                    not ({snapshot} | set(reports.values())).issubset(item["id"] for item in case["inputs"])
                    for case in cases):
                raise SystemPlanError("audit_snapshot must reference distinct snapshot and trusted report inputs")
        if objective["type"] in {"serialized_contributions", "message_routes"}:
            outputs = objective["outputs"]
            if not isinstance(outputs, list) or len(outputs) < 2:
                raise SystemPlanError(f"{objective['type']} requires at least two contribution outputs")
            for output_id in outputs:
                _id(output_id, f"{objective['type']} output")
            if len(set(outputs)) != len(outputs):
                raise SystemPlanError(f"{objective['type']} output identifiers must be unique")
            aggregate = _id(objective["aggregate_output"], f"{objective['type']} aggregate_output")
            if aggregate in outputs:
                raise SystemPlanError(f"{objective['type']} aggregate output must be distinct")
            if objective["type"] == "serialized_contributions":
                for case in cases:
                    values = [case["expected_outputs"].get(output_id) for output_id in outputs]
                    if any(value is None for value in values) or len(set(values)) != len(values):
                        raise SystemPlanError("serialized contribution outputs must exist and be distinct per case")
            else:
                for case in cases:
                    values = [case["expected_outputs"].get(output_id) for output_id in outputs]
                    if any(value is None for value in values) or len(set(values)) != len(values):
                        raise SystemPlanError("routed contribution outputs must exist and be distinct per case")
    required_outputs = set().union(*(set(case["expected_outputs"]) for case in cases))
    objective_outputs = set().union(*(set(obj["outputs"]) for obj in objectives
                                      if obj["type"] == "functional_outputs"))
    if required_outputs != objective_outputs:
        raise SystemPlanError("trusted functional objectives must cover exactly the expected output IDs")
    return assignment


def load_assignment_by_id(assignment_id: str) -> dict[str, Any]:
    _id(assignment_id, "assignment_id")
    for path in sorted(PUZZLE_DIR.glob("assignment_*.json")):
        assignment = load_assignment(path)
        if assignment["assignment_id"] == assignment_id:
            return assignment
    raise SystemPlanError(f"unknown v2 assignment {assignment_id!r}")


def load_assignments() -> list[dict[str, Any]]:
    assignments = [load_assignment(path) for path in sorted(PUZZLE_DIR.glob("assignment_*.json"))]
    orders = [item["campaign_order"] for item in assignments]
    ids = [item["assignment_id"] for item in assignments]
    if len(set(orders)) != len(orders) or len(set(ids)) != len(ids):
        raise SystemPlanError("v2 campaign order and assignment IDs must be unique")
    assignments.sort(key=lambda item: item["campaign_order"])
    earlier_fields = set()
    for assignment in assignments:
        if assignment["campaign_order"] < FIELD_CONTRACT_START:
            continue
        if not set(assignment.get("prerequisites", ())).issubset(earlier_fields):
            raise SystemPlanError("field contract prerequisites must reference earlier field contracts")
        earlier_fields.add(assignment["assignment_id"])
    return assignments


def required_prior_orders(assignment: dict[str, Any], campaign: list[dict[str, Any]]) -> list[str]:
    order = assignment["campaign_order"]
    if assignment["assignment_id"] == FINALE_ASSIGNMENT_ID:
        return [item["assignment_id"] for item in campaign if item["assignment_id"] != FINALE_ASSIGNMENT_ID]
    if "prerequisites" in assignment:
        qualifications = [item["assignment_id"] for item in campaign if item["campaign_order"] < FIELD_CONTRACT_START]
        return qualifications + assignment["prerequisites"]
    return [item["assignment_id"] for item in campaign if item["campaign_order"] < order]


def missing_prior_orders(assignment: dict[str, Any], campaign: list[dict[str, Any]],
                         progress: dict[str, Any]) -> list[str]:
    completed = set(progress["completed_assignments"])
    if assignment["assignment_id"] == FINALE_ASSIGNMENT_ID:
        completed.difference_update(item["assignment_id"] for item in campaign
                                    if requires_revalidation(item, progress))
    return [prior_id for prior_id in required_prior_orders(assignment, campaign) if prior_id not in completed]


def assert_work_order_unlocked(assignment: dict[str, Any]) -> None:
    """Keep direct v2 run/certify calls consistent with unified campaign progression."""
    v1_progress_path = Path(os.environ.get("KERNEL_PANIC_GAME_PROGRESS", game.DEFAULT_PROGRESS))
    try:
        v1_progress = game.load_progress(v1_progress_path)
    except game.GameError as error:
        raise SystemPlanError("commissioning progress is invalid; native work is blocked", 4) from error
    completed_v1 = set(v1_progress["completed_assignments"])
    missing_v1 = [puzzle["puzzle_id"] for puzzle in game.list_puzzles()
                  if puzzle["puzzle_id"] not in completed_v1]
    if missing_v1:
        raise SystemPlanError("customer work orders remain locked until commissioning is complete", 3)

    assignments = load_assignments()
    assignment_id = assignment.get("assignment_id")
    trusted = next((item for item in assignments if item["assignment_id"] == assignment_id), None)
    if trusted is None:
        raise SystemPlanError("assignment is not part of the customer work-order campaign")
    missing_v2 = missing_prior_orders(trusted, assignments, load_progress())
    if missing_v2:
        raise SystemPlanError("customer work order is locked until prior work orders are certified", 3)


def _checked_range_sum(start: int, end: int, context: str) -> int:
    count = end - start + 1
    total = (start + end) * count // 2
    if total > 9_223_372_036_854_775_807:
        raise SystemPlanError(f"{context} sum exceeds signed 64-bit arithmetic")
    return total


def _dependency_closure(components: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    closure: dict[str, set[str]] = {}
    active: set[str] = set()

    def visit(component_id: str) -> set[str]:
        if component_id in active:
            raise SystemPlanError("component start dependencies must be acyclic")
        if component_id in closure:
            return closure[component_id]
        active.add(component_id)
        ancestors: set[str] = set()
        for dependency in components[component_id]["start_after"]:
            if dependency not in components:
                raise SystemPlanError(f"unknown start dependency {dependency!r}")
            if dependency == component_id:
                raise SystemPlanError("component cannot depend on itself")
            ancestors.add(dependency)
            ancestors.update(visit(dependency))
        active.remove(component_id)
        closure[component_id] = ancestors
        return ancestors

    for component_id in components:
        visit(component_id)
    return closure


def validate_solution(assignment: dict[str, Any], solution: Any) -> dict[str, Any]:
    _exact(solution, {"schema_version", "assignment_id", "components", "endpoints", "resources"},
           "player solution")
    if solution["schema_version"] != 2 or isinstance(solution["schema_version"], bool):
        raise SystemPlanError("player solution schema_version must equal 2")
    if solution["assignment_id"] != assignment["assignment_id"]:
        raise SystemPlanError("player solution does not belong to this assignment")
    budget = assignment["budget"]
    input_ids_by_case = [{item["id"] for item in case["inputs"]}
                         for case in assignment["input_cases"]]
    common_input_ids = set.intersection(*input_ids_by_case)
    expected_outputs = {key for case in assignment["input_cases"]
                        for key in case["expected_outputs"]}
    raw_components = solution["components"]
    if not isinstance(raw_components, list) or not 1 <= len(raw_components) <= budget["max_components"]:
        raise SystemPlanError(f"components must contain 1..{budget['max_components']} threads")
    components: dict[str, dict[str, Any]] = {}
    used_ids: set[str] = set()
    total_ops = 0
    local_values: dict[str, set[str]] = {}
    mutex_states: dict[str, dict[str, Any]] = {}
    shared_producers: dict[tuple[str, str], set[str]] = {}
    shared_readers: list[tuple[str, str, str]] = []
    endpoint_send_counts: dict[str, int] = {}
    endpoint_receive_counts: dict[str, int] = {}
    endpoint_reply_counts: dict[str, int] = {}

    for index, component in enumerate(raw_components):
        context = f"components[{index}]"
        _exact(component, {"id", "kind", "priority", "scheduling_policy", "start_after", "operations"}, context)
        component_id = _id(component["id"], context + ".id")
        if component_id in used_ids:
            raise SystemPlanError(f"duplicate component ID {component_id!r}")
        used_ids.add(component_id)
        if not isinstance(component["kind"], str) or component["kind"] != "thread":
            raise SystemPlanError("v2 currently supports pthread workers only; process components are rejected")
        _integer(component["priority"], 10, 50, context + ".priority")
        if not isinstance(component["scheduling_policy"], str) or \
                component["scheduling_policy"] not in {"SCHED_FIFO", "SCHED_RR"}:
            raise SystemPlanError(f"{context}.scheduling_policy is unsupported")
        dependencies = component["start_after"]
        if not isinstance(dependencies, list):
            raise SystemPlanError(f"{context}.start_after must be a unique array")
        for dependency in dependencies:
            _id(dependency, context + ".start_after item")
        if len(set(dependencies)) != len(dependencies):
            raise SystemPlanError(f"{context}.start_after must be a unique array")
        operations = component["operations"]
        if not isinstance(operations, list) or not 1 <= len(operations) <= budget["max_operations_per_worker"]:
            raise SystemPlanError(f"{context}.operations must contain 1..{budget['max_operations_per_worker']} entries")
        total_ops += len(operations)
        if total_ops > budget["max_total_operations"]:
            raise SystemPlanError("plan exceeds the assignment total operation budget")
        local_values[component_id] = set()
        locked_resource: str | None = None
        pending_replies: dict[str, int] = {}
        for op_index, operation in enumerate(operations):
            op_context = f"{context}.operations[{op_index}]"
            if not isinstance(operation, dict) or not isinstance(operation.get("op"), str):
                raise SystemPlanError(f"{op_context} must name a supported operation")
            op = operation["op"]
            if op not in assignment["allowed_operations"]:
                raise SystemPlanError(f"{op_context} operation {op!r} is not available in this assignment")
            _exact(operation, OPERATION_KEYS[op], op_context)
            for field, value in operation.items():
                if field.endswith("_id") or field in {"slot_id", "left_id", "right_id", "value_id"}:
                    _id(value, op_context + "." + field)
            if locked_resource is not None and op not in {"shared_add", "shared_load", "mutex_unlock"}:
                raise SystemPlanError(f"{op_context}: blocking or unrelated work while holding a mutex is forbidden")
            if op in {"load_input", "sum_range", "arithmetic_series_sum"}:
                if operation["input_id"] not in common_input_ids:
                    raise SystemPlanError(f"{op_context} references an input absent from one or more trusted cases")
                if op == "load_input" and (not isinstance(operation["field"], str) or
                                            operation["field"] not in {"start", "end"}):
                    raise SystemPlanError(f"{op_context}.field must be start or end")
                _define(local_values[component_id], operation["output_id"], op_context)
            elif op == "add_values":
                _require_local(local_values[component_id], operation["left_id"], op_context)
                _require_local(local_values[component_id], operation["right_id"], op_context)
                _define(local_values[component_id], operation["output_id"], op_context)
            elif op == "bounded_work":
                _integer(operation["units"], 1, MAX_WORK_UNITS, op_context + ".units")
            elif op in {"ipc_send", "ipc_receive", "ipc_reply"}:
                endpoint_send_counts.setdefault(operation.get("endpoint_id", ""), 0)
                endpoint_receive_counts.setdefault(operation.get("endpoint_id", ""), 0)
                endpoint_reply_counts.setdefault(operation.get("endpoint_id", ""), 0)
                if op == "ipc_send":
                    _require_local(local_values[component_id], operation["value_id"], op_context)
                    endpoint_send_counts[operation["endpoint_id"]] += 1
                elif op == "ipc_receive":
                    _define(local_values[component_id], operation["output_id"], op_context)
                    endpoint_receive_counts[operation["endpoint_id"]] += 1
                    pending_replies[operation["endpoint_id"]] = pending_replies.get(operation["endpoint_id"], 0) + 1
                else:
                    if pending_replies.get(operation["endpoint_id"], 0) <= 0:
                        raise SystemPlanError(f"{op_context} has no preceding receive to reply to")
                    pending_replies[operation["endpoint_id"]] -= 1
                    endpoint_reply_counts[operation["endpoint_id"]] += 1
            elif op == "mutex_lock":
                if locked_resource is not None:
                    raise SystemPlanError(f"{op_context}: nested mutex acquisition is not supported")
                locked_resource = operation["resource_id"]
                mutex_states.setdefault(locked_resource, {"locked": False, "worker": component_id})
                if mutex_states[locked_resource]["worker"] != component_id:
                    mutex_states[locked_resource]["shared"] = True
                if mutex_states[locked_resource]["locked"]:
                    raise SystemPlanError(f"{op_context}: static mutex acquisition is unbalanced")
                mutex_states[locked_resource]["locked"] = True
            elif op == "mutex_unlock":
                if locked_resource != operation["resource_id"]:
                    raise SystemPlanError(f"{op_context}: mutex unlock is not balanced")
                locked_resource = None
                mutex_states[operation["resource_id"]]["locked"] = False
            elif op == "shared_add":
                _require_locked(locked_resource, operation["resource_id"], op_context)
                _require_local(local_values[component_id], operation["value_id"], op_context)
                shared_producers.setdefault((operation["resource_id"], operation["slot_id"]), set()).add(component_id)
            elif op == "shared_load":
                _require_locked(locked_resource, operation["resource_id"], op_context)
                shared_readers.append((component_id, operation["resource_id"], operation["slot_id"]))
                _define(local_values[component_id], operation["output_id"], op_context)
            elif op == "publish_output":
                _require_local(local_values[component_id], operation["value_id"], op_context)
                if operation["output_id"] not in expected_outputs:
                    raise SystemPlanError(f"{op_context} publishes an output not required by the assignment")
        if locked_resource is not None:
            raise SystemPlanError(f"{component_id} ends while holding mutex {locked_resource!r}")
        components[component_id] = component

    closure = _dependency_closure(components)
    for component_id, component in components.items():
        if len(component["operations"]) > budget["max_operations_per_worker"]:
            raise SystemPlanError(f"{component_id} exceeds its operation budget")

    raw_resources = solution["resources"]
    if not isinstance(raw_resources, list) or len(raw_resources) > budget["max_resources"]:
        raise SystemPlanError(f"resources must contain at most {budget['max_resources']} mutexes")
    resources: dict[str, dict[str, Any]] = {}
    for index, resource in enumerate(raw_resources):
        context = f"resources[{index}]"
        _exact(resource, {"id", "kind", "priority_protocol"}, context)
        resource_id = _id(resource["id"], context + ".id")
        if resource_id in used_ids or resource["kind"] != "mutex" or \
                not isinstance(resource["priority_protocol"], str) or \
                resource["priority_protocol"] not in {"none", "inherit"}:
            raise SystemPlanError(f"{context} has a duplicate ID or unsupported mutex configuration")
        used_ids.add(resource_id)
        resources[resource_id] = resource
    if set(mutex_states) - set(resources):
        raise SystemPlanError("operation references an undeclared mutex resource")
    for component in components.values():
        for operation in component["operations"]:
            if operation["op"] in {"mutex_lock", "mutex_unlock", "shared_add", "shared_load"} and \
                    operation["resource_id"] not in resources:
                raise SystemPlanError(f"operation references undeclared resource {operation['resource_id']!r}")
    for slot_key, producers in shared_producers.items():
        resource_id, _ = slot_key
        if resource_id not in resources:
            raise SystemPlanError(f"shared slot uses undeclared resource {resource_id!r}")
        for reader_id, reader_resource, reader_slot in shared_readers:
            if (reader_resource, reader_slot) != slot_key:
                continue
            if any(producer != reader_id and producer not in closure[reader_id] for producer in producers):
                raise SystemPlanError(f"{reader_id} may read {reader_slot} before its writers complete")
    for reader_id, resource_id, slot_id in shared_readers:
        if (resource_id, slot_id) not in shared_producers:
            raise SystemPlanError(f"shared slot {slot_id!r} is read but never written")
    if len(shared_producers) > budget["max_shared_slots"]:
        raise SystemPlanError("plan exceeds the assignment shared-slot budget")

    raw_endpoints = solution["endpoints"]
    if not isinstance(raw_endpoints, list) or len(raw_endpoints) > budget["max_endpoints"]:
        raise SystemPlanError(f"endpoints must contain at most {budget['max_endpoints']} channels")
    endpoints: dict[str, dict[str, Any]] = {}
    for index, endpoint in enumerate(raw_endpoints):
        context = f"endpoints[{index}]"
        _exact(endpoint, {"id", "transport", "server", "clients", "channel_priority"}, context)
        endpoint_id = _id(endpoint["id"], context + ".id")
        if endpoint_id in used_ids or endpoint["transport"] != "qnx_msg" or \
                not isinstance(endpoint["channel_priority"], str) or \
                endpoint["channel_priority"] not in {"inherit", "fixed_priority"}:
            raise SystemPlanError(f"{context} has a duplicate ID or unsupported channel setting")
        used_ids.add(endpoint_id)
        server = _id(endpoint["server"], context + ".server")
        clients = endpoint["clients"]
        if server not in components or not isinstance(clients, list) or not 1 <= len(clients) <= MAX_WORKERS:
            raise SystemPlanError(f"{context} must name an existing server and 1..{MAX_WORKERS} clients")
        for client in clients:
            _id(client, context + ".clients item")
            if client not in components:
                raise SystemPlanError(f"{context} references unknown client {client!r}")
        if len(set(clients)) != len(clients) or server in clients:
            raise SystemPlanError(f"{context}.clients must be unique and exclude its server")
        endpoints[endpoint_id] = endpoint
    for component_id, component in components.items():
        for operation in component["operations"]:
            op = operation["op"]
            if op in {"ipc_send", "ipc_receive", "ipc_reply"}:
                endpoint = endpoints.get(operation["endpoint_id"])
                if endpoint is None:
                    raise SystemPlanError(f"{component_id} references unknown endpoint {operation['endpoint_id']!r}")
                if op == "ipc_send" and component_id not in endpoint["clients"]:
                    raise SystemPlanError(f"{component_id} is not a client of {endpoint['id']}")
                if op != "ipc_send" and component_id != endpoint["server"]:
                    raise SystemPlanError(f"{component_id} is not the server of {endpoint['id']}")
    for endpoint_id, endpoint in endpoints.items():
        if endpoint_send_counts.get(endpoint_id, 0) == 0:
            raise SystemPlanError(f"endpoint {endpoint_id!r} has no sending operation")
        if endpoint_receive_counts.get(endpoint_id, 0) < endpoint_send_counts[endpoint_id]:
            raise SystemPlanError(f"endpoint {endpoint_id!r} cannot receive all declared client requests")
    if set(endpoint_send_counts) - set(endpoints):
        raise SystemPlanError("operation references an undeclared endpoint")
    if set(used_ids) & {input_item["id"] for case in assignment["input_cases"]
                        for input_item in case["inputs"]}:
        raise SystemPlanError("component, endpoint, resource, and trusted input IDs must be globally unique")
    expected_order_ids = {component_id for objective in assignment["mandatory_objectives"]
                          if objective["type"] == "completion_order"
                          for component_id in objective["components"]}
    if not expected_order_ids.issubset(components):
        raise SystemPlanError("solution omits a component named in a trusted completion objective")
    return solution


def _define(values: set[str], value_id: str, context: str) -> None:
    if value_id in values:
        raise SystemPlanError(f"{context} redefines local value {value_id!r}")
    values.add(value_id)


def _require_local(values: set[str], value_id: str, context: str) -> None:
    if value_id not in values:
        raise SystemPlanError(f"{context} uses undefined local value {value_id!r}")


def _require_locked(locked: str | None, resource_id: str, context: str) -> None:
    if locked != resource_id:
        raise SystemPlanError(f"{context} requires mutex {resource_id!r} to be held")


def validate_draft_solution(assignment: dict[str, Any], solution: Any) -> dict[str, Any]:
    """Validate the safe editable shape of a draft without requiring executable references."""
    _exact(solution, {"schema_version", "assignment_id", "components", "endpoints", "resources"},
           "player draft")
    if solution["schema_version"] != 2 or isinstance(solution["schema_version"], bool):
        raise SystemPlanError("player draft schema_version must equal 2")
    if solution["assignment_id"] != assignment["assignment_id"]:
        raise SystemPlanError("player draft does not belong to this assignment")

    budget = assignment["budget"]
    draft_operation_limit = assignment.get("draft_operation_limit", budget["max_total_operations"])
    used_ids: set[str] = set()
    components = solution["components"]
    if not isinstance(components, list) or len(components) > budget["max_components"]:
        raise SystemPlanError(f"components must contain at most {budget['max_components']} threads")
    total_operations = 0
    for index, component in enumerate(components):
        context = f"components[{index}]"
        _exact(component, {"id", "kind", "priority", "scheduling_policy", "start_after", "operations"}, context)
        component_id = _id(component["id"], context + ".id")
        if component_id in used_ids:
            raise SystemPlanError(f"duplicate component ID {component_id!r}")
        used_ids.add(component_id)
        if component["kind"] != "thread":
            raise SystemPlanError("v2 currently supports pthread workers only")
        _integer(component["priority"], 10, 50, context + ".priority")
        if not isinstance(component["scheduling_policy"], str) or \
                component["scheduling_policy"] not in {"SCHED_FIFO", "SCHED_RR"}:
            raise SystemPlanError(f"{context}.scheduling_policy is unsupported")
        dependencies = component["start_after"]
        if not isinstance(dependencies, list) or len(dependencies) > budget["max_components"]:
            raise SystemPlanError(f"{context}.start_after must be a bounded array")
        for dependency in dependencies:
            _id(dependency, context + ".start_after item")
        if len(set(dependencies)) != len(dependencies):
            raise SystemPlanError(f"{context}.start_after must contain unique workers")
        operations = component["operations"]
        if not isinstance(operations, list) or len(operations) > budget["max_operations_per_worker"]:
            raise SystemPlanError(f"{context}.operations exceeds the per-worker budget")
        total_operations += len(operations)
        if total_operations > draft_operation_limit:
            raise SystemPlanError("draft exceeds the total operation budget")
        for operation_index, operation in enumerate(operations):
            op_context = f"{context}.operations[{operation_index}]"
            if not isinstance(operation, dict) or not isinstance(operation.get("op"), str):
                raise SystemPlanError(f"{op_context} must name a supported operation")
            op = operation["op"]
            if op not in assignment["allowed_operations"]:
                raise SystemPlanError(f"{op_context} operation {op!r} is not available in this assignment")
            _exact(operation, OPERATION_KEYS[op], op_context)
            for field, value in operation.items():
                if field.endswith("_id") or field == "slot_id":
                    _id(value, op_context + "." + field)
            if op == "load_input" and (not isinstance(operation["field"], str) or
                                        operation["field"] not in {"start", "end"}):
                raise SystemPlanError(f"{op_context}.field must be start or end")
            if op == "bounded_work":
                _integer(operation["units"], 1, MAX_WORK_UNITS, op_context + ".units")

    endpoints = solution["endpoints"]
    if not isinstance(endpoints, list) or len(endpoints) > budget["max_endpoints"]:
        raise SystemPlanError(f"endpoints must contain at most {budget['max_endpoints']} channels")
    for index, endpoint in enumerate(endpoints):
        context = f"endpoints[{index}]"
        _exact(endpoint, {"id", "transport", "server", "clients", "channel_priority"}, context)
        endpoint_id = _id(endpoint["id"], context + ".id")
        if endpoint_id in used_ids:
            raise SystemPlanError(f"duplicate endpoint ID {endpoint_id!r}")
        used_ids.add(endpoint_id)
        if not isinstance(endpoint["transport"], str) or endpoint["transport"] != "qnx_msg":
            raise SystemPlanError(f"{context}.transport is unsupported")
        _id(endpoint["server"], context + ".server")
        clients = endpoint["clients"]
        if not isinstance(clients, list) or len(clients) > budget["max_components"]:
            raise SystemPlanError(f"{context}.clients exceeds the worker budget")
        for client in clients:
            _id(client, context + ".clients item")
        if len(set(clients)) != len(clients):
            raise SystemPlanError(f"{context}.clients must be unique")
        if not isinstance(endpoint["channel_priority"], str) or \
                endpoint["channel_priority"] not in {"inherit", "fixed_priority"}:
            raise SystemPlanError(f"{context}.channel_priority is unsupported")

    resources = solution["resources"]
    if not isinstance(resources, list) or len(resources) > budget["max_resources"]:
        raise SystemPlanError(f"resources must contain at most {budget['max_resources']} mutexes")
    for index, resource in enumerate(resources):
        context = f"resources[{index}]"
        _exact(resource, {"id", "kind", "priority_protocol"}, context)
        resource_id = _id(resource["id"], context + ".id")
        if resource_id in used_ids:
            raise SystemPlanError(f"duplicate resource ID {resource_id!r}")
        used_ids.add(resource_id)
        if not isinstance(resource["kind"], str) or resource["kind"] != "mutex" or \
                not isinstance(resource["priority_protocol"], str) or \
                resource["priority_protocol"] not in {"none", "inherit"}:
            raise SystemPlanError(f"{context} has an unsupported resource configuration")

    trusted_input_ids = {item["id"] for case in assignment["input_cases"] for item in case["inputs"]}
    if used_ids & trusted_input_ids:
        raise SystemPlanError("component, endpoint, and resource IDs cannot shadow trusted inputs")
    return solution


def compose_plan(assignment: dict[str, Any], solution: Any, case_id: str) -> dict[str, Any]:
    solution = validate_solution(assignment, solution)
    case = next((item for item in assignment["input_cases"] if item["id"] == case_id), None)
    if case is None:
        raise SystemPlanError(f"unknown trusted input case {case_id!r}")
    budget = assignment["budget"]
    plan = {
        "schema_version": 2,
        "workload_id": assignment["assignment_id"],
        "duration_limit_ms": budget["duration_limit_ms"],
        "event_capacity": budget["max_events"],
        "budgets": dict(budget),
        "locked_inputs": [dict(item) for item in case["inputs"]],
        "components": [dict(item) for item in solution["components"]],
        "endpoints": [dict(item) for item in solution["endpoints"]],
        "resources": [dict(item) for item in solution["resources"]],
    }
    validate_plan(plan, assignment)
    return plan


def validate_plan(plan: Any, assignment: dict[str, Any]) -> dict[str, Any]:
    _exact(plan, {"schema_version", "workload_id", "duration_limit_ms", "event_capacity",
                  "budgets", "locked_inputs", "components", "endpoints", "resources"},
           "composed plan")
    if plan["schema_version"] != 2 or plan["workload_id"] != assignment["assignment_id"]:
        raise SystemPlanError("composed plan version or trusted workload ID is invalid")
    if plan["budgets"] != assignment["budget"] or \
            plan["duration_limit_ms"] != assignment["budget"]["duration_limit_ms"] or \
            plan["event_capacity"] != assignment["budget"]["max_events"]:
        raise SystemPlanError("composed plan budgets must match trusted assignment limits")
    inputs = plan["locked_inputs"]
    _exact(plan["budgets"], {"max_components", "max_endpoints", "max_resources", "max_shared_slots",
                            "max_operations_per_worker", "max_total_operations", "max_events",
                            "duration_limit_ms"}, "plan budgets")
    if not isinstance(inputs, list) or not inputs:
        raise SystemPlanError("composed plan must carry locked input ranges")
    for index, item in enumerate(inputs):
        _exact(item, {"id", "start", "end"}, f"locked_inputs[{index}]")
        _id(item["id"], "locked input id")
        start = _integer(item["start"], 0, MAX_INPUT_END, "locked input start")
        end = _integer(item["end"], start, MAX_INPUT_END, "locked input end")
        _checked_range_sum(start, end, item["id"])
    if not any(inputs == case["inputs"] for case in assignment["input_cases"]):
        raise SystemPlanError("composed inputs do not match a trusted evaluation case")
    solution = {"schema_version": 2, "assignment_id": assignment["assignment_id"],
                "components": plan["components"], "endpoints": plan["endpoints"],
                "resources": plan["resources"]}
    validate_solution(assignment, solution)
    if sum(len(component["operations"]) for component in plan["components"]) > plan["budgets"]["max_total_operations"]:
        raise SystemPlanError("composed plan exceeds total operation budget")
    return plan


def _native_number(value: int) -> str:
    return str(value)


def translate_plan(plan: dict[str, Any]) -> str:
    """Encode validated data as a bounded token protocol, never as executable text."""
    lines = ["KP2 {} {} {} {} {}".format(
        plan["duration_limit_ms"], len(plan["locked_inputs"]), len(plan["components"]),
        len(plan["endpoints"]), len(plan["resources"])),
        f"EVENTS {plan['event_capacity']}"]
    for item in plan["locked_inputs"]:
        lines.append(f"INPUT {item['id']} {_native_number(item['start'])} {_native_number(item['end'])}")
    for resource in plan["resources"]:
        lines.append(f"RESOURCE {resource['id']} {resource['priority_protocol']}")
    for endpoint in plan["endpoints"]:
        fields = ["ENDPOINT", endpoint["id"], endpoint["server"], endpoint["channel_priority"],
                  str(len(endpoint["clients"])), *endpoint["clients"]]
        lines.append(" ".join(fields))
    for component in plan["components"]:
        fields = ["WORKER", component["id"], str(component["priority"]),
                  component["scheduling_policy"].removeprefix("SCHED_"),
                  str(len(component["start_after"])), *component["start_after"],
                  str(len(component["operations"]))]
        lines.append(" ".join(fields))
        for operation in component["operations"]:
            op = operation["op"]
            if op == "load_input":
                args = [operation["input_id"], operation["field"], operation["output_id"]]
            elif op in {"sum_range", "arithmetic_series_sum"}:
                args = [operation["input_id"], operation["output_id"]]
            elif op == "add_values":
                args = [operation["left_id"], operation["right_id"], operation["output_id"]]
            elif op == "bounded_work":
                args = [str(operation["units"])]
            elif op == "ipc_send":
                args = [operation["endpoint_id"], operation["value_id"]]
            elif op == "ipc_receive":
                args = [operation["endpoint_id"], operation["output_id"]]
            elif op in {"ipc_reply", "mutex_lock", "mutex_unlock"}:
                args = [operation["endpoint_id"] if op == "ipc_reply" else operation["resource_id"]]
            elif op in {"shared_add", "shared_load"}:
                args = [operation["resource_id"], operation["slot_id"],
                        operation.get("value_id", operation.get("output_id"))]
            else:  # publish_output
                args = [operation["output_id"], operation["value_id"]]
            lines.append(" ".join(["OP", component["id"], op, *args]))
    encoded = "\n".join(lines) + "\n"
    if len(encoded.encode("ascii")) > MAX_PLAN_BYTES:
        raise SystemPlanError(f"translated plan exceeds {MAX_PLAN_BYTES} bytes")
    return encoded


def _parse_native_events(output: str, run_id: str, plan: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    events: list[dict[str, Any]] = []
    summary: dict[str, Any] | None = None
    expected_event_keys = {"schema_version", "record_type", "run_id", "worker_id", "operation_index",
                           "event", "detail", "value", "t_ns", "duration_ns", "requested_priority",
                           "actual_priority", "policy", "endpoint_id", "resource_id"}
    prior_time = -1
    for line_number, line in enumerate(output.splitlines(), 1):
        if not line.strip():
            continue
        if summary is not None:
            raise SystemPlanError("native summary must be the final record", 3)
        try:
            record = json.loads(line, object_pairs_hook=_pairs_without_duplicates)
        except (ValueError, RecursionError) as error:
            raise SystemPlanError(f"native JSONL line {line_number} is malformed", 3) from error
        if not isinstance(record, dict) or record.get("run_id") != run_id or record.get("schema_version") != 2:
            raise SystemPlanError(f"native record on line {line_number} has invalid run identity or schema", 3)
        if record.get("record_type") == "event":
            _exact(record, expected_event_keys, f"native event line {line_number}")
            for key in ("worker_id", "event", "detail", "policy", "endpoint_id", "resource_id"):
                if not isinstance(record[key], str):
                    raise SystemPlanError(f"native event {key} must be text", 3)
            if record["event"] not in EVENT_NAMES:
                raise SystemPlanError(f"native event line {line_number} names an unknown event", 3)
            if len(events) >= plan["event_capacity"]:
                raise SystemPlanError("native event stream exceeds the composed plan capacity", 3)
            for field in ("worker_id", "endpoint_id", "resource_id"):
                if record[field] and not ID_PATTERN.fullmatch(record[field]):
                    raise SystemPlanError(f"native event has invalid {field}", 3)
            for key in ("operation_index", "t_ns", "duration_ns", "requested_priority",
                        "actual_priority", "value"):
                if not isinstance(record[key], int) or isinstance(record[key], bool):
                    raise SystemPlanError(f"native event has invalid integer {key}", 3)
            if record["operation_index"] < -1 or record["t_ns"] < prior_time or \
                    record["duration_ns"] < 0 or record["value"] < 0:
                raise SystemPlanError("native event has invalid or non-monotonic measurements", 3)
            prior_time = record["t_ns"]
            events.append(record)
        elif record.get("record_type") == "summary":
            _exact(record, {"schema_version", "record_type", "run_id", "event_count", "event_overflow",
                            "worker_count", "endpoint_count", "resource_count", "exit_status"},
                   f"native summary line {line_number}")
            for key in ("event_count", "worker_count", "endpoint_count", "resource_count", "exit_status"):
                if not isinstance(record[key], int) or isinstance(record[key], bool) or record[key] < 0:
                    raise SystemPlanError(f"native summary has invalid integer {key}", 3)
            if not isinstance(record["event_overflow"], bool):
                raise SystemPlanError("native summary has invalid event_overflow", 3)
            summary = record
        else:
            raise SystemPlanError(f"native line {line_number} has unknown record_type", 3)
    return events, summary


def _value_provenance(events: list[dict[str, Any]], worker_defs: dict[str, Any]) -> tuple[dict, dict]:
    """Follow operands of observed, completed operations in the validated plan.

    A protected load carries the identities of the observed deposits it read.
    The composer requires all external writers of that slot to finish first.
    The counters describe data flow, including zero-valued and repeated operands.
    """
    deposits: dict[tuple[str, int], Counter] = {}
    slots: dict[tuple[str, str], Counter] = {}
    locals_by_worker: dict[str, dict[str, Counter]] = {worker: {} for worker in worker_defs}
    publications: dict[tuple[str, int], Counter] = {}
    for event in events:
        kind = event["event"]
        if kind not in {"OP_COMPLETE", "FUNCTIONAL_OUTPUT", "RESOURCE_UPDATE"}:
            continue
        worker = event["worker_id"]
        index = event["operation_index"]
        operations = worker_defs.get(worker, {}).get("operations", [])
        if not 0 <= index < len(operations):
            continue
        operation = operations[index]
        values = locals_by_worker[worker]
        op = operation["op"]
        if kind == "RESOURCE_UPDATE" and op == "shared_add":
            if (operation["resource_id"], operation["slot_id"]) == (event["resource_id"], event["detail"]):
                deposits[worker, index] = values.get(operation["value_id"], Counter())
                slots.setdefault((operation["resource_id"], operation["slot_id"]), Counter()).update(
                    {("deposit", worker, index): 1})
        elif kind == "FUNCTIONAL_OUTPUT" and op == "publish_output" and event["detail"] == operation["output_id"]:
            publications[worker, index] = values.get(operation["value_id"], Counter())
        elif kind == "OP_COMPLETE" and "output_id" in operation:
            if op in {"arithmetic_series_sum", "sum_range"}:
                lineage = Counter({("range", operation["input_id"]): 1})
            elif op == "load_input":
                lineage = Counter({("field", operation["input_id"], operation["field"]): 1})
            elif op == "add_values":
                unknown = Counter({("unknown", worker, index): 1})
                lineage = values.get(operation["left_id"], unknown) + values.get(operation["right_id"], unknown)
            elif op == "shared_load":
                lineage = slots.get((operation["resource_id"], operation["slot_id"]), Counter()).copy()
            elif op == "ipc_receive":
                lineage = Counter({("receive", worker, index): 1})
            else:
                continue
            values[operation["output_id"]] = lineage
    return publications, deposits


def evaluate_native_output(assignment: dict[str, Any], plan: dict[str, Any], case_id: str,
                           run_id: str, output: str, target_identity: dict[str, Any] | None) -> dict[str, Any]:
    try:
        events, summary = _parse_native_events(output, run_id, plan)
    except SystemPlanError as error:
        events, summary = [], None
        parse_error = str(error)
    else:
        parse_error = None
    worker_ids = {worker["id"] for worker in plan["components"]}
    worker_defs = {worker["id"]: worker for worker in plan["components"]}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_name.setdefault(event["event"], []).append(event)

    def operation_record(event: dict[str, Any]) -> dict[str, Any] | None:
        worker = worker_defs.get(event["worker_id"])
        index = event["operation_index"]
        if worker is None or index < 0 or index >= len(worker["operations"]):
            return None
        return worker["operations"][index]

    def event_matches_operation(event: dict[str, Any], op_name: str,
                                reference_key: str, reference_value: str) -> bool:
        operation = operation_record(event)
        return bool(operation and operation["op"] == op_name and
                    operation.get(reference_key) == reference_value)
    complete_workers = {event["worker_id"] for event in by_name.get("WORKER_COMPLETE", [])
                        if event["detail"] == "ok"}
    observed_schedule = {event["worker_id"] for event in by_name.get("SCHED_OBSERVED", [])
                         if event["worker_id"] in worker_defs and
                         event["requested_priority"] == worker_defs[event["worker_id"]]["priority"] and
                         event["actual_priority"] == worker_defs[event["worker_id"]]["priority"] and
                         event["policy"] == worker_defs[event["worker_id"]]["scheduling_policy"]}
    lifecycle_events = ("WORKER_CREATE", "WORKER_READY", "SCHED_OBSERVED",
                        "WORKER_RELEASED", "WORKER_COMPLETE")
    lifecycle_complete = all(
        {event["worker_id"] for event in by_name.get(event_name, [])} == worker_ids and
        len(by_name.get(event_name, [])) == len(worker_ids)
        for event_name in lifecycle_events)
    expected_operations = {
        (worker["id"], index, operation["op"])
        for worker in plan["components"]
        for index, operation in enumerate(worker["operations"])
    }
    starts = [(event["worker_id"], event["operation_index"], event["detail"])
              for event in by_name.get("OP_START", [])]
    completes = [(event["worker_id"], event["operation_index"], event["detail"])
                 for event in by_name.get("OP_COMPLETE", [])]
    operation_events_complete = (len(starts) == len(expected_operations) and
                                 len(completes) == len(expected_operations) and
                                 set(starts) == set(completes) == expected_operations)
    expected_runtime_events = {"WORKLOAD_START", "WORKLOAD_COMPLETE"}
    complete_evidence = (
        parse_error is None and summary is not None and summary["event_count"] == len(events) and
        summary["event_overflow"] is False and summary["exit_status"] == 0 and
        summary["worker_count"] == len(worker_ids) and
        summary["endpoint_count"] == len(plan["endpoints"]) and
        summary["resource_count"] == len(plan["resources"]) and
        complete_workers == worker_ids and observed_schedule == worker_ids and
        lifecycle_complete and operation_events_complete and
        len(by_name.get("WORKLOAD_START", [])) == 1 and
        len(by_name.get("WORKLOAD_COMPLETE", [])) == 1 and
        by_name["WORKLOAD_COMPLETE"][0]["detail"] == "ok" and
        target_identity is not None and target_identity.get("verified_qnx_8_0") is True and
        expected_runtime_events.issubset(by_name))
    constraints = [
        {"id": "bounded_worker_count", "passed": 1 <= len(worker_ids) <= plan["budgets"]["max_components"],
         "observed": len(worker_ids)},
        {"id": "operation_budget", "passed": sum(len(item["operations"]) for item in plan["components"])
         <= plan["budgets"]["max_total_operations"],
         "observed": sum(len(item["operations"]) for item in plan["components"])},
        {"id": "resource_budget", "passed": len(plan["resources"]) <= plan["budgets"]["max_resources"],
         "observed": len(plan["resources"])},
    ]
    case = next(case for case in assignment["input_cases"] if case["id"] == case_id)
    actual_outputs: dict[str, list[int]] = {}
    output_records: dict[str, list[dict[str, Any]]] = {}
    for event in by_name.get("FUNCTIONAL_OUTPUT", []):
        actual_outputs.setdefault(event["detail"], []).append(event["value"])
        output_records.setdefault(event["detail"], []).append(event)
    publications, deposits = ({}, {})
    if complete_evidence and any(obj.get("require_provenance") or obj["type"] == "audit_snapshot"
                                 for obj in assignment["mandatory_objectives"]):
        publications, deposits = _value_provenance(events, worker_defs)

    def publication_flow(event: dict[str, Any]) -> Counter:
        return publications.get((event["worker_id"], event["operation_index"]), Counter())

    objective_results: list[dict[str, Any]] = []
    for objective in assignment["mandatory_objectives"]:
        kind = objective["type"]
        if kind == "functional_outputs":
            expected = case["expected_outputs"]
            observed = {output_id: actual_outputs.get(output_id, []) for output_id in objective["outputs"]}
            passed = set(expected) == set(objective["outputs"]) and all(
                observed.get(output_id) == [expected[output_id]] for output_id in expected)
            objective_results.append({"type": kind, "passed": passed,
                                      "expected": expected, "observed": observed})
        elif kind == "all_workers_complete":
            objective_results.append({"type": kind, "passed": complete_workers == worker_ids,
                                      "completed": sorted(complete_workers), "expected": sorted(worker_ids)})
        elif kind == "all_messages_replied":
            sends = [(event["endpoint_id"], event["value"]) for event in by_name.get("IPC_SEND_ATTEMPT", [])]
            receives = [(event["endpoint_id"], event["value"]) for event in by_name.get("MESSAGE_RECEIVED", [])]
            replies = [(event["endpoint_id"], event["value"]) for event in by_name.get("MESSAGE_REPLY", [])]
            completions = [(event["endpoint_id"], event["value"]) for event in by_name.get("IPC_COMPLETE", [])]
            passed = sorted(sends) == sorted(receives) == sorted(replies) == sorted(completions)
            objective_results.append({"type": kind, "passed": passed, "sends": sends,
                                      "receives": receives, "replies": replies,
                                      "client_completions": completions})
        elif kind == "completion_order":
            order = {event["worker_id"]: index for index, event in enumerate(sorted(
                by_name.get("WORKER_COMPLETE", []), key=lambda item: item["t_ns"]))}
            sequence = objective["components"]
            passed = all(left in order and right in order and order[left] < order[right]
                         for left, right in zip(sequence, sequence[1:]))
            objective_results.append({"type": kind, "passed": passed, "required": sequence,
                                      "observed": [event["worker_id"] for event in sorted(
                                          by_name.get("WORKER_COMPLETE", []), key=lambda item: item["t_ns"])]})
        elif kind == "output_order":
            groups = objective["groups"]
            required = {output for group in groups for output in group}
            observed = [event["detail"] for event in by_name.get("FUNCTIONAL_OUTPUT", [])
                        if event["detail"] in required]
            positions = {}
            for index, output in enumerate(observed):
                positions.setdefault(output, []).append(index)
            unique = all(len(positions.get(output, [])) == 1 for output in required)
            passed = unique and all(
                max(positions[output][0] for output in earlier) < min(positions[output][0] for output in later)
                for earlier, later in zip(groups, groups[1:])
            )
            objective_results.append({"type": kind, "passed": passed, "required_groups": groups,
                                      "observed": observed})
        elif kind == "serialized_contributions":
            output_ids = objective["outputs"]
            expected_values = {output_id: case["expected_outputs"][output_id]
                               for output_id in output_ids}
            contribution_events = {output_id: output_records.get(output_id, [])
                                   for output_id in output_ids}
            source_valid = all(len(contribution_events[output_id]) == 1 and
                               contribution_events[output_id][0]["value"] == expected_values[output_id]
                               for output_id in output_ids)
            source_workers = {output_id: contribution_events[output_id][0]["worker_id"]
                              for output_id in output_ids if len(contribution_events[output_id]) == 1}
            source_valid = source_valid and len(set(source_workers.values())) == len(output_ids)
            aggregate_events = output_records.get(objective["aggregate_output"], [])
            aggregate_expected = case["expected_outputs"][objective["aggregate_output"]]
            aggregate_valid = (len(aggregate_events) == 1 and
                               aggregate_events[0]["value"] == aggregate_expected and
                               source_valid and all(aggregate_events[0]["t_ns"] > event[0]["t_ns"]
                                                    for event in contribution_events.values()))

            updates = by_name.get("RESOURCE_UPDATE", [])
            update_pairs = [(event["worker_id"], event["value"]) for event in updates]
            required_pairs = sorted((source_workers[output_id], expected_values[output_id])
                                    for output_id in output_ids if output_id in source_workers)
            update_valid = source_valid and len(updates) == len(output_ids) and \
                sorted(update_pairs) == required_pairs
            for update in updates:
                update_operation = operation_record(update)
                acquired = any(event["worker_id"] == update["worker_id"] and
                               event["resource_id"] == update["resource_id"] and
                               event["t_ns"] < update["t_ns"]
                               for event in by_name.get("MUTEX_ACQUIRED", []))
                released = any(event["worker_id"] == update["worker_id"] and
                               event["resource_id"] == update["resource_id"] and
                               event["t_ns"] > update["t_ns"]
                               for event in by_name.get("MUTEX_RELEASED", []))
                source_time = next((event["t_ns"] for output_id, records in contribution_events.items()
                                    for event in records if event["worker_id"] == update["worker_id"]), -1)
                update_valid = (update_valid and bool(update["resource_id"]) and acquired and released and
                                update["t_ns"] > source_time and bool(update_operation) and
                                update_operation["op"] == "shared_add" and
                                update_operation["resource_id"] == update["resource_id"] and
                                update_operation["slot_id"] == update["detail"])
            update_valid = update_valid and aggregate_valid and all(
                event["t_ns"] < aggregate_events[0]["t_ns"] for event in updates) if aggregate_valid else False
            needs_provenance = objective.get("require_provenance", False)
            if needs_provenance:
                update_valid = (update_valid and publication_flow(aggregate_events[0]) == Counter(
                    ("deposit", event["worker_id"], event["operation_index"]) for event in updates))

            endpoints = {endpoint["id"]: endpoint for endpoint in plan["endpoints"]}
            sends = by_name.get("IPC_SEND_ATTEMPT", [])
            receives = by_name.get("MESSAGE_RECEIVED", [])
            replies = by_name.get("MESSAGE_REPLY", [])
            completions = by_name.get("IPC_COMPLETE", [])
            expected_send_pairs = sorted((source_workers[output_id], expected_values[output_id])
                                         for output_id in output_ids if output_id in source_workers)
            send_valid = source_valid and len(sends) == len(output_ids) and \
                sorted((event["worker_id"], event["value"]) for event in sends) == expected_send_pairs
            send_valid = send_valid and all(event_matches_operation(
                event, "ipc_send", "endpoint_id", event["endpoint_id"]) for event in sends)
            message_valid = send_valid and len(receives) == len(replies) == len(completions) == len(sends)
            if message_valid:
                message_valid = all(
                    sum(event["endpoint_id"] == send["endpoint_id"] and
                        event["value"] == send["value"] and
                        event["t_ns"] > send["t_ns"] and
                        event_matches_operation(event, "ipc_receive", "endpoint_id", send["endpoint_id"]) and
                        event["worker_id"] == endpoints[send["endpoint_id"]]["server"]
                        for event in receives) == 1 and
                    sum(event["endpoint_id"] == send["endpoint_id"] and
                        event["value"] == send["value"] and event["t_ns"] > send["t_ns"] and
                        event_matches_operation(event, "ipc_reply", "endpoint_id", send["endpoint_id"]) and
                        event["worker_id"] == endpoints[send["endpoint_id"]]["server"]
                        for event in replies) == 1 and
                    sum(event["endpoint_id"] == send["endpoint_id"] and
                        event["value"] == send["value"] and event["t_ns"] > send["t_ns"] and
                        event_matches_operation(event, "ipc_send", "endpoint_id", send["endpoint_id"]) and
                        event["worker_id"] == send["worker_id"]
                        for event in completions) == 1
                    for send in sends if send["endpoint_id"] in endpoints)
            message_valid = message_valid and aggregate_valid and all(
                event["t_ns"] < aggregate_events[0]["t_ns"] for event in replies) if aggregate_valid else False
            selected_path = "shared_resource" if update_valid else \
                "synchronous_ipc" if message_valid and not needs_provenance else None
            diagnostic = ("The published total uses both protected deposits."
                          if update_valid else
                          "The total must use both recorded deposits from protected storage."
                          ) if needs_provenance else (
                              "Distinct native contributions reached a protected shared slot or were synchronously acknowledged before the aggregate was published."
                              if selected_path else
                              "Expected distinct contributions and a verifiable mutex-update or acknowledged-message path before aggregate publication.")
            objective_results.append({"type": kind, "passed": selected_path is not None,
                                      "path_observed": selected_path,
                                      "required_contributions": expected_values,
                                      "contributing_workers": source_workers,
                                      "resource_updates": len(updates),
                                      "message_requests": len(sends),
                                      "aggregate_output": objective["aggregate_output"],
                                      "diagnostic": diagnostic,
                                      "observed_resource_updates": updates,
                                      "observed_message_values": [event["value"] for event in sends]})
        elif kind == "message_routes":
            output_ids = objective["outputs"]
            expected_values = {output_id: case["expected_outputs"][output_id]
                               for output_id in output_ids}
            source_events = {output_id: output_records.get(output_id, []) for output_id in output_ids}
            source_valid = all(len(source_events[output_id]) == 1 and
                               source_events[output_id][0]["value"] == expected_values[output_id]
                               for output_id in output_ids)
            source_workers = {output_id: source_events[output_id][0]["worker_id"]
                              for output_id in output_ids if len(source_events[output_id]) == 1}
            source_valid = source_valid and len(set(source_workers.values())) == len(output_ids)
            endpoints = {endpoint["id"]: endpoint for endpoint in plan["endpoints"]}
            sends = by_name.get("IPC_SEND_ATTEMPT", [])
            # A server holds at most one pending request. Match its receive and
            # reply before relating either to a client's synchronous send window.
            pending = {}
            transactions = []
            for event in events:
                worker = event["worker_id"]
                if event["event"] == "MESSAGE_RECEIVED":
                    pending[worker] = event
                elif event["event"] == "MESSAGE_REPLY" and worker in pending:
                    received = pending.pop(worker)
                    if (received["endpoint_id"], received["value"]) == (event["endpoint_id"], event["value"]):
                        transactions.append((received, event))
            completions = by_name.get("IPC_COMPLETE", [])
            routes = []
            used_receipts = set()
            route_valid = source_valid
            for output_id in output_ids:
                matching_sources = source_events.get(output_id, [])
                if len(matching_sources) != 1:
                    route_valid = False
                    continue
                source_event = matching_sources[0]
                value = expected_values[output_id]
                source_sends = [event for event in sends
                                if event["worker_id"] == source_event["worker_id"] and
                                event["value"] == value and event["t_ns"] >= source_event["t_ns"] and
                                event_matches_operation(event, "ipc_send", "endpoint_id",
                                                        event["endpoint_id"])]
                if len(source_sends) != 1:
                    route_valid = False
                    continue
                send = source_sends[0]
                endpoint = endpoints.get(send["endpoint_id"])
                if endpoint is None:
                    route_valid = False
                    continue
                server_id = endpoint["server"]
                completed = [event for event in completions if event["endpoint_id"] == endpoint["id"] and
                             event["worker_id"] == send["worker_id"] and event["value"] == value and
                             event["operation_index"] == send["operation_index"] and
                             event_matches_operation(event, "ipc_send", "endpoint_id", endpoint["id"])]
                if len(completed) != 1:
                    route_valid = False
                    continue
                matches = [(received, reply) for received, reply in transactions
                           if received["endpoint_id"] == endpoint["id"] and
                           received["worker_id"] == server_id and received["value"] == value and
                           send["t_ns"] < received["t_ns"] < completed[0]["t_ns"] and
                           event_matches_operation(received, "ipc_receive", "endpoint_id", endpoint["id"]) and
                           event_matches_operation(reply, "ipc_reply", "endpoint_id", endpoint["id"])]
                if len(matches) != 1:
                    route_valid = False
                    continue
                received, acknowledged = matches[0]
                receipt_key = (server_id, received["operation_index"])
                if receipt_key in used_receipts:
                    route_valid = False
                    continue
                used_receipts.add(receipt_key)
                routes.append({"output_id": output_id, "value": value,
                               "source_worker": send["worker_id"], "server_worker": server_id,
                               "endpoint_id": endpoint["id"],
                               "received_ns": received["t_ns"],
                               "replied_ns": acknowledged["t_ns"],
                               "completed_ns": completed[0]["t_ns"]})
            aggregate_events = output_records.get(objective["aggregate_output"], [])
            aggregate_expected = case["expected_outputs"][objective["aggregate_output"]]
            reporting_workers = {route["server_worker"] for route in routes}
            route_valid = route_valid and len(routes) == len(output_ids)
            aggregate_valid = (len(aggregate_events) == 1 and
                               aggregate_events[0]["value"] == aggregate_expected and routes and
                               aggregate_events[0]["worker_id"] in reporting_workers and
                               aggregate_events[0]["t_ns"] > max(route["replied_ns"] for route in routes))
            needs_provenance = objective.get("require_provenance", False)
            if needs_provenance:
                aggregate_valid = aggregate_valid and publication_flow(aggregate_events[0]) == Counter(
                    ("receive", worker, index) for worker, index in used_receipts)
            objective_results.append({"type": kind, "passed": bool(route_valid and aggregate_valid),
                                      "required_sources": expected_values,
                                      "routes": routes,
                                      "aggregate_output": objective["aggregate_output"],
                                      "reporting_worker": aggregate_events[0]["worker_id"]
                                      if len(aggregate_events) == 1 else None,
                                      "diagnostic": ("The report uses the acknowledged messages from its own sources."
                                                     if needs_provenance else
                                                     "Each distinct source value was sent, received, acknowledged, and completed through native QNX IPC before the reporting worker published the trusted aggregate.")
                                      if route_valid and aggregate_valid else
                                      ("Each report must use the two acknowledged messages attributable to its own sources."
                                       if needs_provenance else
                                       "A source value was missing, duplicated, misrouted, unacknowledged, or the aggregate was not published by a receiving service after its replies.")})
        elif kind == "audit_snapshot":
            audit_values = output_records.get(objective["audit_output"], [])
            audit = audit_values[0] if len(audit_values) == 1 else None
            snapshot_source = Counter({("range", objective["snapshot_input"]): 1})
            committed_before_release = {
                (event["worker_id"], event["operation_index"])
                for event in by_name.get("RESOURCE_UPDATE", [])
                if audit is not None and event["t_ns"] < audit["t_ns"]
            }
            reviews = {}
            reviewers = set()
            for output_id, input_id in objective["reports"].items():
                outputs = output_records.get(output_id, [])
                approved = False
                if len(outputs) == 1 and audit is not None:
                    report = outputs[0]
                    reviewer = report["worker_id"]
                    for key, count in publication_flow(report).items():
                        if key[0] != "deposit" or count != 1:
                            continue
                        _, writer, index = key
                        approved = (writer == audit["worker_id"] and reviewer != writer and
                                    reviewer not in reviewers and
                                    (writer, index) in committed_before_release and
                                    deposits.get((writer, index)) == snapshot_source and
                                    publication_flow(report) == Counter({key: 1, ("range", input_id): 1}))
                        if approved:
                            reviewers.add(reviewer)
                            break
                reviews[output_id] = approved
            passed = all(reviews.values())
            objective_results.append({"type": kind, "passed": passed, "reports": reviews,
                                      "diagnostic": "Both independent reviews used the inspector's protected snapshot."
                                      if passed else
                                      "Each circuit needs its own reviewing thread and must use the inspector's protected snapshot in its published result."})
        elif kind == "input_calculations_before_output":
            input_ranges = {item["id"]: item for item in case["inputs"]}
            output_events = output_records.get(objective["output"], [])
            output_event = output_events[0] if len(output_events) == 1 else None
            observed_inputs = {}
            for input_id in objective["inputs"]:
                input_item = input_ranges[input_id]
                expected_value = _checked_range_sum(
                    input_item["start"], input_item["end"], input_id)
                completed = [event for event in by_name.get("CPU_COMPLETE", [])
                             if event["value"] == expected_value and (
                                 event_matches_operation(event, "sum_range", "input_id", input_id) or
                                 event_matches_operation(event, "arithmetic_series_sum", "input_id", input_id))]
                observed_inputs[input_id] = [{"worker_id": event["worker_id"],
                                              "operation_index": event["operation_index"],
                                              "value": event["value"], "t_ns": event["t_ns"]}
                                             for event in completed]
            output_time = output_event["t_ns"] if output_event else None
            output_valid = (output_event is not None and
                            output_event["value"] == case["expected_outputs"][objective["output"]])
            passed = output_valid and all(
                any(event["t_ns"] < output_time for event in records)
                for records in observed_inputs.values())
            objective_results.append({"type": kind, "passed": bool(passed),
                                      "required_inputs": objective["inputs"],
                                      "observed_inputs": observed_inputs,
                                      "output": objective["output"],
                                      "output_t_ns": output_time,
                                      "diagnostic": "Every trusted input range has a completed native calculation before the ledger output is published."
                                      if passed else
                                      "The ledger was missing a native calculation for one or more trusted input ranges before publication."})
        else:
            errors = [event for event in events if event["event"] in {"WORKER_ERROR", "OPERATION_ERROR"}]
            objective_results.append({"type": kind, "passed": not errors,
                                      "error_events": len(errors)})
    if not complete_evidence:
        status, validity = "INCONCLUSIVE", "INCOMPLETE"
    elif all(item["passed"] for item in constraints) and all(item["passed"] for item in objective_results):
        status, validity = "PASS", "VALID"
    else:
        status, validity = "FAIL", "VALID"
    completion = sorted(by_name.get("WORKER_COMPLETE", []), key=lambda item: item["t_ns"])
    duration = max((event["t_ns"] for event in events), default=0)
    cpu_measurements = [{"worker_id": event["worker_id"],
                         "operation_index": event["operation_index"],
                         "operation": event["detail"], "duration_ns": event["duration_ns"],
                         "reported_value": event["value"]}
                        for event in by_name.get("CPU_COMPLETE", [])]
    send_events = by_name.get("IPC_SEND_ATTEMPT", [])
    reply_events = by_name.get("IPC_COMPLETE", [])
    ipc_latencies = []
    for send in send_events:
        match = next((reply for reply in reply_events
                      if reply["worker_id"] == send["worker_id"] and
                      reply["endpoint_id"] == send["endpoint_id"] and
                      reply["operation_index"] == send["operation_index"]), None)
        if match is not None and match["t_ns"] >= send["t_ns"]:
            ipc_latencies.append({"worker_id": send["worker_id"],
                                  "endpoint_id": send["endpoint_id"],
                                  "operation_index": send["operation_index"],
                                  "round_trip_ns": match["t_ns"] - send["t_ns"]})
    return {
        "result_schema_version": 2,
        "run_id": run_id,
        "assignment_id": assignment["assignment_id"],
        "contract_revision": assignment.get("contract_revision", 1),
        "case_id": case_id,
        "status": status,
        "execution_validity": validity,
        "puzzle_satisfaction": "SATISFIED" if status == "PASS" else
                               "NOT_SATISFIED" if status == "FAIL" else "INCONCLUSIVE",
        "native_execution": any(event["event"] == "WORKLOAD_START" for event in events) and
                            target_identity is not None and
                            target_identity.get("verified_qnx_8_0") is True,
        "target_identity": target_identity,
        "engineering_constraints": constraints,
        "objectives": objective_results,
        "component_completion_order": [event["worker_id"] for event in completion],
        "native_events": events,
        "summary": summary,
        "performance_metrics": {
            "native_event_span_ns": duration,
            "observed_event_count": len(events),
            "worker_count": len(worker_ids),
            "endpoint_count": len(plan["endpoints"]),
            "resource_count": len(plan["resources"]),
            "operation_count": sum(len(item["operations"]) for item in plan["components"]),
            "message_transactions": len(by_name.get("IPC_SEND_ATTEMPT", [])),
            "cpu_operations": cpu_measurements,
            "ipc_round_trip_measurements": ipc_latencies,
        },
        "incomplete_reasons": [] if complete_evidence else [parse_error or
            "target identity, event buffer, native summary, or worker evidence is incomplete"],
    }


def build_native(config: dict[str, Any]) -> dict[str, Any]:
    compiler = phase0.compiler_or_fail(config)
    if not NATIVE_SOURCE.is_file():
        raise SystemPlanError("v2 native executor source is missing", 4)
    NATIVE_BINARY.parent.mkdir(parents=True, exist_ok=True)
    result = phase0.run_qnx_compiler(config, NATIVE_SOURCE, NATIVE_BINARY, timeout=180)
    if result.returncode != 0 or not NATIVE_BINARY.is_file():
        raise SystemPlanError(f"QNX qcc could not build the v2 executor: {(result.stdout + result.stderr).strip()}", 4)
    return {"compiler": compiler, "binary": str(NATIVE_BINARY), "target": "gcc_ntox86_64"}


def run_native_guard_tests(config_path: Path) -> dict[str, Any]:
    """Prove the guest parser rejects malformed/unsupported compact plans before execution."""
    with _native_execution_lock():
        _require_clear_run_registry()
        return _run_native_guard_tests(config_path)


def _run_native_guard_tests(config_path: Path) -> dict[str, Any]:
    assignment = load_assignment()
    solution = _solution(SOLUTION_DIR / "batch_ledger_architecture_a.json")
    plan = compose_plan(assignment, solution, "short_lots")
    encoded = translate_plan(plan)
    cases = {
        "unsupported_operation": encoded.replace(
            "OP ledger_calc arithmetic_series_sum", "OP ledger_calc unsupported_op", 1),
        "invalid_input_reference": encoded.replace(
            "OP ledger_calc arithmetic_series_sum range_low",
            "OP ledger_calc arithmetic_series_sum missing_range", 1),
        "invalid_priority": encoded.replace("WORKER ledger_calc 35", "WORKER ledger_calc 51", 1),
    }
    config = phase0.load_config(config_path)
    build = build_native(config)
    host, user, identity, known_hosts = phase0.require_target_config(config)
    destination = phase0.target_destination(config, host, user)
    phase0.ensure_vmware_target_started(config)
    target_identity, identity_log = phase0.wait_for_target_identity(
        destination, identity, known_hosts, phase0.command_timeout(config),
        phase0.target_ready_timeout(config))
    if target_identity.get("verified_qnx_8_0") is not True:
        raise SystemPlanError("native guard tests require independently verified QNX 8.0 identity", 4)
    guard_id = "kp4b-guard" + uuid.uuid4().hex[:8]
    local_dir = ROOT / "artifacts" / "phase4b" / "native-validation" / guard_id
    local_dir.mkdir(parents=True, exist_ok=False)
    phase0.write_text(local_dir / "target_identity.log", identity_log)
    remote_base = phase0.safe_remote_base(config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
    remote_root = f"{remote_base}/phase4b-{guard_id}"
    command_timeout = phase0.command_timeout(config)
    results = []
    remote_created = False
    try:
        workload._remote_command(destination, identity, known_hosts,
                                 f"mkdir -p {shlex.quote(remote_root)}", command_timeout)
        remote_created = True
        phase0.scp_upload_many([NATIVE_BINARY], destination, identity, known_hosts,
                               remote_root, max(command_timeout, 30))
        workload._remote_command(destination, identity, known_hosts,
                                 f"chmod 700 {shlex.quote(remote_root + '/system_executor_v2')}",
                                 command_timeout)
        for index, (case_name, plan_text) in enumerate(cases.items(), 1):
            case_dir = local_dir / case_name
            case_dir.mkdir(parents=True, exist_ok=False)
            phase0.write_text(case_dir / "plan.kp2", plan_text)
            remote_case = f"{remote_root}/{case_name}"
            workload._remote_command(destination, identity, known_hosts,
                                     f"mkdir -p {shlex.quote(remote_case)}", command_timeout)
            phase0.scp_upload_many([case_dir / "plan.kp2"], destination, identity,
                                   known_hosts, remote_case, max(command_timeout, 30))
            run_id = f"{guard_id}-{index}"
            command = (f"cd {shlex.quote(remote_case)} || exit 1; "
                       f"../system_executor_v2 {shlex.quote(run_id)} > stdout.log 2> stderr.log; "
                       "native_status=$?; printf 'NATIVE_EXIT=%d\\n' \"$native_status\"")
            output = workload._remote_command(destination, identity, known_hosts,
                                               command, command_timeout)
            stdout = workload._read_remote_file(destination, identity, known_hosts,
                                                 remote_case, "stdout.log", command_timeout)
            stderr = workload._read_remote_file(destination, identity, known_hosts,
                                                 remote_case, "stderr.log", command_timeout)
            pid_file = workload._read_remote_file(destination, identity, known_hosts,
                                                   remote_case, "workload.pid", command_timeout)
            rejected = "NATIVE_EXIT=2" in output and pid_file == "__MISSING__" and \
                stdout in {"", "__MISSING__"} and "native validation" in stderr
            result = {"case": case_name, "native_exit": 2 if "NATIVE_EXIT=2" in output else None,
                      "rejected_before_pid_start": pid_file == "__MISSING__",
                      "stderr": stderr, "passed": rejected}
            results.append(result)
            phase0.write_text(case_dir / "result.json", json.dumps(result, indent=2) + "\n")
    finally:
        if remote_created:
            workload._remote_command(destination, identity, known_hosts,
                                     f"rm -rf {shlex.quote(remote_root)}", command_timeout)
    response = {"schema_version": 1, "native_qnx_8_0": True, "target_identity": target_identity,
                "native_build": build, "cases": results,
                "passed": len(results) == len(cases) and all(item["passed"] for item in results),
                "host_fixture_is_native_evidence": False,
                "artifact_directory": str(local_dir.relative_to(ROOT))}
    phase0.write_text(local_dir / "result.json", json.dumps(response, indent=2, sort_keys=True) + "\n")
    return response


def _run_trial(assignment: dict[str, Any], plan: dict[str, Any], case_id: str,
               config: dict[str, Any], trial_number: int, timeout_ms: int,
               run_id: str | None = None, cancel_event: Any | None = None,
               stage_callback: Any | None = None) -> dict[str, Any]:
    trial_started = time.perf_counter()

    def set_stage(name: str) -> None:
        if stage_callback is not None:
            try:
                stage_callback(name)
            except Exception:
                pass

    def check_cancelled() -> None:
        workload._raise_if_cancelled(cancel_event)

    if run_id is None:
        run_id = "kp4b-" + uuid.uuid4().hex[:12]
    if not _is_generated_run_id(run_id):
        raise SystemPlanError("run_id must be kp4b- followed by 12 lowercase hexadecimal digits")
    local_dir = ARTIFACT_ROOT / run_id
    local_dir.mkdir(parents=True, exist_ok=False)
    encoded_plan = translate_plan(plan)
    phase0.write_text(local_dir / "plan.json", json.dumps(plan, indent=2, sort_keys=True) + "\n")
    phase0.write_text(local_dir / "runtime_plan.kp2", encoded_plan)
    stage = {"target_identity_check_ms": 0.0, "deployment_ms": 0.0,
             "remote_process_startup_ms": 0.0, "native_process_wait_ms": 0.0,
             "telemetry_retrieval_ms": 0.0, "evaluation_ms": 0.0, "cleanup_ms": 0.0}
    identity_data = identity = known_hosts = destination = remote_root = remote_trial = None
    remote_created = False
    process_wait_started = 0.0
    cancelled = False
    native_output = ""
    error_message = None
    cleanup_status: dict[str, str] = {"workload.pid": "absent", "client.pid": "absent",
                                      "server.pid": "absent"}
    cleanup_error = None
    status = "INFRASTRUCTURE_ERROR"
    result_data: dict[str, Any]
    command_limit = phase0.command_timeout(config)
    try:
        check_cancelled()
        set_stage("Checking QNX target identity")
        host, user, identity, known_hosts = phase0.require_target_config(config)
        destination = phase0.target_destination(config, host, user)
        preflight_deadline = time.monotonic() + PREFLIGHT_TIMEOUT_SECONDS
        configured_ready_timeout = phase0.target_ready_timeout(config)
        startup_budget = min(VMWARE_START_TIMEOUT_SECONDS,
                             max(1, preflight_deadline - time.monotonic()))
        phase0.ensure_vmware_target_started(config, startup_timeout=startup_budget)
        check_cancelled()
        identity_budget = min(configured_ready_timeout,
                              int(preflight_deadline - time.monotonic()))
        if identity_budget < 1:
            raise phase0.Phase0Error("v2 target preflight exceeded its 150-second limit", 3)
        started = time.perf_counter()
        identity_data, identity_log = phase0.wait_for_target_identity(
            destination, identity, known_hosts, command_limit, identity_budget,
            cancel_check=check_cancelled)
        stage["target_identity_check_ms"] = round((time.perf_counter() - started) * 1000, 3)
        phase0.write_text(local_dir / "target_identity.log", identity_log)
        check_cancelled()
        remote_base = phase0.safe_remote_base(config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
        remote_root = f"{remote_base}/phase4b-{run_id}"
        remote_trial = f"{remote_root}/trial-001"
        set_stage("Preparing native deployment")
        started = time.perf_counter()
        check_cancelled()
        mark_remote_run_pending(run_id)
        remote_created = True
        workload._remote_command(destination, identity, known_hosts,
                                 f"mkdir -p {shlex.quote(remote_root)} {shlex.quote(remote_trial)}",
                                 command_limit)
        check_cancelled()
        phase0.scp_upload_many([NATIVE_BINARY, local_dir / "runtime_plan.kp2"],
                               destination, identity, known_hosts, remote_root,
                               max(command_limit, 30))
        check_cancelled()
        workload._remote_command(destination, identity, known_hosts,
                                 f"chmod 700 {shlex.quote(remote_root + '/system_executor_v2')} && "
                                 f"cp {shlex.quote(remote_root + '/runtime_plan.kp2')} "
                                 f"{shlex.quote(remote_trial + '/plan.kp2')}", command_limit)
        stage["deployment_ms"] = round((time.perf_counter() - started) * 1000, 3)
        child = ("exec ../system_executor_v2 " + shlex.quote(run_id) +
                 " > events.jsonl 2> stderr.log < /dev/null")
        check_cancelled()
        set_stage("Starting native executor")
        check_cancelled()
        started = time.perf_counter()
        workload._start_detached(destination, identity, known_hosts, remote_trial, child, command_limit)
        stage["remote_process_startup_ms"] = round((time.perf_counter() - started) * 1000, 3)
        check_cancelled()
        set_stage("Executing native workload")
        started = process_wait_started = time.perf_counter()
        try:
            native_output = workload._wait_for_process(
                destination, identity, known_hosts, remote_trial, "workload.pid", "events.jsonl",
                run_id, max(0.1, timeout_ms / 1000), command_limit,
                cancel_event=cancel_event, stage_timings=stage)
        except workload.WorkloadCancelled:
            raise
        except workload.WorkloadError as error:
            if error.exit_code != 3:
                raise
            error_message = str(error)
            native_output = workload._read_remote_file(destination, identity, known_hosts,
                                                        remote_trial, "events.jsonl", command_limit)
            if native_output == "__MISSING__":
                native_output = ""
        stage["native_process_wait_ms"] = round((time.perf_counter() - started) * 1000, 3)
        set_stage("Collecting native evidence")
        if native_output:
            phase0.write_text(local_dir / "native_output.jsonl", native_output.rstrip() + "\n")
        stderr = workload._read_remote_file(destination, identity, known_hosts,
                                            remote_trial, "stderr.log", command_limit)
        if stderr not in {"__MISSING__", ""}:
            phase0.write_text(local_dir / "native_stderr.log", stderr.rstrip() + "\n")
        set_stage("Evaluating native contract")
        evaluation_started = time.perf_counter()
        result_data = evaluate_native_output(assignment, plan, case_id, run_id,
                                             native_output, identity_data)
        stage["evaluation_ms"] = round((time.perf_counter() - evaluation_started) * 1000, 3)
        status = result_data["status"]
        if error_message and status == "INCONCLUSIVE":
            result_data["incomplete_reasons"] = [error_message]
    except (KeyboardInterrupt, workload.WorkloadCancelled) as cancellation:
        cancelled = True
        status = "INCONCLUSIVE"
        error_message = (str(cancellation) if isinstance(cancellation, workload.WorkloadCancelled)
                         else "native workload cancelled by operator")
        capture_error = None
        if remote_created and destination and identity:
            try:
                native_output = workload._read_remote_file(
                    destination, identity, known_hosts, remote_trial, "events.jsonl", command_limit)
                if native_output == "__MISSING__":
                    native_output = ""
            except (phase0.Phase0Error, workload.WorkloadError) as error:
                capture_error = f"partial telemetry retrieval failed: {error}"
        if native_output:
            phase0.write_text(local_dir / "native_output.jsonl", native_output.rstrip() + "\n")
        result_data = evaluate_native_output(assignment, plan, case_id, run_id,
                                             native_output, identity_data)
        result_data.update({"status": "INCONCLUSIVE", "execution_validity": "INCOMPLETE",
                            "puzzle_satisfaction": "INCONCLUSIVE"})
        result_data["incomplete_reasons"] = [error_message]
        if capture_error:
            result_data["incomplete_reasons"].append(capture_error)
        if process_wait_started:
            stage["native_process_wait_ms"] = round((time.perf_counter() - process_wait_started) * 1000, 3)
    except (phase0.Phase0Error, workload.WorkloadError, SystemPlanError) as error:
        error_message = str(error)
        if isinstance(error, (SystemPlanError, workload.WorkloadError)) and error.exit_code == 3:
            status = "INCONCLUSIVE"
        else:
            status = "INFRASTRUCTURE_ERROR"
        if native_output:
            phase0.write_text(local_dir / "native_output.jsonl", native_output.rstrip() + "\n")
        evaluation_started = time.perf_counter()
        result_data = evaluate_native_output(
            assignment, plan, case_id, run_id, native_output, identity_data)
        stage["evaluation_ms"] = round((time.perf_counter() - evaluation_started) * 1000, 3)
        prior_reasons = result_data.get("incomplete_reasons", [])
        result_data["status"] = status
        if status in {"INCONCLUSIVE", "INFRASTRUCTURE_ERROR"}:
            result_data["puzzle_satisfaction"] = "INCONCLUSIVE"
        result_data["incomplete_reasons"] = list(dict.fromkeys([error_message, *prior_reasons]))
    finally:
        set_stage("Verifying run-scoped cleanup")
        cleanup_started = time.perf_counter()
        if remote_created and destination and identity:
            try:
                cleanup_status = workload._cleanup_remote_trial(
                    destination, identity, known_hosts, remote_trial, run_id, command_limit)
                _remove_remote_run(destination, identity, known_hosts, remote_root, command_limit)
            except (phase0.Phase0Error, workload.WorkloadError) as error:
                cleanup_error = str(error)
        stage["cleanup_ms"] = round((time.perf_counter() - cleanup_started) * 1000, 3)
    cleanup_verified = cleanup_error is None and set(cleanup_status) == {
        "workload.pid", "client.pid", "server.pid"} and all(
        value in {"absent", "terminated", "stale_pid"} for value in cleanup_status.values())
    if cleanup_verified and remote_created:
        try:
            clear_remote_run_pending(run_id)
        except (OSError, SystemPlanError) as error:
            cleanup_verified = False
            cleanup_error = f"local pending-run registry could not be cleared: {error}"
    if not cleanup_verified:
        status = "INFRASTRUCTURE_ERROR"
        result_data.update({"status": status, "execution_validity": "INCOMPLETE",
                            "puzzle_satisfaction": "INCONCLUSIVE"})
    result = {
        **result_data, "trial": trial_number, "cleanup_verified": cleanup_verified,
        "cancelled": cancelled,
        "cleanup_status": cleanup_status, "cleanup_error": cleanup_error,
        "error": error_message, "stage_timings_ms": stage,
        "end_to_end_ms": round((time.perf_counter() - trial_started) * 1000, 3),
        "artifact_directory": str(local_dir.relative_to(ROOT)),
    }
    phase0.write_text(local_dir / "result.json", json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def run_case(assignment: dict[str, Any], solution: Any, case_id: str, config_path: Path,
             trials: int = 1, timeout_ms: int | None = None,
             run_id: str | None = None, cancel_event: Any | None = None,
             stage_callback: Any | None = None) -> dict[str, Any]:
    if stage_callback is not None:
        stage_callback("Validating composed system")
    _integer(trials, 1, 20, "trials")
    if run_id is not None and trials != 1:
        raise SystemPlanError("an explicit run_id is supported only for a single trial")
    if run_id is not None and not _is_generated_run_id(run_id):
        raise SystemPlanError("run_id must be kp4b- followed by 12 lowercase hexadecimal digits")
    plan = compose_plan(assignment, solution, case_id)
    deadline = plan["duration_limit_ms"] if timeout_ms is None else _integer(timeout_ms, 100, 30000, "timeout_ms")
    try:
        config = phase0.load_config(config_path)
    except phase0.Phase0Error as error:
        raise SystemPlanError("The private QNX configuration could not be loaded.", 4) from error
    batch_id = "batch-" + uuid.uuid4().hex[:12]
    batch_dir = ARTIFACT_ROOT / batch_id
    results = []
    with _native_execution_lock():
        _require_clear_run_registry()
        if stage_callback is not None:
            stage_callback("Building native QNX executor")
        build_start = time.perf_counter()
        try:
            build = build_native(config)
        except phase0.Phase0Error as error:
            raise SystemPlanError("The native QNX executor could not be built.", 4) from error
        build_ms = round((time.perf_counter() - build_start) * 1000, 3)
        batch_dir.mkdir(parents=True, exist_ok=False)
        for number in range(1, trials + 1):
            result = _run_trial(assignment, plan, case_id, config, number, deadline,
                                run_id if number == 1 else None, cancel_event, stage_callback)
            results.append(result)
            if result["cancelled"] or not result["cleanup_verified"]:
                break
    counts = {status: sum(item["status"] == status for item in results) for status in sorted(RESULT_STATUSES)}
    elapsed = [item["end_to_end_ms"] for item in results]
    summary = {
        "result_schema_version": 2, "batch_id": batch_id,
        "assignment_id": assignment["assignment_id"], "solution_name": None,
        "contract_revision": assignment.get("contract_revision", 1),
        "case_id": case_id, "native_build": build, "native_build_ms": build_ms,
        "trial_count": len(results), "requested_trial_count": trials,
        "cancelled": any(item["cancelled"] for item in results), "counts": counts,
        "end_to_end_ms": {"min": round(min(elapsed), 3), "median": round(statistics.median(elapsed), 3),
                           "max": round(max(elapsed), 3)},
        "trials": results,
    }
    summary["artifact_directory"] = str(batch_dir.relative_to(ROOT))
    phase0.write_text(batch_dir / "result.json", json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary


def _solution(path: Path) -> Any:
    return load_json(path)


def local_solution_path(assignment: dict[str, Any]) -> Path:
    return LOCAL_SOLUTION_DIR / f"{assignment['assignment_id']}.json"


def load_player_solution(assignment: dict[str, Any], path: Path | None) -> Any:
    selected = path or local_solution_path(assignment)
    if not selected.is_file():
        raise SystemPlanError(
            f"no player solution at {selected}; run `python scripts/system_plan.py init` first")
    return _solution(selected)


def initialize_solution(assignment: dict[str, Any], reset: bool = False) -> Path:
    destination = local_solution_path(assignment)
    if destination.exists() and not reset:
        raise SystemPlanError(f"player solution already exists at {destination}; use reset explicitly")
    initial = _solution(SOLUTION_DIR / f"{assignment['initial_solution_id']}.json")
    validate_solution(assignment, initial)
    destination.parent.mkdir(parents=True, exist_ok=True)
    phase0.write_json_state(destination, initial)
    return destination


def load_progress() -> dict[str, Any]:
    if not PROGRESS_PATH.is_file():
        return {"schema_version": 1, "completed_assignments": []}
    progress = load_json(PROGRESS_PATH, 256_000)
    if not isinstance(progress, dict) or progress.get("schema_version") != 1 or \
            not isinstance(progress.get("completed_assignments"), list):
        raise SystemPlanError("existing v2 progress file has an invalid format")
    if any(not isinstance(item, str) or not ID_PATTERN.fullmatch(item)
           for item in progress["completed_assignments"]):
        raise SystemPlanError("existing v2 progress file has an invalid assignment identifier")
    certificates = progress.get("certifications_by_contract", {})
    if (not isinstance(certificates, dict) or
            any(not isinstance(revisions, dict) for revisions in certificates.values())):
        raise SystemPlanError("existing v2 progress has an invalid contract history")
    return progress


def requires_revalidation(assignment: dict[str, Any], progress: dict[str, Any]) -> bool:
    revision = assignment.get("contract_revision", 1)
    assignment_id = assignment["assignment_id"]
    certificate = progress.get("certifications_by_contract", {}).get(assignment_id, {}).get(str(revision))
    return (revision > 1 and assignment_id in progress["completed_assignments"] and
            not (isinstance(certificate, dict) and certificate.get("assignment_id") == assignment_id and
                 certificate.get("contract_revision") == revision and certificate.get("certified") is True))


def _records_path(contract_revision: int) -> Path:
    if contract_revision == 1:
        return RECORDS_PATH
    return RECORDS_PATH.with_name(f"{RECORDS_PATH.stem}-revision-{contract_revision}{RECORDS_PATH.suffix}")


def load_optimization_records(contract_revision: int = 1) -> dict[str, Any]:
    path = _records_path(contract_revision)
    if not path.is_file():
        return {"schema_version": 1, "assignments": {}}
    records = load_json(path, 2_000_000)
    _exact(records, {"schema_version", "assignments"}, "optimization records")
    if records["schema_version"] != 1 or not isinstance(records["assignments"], dict):
        raise SystemPlanError("optimization records have an unsupported structure")
    return records


def _record_native_personal_bests(assignment: dict[str, Any], solution: Any,
                                  case_results: list[dict[str, Any]]) -> dict[str, Any] | None:
    trials = [trial for case in case_results for trial in case.get("trials", [])]
    if not trials or any(trial.get("status") != "PASS" or trial.get("native_execution") is not True or
                         not isinstance(trial.get("target_identity"), dict) or
                         trial["target_identity"].get("verified_qnx_8_0") is not True or
                         trial.get("cleanup_verified") is not True for trial in trials):
        return None
    plan = compose_plan(assignment, solution, assignment["input_cases"][0]["id"])
    operation_counts = []
    message_counts = []
    completion_latencies = []
    for trial in trials:
        events = trial.get("native_events")
        if not isinstance(events, list) or not events:
            return None
        operation_counts.append(sum(event.get("event") == "OP_COMPLETE" for event in events))
        message_counts.append(sum(event.get("event") == "IPC_COMPLETE" for event in events))
        starts = [event["t_ns"] for event in events if event.get("event") == "WORKLOAD_START"]
        outputs = [event["t_ns"] for event in events if event.get("event") == "FUNCTIONAL_OUTPUT"]
        if not starts or not outputs or any(not isinstance(value, int) for value in starts + outputs):
            return None
        completion_latencies.append(max(outputs) - min(starts))
    metrics = {
        "worker_count": len(plan["components"]),
        "endpoint_count": len(plan["endpoints"]),
        "mutex_count": len(plan["resources"]),
        "static_operation_count": sum(len(worker["operations"]) for worker in plan["components"]),
        "observed_executed_operation_count": round(statistics.median(operation_counts)),
        "observed_message_transactions": round(statistics.median(message_counts)),
        "observed_functional_completion_latency_ns": round(statistics.median(completion_latencies)),
    }
    design_hash = hashlib.sha256(json.dumps(solution, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=True).encode("ascii")).hexdigest()
    revision = assignment.get("contract_revision", 1)
    records = load_optimization_records(revision)
    assignment_records = records["assignments"].setdefault(assignment["assignment_id"], {})
    recorded_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for metric, value in metrics.items():
        current = assignment_records.get(metric)
        if current is None or value < current["value"]:
            assignment_records[metric] = {
                "value": value,
                "recorded_at_utc": recorded_at,
                "design_hash": design_hash,
                "solution": solution,
            }
    path = _records_path(revision)
    path.parent.mkdir(parents=True, exist_ok=True)
    phase0.write_json_state(path, records)
    return assignment_records


def _case_summary(assignment: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": case["id"], "inputs": case["inputs"],
             "expected_outputs": case["expected_outputs"]} for case in assignment["input_cases"]]


def certify(assignment: dict[str, Any], solution: Any, config_path: Path,
            cancel_event: Any | None = None, stage_callback: Any | None = None) -> dict[str, Any]:
    assert_work_order_unlocked(assignment)
    validate_solution(assignment, solution)
    case_results = []
    for case in assignment["input_cases"]:
        run_options = {}
        if cancel_event is not None:
            run_options["cancel_event"] = cancel_event
        if stage_callback is not None:
            stage_callback(f"Certifying trusted case: {case['id']}")
            run_options["stage_callback"] = stage_callback
        result = run_case(assignment, solution, case["id"], config_path,
                          assignment["certification_trials"], **run_options)
        case_results.append(result)
        if result.get("cancelled", False) or any(
                trial.get("cleanup_verified") is not True for trial in result.get("trials", [])):
            break
    all_pass = (len(case_results) == len(assignment["input_cases"]) and
                all(result["counts"]["PASS"] == assignment["certification_trials"]
                    for result in case_results))
    cancelled = any(result.get("cancelled", False) for result in case_results)
    certification = {
        "schema_version": 1, "assignment_id": assignment["assignment_id"],
        "contract_revision": assignment.get("contract_revision", 1),
        "certified": all_pass, "cancelled": cancelled, "native_evidence_only": True,
        "completed_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cases": [{"case_id": result["case_id"], "counts": result["counts"],
                   "artifact_directory": result["artifact_directory"],
                   "cancelled": result.get("cancelled", False)} for result in case_results],
    }
    personal_records = None
    if all_pass:
        progress = load_progress()
        if assignment["assignment_id"] not in progress["completed_assignments"]:
            progress["completed_assignments"].append(assignment["assignment_id"])
        history = progress.setdefault("certifications_by_contract", {})
        previous = progress.get("last_certification")
        if (isinstance(previous, dict) and previous.get("certified") is True and
                isinstance(previous.get("assignment_id"), str)):
            history.setdefault(previous["assignment_id"], {}).setdefault(
                str(previous.get("contract_revision", 1)), previous)
        history.setdefault(assignment["assignment_id"], {})[str(certification["contract_revision"])] = certification
        progress["last_certification"] = certification
        try:
            phase0.write_json_state(PROGRESS_PATH, progress)
        except OSError:
            certification["certified"] = False
            certification["progress_error"] = "Native cases passed, but local certification progress could not be saved."
        else:
            try:
                personal_records = _record_native_personal_bests(assignment, solution, case_results)
            except (OSError, SystemPlanError, ValueError) as error:
                certification["optimization_record_error"] = str(error)
    return {"certification": certification, "case_results": case_results,
            "personal_records": personal_records}


def recover_remote_run(run_id: str, config_path: Path) -> dict[str, Any]:
    """Recover only one validated v2 run directory after an unclean host interruption."""
    if not _is_generated_run_id(run_id):
        raise SystemPlanError("recovery requires one safe kp4b-prefixed run identifier")
    with _native_execution_lock():
        return _recover_remote_run(run_id, config_path)


def _recover_remote_run(run_id: str, config_path: Path) -> dict[str, Any]:
    config = phase0.load_config(config_path)
    host, user, identity, known_hosts = phase0.require_target_config(config)
    destination = phase0.target_destination(config, host, user)
    phase0.ensure_vmware_target_started(config)
    identity_data, identity_log = phase0.wait_for_target_identity(
        destination, identity, known_hosts, phase0.command_timeout(config),
        phase0.target_ready_timeout(config))
    if not identity_data.get("verified_qnx_8_0"):
        raise SystemPlanError("recovery target identity was not verified as QNX 8.0", 4)
    remote_root = (f"{phase0.safe_remote_base(config.get('remote_base_dir', '/tmp/kernel-panic-phase0'))}"
                   f"/phase4b-{run_id}")
    remote_trial = f"{remote_root}/trial-001"
    statuses = workload._cleanup_remote_trial(
        destination, identity, known_hosts, remote_trial, run_id,
        phase0.command_timeout(config))
    if set(statuses) != {"workload.pid", "client.pid", "server.pid"} or \
            any(status not in {"absent", "stale_pid", "terminated"}
                for status in statuses.values()):
        raise SystemPlanError("run-scoped QNX cleanup could not be verified", 4)
    _remove_remote_run(destination, identity, known_hosts, remote_root,
                       max(phase0.command_timeout(config), 20))
    document = {"schema_version": 1, "runs": {}}
    if RECOVERY_PATH.is_file():
        document = load_json(RECOVERY_PATH, 32768)
        _exact(document, {"schema_version", "runs"}, "local recovery record")
        if document["schema_version"] != 1 or not isinstance(document["runs"], dict):
            raise SystemPlanError("local recovery record has an unsupported structure", 4)
    document["runs"][run_id] = {
        "target_release": identity_data.get("release"),
        "verified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cleanup_status": statuses,
    }
    while len(document["runs"]) > 128:
        oldest = min((key for key in document["runs"] if key != run_id),
                     key=lambda key: (str(document["runs"][key].get("verified_at_utc", ""))
                                      if isinstance(document["runs"][key], dict) else "", key))
        del document["runs"][oldest]
    phase0.write_json_state(RECOVERY_PATH, document)
    clear_remote_run_pending(run_id)
    return {"run_id": run_id, "target_release": identity_data.get("release"),
            "target_identity_verified": True, "cleanup_status": statuses,
            "remote_run_directory_removed": True, "cleanup_verified": True}


def recovery_verified_for_run(run_id: str) -> bool:
    if not RECOVERY_PATH.is_file():
        return False
    document = load_json(RECOVERY_PATH, 32768)
    _exact(document, {"schema_version", "runs"}, "local recovery record")
    if document["schema_version"] != 1 or not isinstance(document["runs"], dict):
        raise SystemPlanError("local recovery record has an unsupported structure", 4)
    recovery = document["runs"].get(run_id)
    if not isinstance(recovery, dict) or set(recovery) != {
            "target_release", "verified_at_utc", "cleanup_status"}:
        return False
    statuses = recovery["cleanup_status"]
    return (recovery["target_release"] == "8.0.0" and isinstance(statuses, dict) and
            set(statuses) == {"workload.pid", "client.pid", "server.pid"} and
            all(value in {"absent", "stale_pid", "terminated"} for value in statuses.values()))


def run_acceptance_matrix(assignment: dict[str, Any], config_path: Path, trials: int) -> dict[str, Any]:
    """Native per-assignment acceptance matrix; labels never reach the native evaluator."""
    _integer(trials, 10, 20, "matrix trials")
    configurations = {
        "batch_ledger": {
            "single_worker": ("batch_ledger_single_worker.json", "PASS"),
            "architecture_a": ("batch_ledger_architecture_a.json", "PASS"),
            "architecture_b": ("batch_ledger_architecture_b.json", "PASS"),
            "starter": ("batch_ledger_initial.json", "FAIL"),
            "incorrect_function": ("batch_ledger_incorrect_function.json", "FAIL"),
            "skipped_zero_input": ("batch_ledger_skipped_zero_input.json", "FAIL"),
        },
        "shared_actuator": {
            "shared_resource": ("shared_actuator_shared_resource.json", "PASS"),
            "single_owner_service": ("shared_actuator_service.json", "PASS"),
            "starter": ("shared_actuator_initial.json", "FAIL"),
            "missing_serialization": ("shared_actuator_incomplete.json", "FAIL"),
        },
        "telemetry_router": {
            "centralized": ("telemetry_router_central.json", "PASS"),
            "distributed": ("telemetry_router_distributed.json", "PASS"),
            "starter": ("telemetry_router_initial.json", "FAIL"),
            "missing_route": ("telemetry_router_incomplete.json", "FAIL"),
        },
    }
    labels = configurations.get(assignment["assignment_id"])
    if labels is None:
        raise SystemPlanError("no native acceptance matrix is defined for this assignment")
    matrix_id = "matrix-" + uuid.uuid4().hex[:12]
    output: dict[str, Any] = {"schema_version": 1, "matrix_id": matrix_id,
                              "assignment_id": assignment["assignment_id"],
                              "native_execution_required": True, "trial_policy": trials,
                              "runs": []}
    matrix_path = ROOT / "artifacts" / "phase4d" / assignment["assignment_id"] / "acceptance" / f"{matrix_id}.json"
    matrix_path.parent.mkdir(parents=True, exist_ok=True)
    phase0.write_text(matrix_path, json.dumps(output, indent=2, sort_keys=True) + "\n")
    for label, (filename, expected_status) in labels.items():
        candidate = _solution(SOLUTION_DIR / filename)
        validate_solution(assignment, candidate)
        for case in assignment["input_cases"]:
            result = run_case(assignment, candidate, case["id"], config_path, trials)
            output["runs"].append({"configuration": label, "case_id": case["id"],
                                   "expected_status": expected_status,
                                   "counts": result["counts"],
                                   "end_to_end_ms": result["end_to_end_ms"],
                                   "artifact_directory": result["artifact_directory"]})
            phase0.write_text(matrix_path, json.dumps(output, indent=2, sort_keys=True) + "\n")
    mismatches = []
    for row in output["runs"]:
        intended = row["expected_status"]
        if row["counts"][intended] != trials or sum(
                count for status, count in row["counts"].items() if status != intended) != 0:
            mismatches.append({"configuration": row["configuration"], "case_id": row["case_id"],
                               "expected_status": intended, "counts": row["counts"]})
    output["validation"] = {"passed": not mismatches, "mismatches": mismatches}
    phase0.write_text(matrix_path, json.dumps(output, indent=2, sort_keys=True) + "\n")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    config_path = Path(os.environ.get("KERNEL_PANIC_CONFIG", str(phase0.DEFAULT_CONFIG)))
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("list", help="list the v2 headless proof assignment")
    init_parser = subparsers.add_parser("init", help="copy the inadequate starter system into the ignored local workspace")
    init_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    reset_parser = subparsers.add_parser("reset", help="restore the assignment's trusted initial player solution")
    reset_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    progress_parser = subparsers.add_parser("progress", help="show local v2 certification progress")
    progress_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    inspect_parser = subparsers.add_parser("inspect", help="show trusted briefing, cases, constraints, and objectives")
    inspect_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    validate_parser = subparsers.add_parser("validate", help="validate a player-created component plan")
    validate_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    validate_parser.add_argument("--solution", type=Path, required=True)
    validate_parser.add_argument("--case", required=True)
    build_parser = subparsers.add_parser("build", help="cross-compile the generic native QNX executor")
    build_parser.add_argument("--config", type=Path, default=config_path)
    run_parser = subparsers.add_parser("run", help="run one selected case on native QNX")
    run_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    run_parser.add_argument("--solution", type=Path)
    run_parser.add_argument("--case", required=True)
    run_parser.add_argument("--config", type=Path, default=config_path)
    run_parser.add_argument("--trials", type=int, default=1)
    run_parser.add_argument("--timeout-ms", type=int)
    run_parser.add_argument("--run-id", help="optional safe identifier for one native trial")
    certify_parser = subparsers.add_parser("certify", help="run all trusted cases and persist only complete native passes")
    certify_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    certify_parser.add_argument("--solution", type=Path)
    certify_parser.add_argument("--config", type=Path, default=config_path)
    matrix_parser = subparsers.add_parser("matrix", help="execute the Phase 4B native acceptance matrix")
    matrix_parser.add_argument("--assignment", type=Path, default=PUZZLE_PATH)
    matrix_parser.add_argument("--config", type=Path, default=config_path)
    matrix_parser.add_argument("--trials", type=int, default=10)
    guard_parser = subparsers.add_parser("native-guard-test", help="run malformed-plan rejection tests on native QNX")
    guard_parser.add_argument("--config", type=Path, default=config_path)
    recover_parser = subparsers.add_parser(
        "recover-run", help="verify cleanup and remove one interrupted v2 run directory")
    recover_parser.add_argument("--run-id", required=True)
    recover_parser.add_argument("--config", type=Path, default=config_path)
    args = parser.parse_args(argv)
    try:
        if args.action == "recover-run":
            response = recover_remote_run(args.run_id, args.config)
            print(json.dumps(response, indent=2, sort_keys=True))
            return 0
        if args.action == "list":
            assignment = load_assignment()
            progress = load_progress()
            print(json.dumps({"assignments": [{"id": assignment["assignment_id"],
                                                "title": assignment["title"],
                                                "status": "completed" if assignment["assignment_id"] in
                                                progress["completed_assignments"] else "available"}]}, indent=2))
            return 0
        assignment_path = getattr(args, "assignment", PUZZLE_PATH)
        assignment = load_assignment(assignment_path)
        if args.action == "init":
            print(json.dumps({"solution": str(initialize_solution(assignment)), "initialized": True}, indent=2))
            return 0
        if args.action == "reset":
            print(json.dumps({"solution": str(initialize_solution(assignment, reset=True)), "reset": True}, indent=2))
            return 0
        if args.action == "progress":
            progress = load_progress()
            print(json.dumps({"assignment_id": assignment["assignment_id"],
                              "completed": assignment["assignment_id"] in progress["completed_assignments"],
                              "saved_solution": local_solution_path(assignment).is_file(),
                              "last_certification": progress.get("last_certification")}, indent=2))
            return 0
        if args.action == "inspect":
            print(json.dumps({"assignment_id": assignment["assignment_id"],
                              "title": assignment["title"], "briefing": assignment["briefing"],
                              "engineering_context": assignment["engineering_context"],
                              "requirements": assignment["requirements"], "cases": _case_summary(assignment),
                              "budget": assignment["budget"],
                              "mandatory_objectives": assignment["mandatory_objectives"]}, indent=2))
            return 0
        if args.action == "matrix":
            matrix = run_acceptance_matrix(assignment, args.config, args.trials)
            print(json.dumps(matrix, indent=2))
            if matrix["validation"]["passed"]:
                return 0
            if any(row["counts"]["INFRASTRUCTURE_ERROR"] for row in matrix["runs"]):
                return 4
            if any(row["counts"]["INCONCLUSIVE"] for row in matrix["runs"]):
                return 3
            return 1
        if args.action == "build":
            print(json.dumps(build_native(phase0.load_config(args.config)), indent=2, sort_keys=True))
            return 0
        if args.action == "native-guard-test":
            response = run_native_guard_tests(args.config)
            print(json.dumps(response, indent=2))
            return 0 if response["passed"] else 1
        candidate = load_player_solution(assignment, args.solution) if args.action in {"run", "certify"} else _solution(args.solution)
        if args.action == "validate":
            plan = compose_plan(assignment, candidate, args.case)
            print(json.dumps({"valid": True, "case_id": args.case,
                              "workers": len(plan["components"]), "endpoints": len(plan["endpoints"]),
                              "resources": len(plan["resources"]),
                              "operations": sum(len(item["operations"]) for item in plan["components"]),
                              "plan_bytes": len(translate_plan(plan).encode("ascii"))}, indent=2))
            return 0
        if args.action == "certify":
            response = certify(assignment, candidate, args.config)
            print(json.dumps(response, indent=2))
            if response["certification"]["certified"]:
                return 0
            if response["certification"]["cancelled"] or any(
                    result["counts"]["INCONCLUSIVE"] for result in response["case_results"]):
                return 3
            if any(result["counts"]["INFRASTRUCTURE_ERROR"]
                   for result in response["case_results"]):
                return 4
            return 1
        assert_work_order_unlocked(assignment)
        response = run_case(assignment, candidate, args.case, args.config,
                           args.trials, args.timeout_ms, args.run_id)
        print(json.dumps(response, indent=2))
        counts = response["counts"]
        if counts["INFRASTRUCTURE_ERROR"]:
            return 4
        if counts["INCONCLUSIVE"]:
            return 3
        if counts["FAIL"]:
            return 1
        return 0
    except (SystemPlanError, phase0.Phase0Error, workload.WorkloadError) as error:
        print(f"system plan: {error}", file=sys.stderr)
        return getattr(error, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())
