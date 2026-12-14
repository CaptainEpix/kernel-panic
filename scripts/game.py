"""Puzzle contracts, player solutions, native evaluation, and local campaign state."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from . import phase0, workload
except ImportError:  # Running as `python scripts/game.py`.
    import phase0
    import workload


ROOT = Path(__file__).resolve().parents[1]
PUZZLE_DIR = ROOT / "config" / "puzzles"
LOCAL_GAME_DIR = ROOT / ".local" / "game"
DEFAULT_PROGRESS = LOCAL_GAME_DIR / "progress.json"
DEFAULT_SOLUTIONS = LOCAL_GAME_DIR / "solutions"
MAX_PUZZLE_BYTES = 65536
MAX_TRIALS = 100
GAME_STATUSES = {"PASS", "FAIL", "INCONCLUSIVE", "INFRASTRUCTURE_ERROR"}
SOLUTION_ID = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
WORKER_PATH = re.compile(
    r"^workers\.([A-Za-z0-9_-]{1,31})\.(priority|scheduling_policy|role|type|operations\.[0-2]\.(?:units|op|resource|channel|value))$"
)
OPTION_PATH = re.compile(r"^options\.([A-Za-z0-9_-]{1,31})$")
EDITABLE_WORKER_PATH = re.compile(
    r"^workers\.([A-Za-z0-9_-]{1,31})\.(priority|scheduling_policy|operations\.[0-2]\.units)$"
)
NATIVE_OBJECTIVE_TYPES = {
    "required_event", "observed_priority", "event_order", "completion_order",
    "all_workers_completed", "no_unexpected_errors", "maximum_worker_count",
    "maximum_duration_ms",
}
GAME_OBJECTIVE_TYPES = NATIVE_OBJECTIVE_TYPES | {
    "observed_priority_at_least", "ipc_reply_valid",
}


class GameError(Exception):
    """An expected puzzle contract or gameplay CLI failure."""

    def __init__(self, message: str, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


def default_progress_path() -> Path:
    return Path(os.environ.get("KERNEL_PANIC_GAME_PROGRESS", str(DEFAULT_PROGRESS)))


def _fail(message: str) -> None:
    raise GameError(message)


def _exact_keys(value: Any, keys: set[str], context: str) -> None:
    if not isinstance(value, dict):
        _fail(f"{context} must be a JSON object")
    missing = keys - value.keys()
    extra = value.keys() - keys
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {', '.join(sorted(missing))}")
        if extra:
            details.append(f"unknown {', '.join(sorted(extra))}")
        _fail(f"{context}: {'; '.join(details)}")


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _read_json(path: Path, maximum: int = MAX_PUZZLE_BYTES) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise GameError(f"cannot read {path}: {error}") from error
    if len(raw) > maximum:
        _fail(f"{path} exceeds the {maximum}-byte contract limit")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_without_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise GameError(f"invalid JSON in {path}: {error}") from error


def _safe_id(value: Any, context: str) -> str:
    if not isinstance(value, str) or not workload.IDENTIFIER.fullmatch(value):
        _fail(f"{context} must be a simple identifier")
    return value


def _int(value: Any, minimum: int, maximum: int, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        _fail(f"{context} must be an integer from {minimum} to {maximum}")
    return value


def _path_get(system: dict[str, Any], path: str) -> Any:
    worker_match = WORKER_PATH.fullmatch(path)
    if worker_match:
        worker_id, field = worker_match.groups()
        workers = {item["id"]: item for item in system["workers"]}
        if worker_id not in workers:
            _fail(f"parameter path {path!r} references an unknown worker")
        worker = workers[worker_id]
        if field.startswith("operations."):
            _, index, leaf = field.split(".")
            if int(index) >= len(worker["operations"]):
                _fail(f"parameter path {path!r} references an unavailable operation")
            return worker["operations"][int(index)][leaf]
        return worker[field]
    option_match = OPTION_PATH.fullmatch(path)
    if option_match:
        key = option_match.group(1)
        if key not in system["options"]:
            _fail(f"parameter path {path!r} references an unknown option")
        return system["options"][key]
    _fail(f"unsupported system parameter path {path!r}")


def _path_set(system: dict[str, Any], path: str, value: Any) -> None:
    worker_match = WORKER_PATH.fullmatch(path)
    if worker_match:
        worker_id, field = worker_match.groups()
        workers = {item["id"]: item for item in system["workers"]}
        if worker_id not in workers:
            _fail(f"parameter path {path!r} references an unknown worker")
        if field.startswith("operations."):
            _, index, leaf = field.split(".")
            index_value = int(index)
            if index_value >= len(workers[worker_id]["operations"]):
                _fail(f"parameter path {path!r} references an unavailable operation")
            workers[worker_id]["operations"][index_value][leaf] = value
        else:
            workers[worker_id][field] = value
        return
    option_match = OPTION_PATH.fullmatch(path)
    if option_match:
        key = option_match.group(1)
        if key not in system["options"]:
            _fail(f"parameter path {path!r} references an unknown option")
        system["options"][key] = value
        return
    _fail(f"unsupported system parameter path {path!r}")


def _parameter_value(parameter: dict[str, Any], system: dict[str, Any],
                     changes: dict[str, Any]) -> Any:
    if parameter["id"] in changes:
        return changes[parameter["id"]]
    if parameter["path"] is None:
        return parameter["initial"]
    return _path_get(system, parameter["path"])


def _validate_objective(objective: Any, worker_ids: set[str], context: str) -> None:
    if not isinstance(objective, dict) or not isinstance(objective.get("type"), str):
        _fail(f"{context} must be an objective object")
    kind = objective["type"]
    shapes: dict[str, set[str]] = {
        "required_event": {"id", "type", "worker_id", "event", "description"},
        "observed_priority": {"id", "type", "worker_id", "event", "priority", "description"},
        "observed_priority_at_least": {"id", "type", "worker_id", "event", "minimum", "description"},
        "event_order": {"id", "type", "events", "description"},
        "completion_order": {"id", "type", "workers", "description"},
        "all_workers_completed": {"id", "type", "description"},
        "no_unexpected_errors": {"id", "type", "description"},
        "maximum_worker_count": {"id", "type", "maximum", "description"},
        "maximum_duration_ms": {"id", "type", "maximum", "description"},
        "ipc_reply_valid": {"id", "type", "worker_id", "description"},
    }
    if kind not in GAME_OBJECTIVE_TYPES:
        _fail(f"{context}.type is unsupported")
    _exact_keys(objective, shapes[kind], context)
    _safe_id(objective["id"], f"{context}.id")
    if not isinstance(objective["description"], str) or not objective["description"].strip():
        _fail(f"{context}.description must be non-empty text")
    if kind in {"required_event", "observed_priority", "observed_priority_at_least", "ipc_reply_valid"}:
        if _safe_id(objective["worker_id"], f"{context}.worker_id") not in worker_ids:
            _fail(f"{context}.worker_id does not identify a configured worker")
    if kind in {"required_event", "observed_priority", "observed_priority_at_least"}:
        if objective["event"] not in workload.EVENT_NAMES:
            _fail(f"{context}.event is unsupported")
    if kind == "observed_priority":
        _int(objective["priority"], 1, 253, f"{context}.priority")
    elif kind == "observed_priority_at_least":
        _int(objective["minimum"], 1, 253, f"{context}.minimum")
    elif kind == "event_order":
        refs = objective["events"]
        if not isinstance(refs, list) or not 2 <= len(refs) <= 8:
            _fail(f"{context}.events must contain 2 to 8 event references")
        for index, reference in enumerate(refs):
            _exact_keys(reference, {"worker_id", "event"}, f"{context}.events[{index}]")
            if _safe_id(reference["worker_id"], f"{context}.events[{index}].worker_id") not in worker_ids:
                _fail(f"{context}.events[{index}] references an unknown worker")
            if reference["event"] not in workload.EVENT_NAMES:
                _fail(f"{context}.events[{index}].event is unsupported")
    elif kind == "completion_order":
        workers = objective["workers"]
        if not isinstance(workers, list) or len(workers) != len(worker_ids) or set(workers) != worker_ids:
            _fail(f"{context}.workers must name each configured worker exactly once")
    elif kind == "maximum_worker_count":
        _int(objective["maximum"], 1, workload.MAX_WORKERS, f"{context}.maximum")
    elif kind == "maximum_duration_ms":
        _int(objective["maximum"], 100, 30000, f"{context}.maximum")


def _native_objectives(puzzle: dict[str, Any]) -> list[dict[str, Any]]:
    objectives = []
    for objective in puzzle["mandatory_objectives"]:
        if objective["type"] in NATIVE_OBJECTIVE_TYPES:
            objectives.append({key: value for key, value in objective.items()
                               if key not in {"id", "description"}})
        elif objective["type"] == "observed_priority_at_least":
            objectives.append({"type": "required_event", "worker_id": objective["worker_id"],
                               "event": objective["event"]})
        elif objective["type"] == "ipc_reply_valid":
            objectives.append({"type": "required_event", "worker_id": objective["worker_id"],
                               "event": "IPC_COMPLETE"})
    if not any(item["type"] == "all_workers_completed" for item in objectives):
        objectives.append({"type": "all_workers_completed"})
    if not any(item["type"] == "no_unexpected_errors" for item in objectives):
        objectives.append({"type": "no_unexpected_errors"})
    return objectives


def validate_puzzle(puzzle: Any) -> dict[str, Any]:
    top_keys = {
        "schema_version", "puzzle_id", "campaign_order", "title", "briefing",
        "educational_context", "initial_system_configuration", "editable_parameters",
        "locked_parameters", "engineering_constraints", "mandatory_objectives",
        "optional_optimization_objectives", "evaluation_cases", "certification_trials",
        "tutorial_text", "technical_explanation",
    }
    required_keys = (top_keys if isinstance(puzzle, dict) and "certification_trials" in puzzle
                     else top_keys - {"certification_trials"})
    _exact_keys(puzzle, required_keys, "puzzle definition")
    if puzzle["schema_version"] != 1 or isinstance(puzzle["schema_version"], bool):
        _fail("puzzle schema_version must be integer 1")
    _safe_id(puzzle["puzzle_id"], "puzzle_id")
    _int(puzzle["campaign_order"], 1, 99, "campaign_order")
    puzzle.setdefault("certification_trials", 1)
    _int(puzzle["certification_trials"], 1, 10, "certification_trials")
    for field in ("title", "briefing", "educational_context", "tutorial_text", "technical_explanation"):
        if not isinstance(puzzle[field], str) or not puzzle[field].strip():
            _fail(f"{field} must be non-empty text")

    system = puzzle["initial_system_configuration"]
    _exact_keys(system, {"schema_version", "workload_id", "experiment", "duration_limit_ms",
                         "watchdog_ms", "workers", "options"},
                "initial_system_configuration")
    worker_ids = set()
    for worker in system["workers"] if isinstance(system["workers"], list) else []:
        _exact_keys(worker, {"id", "type", "role", "priority", "scheduling_policy",
                             "depends_on", "operations"}, "initial worker")
        worker_ids.add(_safe_id(worker["id"], "initial worker id"))
    if len(worker_ids) != len(system["workers"]):
        _fail("initial worker identifiers must be unique")

    parameters = puzzle["editable_parameters"]
    if not isinstance(parameters, list) or not parameters or len(parameters) > 24:
        _fail("editable_parameters must contain 1 to 24 entries")
    parameter_by_id: dict[str, dict[str, Any]] = {}
    parameter_paths: set[str] = set()
    for index, parameter in enumerate(parameters):
        context = f"editable_parameters[{index}]"
        _exact_keys(parameter, {"id", "path", "type", "initial", "minimum", "maximum",
                                "values", "description"}, context)
        parameter_id = _safe_id(parameter["id"], f"{context}.id")
        if parameter_id in parameter_by_id:
            _fail(f"duplicate editable parameter {parameter_id!r}")
        parameter_by_id[parameter_id] = parameter
        if not isinstance(parameter["description"], str) or not parameter["description"].strip():
            _fail(f"{context}.description must be non-empty text")
        path = parameter["path"]
        if path is not None:
            if not (EDITABLE_WORKER_PATH.fullmatch(path) or OPTION_PATH.fullmatch(path)):
                _fail(f"{context}.path is not player-editable")
            if path in parameter_paths:
                _fail(f"editable parameter paths must be unique: {path!r}")
            parameter_paths.add(path)
            initial_value = _path_get(system, path)
            if initial_value != parameter["initial"]:
                _fail(f"{context}.initial must match the initial system configuration")
        elif parameter["type"] != "enum":
            _fail(f"{context} without a workload path must be an enum parameter")
        if parameter["type"] == "integer":
            if parameter["values"] is not None:
                _fail(f"{context}.values must be null for integer parameters")
            minimum = _int(parameter["minimum"], 1, 200_000_000, f"{context}.minimum")
            maximum = _int(parameter["maximum"], minimum, 200_000_000, f"{context}.maximum")
            _int(parameter["initial"], minimum, maximum, f"{context}.initial")
        elif parameter["type"] == "boolean":
            if (parameter["minimum"] is not None or parameter["maximum"] is not None or
                    parameter["values"] != [False, True] or type(parameter["initial"]) is not bool):
                _fail(f"{context} has an invalid boolean contract")
        elif parameter["type"] == "enum":
            values = parameter["values"]
            if (parameter["minimum"] is not None or parameter["maximum"] is not None or
                    not isinstance(values, list) or not values or
                    any(not isinstance(value, str) for value in values) or
                    len(values) != len(set(values)) or parameter["initial"] not in values):
                _fail(f"{context} has an invalid enum contract")
        else:
            _fail(f"{context}.type must be integer, boolean, or enum")

    locked = puzzle["locked_parameters"]
    if not isinstance(locked, list) or not locked:
        _fail("locked_parameters must be a non-empty array")
    locked_paths: set[str] = set()
    for index, item in enumerate(locked):
        context = f"locked_parameters[{index}]"
        _exact_keys(item, {"path", "value", "reason"}, context)
        if item["path"] in locked_paths or item["path"] in parameter_paths:
            _fail(f"{context}.path duplicates an editable or locked parameter")
        locked_paths.add(item["path"])
        if _path_get(system, item["path"]) != item["value"]:
            _fail(f"{context}.value must match the initial system configuration")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            _fail(f"{context}.reason must be non-empty text")

    objectives = puzzle["mandatory_objectives"]
    if not isinstance(objectives, list) or not objectives or len(objectives) > 12:
        _fail("mandatory_objectives must contain 1 to 12 objectives")
    objective_ids: set[str] = set()
    for index, objective in enumerate(objectives):
        _validate_objective(objective, worker_ids, f"mandatory_objectives[{index}]")
        if objective["id"] in objective_ids:
            _fail(f"duplicate mandatory objective id {objective['id']!r}")
        objective_ids.add(objective["id"])

    constraints = puzzle["engineering_constraints"]
    if not isinstance(constraints, list) or not constraints or len(constraints) > 24:
        _fail("engineering_constraints must contain 1 to 24 entries")
    constraint_ids: set[str] = set()
    for index, constraint in enumerate(constraints):
        context = f"engineering_constraints[{index}]"
        if not isinstance(constraint, dict) or not isinstance(constraint.get("type"), str):
            _fail(f"{context} must be a constraint object")
        kind = constraint["type"]
        common = {"id", "type", "description", "when"}
        if kind == "parameter_range":
            _exact_keys(constraint, common | {"parameter", "minimum", "maximum"}, context)
            if constraint["parameter"] not in parameter_by_id:
                _fail(f"{context}.parameter is not editable")
            if parameter_by_id[constraint["parameter"]]["type"] != "integer":
                _fail(f"{context}.parameter must be an integer parameter")
            _int(constraint["minimum"], 1, 200_000_000, f"{context}.minimum")
            _int(constraint["maximum"], constraint["minimum"], 200_000_000, f"{context}.maximum")
        elif kind == "same_value":
            _exact_keys(constraint, common | {"parameters", "expected"}, context)
            refs = constraint["parameters"]
            if (not isinstance(refs, list) or len(refs) < 2 or
                    any(ref not in parameter_by_id for ref in refs) or len(set(refs)) != len(refs)):
                _fail(f"{context}.parameters must list distinct editable identifiers")
            for ref in refs:
                parameter = parameter_by_id[ref]
                expected = constraint["expected"]
                if parameter["type"] == "integer":
                    _int(expected, parameter["minimum"], parameter["maximum"],
                         f"{context}.expected for {ref}")
                elif parameter["type"] == "boolean":
                    if type(expected) is not bool:
                        _fail(f"{context}.expected must be boolean for {ref}")
                elif expected not in parameter["values"]:
                    _fail(f"{context}.expected is not an allowed value for {ref}")
        elif kind == "ordered_values":
            _exact_keys(constraint, common | {"parameters"}, context)
            refs = constraint["parameters"]
            if not isinstance(refs, list) or len(refs) < 2 or len(set(refs)) != len(refs):
                _fail(f"{context}.parameters must contain at least two distinct references")
            for ref in refs:
                if isinstance(ref, str) and ref.startswith("@"):
                    value = _path_get(system, ref[1:])
                elif ref not in parameter_by_id:
                    _fail(f"{context} references unknown parameter {ref!r}")
                else:
                    parameter = parameter_by_id[ref]
                    value = parameter["initial"] if parameter["path"] is None else _path_get(system, parameter["path"])
                if not isinstance(value, int) or isinstance(value, bool):
                    _fail(f"{context} ordering values must be numeric priorities")
        else:
            _fail(f"{context}.type is unsupported")
        _safe_id(constraint["id"], f"{context}.id")
        if constraint["id"] in constraint_ids:
            _fail(f"duplicate engineering constraint id {constraint['id']!r}")
        constraint_ids.add(constraint["id"])
        if not isinstance(constraint["description"], str) or not constraint["description"].strip():
            _fail(f"{context}.description must be non-empty text")
        condition = constraint["when"]
        if condition is not None:
            _exact_keys(condition, {"parameter", "equals"}, f"{context}.when")
            if condition["parameter"] not in parameter_by_id:
                _fail(f"{context}.when.parameter is unknown")
            condition_parameter = parameter_by_id[condition["parameter"]]
            if condition_parameter["type"] == "integer":
                _int(condition["equals"], condition_parameter["minimum"],
                     condition_parameter["maximum"], f"{context}.when.equals")
            elif condition_parameter["type"] == "boolean":
                if type(condition["equals"]) is not bool:
                    _fail(f"{context}.when.equals must be boolean")
            elif condition["equals"] not in condition_parameter["values"]:
                _fail(f"{context}.when.equals is not an allowed parameter value")

    optional = puzzle["optional_optimization_objectives"]
    if not isinstance(optional, list) or len(optional) > 8:
        _fail("optional_optimization_objectives must contain at most 8 entries")
    optional_ids = set()
    for index, objective in enumerate(optional):
        context = f"optional_optimization_objectives[{index}]"
        _exact_keys(objective, {"id", "type", "metric", "description"}, context)
        _safe_id(objective["id"], f"{context}.id")
        if objective["id"] in optional_ids or objective["type"] != "report_metric":
            _fail(f"{context} must be a unique report_metric objective")
        optional_ids.add(objective["id"])
        if objective["metric"] not in {"priority_adjustments", "architecture_changes",
                                        "completion_consistency", "timing_distribution",
                                        "response_latency"}:
            _fail(f"{context}.metric is unsupported")
        if not isinstance(objective["description"], str) or not objective["description"].strip():
            _fail(f"{context}.description must be non-empty text")

    cases = puzzle["evaluation_cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 4:
        _fail("evaluation_cases must contain 1 to 4 cases")
    case_ids = set()
    for index, case in enumerate(cases):
        context = f"evaluation_cases[{index}]"
        _exact_keys(case, {"case_id", "title", "scenario", "workload_overrides"}, context)
        case_id = _safe_id(case["case_id"], f"{context}.case_id")
        if case_id in case_ids:
            _fail(f"duplicate evaluation case {case_id!r}")
        case_ids.add(case_id)
        for field in ("title", "scenario"):
            if not isinstance(case[field], str) or not case[field].strip():
                _fail(f"{context}.{field} must be non-empty text")
        overrides = case["workload_overrides"]
        if not isinstance(overrides, dict) or len(overrides) > 8:
            _fail(f"{context}.workload_overrides must be an object with at most 8 values")
        for path, value in overrides.items():
            if not WORKER_PATH.fullmatch(path) or not ".operations." in path or not path.endswith(".units"):
                _fail(f"{context} may override only bounded CPU-work units")
            current = _path_get(system, path)
            if not isinstance(current, int) or isinstance(current, bool):
                _fail(f"{context} CPU-work override path is not a work-unit value")
            _int(value, 1, workload.MAX_WORK_UNITS, f"{context}.{path}")

    template = copy.deepcopy(system)
    template["objectives"] = _native_objectives(puzzle)
    workload.validate_spec(template)
    for case in cases:
        case_spec = copy.deepcopy(template)
        for path, value in case["workload_overrides"].items():
            _path_set(case_spec, path, value)
        workload.validate_spec(case_spec)
    return puzzle


def load_puzzle(puzzle_id: str) -> dict[str, Any]:
    _safe_id(puzzle_id, "puzzle_id")
    path = PUZZLE_DIR / f"{puzzle_id}.json"
    puzzle = validate_puzzle(_read_json(path))
    if puzzle["puzzle_id"] != puzzle_id:
        _fail(f"puzzle file identity does not match {puzzle_id!r}")
    return puzzle


def list_puzzles() -> list[dict[str, Any]]:
    puzzles = []
    for path in sorted(PUZZLE_DIR.glob("*.json")):
        puzzle = validate_puzzle(_read_json(path))
        if puzzle["puzzle_id"] != path.stem:
            _fail(f"puzzle file identity does not match {path.stem!r}")
        puzzles.append(puzzle)
    if len({puzzle["campaign_order"] for puzzle in puzzles}) != len(puzzles):
        _fail("campaign_order values must be unique")
    return sorted(puzzles, key=lambda puzzle: puzzle["campaign_order"])


def construct_initial_solution(puzzle: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "puzzle_id": puzzle["puzzle_id"], "changes": {}}


def validate_solution(puzzle: dict[str, Any], solution: Any) -> dict[str, Any]:
    _exact_keys(solution, {"schema_version", "puzzle_id", "changes"}, "player solution")
    if solution["schema_version"] != 1 or isinstance(solution["schema_version"], bool):
        _fail("player solution schema_version must be integer 1")
    if solution["puzzle_id"] != puzzle["puzzle_id"]:
        _fail("player solution puzzle_id does not match the loaded assignment")
    changes = solution["changes"]
    if not isinstance(changes, dict):
        _fail("player solution changes must be an object")
    parameters = {parameter["id"]: parameter for parameter in puzzle["editable_parameters"]}
    locked_paths = {item["path"] for item in puzzle["locked_parameters"]}
    for key, value in changes.items():
        if key not in parameters:
            if key in locked_paths:
                _fail(f"{key!r} is locked and cannot be changed by a player solution")
            _fail(f"unknown editable parameter {key!r}")
        parameter = parameters[key]
        if parameter["type"] == "integer":
            _int(value, parameter["minimum"], parameter["maximum"], f"changes.{key}")
        elif parameter["type"] == "boolean":
            if type(value) is not bool:
                _fail(f"changes.{key} must be boolean")
        elif not isinstance(value, str) or value not in parameter["values"]:
            _fail(f"changes.{key} must be one of {parameter['values']}")
    return solution


def parameter_values(puzzle: dict[str, Any], solution: dict[str, Any]) -> dict[str, Any]:
    validate_solution(puzzle, solution)
    system = puzzle["initial_system_configuration"]
    return {parameter["id"]: _parameter_value(parameter, system, solution["changes"])
            for parameter in puzzle["editable_parameters"]}


def _condition_active(condition: dict[str, Any] | None,
                      values: dict[str, Any]) -> bool:
    return condition is None or values[condition["parameter"]] == condition["equals"]


def evaluate_engineering_constraints(puzzle: dict[str, Any],
                                     solution: dict[str, Any]) -> list[dict[str, Any]]:
    values = parameter_values(puzzle, solution)
    system = puzzle["initial_system_configuration"]
    results = []
    for constraint in puzzle["engineering_constraints"]:
        active = _condition_active(constraint["when"], values)
        observed: Any = None
        if not active:
            passed = True
            diagnostic = "Not applicable to the selected solution strategy."
        elif constraint["type"] == "parameter_range":
            observed = values[constraint["parameter"]]
            passed = constraint["minimum"] <= observed <= constraint["maximum"]
            diagnostic = ("Value is within the engineering envelope." if passed else
                          f"Value {observed!r} is outside {constraint['minimum']}..{constraint['maximum']}.")
        elif constraint["type"] == "same_value":
            observed = [values[parameter] for parameter in constraint["parameters"]]
            passed = all(value == constraint["expected"] for value in observed)
            diagnostic = ("All linked values match the required setting." if passed else
                          f"Values {observed!r} must all equal {constraint['expected']!r}.")
        else:
            observed = [(_path_get(system, reference[1:]) if reference.startswith("@")
                         else values[reference]) for reference in constraint["parameters"]]
            try:
                passed = all(left < right for left, right in zip(observed, observed[1:]))
            except TypeError:
                passed = False
            diagnostic = ("Values satisfy the required strict ordering." if passed else
                          f"Values {observed!r} must be strictly increasing in the listed order.")
        results.append({"id": constraint["id"], "passed": passed,
                        "description": constraint["description"],
                        "observed": observed, "diagnostic": diagnostic,
                        "applicable": active})
    return results


def build_workload_spec(puzzle: dict[str, Any], solution: dict[str, Any],
                        case: dict[str, Any] | None = None) -> dict[str, Any]:
    validate_solution(puzzle, solution)
    constraints = evaluate_engineering_constraints(puzzle, solution)
    if any(not item["passed"] for item in constraints):
        _fail("solution violates one or more engineering constraints")
    system = copy.deepcopy(puzzle["initial_system_configuration"])
    parameters = {parameter["id"]: parameter for parameter in puzzle["editable_parameters"]}
    for parameter_id, value in solution["changes"].items():
        path = parameters[parameter_id]["path"]
        if path is not None:
            _path_set(system, path, value)
    if case is not None:
        if case not in puzzle["evaluation_cases"]:
            _fail("evaluation case does not belong to this puzzle")
        for path, value in case["workload_overrides"].items():
            _path_set(system, path, value)
    system["objectives"] = _native_objectives(puzzle)
    return workload.validate_spec(system)


def _default_solution_path(puzzle_id: str, solutions_dir: Path | None = None) -> Path:
    root = solutions_dir or DEFAULT_SOLUTIONS
    return root / f"{puzzle_id}.json"


def save_solution(puzzle: dict[str, Any], solution: dict[str, Any],
                  path: Path | None = None) -> Path:
    validate_solution(puzzle, solution)
    destination = path or _default_solution_path(puzzle["puzzle_id"])
    phase0.write_json_state(destination, solution)
    return destination


def load_solution(puzzle: dict[str, Any], path: Path | None = None,
                  missing_as_initial: bool = True) -> dict[str, Any]:
    source = path or _default_solution_path(puzzle["puzzle_id"])
    if not source.exists() and missing_as_initial:
        return construct_initial_solution(puzzle)
    solution = _read_json(source, workload.MAX_SPEC_BYTES)
    if puzzle["puzzle_id"] == "assignment_01_first_shift" and isinstance(solution, dict) and \
            set(solution) == {"schema_version", "puzzle_id", "changes"} and \
            isinstance(solution.get("changes"), dict):
        legacy_fields = {"strategy", "safety_work_units", "safety_policy",
                         "production_policy", "quality_policy"}
        changes = solution["changes"]
        current_fields = {parameter["id"] for parameter in puzzle["editable_parameters"]}
        if changes.keys() & legacy_fields:
            unknown = changes.keys() - current_fields - legacy_fields
            if unknown:
                return validate_solution(puzzle, solution)
            solution = {**solution, "changes": {key: value for key, value in changes.items()
                                                 if key in current_fields}}
    return validate_solution(puzzle, solution)


def solution_identifier(puzzle: dict[str, Any], solution: dict[str, Any]) -> str:
    validate_solution(puzzle, solution)
    encoded = json.dumps(solution["changes"], sort_keys=True, separators=(",", ":")).encode()
    return "s" + hashlib.sha256(encoded).hexdigest()[:12]


def _completion_order(events: list[dict[str, Any]]) -> list[str]:
    completed: dict[str, int] = {}
    for event in events:
        if event["event"] == "WORKER_COMPLETE" and event["detail"] == "ok":
            completed.setdefault(event["worker_id"], event["t_ns"])
    return sorted(completed, key=completed.get)


def _first_event(events: list[dict[str, Any]], worker_id: str,
                 event_name: str) -> dict[str, Any] | None:
    matches = [event for event in events if event["worker_id"] == worker_id and
               event["event"] == event_name]
    return min(matches, key=lambda event: event["t_ns"]) if matches else None


def _evaluate_objective(objective: dict[str, Any], events: list[dict[str, Any]],
                        spec: dict[str, Any], native_output: str) -> dict[str, Any]:
    kind = objective["type"]
    passed = False
    observed: Any = None
    if kind == "required_event":
        observed = _first_event(events, objective["worker_id"], objective["event"])
        passed = observed is not None
    elif kind in {"observed_priority", "observed_priority_at_least"}:
        observed_events = [event for event in events
                           if event["worker_id"] == objective["worker_id"] and
                           event["event"] == objective["event"]]
        observed = [event["actual_priority"] for event in observed_events]
        if kind == "observed_priority":
            passed = objective["priority"] in observed
        else:
            passed = any(value >= objective["minimum"] for value in observed)
    elif kind == "event_order":
        selected = [_first_event(events, item["worker_id"], item["event"])
                    for item in objective["events"]]
        observed = [item["t_ns"] if item else None for item in selected]
        passed = all(item is not None for item in selected) and all(
            left["t_ns"] < right["t_ns"] for left, right in zip(selected, selected[1:]))
    elif kind == "completion_order":
        observed = _completion_order(events)
        passed = observed == objective["workers"]
    elif kind == "all_workers_completed":
        completed = {event["worker_id"] for event in events
                     if event["event"] == "WORKER_COMPLETE" and event["detail"] == "ok"}
        expected = {worker["id"] for worker in spec["workers"]}
        observed = sorted(completed)
        passed = expected.issubset(completed)
    elif kind == "no_unexpected_errors":
        observed = [event for event in events if event["event"] == "WORKER_ERROR" or
                    (event["event"] == "WORKER_COMPLETE" and event["detail"] != "ok")]
        passed = not observed
    elif kind == "maximum_worker_count":
        created = {event["worker_id"] for event in events if event["event"] == "WORKER_CREATE"}
        observed = len(created)
        passed = observed <= objective["maximum"]
    elif kind == "maximum_duration_ms":
        times = [event["t_ns"] for event in events]
        observed = max(times) - min(times) if times else None
        passed = observed is not None and observed <= objective["maximum"] * 1_000_000
    elif kind == "ipc_reply_valid":
        client = objective["worker_id"]
        request = spec["options"]["request_value"]
        expected_line = f"IPC_RESULT worker={client} input={request} result={request + 7}"
        observed = [line.strip() for line in native_output.splitlines()
                    if line.startswith("IPC_RESULT ")]
        passed = expected_line in observed
    if passed:
        diagnostic = objective["description"]
    elif kind == "event_order":
        refs = objective["events"]
        missing = [reference for reference, event in zip(refs, selected) if event is None]
        required = " → ".join(f"{item['worker_id']} {item['event']}" for item in refs)
        if missing:
            missing_text = ", ".join(f"{item['worker_id']} {item['event']}" for item in missing)
            diagnostic = f"Missing event(s): {missing_text}; required order: {required}."
        else:
            origin = min(event["t_ns"] for event in selected)
            ordered = sorted(zip(refs, selected), key=lambda pair: pair[1]["t_ns"])

            def relative_time(timestamp: int) -> str:
                delta = timestamp - origin
                return f"{delta / 1000:.1f} µs" if delta < 1_000_000 else f"{delta / 1_000_000:.2f} ms"

            observed_text = " → ".join(
                f"{item['worker_id']} {item['event']} (+{relative_time(event['t_ns'])})"
                for item, event in ordered)
            diagnostic = f"Observed order: {observed_text}; required order: {required}."
    elif kind == "completion_order":
        observed_text = " → ".join(observed) if observed else "no worker completions"
        required = " → ".join(objective["workers"])
        diagnostic = f"Observed worker completion order: {observed_text}; required order: {required}."
    elif kind in {"observed_priority", "observed_priority_at_least"}:
        diagnostic = f"Observed priorities {observed!r} did not meet the requested priority condition."
    elif kind == "ipc_reply_valid":
        diagnostic = "No native client output confirmed the expected synchronous reply value."
    else:
        diagnostic = f"Required native evidence was not observed for {objective['id']}."
    return {"id": objective["id"], "type": kind, "passed": bool(passed),
            "description": objective["description"], "observed": observed,
            "diagnostic": diagnostic}


def _response_latency(events: list[dict[str, Any]], spec: dict[str, Any]) -> int | None:
    client = next((worker["id"] for worker in spec["workers"]
                   if worker["role"] == "client"), None)
    if client is None:
        return None
    start = _first_event(events, client, "IPC_SEND_ATTEMPT")
    end = _first_event(events, client, "IPC_COMPLETE")
    return end["t_ns"] - start["t_ns"] if start and end and end["t_ns"] >= start["t_ns"] else None


def _trial_view(puzzle: dict[str, Any], case: dict[str, Any], spec: dict[str, Any],
                raw_result: dict[str, Any], events: list[dict[str, Any]],
                native_output: str, evidence: str) -> dict[str, Any]:
    objective_results = [_evaluate_objective(objective, events, spec, native_output)
                         for objective in puzzle["mandatory_objectives"]]
    execution_validity = raw_result.get("execution_validity", "NOT_RUN")
    raw_status = raw_result.get("status", "INFRASTRUCTURE_ERROR")
    if raw_status == "INFRASTRUCTURE_ERROR":
        status = "INFRASTRUCTURE_ERROR"
    elif raw_status == "INCONCLUSIVE" or execution_validity in {"INCOMPLETE", "NOT_RUN"}:
        status = "INCONCLUSIVE"
    elif raw_status == "FAIL" or any(not item["passed"] for item in objective_results):
        status = "FAIL"
    else:
        status = "PASS"
    reply_objective = next((item for item in puzzle["mandatory_objectives"]
                            if item["type"] == "ipc_reply_valid"), None)
    missing_reply_output = (reply_objective is not None and
                            _first_event(events, reply_objective["worker_id"], "IPC_COMPLETE") is not None and
                            not any(line.startswith("IPC_RESULT ") for line in native_output.splitlines()))
    if missing_reply_output and status != "INFRASTRUCTURE_ERROR":
        status = "INCONCLUSIVE"
        execution_validity = "INCOMPLETE"
    return {
        "trial": raw_result.get("trial"), "run_id": raw_result.get("run_id"),
        "status": status, "execution_validity": execution_validity,
        "cancelled": raw_result.get("cancelled", False),
        "puzzle_satisfaction": ("SATISFIED" if status == "PASS" else
                                 "NOT_SATISFIED" if status == "FAIL" else
                                 "INCONCLUSIVE" if status == "INCONCLUSIVE" else "NOT_EVALUATED"),
        "native_execution": raw_result.get("native_execution", False),
        "target_identity": raw_result.get("target_identity"),
        "objectives": objective_results,
        "completion_order": _completion_order(events),
        "base_and_effective_priorities": [
            {"worker_id": event["worker_id"], "event": event["event"],
             "requested_priority": event["requested_priority"],
             "effective_priority": event["actual_priority"],
             "policy": event["policy"], "t_ns": event["t_ns"], "detail": event["detail"]}
            for event in events if event["event"] in {"WORKER_READY", "SCHED_OBSERVED"}
        ],
        "synchronization_events": [event for event in events if event["event"].startswith("MUTEX_") or
                                   event["event"].startswith("IPC_") or
                                   event["event"].startswith("MESSAGE_")],
        "performance_metrics": {
            **raw_result.get("performance_metrics", {}),
            "ipc_response_latency_ns": _response_latency(events, spec),
        },
        "worker_events": events,
        "native_output": native_output,
        "evidence_directory": evidence,
        "diagnostics": [item["diagnostic"] for item in objective_results if not item["passed"]],
    }


def _distribution(values: list[int]) -> dict[str, int | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    return {"min": min(values), "median": int(statistics.median(values)), "max": max(values)}


def _optimization_metrics(puzzle: dict[str, Any], solution: dict[str, Any],
                          trials: list[dict[str, Any]]) -> dict[str, Any]:
    values = parameter_values(puzzle, solution)
    changed = []
    priority_count = 0
    absolute_priority_delta = 0
    for parameter in puzzle["editable_parameters"]:
        if parameter["path"] is None:
            initial = parameter["initial"]
        else:
            initial = _path_get(puzzle["initial_system_configuration"], parameter["path"])
        current = values[parameter["id"]]
        if current != initial:
            item = {"parameter": parameter["id"], "from": initial, "to": current}
            changed.append(item)
            if parameter["path"] and parameter["path"].endswith(".priority"):
                priority_count += 1
                absolute_priority_delta += abs(current - initial)
    elapsed = [trial["performance_metrics"].get("elapsed_ns") for trial in trials
               if isinstance(trial["performance_metrics"].get("elapsed_ns"), int)]
    latency = [trial["performance_metrics"].get("ipc_response_latency_ns") for trial in trials
               if isinstance(trial["performance_metrics"].get("ipc_response_latency_ns"), int)]
    completed_trials = [trial for trial in trials if trial["status"] in {"PASS", "FAIL"}]
    successful = sum(trial["status"] == "PASS" for trial in completed_trials)
    metrics: dict[str, Any] = {
        "architecture_changes": changed,
        "architecture_change_count": len(changed),
        "priority_adjustments": {"count": priority_count,
                                  "absolute_delta": absolute_priority_delta},
        "event_span_ns": _distribution(elapsed),
        "ipc_response_latency_ns": _distribution(latency),
        "completion_consistency": {
            "completed_trials": len(completed_trials),
            "successful_trials": successful,
            "ratio": successful / len(completed_trials) if completed_trials else None,
        },
    }
    metric_values = {
        "priority_adjustments": metrics["priority_adjustments"],
        "architecture_changes": metrics["architecture_changes"],
        "completion_consistency": metrics["completion_consistency"],
        "timing_distribution": metrics["event_span_ns"],
        "response_latency": metrics["ipc_response_latency_ns"],
    }
    metrics["optional_objectives"] = [
        {"id": objective["id"], "metric": objective["metric"],
         "value": metric_values[objective["metric"]],
         "description": objective["description"]}
        for objective in puzzle["optional_optimization_objectives"]
    ]
    return metrics


def _load_raw_trial(run_id: str, trial_number: int) -> tuple[list[dict[str, Any]], str, str]:
    root = ROOT / "artifacts" / "workloads" / run_id
    trial_dir = root / f"trial-{trial_number:03d}"
    event_path = trial_dir / "events.jsonl"
    output_path = trial_dir / "native_output.log"
    events: list[dict[str, Any]] = []
    if event_path.exists():
        events = workload.parse_event_lines(event_path.read_text(encoding="utf-8"))
    output = output_path.read_text(encoding="utf-8") if output_path.exists() else ""
    try:
        evidence = trial_dir.relative_to(ROOT).as_posix()
    except ValueError:
        evidence = ""
    return events, output, evidence


def load_progress(path: Path | None = None) -> dict[str, Any]:
    progress_path = path or default_progress_path()
    if not progress_path.exists():
        return {"schema_version": 1, "completed_assignments": [], "last_results": {},
                "completion_evidence": {}}
    return _validate_progress(_read_json(progress_path, 1_000_000))


def _validate_progress(progress: Any) -> dict[str, Any]:
    _exact_keys(progress, {"schema_version", "completed_assignments", "last_results",
                           "completion_evidence"}, "campaign progress")
    if progress["schema_version"] != 1 or isinstance(progress["schema_version"], bool):
        _fail("campaign progress schema_version must be integer 1")
    if (not isinstance(progress["completed_assignments"], list) or
            any(not isinstance(item, str) for item in progress["completed_assignments"]) or
            len(progress["completed_assignments"]) != len(set(progress["completed_assignments"]))):
        _fail("completed_assignments must be a unique array of identifiers")
    if not isinstance(progress["last_results"], dict) or not isinstance(progress["completion_evidence"], dict):
        _fail("last_results and completion_evidence must be objects")
    puzzle_ids = {puzzle["puzzle_id"] for puzzle in list_puzzles()}
    if not set(progress["last_results"]).issubset(puzzle_ids):
        _fail("last_results contains an unknown assignment identifier")
    for puzzle_id in progress["completed_assignments"]:
        proof = progress["completion_evidence"].get(puzzle_id)
        if puzzle_id not in puzzle_ids or proof is None or not _completion_proof_valid(puzzle_id, proof):
            _fail(f"completed assignment {puzzle_id!r} lacks complete native PASS evidence")
    if set(progress["completion_evidence"]) != set(progress["completed_assignments"]):
        _fail("completion_evidence must correspond exactly to completed_assignments")
    return progress


def campaign_state(progress: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    progress_value = _validate_progress(progress) if progress is not None else load_progress()
    puzzles = list_puzzles()
    completed = set(progress_value["completed_assignments"])
    states = []
    previous_complete = True
    for puzzle in puzzles:
        is_completed = puzzle["puzzle_id"] in completed
        states.append({"puzzle_id": puzzle["puzzle_id"], "campaign_order": puzzle["campaign_order"],
                       "title": puzzle["title"], "available": previous_complete or is_completed,
                       "completed": is_completed,
                       "last_result": progress_value["last_results"].get(puzzle["puzzle_id"])})
        previous_complete = previous_complete and is_completed
    return states


def _write_progress(progress: dict[str, Any], path: Path | None = None) -> None:
    destination = path or default_progress_path()
    phase0.write_json_state(destination, progress)


def _progress_summary(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "overall_result": result["overall_result"],
        "solution_id": result["solution_id"],
        "game_run_id": result.get("game_run_id"),
        "result_artifact": result.get("result_artifact"),
        "completed_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "native_execution": result["native_execution"],
        "target_identity": result["target_identity"],
        "case_summaries": [{"case_id": case["case_id"], "status": case["status"],
                             "counts": case["counts"], "evidence_directories": case["evidence_directories"]}
                            for case in result["evaluation_cases"]],
        "trial_evidence": [
            {"case_id": case["case_id"], "status": trial["status"],
             "native_execution": trial["native_execution"],
             "target_identity": trial["target_identity"],
             "evidence_directory": trial["evidence_directory"]}
            for case in result["evaluation_cases"] for trial in case["trials"]
        ],
        "performance_metrics": result["performance_metrics"],
    }


def _persist_game_result(result: dict[str, Any]) -> None:
    game_run_id = f"g{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:8]}"
    output_dir = ROOT / "artifacts" / "games" / game_run_id
    try:
        output_dir.mkdir(parents=True, exist_ok=False)
        result["game_run_id"] = game_run_id
        result["created_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        result["result_artifact"] = (output_dir / "result.json").relative_to(ROOT).as_posix()
        (output_dir / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")
    except OSError as error:
        raise GameError(f"could not persist complete gameplay result: {error}", 4) from error


def _verified_qnx_identity(identity: Any) -> bool:
    return (isinstance(identity, dict) and identity.get("verified_qnx_8_0") is True and
            identity.get("sysname") == "QNX" and
            isinstance(identity.get("release"), str) and identity["release"].startswith("8.0"))


def _evidence_path_is_local_artifact(path: Any) -> bool:
    if not isinstance(path, str) or not path.startswith("artifacts/workloads/"):
        return False
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        return False
    trial_dir = (ROOT / relative).resolve()
    try:
        trial_dir.relative_to(ROOT.resolve())
    except ValueError:
        return False
    if not (trial_dir / "events.jsonl").is_file() or not (trial_dir / "native_output.log").is_file():
        return False
    run_result_path = trial_dir.parent / "result.json"
    if not run_result_path.is_file():
        return False
    try:
        native_result = _read_json(run_result_path, 1_000_000)
    except GameError:
        return False
    return (isinstance(native_result, dict) and native_result.get("native_execution") is True and
            _verified_qnx_identity(native_result.get("target_identity")))


def _completion_proof_valid(puzzle_id: str, proof: Any) -> bool:
    if (not isinstance(proof, dict) or proof.get("overall_result") != "PASS" or
            proof.get("native_execution") is not True or
            not _verified_qnx_identity(proof.get("target_identity"))):
        return False
    try:
        puzzle = load_puzzle(puzzle_id)
        expected_cases = {case["case_id"] for case in puzzle["evaluation_cases"]}
        required_trials = puzzle["certification_trials"]
    except GameError:
        return False
    cases = proof.get("case_summaries")
    if (not isinstance(cases, list) or len(cases) != len(expected_cases) or
            any(not isinstance(case, dict) for case in cases) or
            {case.get("case_id") for case in cases} != expected_cases):
        return False
    for case in cases:
        evidence_directories = case.get("evidence_directories")
        counts = case.get("counts")
        if (case.get("status") != "PASS" or not isinstance(evidence_directories, list) or
                not evidence_directories or
                any(not _evidence_path_is_local_artifact(path) for path in evidence_directories) or
                not isinstance(counts, dict) or
                counts.get("PASS", 0) < required_trials):
            return False
    trials = proof.get("trial_evidence")
    if (not isinstance(trials, list) or len(trials) < len(expected_cases) or
            any(not isinstance(trial, dict) for trial in trials) or
            any(sum(trial.get("case_id") == case_id for trial in trials) <
                required_trials for case_id in expected_cases)):
        return False
    return all(trial.get("status") == "PASS" and trial.get("native_execution") is True and
                _verified_qnx_identity(trial.get("target_identity")) and
                _evidence_path_is_local_artifact(trial.get("evidence_directory")) and
                trial.get("case_id") in expected_cases for trial in trials)


def _can_complete(puzzle: dict[str, Any], result: dict[str, Any]) -> bool:
    if (not isinstance(result, dict) or result.get("puzzle_id") != puzzle["puzzle_id"] or
            result.get("overall_result") != "PASS" or result.get("native_execution") is not True or
            not _verified_qnx_identity(result.get("target_identity")) or
            not isinstance(result.get("evaluation_cases"), list) or not result["evaluation_cases"] or
            not isinstance(result.get("result_artifact"), str)):
        return False
    try:
        proof = _progress_summary(result)
    except (KeyError, TypeError):
        return False
    return _completion_proof_valid(puzzle["puzzle_id"], proof)


def _record_result(puzzle: dict[str, Any], result: dict[str, Any],
                   progress_path: Path | None = None) -> None:
    progress = load_progress(progress_path)
    summary = _progress_summary(result)
    progress["last_results"][puzzle["puzzle_id"]] = summary
    if _can_complete(puzzle, result):
        completed = set(progress["completed_assignments"])
        completed.add(puzzle["puzzle_id"])
        progress["completed_assignments"] = [item["puzzle_id"] for item in list_puzzles()
                                              if item["puzzle_id"] in completed]
        progress["completion_evidence"][puzzle["puzzle_id"]] = summary
    _write_progress(progress, progress_path)


def run_solution(puzzle: dict[str, Any], solution: dict[str, Any],
                 config_path: Path | None = None, trials: int = 1,
                 progress_path: Path | None = None, persist_progress: bool = True,
                 enforce_availability: bool = True,
                 case_ids: list[str] | None = None,
                 cancel_event: Any | None = None) -> dict[str, Any]:
    validate_solution(puzzle, solution)
    _int(trials, 1, MAX_TRIALS, "trials")
    all_cases = puzzle["evaluation_cases"]
    if case_ids is None:
        selected_cases = all_cases
    else:
        if (not isinstance(case_ids, list) or not case_ids or
                any(not isinstance(case_id, str) for case_id in case_ids) or
                len(case_ids) != len(set(case_ids))):
            _fail("case_ids must be a non-empty list of unique evaluation case IDs")
        requested_cases = set(case_ids)
        selected_cases = [case for case in all_cases if case["case_id"] in requested_cases]
        if len(selected_cases) != len(requested_cases):
            _fail("case_ids contains an unknown evaluation case")
    state = next((item for item in campaign_state(load_progress(progress_path))
                  if item["puzzle_id"] == puzzle["puzzle_id"]), None)
    if state is None:
        _fail("puzzle is not registered in the campaign")
    if enforce_availability and not state["available"]:
        _fail(f"{puzzle['puzzle_id']} is locked; complete the previous assignment first")
    constraints = evaluate_engineering_constraints(puzzle, solution)
    solution_id = solution_identifier(puzzle, solution)
    started = time.perf_counter()
    if any(not item["passed"] for item in constraints):
        result = {
            "result_schema_version": 1, "puzzle_id": puzzle["puzzle_id"],
            "solution_id": solution_id, "solution": solution,
            "overall_result": "FAIL",
            "engineering_constraints": constraints, "execution_validity": "NOT_RUN",
            "native_execution": False, "target_identity": None,
            "behavioral_objectives": [], "evaluation_cases": [],
            "evaluation_scope": ("ALL_CASES" if len(selected_cases) == len(all_cases)
                                 else "SELECTED_CASES"),
            "certification_trials_required": puzzle["certification_trials"],
            "execution_timing": {"cases": [], "total_wall_ms": round(
                (time.perf_counter() - started) * 1000, 3)},
            "performance_metrics": _optimization_metrics(puzzle, solution, []),
            "end_to_end_latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "infrastructure_error": None,
            "cancelled": False,
            "cleanup_verified": True,
            "diagnostics": [item["diagnostic"] for item in constraints if not item["passed"]],
        }
        _persist_game_result(result)
        return result

    all_trials: list[dict[str, Any]] = []
    case_results = []
    target_identity = None
    infrastructure_error = None
    native_results = []
    config = config_path or phase0.DEFAULT_CONFIG
    for case in selected_cases:
        case_setup_started = time.perf_counter()
        spec = build_workload_spec(puzzle, solution, case)
        # A fresh, safe workload ID keeps every evaluation case independently auditable.
        spec["workload_id"] = f"{puzzle['puzzle_id'][:10]}-{case['case_id'][:8]}"
        spec = workload.validate_spec(spec)
        host_spec_validation_ms = round((time.perf_counter() - case_setup_started) * 1000, 3)
        if cancel_event is None:
            native_result = workload.run_native(spec, config, trials)
        else:
            native_result = workload.run_native(spec, config, trials, cancel_event=cancel_event)
        native_results.append(native_result)
        case_evaluation_started = time.perf_counter()
        run_id = native_result["run_id"]
        case_trials = []
        for raw_trial in native_result["trials"]:
            if raw_trial.get("native_execution"):
                events, output, evidence = _load_raw_trial(run_id, raw_trial["trial"])
                try:
                    if events:
                        events = workload.parse_event_lines(
                            "\n".join(json.dumps(event) for event in events), raw_trial.get("run_id"))
                except workload.WorkloadError:
                    events = []
                    raw_trial = {**raw_trial, "status": "INCONCLUSIVE",
                                 "execution_validity": "INCOMPLETE"}
            else:
                events, output, evidence = [], "", f"artifacts/workloads/{run_id}"
            trial = _trial_view(puzzle, case, spec, raw_trial, events, output, evidence)
            case_trials.append(trial)
            all_trials.append(trial)
            if target_identity is None and trial["target_identity"]:
                target_identity = trial["target_identity"]
        counts = {status: sum(trial["status"] == status for trial in case_trials)
                  for status in sorted(GAME_STATUSES)}
        case_status = _aggregate_status(counts)
        stage_timings = native_result.get("stage_timings_ms", {})
        stage_timings["host_spec_validation_ms"] = host_spec_validation_ms
        stage_timings["game_evaluation_ms"] = round(
            (time.perf_counter() - case_evaluation_started) * 1000, 3)
        for key, value in stage_timings.items():
            if key.endswith("_ms") and isinstance(value, (int, float)):
                stage_timings[key] = round(value, 3)
        case_results.append({
            "case_id": case["case_id"], "title": case["title"],
            "scenario": case["scenario"], "status": case_status,
            "counts": counts, "trials": case_trials,
            "evidence_directories": sorted({trial["evidence_directory"] for trial in case_trials
                                             if trial["evidence_directory"]}),
            "infrastructure_error": native_result.get("infrastructure_error"),
            "cancelled": native_result.get("cancelled", False),
            "cleanup_verified": native_result.get("cleanup_verified", False),
            "stage_timings_ms": native_result.get("stage_timings_ms", {}),
        })
        if native_result.get("infrastructure_error"):
            infrastructure_error = native_result["infrastructure_error"]

    global_counts = {status: sum(trial["status"] == status for trial in all_trials)
                     for status in sorted(GAME_STATUSES)}
    overall = _aggregate_status(global_counts)
    execution_timing = {
        "cases": [{"case_id": case["case_id"], "stages_ms": case["stage_timings_ms"]}
                  for case in case_results],
        "total_wall_ms": round((time.perf_counter() - started) * 1000, 3),
    }
    objective_summaries = []
    for case in case_results:
        for objective in puzzle["mandatory_objectives"]:
            matching = [trial for trial in case["trials"] if trial["status"] in {"PASS", "FAIL"}]
            passed = sum(next(item["passed"] for item in trial["objectives"]
                              if item["id"] == objective["id"]) for trial in matching)
            objective_summaries.append({
                "case_id": case["case_id"], "id": objective["id"],
                "type": objective["type"], "description": objective["description"],
                "passed_trials": passed, "evaluated_trials": len(matching),
                "failed_trials": len(matching) - passed,
                "status": ("PASS" if matching and passed == len(matching) else
                           "FAIL" if matching and passed < len(matching) else case["status"]),
                "diagnostic": objective["description"] if matching and passed == len(matching) else
                              next((item["diagnostic"] for trial in case["trials"]
                                    for item in trial["objectives"] if item["id"] == objective["id"] and
                                    not item["passed"]), "No complete native evidence was available."),
            })
    result = {
        "result_schema_version": 1, "puzzle_id": puzzle["puzzle_id"],
        "solution_id": solution_id, "solution": solution,
        "overall_result": overall,
        "engineering_constraints": constraints,
        "execution_validity": _execution_validity(all_trials),
        "native_execution": any(trial["native_execution"] for trial in all_trials),
        "target_identity": target_identity,
        "behavioral_objectives": objective_summaries,
        "evaluation_cases": case_results,
        "evaluation_scope": ("ALL_CASES" if len(selected_cases) == len(all_cases)
                             else "SELECTED_CASES"),
        "certification_trials_required": puzzle["certification_trials"],
        "execution_timing": execution_timing,
        "performance_metrics": _optimization_metrics(puzzle, solution, all_trials),
        "end_to_end_latency_ms": execution_timing["total_wall_ms"],
        "infrastructure_error": infrastructure_error,
        "cancelled": any(item.get("cancelled", False) for item in native_results),
        "cleanup_verified": all(item.get("cleanup_verified", False) for item in native_results),
        "diagnostics": _result_diagnostics(overall, objective_summaries, infrastructure_error),
    }
    if result["cancelled"]:
        result["diagnostics"].append(
            "Operator cancelled the workload; native output and cleanup evidence are preserved, "
            "but the incomplete run cannot certify the assignment."
        )
    persist_started = time.perf_counter()
    _persist_game_result(result)
    if (persist_progress and len(selected_cases) == len(all_cases) and
            trials >= puzzle["certification_trials"]):
        _record_result(puzzle, result, progress_path)
    execution_timing["result_and_progress_persistence_ms"] = round(
        (time.perf_counter() - persist_started) * 1000, 3)
    execution_timing["total_wall_ms"] = round((time.perf_counter() - started) * 1000, 3)
    result["end_to_end_latency_ms"] = execution_timing["total_wall_ms"]
    artifact = result.get("result_artifact")
    if isinstance(artifact, str):
        result_path = ROOT / artifact
        if result_path.is_file():
            result_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8")
    return result


def _aggregate_status(counts: dict[str, int]) -> str:
    if counts.get("INFRASTRUCTURE_ERROR", 0):
        return "INFRASTRUCTURE_ERROR"
    if counts.get("INCONCLUSIVE", 0):
        return "INCONCLUSIVE"
    if counts.get("FAIL", 0):
        return "FAIL"
    return "PASS" if counts.get("PASS", 0) else "INCONCLUSIVE"


def _execution_validity(trials: list[dict[str, Any]]) -> str:
    native = [trial for trial in trials if trial["native_execution"]]
    if any(trial["execution_validity"] == "INCOMPLETE" for trial in trials):
        return "INCOMPLETE"
    if not native:
        return "NOT_RUN"
    if any(trial["execution_validity"] in {"INCOMPLETE", "NOT_RUN"} or
           trial["status"] == "INFRASTRUCTURE_ERROR" for trial in trials):
        return "INCOMPLETE"
    if any(trial["execution_validity"] == "INVALID" for trial in native):
        return "INVALID"
    return "VALID" if all(trial["execution_validity"] == "VALID" for trial in native) else "INCOMPLETE"


def _result_diagnostics(overall: str, objectives: list[dict[str, Any]],
                        infrastructure_error: str | None) -> list[str]:
    if infrastructure_error:
        return [f"Native execution was unavailable or could not be cleaned up: {infrastructure_error}"]
    if overall == "INCONCLUSIVE":
        return ["Execution evidence was incomplete or inconclusive; this attempt does not count as a solution failure."]
    if overall == "INFRASTRUCTURE_ERROR":
        return ["The target, deployment, transport, or cleanup failed; no engineering failure is inferred."]
    failed = [item["diagnostic"] for item in objectives if item["status"] == "FAIL"]
    return failed if failed else ["All mandatory objectives passed using complete native execution evidence."]


def reset_assignment(puzzle_id: str, progress_path: Path | None = None,
                     solutions_dir: Path | None = None) -> dict[str, Any]:
    puzzle = load_puzzle(puzzle_id)
    progress = load_progress(progress_path)
    order = puzzle["campaign_order"]
    later_ids = {item["puzzle_id"] for item in list_puzzles()
                 if item["campaign_order"] >= order}
    progress["completed_assignments"] = [item for item in progress["completed_assignments"]
                                          if item not in later_ids]
    for item in later_ids:
        progress["last_results"].pop(item, None)
        progress["completion_evidence"].pop(item, None)
    solution_path = _default_solution_path(puzzle_id, solutions_dir)
    if solution_path.exists():
        solution_path.unlink()
    _write_progress(progress, progress_path)
    return {"reset_assignment": puzzle_id, "reset_later_progress": sorted(later_ids - {puzzle_id}),
            "campaign": campaign_state(progress)}


def _parse_cli_value(parameter: dict[str, Any], raw: str) -> Any:
    if parameter["type"] == "integer":
        try:
            return int(raw, 10)
        except ValueError as error:
            raise GameError("integer parameter value must be decimal digits") from error
    if parameter["type"] == "boolean":
        if raw.lower() not in {"true", "false"}:
            _fail("boolean parameter value must be true or false")
        return raw.lower() == "true"
    return raw


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("list", help="list assignments and availability")
    inspect_parser = subparsers.add_parser("inspect", help="show a fictional briefing and parameter contract")
    inspect_parser.add_argument("puzzle_id")
    init_parser = subparsers.add_parser("init", help="create a local initial player solution")
    init_parser.add_argument("puzzle_id")
    init_parser.add_argument("--solution", type=Path)
    set_parser = subparsers.add_parser("set", help="change one editable solution parameter")
    set_parser.add_argument("puzzle_id")
    set_parser.add_argument("--parameter", required=True)
    set_parser.add_argument("--value", required=True)
    set_parser.add_argument("--solution", type=Path)
    validate_parser = subparsers.add_parser("validate", help="validate a solution and its engineering constraints")
    validate_parser.add_argument("puzzle_id")
    validate_parser.add_argument("--solution", type=Path)
    run_parser = subparsers.add_parser("run", help="execute a solution against the native QNX target")
    run_parser.add_argument("puzzle_id")
    run_parser.add_argument("--solution", type=Path)
    run_parser.add_argument("--config", type=Path,
                            default=Path(os.environ.get("KERNEL_PANIC_CONFIG",
                                                       str(phase0.DEFAULT_CONFIG))))
    run_parser.add_argument("--trials", type=int, default=1)
    run_parser.add_argument("--progress-file", type=Path,
                            default=default_progress_path(),
                            help="use an isolated local campaign record for acceptance runs")
    run_parser.add_argument("--summary", action="store_true",
                            help="print a concise result; full telemetry is saved as a game artifact")
    progress_parser = subparsers.add_parser("progress", help="show local campaign progress")
    progress_parser.add_argument("--file", type=Path)
    reset_parser = subparsers.add_parser("reset", help="reset assignment progress and local solution")
    reset_parser.add_argument("puzzle_id")
    reset_parser.add_argument("--progress-file", type=Path)
    reset_parser.add_argument("--solutions-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "list":
            for item in campaign_state():
                state = "completed" if item["completed"] else "available" if item["available"] else "locked"
                print(f"{item['campaign_order']:02d}  {item['puzzle_id']}  {item['title']}  [{state}]")
            return 0
        if args.action == "progress":
            print(json.dumps(campaign_state(load_progress(args.file)), indent=2, sort_keys=True))
            return 0
        puzzle = load_puzzle(args.puzzle_id)
        if args.action == "inspect":
            print(f"Assignment {puzzle['campaign_order']:02d}: {puzzle['title']}\n")
            print(puzzle["briefing"])
            print(f"\nEngineering context: {puzzle['educational_context']}\n\nEditable parameters:")
            for parameter in puzzle["editable_parameters"]:
                print(f"- {parameter['id']}: {parameter['description']} (initial {parameter['initial']!r})")
            print("\nLocked parameters:")
            for item in puzzle["locked_parameters"]:
                print(f"- {item['path']} = {item['value']!r}: {item['reason']}")
            print(f"\nHint: {puzzle['tutorial_text']}")
            return 0
        if args.action == "init":
            path = save_solution(puzzle, construct_initial_solution(puzzle), args.solution)
            print(json.dumps({"solution": str(path), "puzzle_id": puzzle["puzzle_id"]}, sort_keys=True))
            return 0
        if args.action == "set":
            solution = load_solution(puzzle, args.solution)
            parameter = next((item for item in puzzle["editable_parameters"]
                              if item["id"] == args.parameter), None)
            if parameter is None:
                _fail(f"unknown editable parameter {args.parameter!r}")
            changes = dict(solution["changes"])
            changes[args.parameter] = _parse_cli_value(parameter, args.value)
            updated = validate_solution(puzzle, {**solution, "changes": changes})
            path = save_solution(puzzle, updated, args.solution)
            print(json.dumps({"solution": str(path), "puzzle_id": puzzle["puzzle_id"],
                              "changes": updated["changes"]}, indent=2, sort_keys=True))
            return 0
        if args.action == "validate":
            solution = load_solution(puzzle, args.solution)
            constraints = evaluate_engineering_constraints(puzzle, solution)
            print(json.dumps({"valid_solution": True,
                              "engineering_constraints_pass": all(item["passed"] for item in constraints),
                              "solution_id": solution_identifier(puzzle, solution),
                              "engineering_constraints": constraints}, indent=2, sort_keys=True))
            return 0 if all(item["passed"] for item in constraints) else 1
        if args.action == "reset":
            print(json.dumps(reset_assignment(args.puzzle_id, args.progress_file,
                                              args.solutions_dir), indent=2, sort_keys=True))
            return 0
        solution = load_solution(puzzle, args.solution)
        result = run_solution(puzzle, solution, args.config, args.trials, args.progress_file)
        if args.summary:
            display = {key: result[key] for key in (
                "game_run_id", "result_artifact", "puzzle_id", "solution_id",
                "overall_result", "execution_validity", "native_execution",
                "target_identity", "behavioral_objectives", "evaluation_cases",
                "performance_metrics", "end_to_end_latency_ms", "infrastructure_error",
                "diagnostics") if key in result}
            for case in display.get("evaluation_cases", []):
                case.pop("trials", None)
            print(json.dumps(display, indent=2, sort_keys=True))
        else:
            print(json.dumps(result, indent=2, sort_keys=True))
        return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 3,
                "INFRASTRUCTURE_ERROR": 4}[result["overall_result"]]
    except (GameError, workload.WorkloadError, phase0.Phase0Error) as error:
        print(f"game: {error}", file=sys.stderr)
        return getattr(error, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())
