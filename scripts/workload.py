"""Validate, execute, and evaluate bounded native QNX workloads."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import statistics
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from . import phase0
except ImportError:  # Running as `python scripts/workload.py`.
    import phase0


ROOT = Path(__file__).resolve().parents[1]
ENGINE_BINARY = ROOT / "build" / "workload_engine"
MAX_SPEC_BYTES = 32768
MAX_WORKERS = 3
MAX_WORK_UNITS = 200_000_000
SAFE_PRIORITY = (10, 50)
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,31}$")
EVENT_NAMES = {
    "WORKLOAD_START", "WORKER_CREATE", "WORKER_READY", "WORKER_RELEASED",
    "SCHED_OBSERVED", "CPU_START", "CPU_COMPLETE", "MUTEX_ATTEMPT",
    "MUTEX_ACQUIRED", "MUTEX_RELEASED", "IPC_SEND_ATTEMPT",
    "MESSAGE_RECEIVED", "MESSAGE_REPLY", "IPC_COMPLETE", "WORKER_COMPLETE",
    "WORKER_ERROR", "WORKLOAD_COMPLETE",
}
RESULT_STATUSES = {"PASS", "FAIL", "INCONCLUSIVE", "INFRASTRUCTURE_ERROR"}


class WorkloadError(Exception):
    """An expected workload CLI failure."""

    def __init__(self, message: str, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


class WorkloadCancelled(WorkloadError):
    """The caller cancelled a run; its normal cleanup path must still complete."""


def _raise_if_cancelled(cancel_event: Any | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise WorkloadCancelled("native workload cancelled by the operator", 3)


def _build_fingerprint(config: dict[str, Any], source_paths: tuple[Path, ...]) -> str:
    compiler = Path(phase0.compiler_or_fail(config)).resolve()
    compiler_stat = compiler.stat()
    digest = hashlib.sha256()
    digest.update(f"{compiler}|{compiler_stat.st_size}|{compiler_stat.st_mtime_ns}".encode())
    for source in source_paths:
        digest.update(str(source.relative_to(ROOT)).encode())
        digest.update(source.read_bytes())
    return digest.hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_native_build(config: dict[str, Any], cache_file: Path | None = None,
                         source_paths: tuple[Path, ...] | None = None,
                         output_dir: Path | None = None) -> bool:
    sources = source_paths or (*phase0.SOURCE_FILES, phase0.PROTOCOL_HEADER)
    outputs_directory = output_dir or ROOT / "build"
    marker = cache_file or ROOT / ".local" / "game" / "native-build.json"
    fingerprint = _build_fingerprint(config, sources)
    outputs = [outputs_directory / source.stem for source in phase0.SOURCE_FILES]
    if source_paths is not None:
        outputs = [outputs_directory / source.stem for source in sources if source.suffix == ".c"]
    try:
        cached = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cached = {}
    if not isinstance(cached, dict):
        cached = {}
    try:
        output_hashes = {path.name: _file_sha256(path) for path in outputs}
    except OSError:
        output_hashes = {}
    if (cached.get("fingerprint") == fingerprint and output_hashes and
            cached.get("output_sha256") == output_hashes):
        return True
    phase0.build(config)
    if not outputs or any(not path.is_file() for path in outputs):
        raise WorkloadError("native build did not produce all expected executables", 2)
    marker.parent.mkdir(parents=True, exist_ok=True)
    output_hashes = {path.name: _file_sha256(path) for path in outputs}
    phase0.write_text(marker, json.dumps({"fingerprint": fingerprint,
                                          "output_sha256": output_hashes}, sort_keys=True) + "\n")
    return False


def _fail(message: str) -> None:
    raise WorkloadError(message)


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


def _integer(value: Any, minimum: int, maximum: int, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        _fail(f"{context} must be an integer from {minimum} to {maximum}")
    return value


def _identifier(value: Any, context: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        _fail(f"{context} must match {IDENTIFIER.pattern}")
    return value


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def load_spec(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise WorkloadError(f"cannot read workload specification {path}: {error}") from error
    if len(raw) > MAX_SPEC_BYTES:
        _fail(f"workload specification exceeds {MAX_SPEC_BYTES} bytes")
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs_without_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise WorkloadError(f"invalid workload JSON: {error}") from error
    return validate_spec(parsed)


def _validate_operation(operation: Any, context: str) -> dict[str, Any]:
    if not isinstance(operation, dict) or not isinstance(operation.get("op"), str):
        _fail(f"{context} must be an operation object with an op field")
    name = operation["op"]
    shapes: dict[str, set[str]] = {
        "cpu_work": {"op", "units"},
        "mutex_acquire": {"op", "resource"},
        "mutex_release": {"op", "resource"},
        "ipc_send": {"op", "channel", "value"},
        "ipc_receive": {"op", "channel"},
        "ipc_reply": {"op", "channel"},
    }
    if name not in shapes:
        _fail(f"{context} uses unsupported operation {name!r}")
    _exact_keys(operation, shapes[name], context)
    if name == "cpu_work":
        _integer(operation["units"], 1, MAX_WORK_UNITS, f"{context}.units")
    elif name.startswith("mutex_"):
        _identifier(operation["resource"], f"{context}.resource")
    elif name.startswith("ipc_"):
        _identifier(operation["channel"], f"{context}.channel")
        if name == "ipc_send":
            _integer(operation["value"], -2147483648, 2147483640,
                     f"{context}.value")
    return operation


def _validate_objectives(objectives: Any, worker_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(objectives, list) or not objectives or len(objectives) > 12:
        _fail("objectives must be a non-empty array with at most 12 entries")
    allowed = {
        "required_event": {"type", "worker_id", "event"},
        "observed_priority": {"type", "worker_id", "event", "priority"},
        "event_order": {"type", "events"},
        "completion_order": {"type", "workers"},
        "all_workers_completed": {"type"},
        "no_unexpected_errors": {"type"},
        "maximum_worker_count": {"type", "maximum"},
        "maximum_duration_ms": {"type", "maximum"},
    }
    result = []
    for index, objective in enumerate(objectives):
        context = f"objectives[{index}]"
        if (not isinstance(objective, dict) or
                not isinstance(objective.get("type"), str) or
                objective["type"] not in allowed):
            _fail(f"{context}.type is unsupported")
        kind = objective["type"]
        _exact_keys(objective, allowed[kind], context)
        if kind == "required_event":
            if _identifier(objective["worker_id"], f"{context}.worker_id") not in worker_ids:
                _fail(f"{context}.worker_id does not identify a configured worker")
            if not isinstance(objective["event"], str) or objective["event"] not in EVENT_NAMES:
                _fail(f"{context}.event is unsupported")
        elif kind == "observed_priority":
            if _identifier(objective["worker_id"], f"{context}.worker_id") not in worker_ids:
                _fail(f"{context}.worker_id does not identify a configured worker")
            if not isinstance(objective["event"], str) or objective["event"] not in EVENT_NAMES:
                _fail(f"{context}.event is unsupported")
            _integer(objective["priority"], 1, 253, f"{context}.priority")
        elif kind == "event_order":
            sequence = objective["events"]
            if not isinstance(sequence, list) or not 2 <= len(sequence) <= 8:
                _fail(f"{context}.events must contain 2 to 8 ordered event references")
            for event_index, reference in enumerate(sequence):
                _exact_keys(reference, {"worker_id", "event"},
                            f"{context}.events[{event_index}]")
                if _identifier(reference["worker_id"], f"{context}.events[{event_index}].worker_id") not in worker_ids:
                    _fail(f"{context}.events[{event_index}] references an unknown worker")
                if not isinstance(reference["event"], str) or reference["event"] not in EVENT_NAMES:
                    _fail(f"{context}.events[{event_index}].event is unsupported")
        elif kind == "completion_order":
            order = objective["workers"]
            if (not isinstance(order, list) or len(order) != len(worker_ids) or
                    any(not isinstance(item, str) for item in order) or
                    set(order) != worker_ids):
                _fail(f"{context}.workers must list every worker exactly once")
        elif kind == "maximum_worker_count":
            _integer(objective["maximum"], 1, MAX_WORKERS, f"{context}.maximum")
        elif kind == "maximum_duration_ms":
            _integer(objective["maximum"], 100, 30000, f"{context}.maximum")
        result.append(objective)
    return result


def validate_spec(spec: Any) -> dict[str, Any]:
    top_keys = {"schema_version", "workload_id", "experiment", "duration_limit_ms",
                "watchdog_ms", "workers", "options", "objectives"}
    _exact_keys(spec, top_keys, "workload specification")
    if spec["schema_version"] != 1 or isinstance(spec["schema_version"], bool):
        _fail("schema_version must be integer 1")
    _identifier(spec["workload_id"], "workload_id")
    experiment = spec["experiment"]
    if (not isinstance(experiment, str) or
            experiment not in {"scheduling", "priority_inversion", "message_inheritance"}):
        _fail("experiment must be scheduling, priority_inversion, or message_inheritance")
    duration = _integer(spec["duration_limit_ms"], 100, 29000, "duration_limit_ms")
    watchdog = _integer(spec["watchdog_ms"], duration, 30000, "watchdog_ms")
    del duration, watchdog

    workers = spec["workers"]
    if not isinstance(workers, list) or len(workers) != MAX_WORKERS:
        _fail(f"workers must contain exactly {MAX_WORKERS} workers")
    by_id: dict[str, dict[str, Any]] = {}
    for index, worker in enumerate(workers):
        context = f"workers[{index}]"
        _exact_keys(worker, {"id", "type", "role", "priority", "scheduling_policy",
                             "depends_on", "operations"}, context)
        worker_id = _identifier(worker["id"], f"{context}.id")
        if worker_id in by_id:
            _fail(f"duplicate worker id {worker_id!r}")
        by_id[worker_id] = worker
        if (not isinstance(worker["type"], str) or
                worker["type"] not in {"cpu_thread", "ipc_server", "ipc_client"}):
            _fail(f"{context}.type is unsupported")
        if not isinstance(worker["role"], str) or not IDENTIFIER.fullmatch(worker["role"]):
            _fail(f"{context}.role must be a simple identifier")
        _integer(worker["priority"], *SAFE_PRIORITY, f"{context}.priority")
        if (not isinstance(worker["scheduling_policy"], str) or
                worker["scheduling_policy"] not in {"SCHED_FIFO", "SCHED_RR"}):
            _fail(f"{context}.scheduling_policy must be SCHED_FIFO or SCHED_RR")
        dependencies = worker["depends_on"]
        if (not isinstance(dependencies, list) or
                any(not isinstance(item, str) for item in dependencies) or
                len(dependencies) != len(set(dependencies))):
            _fail(f"{context}.depends_on must be an array of unique worker ids")
        operations = worker["operations"]
        if not isinstance(operations, list) or not 1 <= len(operations) <= 3:
            _fail(f"{context}.operations must contain 1 to 3 operations")
        worker["operations"] = [
            _validate_operation(operation, f"{context}.operations[{op_index}]")
            for op_index, operation in enumerate(operations)
        ]

    for worker_id, worker in by_id.items():
        for dependency in worker["depends_on"]:
            if dependency not in by_id or dependency == worker_id:
                _fail(f"worker {worker_id!r} has an unknown or self dependency")
    _validate_dependency_graph(by_id)

    options = spec["options"]
    if not isinstance(options, dict):
        _fail("options must be a JSON object")
    roles = {worker["role"]: worker for worker in workers}

    if experiment == "scheduling":
        _exact_keys(options, set(), "scheduling options")
        if any(worker["type"] != "cpu_thread" or worker["role"] != "competitor" or
               worker["depends_on"] or len(worker["operations"]) != 1 or
               worker["operations"][0]["op"] != "cpu_work" for worker in workers):
            _fail("scheduling requires three independent cpu_thread competitors")
    elif experiment == "priority_inversion":
        if len(roles) != MAX_WORKERS:
            _fail("priority_inversion worker roles must be unique")
        _exact_keys(options, {"mutex_priority_inheritance"}, "priority_inversion options")
        if not isinstance(options["mutex_priority_inheritance"], bool):
            _fail("mutex_priority_inheritance must be boolean")
        if set(roles) != {"holder", "waiter", "competitor"}:
            _fail("priority_inversion roles must be holder, waiter, and competitor")
        holder, waiter, competitor = roles["holder"], roles["waiter"], roles["competitor"]
        if (any(item["type"] != "cpu_thread" for item in workers) or
                holder["operations"][0].get("op") != "mutex_acquire" or
                [item["op"] for item in holder["operations"]] !=
                ["mutex_acquire", "cpu_work", "mutex_release"] or
                [item["op"] for item in waiter["operations"]] !=
                ["mutex_acquire", "mutex_release"] or
                [item["op"] for item in competitor["operations"]] != ["cpu_work"]):
            _fail("priority_inversion operations must implement holder, waiter, and CPU competitor roles")
        resources = {item.get("resource") for worker in (holder, waiter)
                     for item in worker["operations"] if "resource" in item}
        if len(resources) != 1:
            _fail("holder and waiter must share exactly one mutex resource")
        if (holder["depends_on"] or holder["priority"] >= competitor["priority"] or
                competitor["priority"] >= waiter["priority"] or
                waiter["id"] not in competitor["depends_on"] or
                holder["id"] not in waiter["depends_on"] or
                len({item["scheduling_policy"] for item in workers}) != 1):
            _fail("priority inversion requires low < medium < high, ordered dependencies, and a common policy")
    else:
        if len(roles) != MAX_WORKERS:
            _fail("message_inheritance worker roles must be unique")
        _exact_keys(options, {"channel_priority_inheritance", "request_value"},
                    "message_inheritance options")
        if not isinstance(options["channel_priority_inheritance"], bool):
            _fail("channel_priority_inheritance must be boolean")
        _integer(options["request_value"], -2147483648, 2147483640, "options.request_value")
        if set(roles) != {"server", "client", "competitor"}:
            _fail("message_inheritance roles must be server, client, and competitor")
        server, client, competitor = roles["server"], roles["client"], roles["competitor"]
        if (server["type"] != "ipc_server" or client["type"] != "ipc_client" or
                competitor["type"] != "cpu_thread" or
                [item["op"] for item in server["operations"]] !=
                ["ipc_receive", "cpu_work", "ipc_reply"] or
                [item["op"] for item in client["operations"]] != ["ipc_send"] or
                [item["op"] for item in competitor["operations"]] != ["cpu_work"]):
            _fail("message_inheritance requires server, client, and CPU competitor operations")
        channels = {server["operations"][0]["channel"],
                    server["operations"][2]["channel"],
                    client["operations"][0]["channel"]}
        if (len(channels) != 1 or server["depends_on"] or
                server["id"] not in client["depends_on"] or
                server["id"] not in competitor["depends_on"] or
                not server["priority"] < competitor["priority"] < client["priority"] or
                len({item["scheduling_policy"] for item in workers}) != 1 or
                client["operations"][0]["value"] != options["request_value"]):
            _fail("message_inheritance requires one channel, server-first dependencies, and server < medium < client priorities")

    worker_ids = set(by_id)
    objectives = _validate_objectives(spec["objectives"], worker_ids)
    spec["objectives"] = objectives
    return spec


def _validate_dependency_graph(workers: dict[str, dict[str, Any]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(worker_id: str) -> None:
        if worker_id in visiting:
            _fail("worker dependencies must be acyclic")
        if worker_id in visited:
            return
        visiting.add(worker_id)
        for dependency in workers[worker_id]["depends_on"]:
            visit(dependency)
        visiting.remove(worker_id)
        visited.add(worker_id)

    for worker_id in workers:
        visit(worker_id)


def parse_event_lines(lines: str, expected_run_id: str | None = None) -> list[dict[str, Any]]:
    events = []
    required = {"schema_version", "run_id", "worker_id", "event", "t_ns",
                "requested_priority", "actual_priority", "policy", "detail"}
    for line_number, line in enumerate(lines.splitlines(), 1):
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line, object_pairs_hook=_pairs_without_duplicates)
        except (json.JSONDecodeError, ValueError) as error:
            raise WorkloadError(f"invalid telemetry JSON on line {line_number}: {error}") from error
        _exact_keys(event, required, f"event line {line_number}")
        if (event["schema_version"] != 1 or isinstance(event["schema_version"], bool) or
                not isinstance(event["run_id"], str) or
                not IDENTIFIER.fullmatch(event["run_id"]) or
                (expected_run_id and event["run_id"] != expected_run_id) or
                not isinstance(event["worker_id"], str) or
                not IDENTIFIER.fullmatch(event["worker_id"]) or
                not isinstance(event["event"], str) or event["event"] not in EVENT_NAMES or
                not isinstance(event["detail"], str) or
                not isinstance(event["policy"], str)):
            _fail(f"event line {line_number} contains invalid identifiers or event fields")
        for name in ("t_ns", "requested_priority", "actual_priority"):
            if not isinstance(event[name], int) or isinstance(event[name], bool):
                _fail(f"event line {line_number} field {name} must be an integer")
        if event["t_ns"] <= 0 or event["requested_priority"] not in {-1, *range(1, 254)} or event["actual_priority"] not in {-1, *range(1, 254)}:
            _fail(f"event line {line_number} has out-of-range time or priority")
        events.append(event)
    return events


def _worker_completion_order(events: list[dict[str, Any]]) -> list[str]:
    completed: dict[str, int] = {}
    for event in events:
        if event["event"] == "WORKER_COMPLETE":
            completed.setdefault(event["worker_id"], event["t_ns"])
    return sorted(completed, key=lambda worker_id: completed[worker_id])


def _performance(events: list[dict[str, Any]]) -> dict[str, Any]:
    starts: dict[str, int] = {}
    cpu_durations: list[int] = []
    for event in events:
        if event["event"] == "CPU_START":
            starts.setdefault(event["worker_id"], event["t_ns"])
        elif event["event"] == "CPU_COMPLETE" and event["worker_id"] in starts:
            elapsed = event["t_ns"] - starts[event["worker_id"]]
            if elapsed >= 0:
                cpu_durations.append(elapsed)
    timestamps = [event["t_ns"] for event in events]
    if not timestamps:
        return {"elapsed_ns": None, "cpu_work_ns": []}
    return {
        "elapsed_ns": max(timestamps) - min(timestamps),
        "cpu_work_ns": cpu_durations,
        "cpu_work_median_ns": int(statistics.median(cpu_durations)) if cpu_durations else None,
    }


def evaluate(spec: dict[str, Any], events: list[dict[str, Any]],
             infrastructure_error: str | None = None) -> dict[str, Any]:
    worker_ids = {worker["id"] for worker in spec["workers"]}
    event_worker_ids = {event["worker_id"] for event in events}
    complete_workers = {event["worker_id"] for event in events
                        if event["event"] == "WORKER_COMPLETE" and event["detail"] == "ok"}
    workload_completions = [event for event in events
                            if event["event"] == "WORKLOAD_COMPLETE"]
    unexpected_errors = [event for event in events if event["event"] == "WORKER_ERROR" or
                         (event["event"] == "WORKER_COMPLETE" and event["detail"] != "ok")]
    invalid_reasons = []
    if infrastructure_error:
        status = "INFRASTRUCTURE_ERROR"
        execution_validity = "NOT_RUN"
        satisfaction = "NOT_EVALUATED"
        objectives = []
    else:
        if not events:
            invalid_reasons.append("no native telemetry events were collected")
        if not worker_ids.issubset(event_worker_ids):
            invalid_reasons.append("telemetry is missing one or more configured workers")
        if not workload_completions:
            invalid_reasons.append("workload completion event is missing")
        if not worker_ids.issubset(complete_workers):
            invalid_reasons.append("one or more workers lack a successful completion event")
        if any(event["actual_priority"] < 0 for event in events
               if event["event"] in {"WORKER_READY", "SCHED_OBSERVED"}):
            invalid_reasons.append("actual scheduling priority was not observed")
        if invalid_reasons:
            execution_validity = "INCOMPLETE"
            satisfaction = "INCONCLUSIVE"
            status = "INCONCLUSIVE"
            objectives = []
        else:
            execution_validity = "INVALID" if unexpected_errors else "VALID"
            objectives = []
            for objective in spec["objectives"]:
                kind = objective["type"]
                passed = False
                if kind == "required_event":
                    passed = any(event["worker_id"] == objective["worker_id"] and
                                 event["event"] == objective["event"] for event in events)
                elif kind == "observed_priority":
                    passed = any(event["worker_id"] == objective["worker_id"] and
                                 event["event"] == objective["event"] and
                                 event["actual_priority"] == objective["priority"]
                                 for event in events)
                elif kind == "event_order":
                    selected = []
                    for reference in objective["events"]:
                        matches = [event for event in events
                                   if event["worker_id"] == reference["worker_id"] and
                                   event["event"] == reference["event"]]
                        if not matches:
                            selected = []
                            break
                        selected.append(min(matches, key=lambda event: event["t_ns"])["t_ns"])
                    passed = bool(selected) and all(
                        earlier < later for earlier, later in zip(selected, selected[1:]))
                elif kind == "completion_order":
                    passed = _worker_completion_order(events) == objective["workers"]
                elif kind == "all_workers_completed":
                    passed = worker_ids.issubset(complete_workers)
                elif kind == "no_unexpected_errors":
                    passed = not unexpected_errors
                elif kind == "maximum_worker_count":
                    created = {event["worker_id"] for event in events
                               if event["event"] == "WORKER_CREATE"}
                    passed = len(created) <= objective["maximum"]
                elif kind == "maximum_duration_ms":
                    elapsed_ns = _performance(events)["elapsed_ns"]
                    passed = elapsed_ns is not None and elapsed_ns <= objective["maximum"] * 1_000_000
                objectives.append({"type": kind, "passed": passed, "objective": objective})
            satisfaction = "SATISFIED" if all(item["passed"] for item in objectives) else "NOT_SATISFIED"
            status = "PASS" if satisfaction == "SATISFIED" else "FAIL"
    return {
        "result_schema_version": 1,
        "run_id": events[0]["run_id"] if events else None,
        "status": status,
        "execution_validity": execution_validity,
        "puzzle_satisfaction": satisfaction,
        "objectives": objectives,
        "incomplete_reasons": invalid_reasons,
        "unexpected_errors": unexpected_errors,
        "performance_metrics": _performance(events),
    }


def aggregate_trials(results: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {status: sum(result["status"] == status for result in results)
              for status in sorted(RESULT_STATUSES)}
    durations = [result["performance_metrics"]["elapsed_ns"] for result in results
                 if result["performance_metrics"]["elapsed_ns"] is not None]
    return {
        "trial_count": len(results),
        "counts": counts,
        "elapsed_ns": {
            "min": min(durations) if durations else None,
            "median": int(statistics.median(durations)) if durations else None,
            "max": max(durations) if durations else None,
        },
    }


def _native_command(spec: dict[str, Any], run_id: str) -> list[str]:
    workers = {worker["role"]: worker for worker in spec["workers"]}
    if spec["experiment"] == "scheduling":
        ordered = spec["workers"]
        command = ["schedule", run_id]
        for worker in ordered:
            command.extend([worker["id"], str(worker["priority"]),
                            worker["scheduling_policy"].removeprefix("SCHED_"),
                            str(worker["operations"][0]["units"])])
        return command
    if spec["experiment"] == "priority_inversion":
        holder, waiter, competitor = (workers[name] for name in ("holder", "waiter", "competitor"))
        return ["mutex", run_id,
                "inherit" if spec["options"]["mutex_priority_inheritance"] else "none",
                holder["id"], str(holder["priority"]), holder["scheduling_policy"].removeprefix("SCHED_"),
                waiter["id"], str(waiter["priority"]), waiter["scheduling_policy"].removeprefix("SCHED_"),
                competitor["id"], str(competitor["priority"]), competitor["scheduling_policy"].removeprefix("SCHED_"),
                str(holder["operations"][1]["units"]),
                str(competitor["operations"][0]["units"])]
    raise WorkloadError("IPC workloads require separate server and client launch commands")


def _remote_command(destination: str, identity: str, known_hosts: str | None,
                    command: str, timeout: float) -> str:
    result = phase0.ssh_run(destination, identity, known_hosts, command,
                            timeout=timeout, operation="QNX workload command")
    if result.returncode != 0:
        detail = (result.stdout + result.stderr).strip()
        raise WorkloadError(f"remote command failed (exit {result.returncode}): {detail}", 4)
    return result.stdout


def _read_remote_file(destination: str, identity: str, known_hosts: str | None,
                      directory: str, filename: str, timeout: int) -> str:
    command = (f"cd {shlex.quote(directory)} || exit 1; "
               f"if [ -f {shlex.quote(filename)} ]; then cat {shlex.quote(filename)}; "
               "else printf '__MISSING__\\n'; fi")
    return _remote_command(destination, identity, known_hosts, command, timeout).strip()


def _start_detached(destination: str, identity: str, known_hosts: str | None,
                    directory: str, child: str, timeout: int) -> None:
    command = (f"cd {shlex.quote(directory)} || exit 1; "
               f"on -d /bin/sh -c {shlex.quote(child)}")
    _remote_command(destination, identity, known_hosts, command, timeout)


def _terminate_remote(destination: str, identity: str, known_hosts: str | None,
                      directory: str, pid_file: str, expected_run_id: str,
                      timeout: int) -> str:
    command = (f"if [ ! -d {shlex.quote(directory)} ]; then echo absent; exit 0; fi; "
               f"cd {shlex.quote(directory)} || exit 1; "
               f"if [ -f {shlex.quote(pid_file)} ]; then "
               f"pid=$(cat {shlex.quote(pid_file)}); "
               "case \"$pid\" in ''|*[!0-9]*) exit 2 ;; esac; "
               "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
               f"case \"$details\" in *{shlex.quote(expected_run_id)}*) ;; "
               "*) rm -f " + shlex.quote(pid_file) +
               "; echo stale_pid; exit 0 ;; esac; "
               "kill -TERM \"$pid\" 2>/dev/null || true; "
               "i=0; while [ $i -lt 20 ]; do "
               "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
               f"case \"$details\" in *{shlex.quote(expected_run_id)}*) ;; "
               "*) rm -f " + shlex.quote(pid_file) +
               "; echo terminated; exit 0 ;; esac; "
               "sleep 1; i=$((i + 1)); done; "
               "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
               f"case \"$details\" in *{shlex.quote(expected_run_id)}*) "
               "kill -KILL \"$pid\" 2>/dev/null || true ;; esac; "
               f"rm -f {shlex.quote(pid_file)}; echo terminated; "
               "else echo absent; fi")
    return _remote_command(destination, identity, known_hosts, command,
                           max(timeout, 25)).strip()


def _cleanup_remote_trial(destination: str, identity: str, known_hosts: str | None,
                          directory: str, expected_run_id: str,
                          timeout: int) -> dict[str, str]:
    if not IDENTIFIER.fullmatch(expected_run_id):
        raise WorkloadError("invalid cleanup run identifier", 4)
    command = (
        f"if [ ! -d {shlex.quote(directory)} ]; then "
        "printf 'workload.pid=absent\\nclient.pid=absent\\nserver.pid=absent\\n'; "
        f"else cd {shlex.quote(directory)} || exit 1; "
        "for pid_file in workload.pid client.pid server.pid; do "
        "if [ ! -f \"$pid_file\" ]; then printf '%s=absent\\n' \"$pid_file\"; continue; fi; "
        "pid=$(cat \"$pid_file\"); case \"$pid\" in ''|*[!0-9]*) "
        "printf '%s=failed\\n' \"$pid_file\"; continue ;; esac; "
        "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
        f"case \"$details\" in *{shlex.quote(expected_run_id)}*) ;; "
        "*) rm -f \"$pid_file\"; printf '%s=stale_pid\\n' \"$pid_file\"; continue ;; esac; "
        "kill -TERM \"$pid\" 2>/dev/null || true; "
        "kill -CONT \"$pid\" 2>/dev/null || true; i=0; "
        "while [ $i -lt 3 ]; do details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
        f"case \"$details\" in *{shlex.quote(expected_run_id)}*) sleep 1 ;; *) break ;; esac; "
        "i=$((i + 1)); done; details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
        f"case \"$details\" in *{shlex.quote(expected_run_id)}*) kill -KILL \"$pid\" 2>/dev/null || true ;; esac; "
        "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
        f"case \"$details\" in *{shlex.quote(expected_run_id)}*) printf '%s=failed\\n' \"$pid_file\" ;; "
        "*) rm -f \"$pid_file\"; printf '%s=terminated\\n' \"$pid_file\" ;; esac; "
        "done; fi"
    )
    output = _remote_command(destination, identity, known_hosts, command, timeout).strip()
    actions: dict[str, str] = {}
    for line in output.splitlines():
        name, separator, action = line.partition("=")
        if not separator or name not in {"workload.pid", "client.pid", "server.pid"} or \
                action not in {"absent", "stale_pid", "terminated", "failed"}:
            raise WorkloadError("QNX cleanup returned an invalid PID status", 4)
        actions[name] = action
    if set(actions) != {"workload.pid", "client.pid", "server.pid"}:
        raise WorkloadError("QNX cleanup did not report every run-scoped PID", 4)
    if "failed" in actions.values():
        raise WorkloadError("QNX cleanup could not terminate a run-scoped PID", 4)
    return actions


def _retrieve_remote_trial_logs(destination: str, identity: str, known_hosts: str | None,
                                directory: str, timeout: int) -> dict[str, str | None]:
    filenames = ("events.jsonl", "stderr.log", "server.log", "client.log", "server.ready")
    pieces = [f"cd {shlex.quote(directory)} || exit 1"]
    for filename in filenames:
        quoted = shlex.quote(filename)
        pieces.append(
            f"printf '__KP_LOG_BEGIN_{filename}__\\n'; "
            f"if [ -f {quoted} ]; then cat {quoted}; else printf '__KP_MISSING__'; fi; "
            f"printf '\\n__KP_LOG_END_{filename}__\\n'"
        )
    output = _remote_command(destination, identity, known_hosts,
                             "; ".join(pieces), timeout)
    files: dict[str, str | None] = {}
    for filename in filenames:
        begin = f"__KP_LOG_BEGIN_{filename}__\n"
        end = f"\n__KP_LOG_END_{filename}__"
        if begin not in output or end not in output:
            raise WorkloadError("QNX telemetry retrieval omitted a delimited log", 4)
        content = output.split(begin, 1)[1].split(end, 1)[0]
        files[filename] = None if content == "__KP_MISSING__" else content
    return files


def _probe_live_ipc_server(destination: str, identity: str, known_hosts: str | None,
                           directory: str, expected_run_id: str,
                           timeout: int, suspend_for_cancel: bool = False) -> str | None:
    if not IDENTIFIER.fullmatch(expected_run_id):
        raise WorkloadError("invalid IPC probe run identifier", 4)
    verified_live = (
        f"case \"$details\" in *{shlex.quote(expected_run_id)}*) "
        "printf 'LIVE %s\\n' \"$pid\" ;; *) printf '__MISSING__\\n' ;; esac"
    )
    if suspend_for_cancel:
        verified_live = (
            "if kill -STOP \"$pid\" 2>/dev/null; then "
            "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
            f"case \"$details\" in *{shlex.quote(expected_run_id)}*) "
            "printf 'LIVE %s\\n' \"$pid\" ;; *) printf '__MISSING__\\n' ;; esac; "
            "else printf '__MISSING__\\n'; fi"
        )
    command_prefix = (
        f"cd {shlex.quote(directory)} || exit 1; "
        "if [ -f server.pid ] && [ -f server.ready ]; then "
        "pid=$(cat server.pid); case \"$pid\" in ''|*[!0-9]*) exit 2 ;; esac; "
        "details=$(pidin -p \"$pid\" arguments 2>/dev/null || true); "
    )
    command = command_prefix + verified_live + "; else printf '__MISSING__\\n'; fi"
    output = _remote_command(destination, identity, known_hosts, command, timeout).strip()
    fields = output.split()
    if len(fields) == 2 and fields[0] == "LIVE" and fields[1].isdecimal():
        return fields[1]
    if output == "__MISSING__":
        return None
    raise WorkloadError("QNX IPC process probe returned an invalid response", 4)


def _watch_cancellation(cancel_event: Any, done: threading.Event,
                        outcome: dict[str, Any], destination: str,
                        identity: str, known_hosts: str | None,
                        directory: str, run_id: str, timeout: int) -> None:
    while not done.is_set():
        if cancel_event.wait(.05):
            if done.is_set():
                return
            started = time.perf_counter()
            try:
                outcome["actions"] = _cleanup_remote_trial(
                    destination, identity, known_hosts, directory, run_id, timeout)
            except (WorkloadError, phase0.Phase0Error) as error:
                outcome["error"] = str(error)
            outcome["elapsed_ms"] = (time.perf_counter() - started) * 1000
            return


def _wait_for_process(destination: str, identity: str, known_hosts: str | None,
                      directory: str, pid_file: str, log_file: str,
                      run_id: str, timeout_seconds: float,
                      command_timeout: int, cancel_event: Any | None = None,
                      stage_timings: dict[str, Any] | None = None) -> str:
    deadline = time.monotonic() + timeout_seconds
    launch_deadline = min(deadline, time.monotonic() + 5.0)
    observed_pid = False
    while time.monotonic() < deadline:
        _raise_if_cancelled(cancel_event)
        pid_text = _read_remote_file(destination, identity, known_hosts,
                                     directory, pid_file, command_timeout)
        if pid_text != "__MISSING__":
            if not pid_text.isdecimal():
                raise WorkloadError(f"invalid remote workload PID file {pid_file}", 4)
            observed_pid = True
        else:
            fetch_started = time.perf_counter()
            log = _read_remote_file(destination, identity, known_hosts,
                                    directory, log_file, command_timeout)
            if stage_timings is not None:
                stage_timings["telemetry_retrieval_ms"] += (
                    time.perf_counter() - fetch_started) * 1000
            if log not in {"__MISSING__", ""}:
                return log
            if not observed_pid and time.monotonic() >= launch_deadline:
                diagnostic = _read_remote_file(destination, identity, known_hosts,
                                               directory, "stderr.log", command_timeout)
                detail = "" if diagnostic in {"__MISSING__", ""} else f": {diagnostic}"
                raise WorkloadError(f"remote workload failed to start{detail}", 4)
        time.sleep(0.2)
    if observed_pid:
        _terminate_remote(destination, identity, known_hosts, directory,
                          pid_file, run_id, command_timeout)
    output = _read_remote_file(destination, identity, known_hosts,
                               directory, log_file, command_timeout)
    diagnostic_file = "stderr.log" if log_file == "events.jsonl" else log_file
    diagnostic = _read_remote_file(destination, identity, known_hosts,
                                   directory, diagnostic_file, command_timeout)
    detail = ""
    if output not in {"__MISSING__", ""}:
        detail += f"; output: {output[-2000:]}"
    if diagnostic not in {"__MISSING__", ""} and diagnostic != output:
        detail += f"; diagnostic: {diagnostic[-2000:]}"
    raise WorkloadError(
        f"remote workload exceeded {timeout_seconds:g}s timeout{detail}", 3
    )


def _collect_trial(spec: dict[str, Any], run_id: str, trial_number: int,
                   destination: str, identity: str, known_hosts: str | None,
                   trial_dir: str, command_timeout: int,
                   cancel_event: Any | None = None,
                   stage_timings: dict[str, Any] | None = None
                   ) -> tuple[list[dict[str, Any]], str, dict[str, str | None]]:
    _raise_if_cancelled(cancel_event)
    limit = min(spec["duration_limit_ms"], spec["watchdog_ms"]) / 1000.0
    limit = max(1.0, limit)
    if spec["experiment"] != "message_inheritance":
        args = _native_command(spec, run_id)
        args.extend(["--pid-file", "workload.pid"])
        child = ("exec ../workload_engine " + " ".join(shlex.quote(arg) for arg in args) +
                 " > events.jsonl 2> stderr.log < /dev/null")
        startup_started = time.perf_counter()
        _start_detached(destination, identity, known_hosts, trial_dir, child, command_timeout)
        if stage_timings is not None:
            stage_timings["remote_process_startup_ms"] += (
                time.perf_counter() - startup_started) * 1000
        _raise_if_cancelled(cancel_event)
        wait_started = time.perf_counter()
        try:
            event_output = _wait_for_process(destination, identity, known_hosts, trial_dir,
                                             "workload.pid", "events.jsonl", run_id,
                                             limit, command_timeout, cancel_event, stage_timings)
        finally:
            if stage_timings is not None:
                stage_timings["remote_process_wait_ms"] += (
                    time.perf_counter() - wait_started) * 1000
        stderr = _read_remote_file(destination, identity, known_hosts,
                                   trial_dir, "stderr.log", command_timeout)
        output = event_output
        if stderr not in {"__MISSING__", ""}:
            output += "\n" + stderr
        parse_started = time.perf_counter()
        events = parse_event_lines(output, run_id)
        if stage_timings is not None:
            stage_timings["event_parse_ms"] += (time.perf_counter() - parse_started) * 1000
        return events, output, {
            "events.jsonl": event_output,
            "stderr.log": None if stderr == "__MISSING__" else stderr,
        }

    by_role = {worker["role"]: worker for worker in spec["workers"]}
    server, client, competitor = (by_role[name] for name in ("server", "client", "competitor"))
    channel_mode = ("inherit" if spec["options"]["channel_priority_inheritance"]
                    else "fixed")
    server_args = [
        "ipc-server", run_id, server["id"], str(server["priority"]),
        server["scheduling_policy"].removeprefix("SCHED_"), client["id"],
        str(client["priority"]), client["scheduling_policy"].removeprefix("SCHED_"),
        competitor["id"], str(competitor["priority"]),
        competitor["scheduling_policy"].removeprefix("SCHED_"), channel_mode,
        str(server["operations"][1]["units"]),
        str(competitor["operations"][0]["units"]), "server.ready", "server.pid",
    ]
    server_child = ("exec ../workload_engine " +
                    " ".join(shlex.quote(arg) for arg in server_args) +
                    " > server.log 2>&1 < /dev/null")
    startup_started = time.perf_counter()
    _start_detached(destination, identity, known_hosts, trial_dir, server_child,
                    command_timeout)
    ready_deadline = time.monotonic() + limit
    ready = "__MISSING__"
    while time.monotonic() < ready_deadline:
        _raise_if_cancelled(cancel_event)
        ready = _read_remote_file(destination, identity, known_hosts,
                                  trial_dir, "server.ready", command_timeout)
        if ready != "__MISSING__":
            break
        time.sleep(0.2)
    if ready == "__MISSING__":
        log = _read_remote_file(destination, identity, known_hosts,
                                trial_dir, "server.log", command_timeout)
        _terminate_remote(destination, identity, known_hosts, trial_dir,
                          "server.pid", run_id, command_timeout)
        raise WorkloadError(f"IPC server failed to become ready: {log}", 4)
    if stage_timings is not None:
        stage_timings["remote_process_startup_ms"] += (time.perf_counter() - startup_started) * 1000
    values = ready.split()
    if len(values) != 2 or not all(value.isdecimal() for value in values):
        _terminate_remote(destination, identity, known_hosts, trial_dir,
                          "server.pid", run_id, command_timeout)
        raise WorkloadError("IPC server emitted an invalid readiness record", 4)
    server_pid, channel_id = values
    client_args = [
        "ipc-client", run_id, client["id"], str(client["priority"]),
        client["scheduling_policy"].removeprefix("SCHED_"), server_pid,
        channel_id, str(spec["options"]["request_value"]),
        "--pid-file", "client.pid",
    ]
    client_child = ("exec ../workload_engine " +
                    " ".join(shlex.quote(arg) for arg in client_args) +
                    " > client.log 2>&1 < /dev/null")
    _raise_if_cancelled(cancel_event)
    startup_started = time.perf_counter()
    _start_detached(destination, identity, known_hosts, trial_dir, client_child,
                    command_timeout)
    if stage_timings is not None:
        stage_timings["remote_process_startup_ms"] += (time.perf_counter() - startup_started) * 1000
    try:
        wait_started = time.perf_counter()
        try:
            client_log = _wait_for_process(destination, identity, known_hosts, trial_dir,
                                           "client.pid", "client.log", run_id,
                                           limit, command_timeout, cancel_event, stage_timings)
        finally:
            if stage_timings is not None:
                stage_timings["remote_process_wait_ms"] += (
                    time.perf_counter() - wait_started) * 1000
        wait_started = time.perf_counter()
        try:
            server_log = _wait_for_process(destination, identity, known_hosts, trial_dir,
                                           "server.pid", "server.log", run_id,
                                           limit, command_timeout, cancel_event, stage_timings)
        finally:
            if stage_timings is not None:
                stage_timings["remote_process_wait_ms"] += (
                    time.perf_counter() - wait_started) * 1000
    except WorkloadError:
        _terminate_remote(destination, identity, known_hosts, trial_dir,
                          "client.pid", run_id, command_timeout)
        _terminate_remote(destination, identity, known_hosts, trial_dir,
                          "server.pid", run_id, command_timeout)
        raise
    all_output = server_log + "\n" + client_log
    parse_started = time.perf_counter()
    events = parse_event_lines(all_output, run_id)
    if stage_timings is not None:
        stage_timings["event_parse_ms"] += (time.perf_counter() - parse_started) * 1000
    return events, all_output, {
        "server.log": server_log,
        "client.log": client_log,
        "server.ready": ready,
    }


def _remote_process_matches(destination: str, identity: str, known_hosts: str | None,
                            pid: str, run_id: str, timeout: int) -> bool:
    output = _remote_command(
        destination, identity, known_hosts,
        f"pidin -p {shlex.quote(pid)} arguments 2>/dev/null || true",
        timeout,
    )
    return "workload_engine" in output and run_id in output


def run_timeout_cleanup_test(spec: dict[str, Any], config_path: Path,
                             stall_ms: int) -> dict[str, Any]:
    if spec["experiment"] != "message_inheritance":
        raise WorkloadError("timeout-test requires a message_inheritance workload")
    _integer(stall_ms, 500, 10000, "--stall-ms")
    config = phase0.load_config(config_path)
    test_id = "t" + uuid.uuid4().hex[:12]
    output_dir = ROOT / "artifacts" / "workloads" / f"timeout-{test_id}"
    output_dir.mkdir(parents=True, exist_ok=False)
    remote_root = None
    destination = identity = known_hosts = None
    server_pid = None
    result: dict[str, Any] = {
        "result_schema_version": 1,
        "test_id": test_id,
        "workload_id": spec["workload_id"],
        "native_execution": False,
        "cleanup_verified": False,
        "status": "INFRASTRUCTURE_ERROR",
    }
    try:
        phase0.build(config)
        if config.get("vmware_vmx"):
            phase0.start_vmware_target(config)
        host, user, identity, known_hosts = phase0.require_target_config(config)
        destination = phase0.target_destination(config, host, user)
        identity_data, identity_log = phase0.wait_for_target_identity(
            destination, identity, known_hosts, phase0.command_timeout(config),
            phase0.target_ready_timeout(config),
        )
        result["target_identity"] = identity_data
        phase0.write_text(output_dir / "target_identity.log", identity_log)
        command_timeout = phase0.command_timeout(config)
        remote_base = phase0.safe_remote_base(
            config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
        remote_root = f"{remote_base}/timeout-{test_id}"
        trial_dir = f"{remote_root}/trial-001"
        _remote_command(destination, identity, known_hosts,
                        f"mkdir -p {shlex.quote(trial_dir)}", command_timeout)
        phase0.scp_upload_many([ENGINE_BINARY], destination, identity, known_hosts,
                               remote_root, timeout=max(command_timeout, 30))
        _remote_command(destination, identity, known_hosts,
                        f"chmod 700 {shlex.quote(remote_root + '/workload_engine')}",
                        command_timeout)
        by_role = {worker["role"]: worker for worker in spec["workers"]}
        server, client, competitor = (by_role[name]
                                     for name in ("server", "client", "competitor"))
        channel_mode = ("inherit" if spec["options"]["channel_priority_inheritance"]
                        else "fixed")
        server_args = [
            "ipc-server", test_id, server["id"], str(server["priority"]),
            server["scheduling_policy"].removeprefix("SCHED_"), client["id"],
            str(client["priority"]), client["scheduling_policy"].removeprefix("SCHED_"),
            competitor["id"], str(competitor["priority"]),
            competitor["scheduling_policy"].removeprefix("SCHED_"), channel_mode,
            str(server["operations"][1]["units"]),
            str(competitor["operations"][0]["units"]), "server.ready", "server.pid",
        ]
        child = ("exec ../workload_engine " +
                 " ".join(shlex.quote(arg) for arg in server_args) +
                 " > server.log 2>&1 < /dev/null")
        _start_detached(destination, identity, known_hosts, trial_dir,
                        child, command_timeout)
        deadline = time.monotonic() + min(20.0, spec["watchdog_ms"] / 1000.0)
        ready = "__MISSING__"
        while time.monotonic() < deadline:
            ready = _read_remote_file(destination, identity, known_hosts,
                                      trial_dir, "server.ready", command_timeout)
            if ready != "__MISSING__":
                break
            time.sleep(0.2)
        fields = ready.split()
        if len(fields) != 2 or not all(field.isdecimal() for field in fields):
            log = _read_remote_file(destination, identity, known_hosts,
                                    trial_dir, "server.log", command_timeout)
            raise WorkloadError(f"stalled IPC server failed to become ready: {log}", 4)
        server_pid = fields[0]
        pid_text = _read_remote_file(destination, identity, known_hosts,
                                     trial_dir, "server.pid", command_timeout)
        if pid_text != server_pid or not _remote_process_matches(
                destination, identity, known_hosts, server_pid, test_id, command_timeout):
            raise WorkloadError("server PID did not match its unique native workload run", 4)
        result["native_execution"] = True
        time.sleep(stall_ms / 1000.0)
        pid_text = _read_remote_file(destination, identity, known_hosts,
                                     trial_dir, "server.pid", command_timeout)
        if pid_text != server_pid or not _remote_process_matches(
                destination, identity, known_hosts, server_pid, test_id, command_timeout):
            raise WorkloadError("stalled server exited before the host timeout", 4)
        cleanup_action = _terminate_remote(destination, identity, known_hosts,
                                           trial_dir, "server.pid", test_id,
                                           command_timeout)
        still_matches = _remote_process_matches(destination, identity, known_hosts,
                                                server_pid, test_id, command_timeout)
        pid_after = _read_remote_file(destination, identity, known_hosts,
                                      trial_dir, "server.pid", command_timeout)
        result.update({
            "stalled_for_ms": stall_ms,
            "pid_scoped_cleanup": cleanup_action,
            "cleanup_verified": not still_matches and pid_after == "__MISSING__",
            "status": "PASS" if not still_matches and pid_after == "__MISSING__" else "FAIL",
        })
        server_log = _read_remote_file(destination, identity, known_hosts,
                                       trial_dir, "server.log", command_timeout)
        phase0.write_text(output_dir / "server.log", server_log)
    except (phase0.Phase0Error, WorkloadError, OSError) as error:
        result["error"] = str(error)
    finally:
        if remote_root and destination and identity:
            try:
                _terminate_remote(destination, identity, known_hosts,
                                  f"{remote_root}/trial-001", "server.pid",
                                  test_id, phase0.command_timeout(config))
                _remote_command(destination, identity, known_hosts,
                                f"rm -rf {shlex.quote(remote_root)}",
                                max(phase0.command_timeout(config), 20))
            except (WorkloadError, phase0.Phase0Error) as error:
                result["cleanup_verified"] = False
                result["cleanup_error"] = str(error)
                result["status"] = "INFRASTRUCTURE_ERROR"
    phase0.write_text(output_dir / "timeout_test.json",
                      json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def run_native(spec: dict[str, Any], config_path: Path, trial_count: int,
               cancel_event: Any | None = None) -> dict[str, Any]:
    overall_started = time.perf_counter()
    config = phase0.load_config(config_path)
    run_id = "r" + uuid.uuid4().hex[:12]
    output_dir = ROOT / "artifacts" / "workloads" / run_id
    output_dir.mkdir(parents=True, exist_ok=False)
    trials = []
    captured_trials: set[int] = set()
    identity_data: dict[str, Any] | None = None
    infrastructure_error = None
    remote_root = None
    destination = identity = known_hosts = None
    cancelled = False
    cancellation_reason = None
    cleanup_verified = True
    cleanup_records: list[dict[str, Any]] = []
    stage_timings: dict[str, Any] = {
        "native_build_ms": 0.0,
        "build_cache_reused": False,
        "vm_start_ms": 0.0,
        "target_identity_check_ms": 0.0,
        "deployment_ms": 0.0,
        "remote_process_startup_ms": 0.0,
        "remote_process_wait_ms": 0.0,
        "telemetry_retrieval_ms": 0.0,
        "event_parse_ms": 0.0,
        "engine_evaluation_ms": 0.0,
        "native_execution_event_span_ns": [],
        "cancel_watchdog_ms": 0.0,
        "cleanup_ms": 0.0,
    }
    try:
        _raise_if_cancelled(cancel_event)
        stage_started = time.perf_counter()
        stage_timings["build_cache_reused"] = _ensure_native_build(config)
        stage_timings["native_build_ms"] = round((time.perf_counter() - stage_started) * 1000, 3)
        host, user, identity, known_hosts = phase0.require_target_config(config)
        destination = phase0.target_destination(config, host, user)
        _raise_if_cancelled(cancel_event)
        stage_started = time.perf_counter()
        try:
            identity_data, identity_log = phase0.wait_for_target_identity(
                destination, identity, known_hosts, phase0.command_timeout(config),
                min(3, phase0.target_ready_timeout(config)) if config.get("vmware_vmx")
                else phase0.target_ready_timeout(config),
                lambda: _raise_if_cancelled(cancel_event),
            )
        except phase0.Phase0Error as error:
            stage_timings["target_identity_check_ms"] += (
                time.perf_counter() - stage_started) * 1000
            if not config.get("vmware_vmx") or error.exit_code != 3:
                raise
            _raise_if_cancelled(cancel_event)
            stage_started = time.perf_counter()
            phase0.ensure_vmware_target_started(config)
            stage_timings["vm_start_ms"] = round(
                (time.perf_counter() - stage_started) * 1000, 3)
            stage_started = time.perf_counter()
            identity_data, identity_log = phase0.wait_for_target_identity(
                destination, identity, known_hosts, phase0.command_timeout(config),
                phase0.target_ready_timeout(config),
                lambda: _raise_if_cancelled(cancel_event),
            )
            stage_timings["target_identity_check_ms"] += (
                time.perf_counter() - stage_started) * 1000
        else:
            stage_timings["target_identity_check_ms"] += (
                time.perf_counter() - stage_started) * 1000
        phase0.write_text(output_dir / "target_identity.log", identity_log)
        remote_base = phase0.safe_remote_base(config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
        remote_root = f"{remote_base}/workload-{run_id}"
        command_limit = phase0.command_timeout(config)
        stage_started = time.perf_counter()
        _remote_command(destination, identity, known_hosts,
                        f"mkdir -p {shlex.quote(remote_root)}", command_limit)
        phase0.scp_upload_many([ENGINE_BINARY], destination, identity, known_hosts,
                               remote_root, timeout=max(command_limit, 30))
        stage_timings["deployment_ms"] += (time.perf_counter() - stage_started) * 1000
        for trial_number in range(1, trial_count + 1):
            _raise_if_cancelled(cancel_event)
            trial_id = f"{run_id}-{trial_number:03d}"
            trial_dir = f"{remote_root}/trial-{trial_number:03d}"
            local_trial_dir = output_dir / f"trial-{trial_number:03d}"
            local_trial_dir.mkdir()
            stage_started = time.perf_counter()
            trial_setup = f"mkdir -p {shlex.quote(trial_dir)}"
            if trial_number == 1:
                trial_setup = (f"chmod 700 {shlex.quote(remote_root + '/workload_engine')} && "
                               + trial_setup)
            _remote_command(destination, identity, known_hosts,
                            trial_setup, command_limit)
            stage_timings["deployment_ms"] += (time.perf_counter() - stage_started) * 1000
            watchdog_done = threading.Event()
            watchdog_outcome: dict[str, Any] = {}
            watchdog_thread = None
            if cancel_event is not None:
                watchdog_thread = threading.Thread(
                    target=_watch_cancellation,
                    args=(cancel_event, watchdog_done, watchdog_outcome,
                          destination, identity, known_hosts, trial_dir,
                          trial_id, command_limit),
                    name=f"qnx-cancel-{run_id[-6:]}", daemon=True)
                watchdog_thread.start()
            try:
                events, output, raw_logs = _collect_trial(
                    spec, trial_id, trial_number, destination, identity, known_hosts,
                    trial_dir, command_limit, cancel_event, stage_timings)
            finally:
                if watchdog_thread is not None:
                    if cancel_event is None or not cancel_event.is_set():
                        watchdog_done.set()
                    watchdog_thread.join()
                    watchdog_done.set()
                stage_timings["cancel_watchdog_ms"] += watchdog_outcome.get("elapsed_ms", 0.0)
                if watchdog_outcome.get("actions"):
                    for pid_file, action in watchdog_outcome["actions"].items():
                        cleanup_records.append({"trial": trial_number,
                                                "pid_file": pid_file,
                                                "action": action,
                                                "source": "cancel_watchdog"})
                if watchdog_outcome.get("error"):
                    cleanup_records.append({"trial": trial_number,
                                            "cancel_watchdog_error": watchdog_outcome["error"]})
            phase0.write_text(local_trial_dir / "events.jsonl",
                              "".join(json.dumps(event, sort_keys=True) + "\n"
                                      for event in events))
            phase0.write_text(local_trial_dir / "native_output.log", output)
            for filename, contents in raw_logs.items():
                if contents is not None:
                    phase0.write_text(local_trial_dir / filename, contents)
            captured_trials.add(trial_number)
            if events:
                timestamps = [event["t_ns"] for event in events]
                stage_timings["native_execution_event_span_ns"].append(
                    max(timestamps) - min(timestamps))
            stage_started = time.perf_counter()
            evaluation = evaluate(spec, events)
            stage_timings["engine_evaluation_ms"] += (time.perf_counter() - stage_started) * 1000
            evaluation.update({"trial": trial_number, "run_id": trial_id,
                               "native_execution": True,
                               "target_identity": identity_data})
            trials.append(evaluation)
            phase0.write_text(local_trial_dir / "result.json",
                              json.dumps(evaluation, indent=2, sort_keys=True) + "\n")
    except WorkloadCancelled as error:
        cancelled = True
        cancellation_reason = str(error)
    except (phase0.Phase0Error, WorkloadError, OSError) as error:
        infrastructure_error = str(error)
    finally:
        cleanup_started = time.perf_counter()
        if remote_root and destination and identity:
            attempted = min(trial_count, len(trials) + 1)
            termination_errors = []
            for trial_number in range(1, attempted + 1):
                trial_dir = f"{remote_root}/trial-{trial_number:03d}"
                try:
                    actions = _cleanup_remote_trial(
                        destination, identity, known_hosts, trial_dir,
                        f"{run_id}-{trial_number:03d}",
                        phase0.command_timeout(config))
                    for pid_file, action in actions.items():
                        cleanup_records.append({"trial": trial_number,
                                                "pid_file": pid_file,
                                                "action": action})
                        if action not in {"absent", "stale_pid", "terminated"}:
                            termination_errors.append(f"unexpected cleanup status for {pid_file}")
                except (WorkloadError, phase0.Phase0Error) as error:
                    termination_errors.append(str(error))
                    cleanup_records.append({"trial": trial_number,
                                            "cleanup_error": str(error)})
                local_trial_dir = output_dir / f"trial-{trial_number:03d}"
                if local_trial_dir.is_dir() and trial_number not in captured_trials:
                    try:
                        retrieval_started = time.perf_counter()
                        saved_logs = _retrieve_remote_trial_logs(
                            destination, identity, known_hosts, trial_dir,
                            phase0.command_timeout(config))
                        stage_timings["telemetry_retrieval_ms"] += (
                            time.perf_counter() - retrieval_started) * 1000
                        for filename, saved in saved_logs.items():
                            if saved is not None:
                                phase0.write_text(local_trial_dir / filename, saved)
                    except (WorkloadError, phase0.Phase0Error, OSError) as error:
                        cleanup_records.append({"trial": trial_number,
                                                "retrieval_error": str(error)})
            if termination_errors:
                cleanup_verified = False
                if infrastructure_error is None:
                    infrastructure_error = "could not confirm remote per-run process cleanup"
            else:
                try:
                    _remote_command(destination, identity, known_hosts,
                                    f"rm -rf {shlex.quote(remote_root)}",
                                    max(phase0.command_timeout(config), 20))
                    cleanup_records.append({"remote_run_directory_removed": True})
                except (WorkloadError, phase0.Phase0Error) as error:
                    cleanup_verified = False
                    cleanup_records.append({"remote_run_directory_removed": False,
                                            "error": str(error)})
                    if infrastructure_error is None:
                        infrastructure_error = "could not confirm remote per-run cleanup"
        phase0.write_text(output_dir / "cleanup.log",
                          json.dumps({"cleanup_verified": cleanup_verified,
                                      "actions": cleanup_records}, indent=2, sort_keys=True) + "\n")
        stage_timings["cleanup_ms"] = round((time.perf_counter() - cleanup_started) * 1000, 3)
    if cancelled and infrastructure_error is None:
        trial_number = len(trials) + 1
        cancelled_run_id = f"{run_id}-{trial_number:03d}"
        local_trial_dir = output_dir / f"trial-{trial_number:03d}"
        local_trial_dir.mkdir(parents=True, exist_ok=True)
        partial_events = []
        partial_output = []
        parse_started = time.perf_counter()
        for filename in ("events.jsonl", "server.log", "client.log"):
            path = local_trial_dir / filename
            if not path.is_file():
                continue
            contents = path.read_text(encoding="utf-8")
            partial_output.append(contents)
            try:
                partial_events.extend(parse_event_lines(contents, cancelled_run_id))
            except WorkloadError:
                cleanup_records.append({"trial": trial_number,
                                        "partial_telemetry_error": filename})
        partial_events = list({(event["run_id"], event["worker_id"], event["event"], event["t_ns"]): event
                               for event in partial_events}.values())
        partial_events.sort(key=lambda event: event["t_ns"])
        stage_timings["event_parse_ms"] += (time.perf_counter() - parse_started) * 1000
        if partial_events:
            timestamps = [event["t_ns"] for event in partial_events]
            stage_timings["native_execution_event_span_ns"].append(
                max(timestamps) - min(timestamps))
        phase0.write_text(local_trial_dir / "events.jsonl",
                          "".join(json.dumps(event, sort_keys=True) + "\n"
                                  for event in partial_events))
        partial_native_output = "\n".join(partial_output)
        phase0.write_text(local_trial_dir / "native_output.log", partial_native_output)
        evaluation_started = time.perf_counter()
        cancelled_trial = evaluate(spec, partial_events)
        stage_timings["engine_evaluation_ms"] += (time.perf_counter() - evaluation_started) * 1000
        native_started = bool(partial_events) or (
            identity_data is not None and
            identity_data.get("verified_qnx_8_0") is True and
            any(line.startswith("READY pid=") for line in partial_native_output.splitlines()))
        cancelled_trial.update({"trial": trial_number,
                                "run_id": cancelled_run_id,
                                "native_execution": native_started,
                                "target_identity": identity_data,
                                "cancelled": True,
                                "status": "INCONCLUSIVE",
                                "execution_validity": "INCOMPLETE",
                                "puzzle_satisfaction": "INCONCLUSIVE",
                                "incomplete_reasons": ["operator cancelled before complete result adjudication"]})
        phase0.write_text(local_trial_dir / "result.json",
                          json.dumps(cancelled_trial, indent=2, sort_keys=True) + "\n")
        trials.append(cancelled_trial)
    if infrastructure_error:
        failed = evaluate(spec, [], infrastructure_error)
        failed.update({"trial": len(trials) + 1,
                       "run_id": f"{run_id}-{len(trials) + 1:03d}",
                       "native_execution": False,
                       "target_identity": identity_data})
        trials.append(failed)
    summary = aggregate_trials(trials)
    result = {
        "result_schema_version": 1,
        "run_id": run_id,
        "workload_id": spec["workload_id"],
        "experiment": spec["experiment"],
        "native_execution": any(trial.get("native_execution") is True for trial in trials),
        "target_identity": identity_data,
        "trials": trials,
        "summary": summary,
        "infrastructure_error": infrastructure_error,
        "cancelled": cancelled,
        "cancellation_reason": cancellation_reason if cancelled else None,
        "cleanup_verified": cleanup_verified,
        "stage_timings_ms": stage_timings,
        "end_to_end_wall_ms": round((time.perf_counter() - overall_started) * 1000, 3),
    }
    phase0.write_text(output_dir / "result.json",
                      json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    validate_parser = subparsers.add_parser("validate", help="strictly validate a workload specification")
    validate_parser.add_argument("spec", type=Path)
    build_parser = subparsers.add_parser("build", help="cross-compile all Phase 0 and Phase 1 native programs")
    build_parser.add_argument("--config", type=Path, default=phase0.DEFAULT_CONFIG)
    run_parser = subparsers.add_parser("run", help="execute a workload on the configured native QNX target")
    run_parser.add_argument("spec", type=Path)
    run_parser.add_argument("--config", type=Path, default=phase0.DEFAULT_CONFIG)
    run_parser.add_argument("--trials", type=int, default=1)
    timeout_parser = subparsers.add_parser("timeout-test", help="verify bounded host cleanup of a stalled native server")
    timeout_parser.add_argument("spec", type=Path)
    timeout_parser.add_argument("--config", type=Path, default=phase0.DEFAULT_CONFIG)
    timeout_parser.add_argument("--stall-ms", type=int, default=1500)
    args = parser.parse_args(argv)
    try:
        if args.action == "validate":
            spec = load_spec(args.spec)
            print(json.dumps({"valid": True, "workload_id": spec["workload_id"],
                              "experiment": spec["experiment"]}, sort_keys=True))
            return 0
        if args.action == "build":
            result = phase0.build(phase0.load_config(args.config))
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        spec = load_spec(args.spec)
        if args.action == "timeout-test":
            result = run_timeout_cleanup_test(spec, args.config, args.stall_ms)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["status"] == "PASS" else 4
        _integer(args.trials, 1, 100, "--trials")
        result = run_native(spec, args.config, args.trials)
        print(json.dumps(result, indent=2, sort_keys=True))
        if result["infrastructure_error"]:
            return 4
        statuses = [trial["status"] for trial in result["trials"]]
        if any(status == "FAIL" for status in statuses):
            return 1
        if any(status == "INCONCLUSIVE" for status in statuses):
            return 3
        return 0
    except (WorkloadError, phase0.Phase0Error) as error:
        print(f"workload: {error}", file=sys.stderr)
        return getattr(error, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())