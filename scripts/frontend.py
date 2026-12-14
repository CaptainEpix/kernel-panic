"""Serve the localhost-only KERNEL PANIC headless graphical frontend."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from . import game, phase0, system_plan
except ImportError:  # Running as `python scripts/frontend.py`.
    import game
    import phase0
    import system_plan


ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
CURATED_RECORDINGS_INDEX = ROOT / "config" / "recorded_demo_index.json"
MAX_BODY_BYTES = 32768
MAX_RECORDING_BYTES = 8_000_000
MAX_RECORDING_INDEX_BYTES = 65536
MAX_RECORDING_IDS = 100
MAX_V2_LAYOUT_BYTES = 8192
MAX_RETAINED_JOBS = 8
RECORDING_ID = re.compile(r"^g\d{8}T\d{6}Z-[a-f0-9]{8}$")
JOB_ID = re.compile(r"^[a-f0-9]{32}$")
PUZZLE_ID = re.compile(r"^[A-Za-z0-9_-]{1,31}$")
STATIC_FILES = {
    "/": "index.html",
    "/campaign": "campaign.html",
    "/completion": "completion.html",
    "/campaign.css": "campaign.css",
    "/campaign.js": "campaign.js",
    "/campaign-navigation.js": "campaign-navigation.js",
    "/audio.js": "audio.js",
    "/audio.css": "audio.css",
    "/app.css": "app.css",
    "/workstation.css": "workstation.css",
    "/desktop.css": "desktop.css",
    "/work-orders.js": "work-orders.js",
    "/app.js": "app.js",
    "/training.js": "training.js",
    "/training.css": "training.css",
    "/playback.js": "playback.js",
    "/execution-graph.js": "execution-graph.js",
    "/playback.css": "playback.css",
    "/construction": "construction.html",
    "/construction.css": "construction.css",
    "/construction.js": "construction.js",
}
LOCAL_AUDIO_DIRECTORY = ROOT / ".local" / "audio"
AUDIO_DIRECTORY = LOCAL_AUDIO_DIRECTORY if LOCAL_AUDIO_DIRECTORY.is_dir() else WEB_ROOT / "audio-assets"
AUDIO_ASSETS = (
    "title.wav", "workstation.wav", "ending.mp3", "workstation_click.mp3", "component_insert.mp3",
    "native_run_start.mp3", "ipc_request.mp3", "ipc_reply.mp3", "evaluation_success.mp3",
    "evaluation_failure.mp3", "certification.mp3", "component_remove.mp3", "connection_established.mp3",
    "work_order_accepted.mp3", "mutex_acquire.mp3", "mutex_release.mp3", "output_publish.mp3",
    "infrastructure_warning.mp3", "engineering_qualification.mp3", "campaign_complete.mp3",
)
MAX_AUDIO_BYTES = 16 * 1024 * 1024


def _construction_practice(assignment: dict[str, Any]) -> dict[str, Any]:
    """Use native validation and evaluation with a server-owned practice objective."""
    cases = [
        {**case, "expected_outputs": {"ledger_total": next(
            item["end"] for item in case["inputs"] if item["id"] == "range_low")}}
        for case in assignment["input_cases"]
    ]
    return {
        **assignment,
        "input_cases": cases,
        "mandatory_objectives": [
            item for item in assignment["mandatory_objectives"]
            if item["type"] != "input_calculations_before_output"
        ],
    }


class FrontendError(Exception):
    def __init__(self, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.status = status
        self.details = details


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value {value} is not permitted")


def _public_identity(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "sysname": value.get("sysname"),
        "release": value.get("release"),
        "verified_qnx_8_0": game._verified_qnx_identity(value),
        "uname_a": value.get("uname_a"),
    }


def public_result(value: Any) -> Any:
    """Hide raw local transport/configuration errors before returning API results."""
    if isinstance(value, list):
        return [public_result(item) for item in value]
    if not isinstance(value, dict):
        return value
    output = {key: public_result(item) for key, item in value.items()}
    if isinstance(value.get("event"), str) and type(value.get("value")) is int:
        # JSON numbers can lose precision in the browser above 2**53.
        output["value_text"] = str(value["value"])
    if value.get("type") == "functional_outputs" and isinstance(value.get("expected"), dict):
        output["expected_text"] = {key: str(number) for key, number in value["expected"].items()}
        if isinstance(value.get("observed"), dict):
            output["observed_text"] = {key: [str(number) for number in values]
                                       for key, values in value["observed"].items()}
    if "target_identity" in output:
        output["target_identity"] = _public_identity(output["target_identity"])
    if output.get("infrastructure_error"):
        output["infrastructure_error"] = (
            "Native target, transport, or cleanup failed; inspect local configuration and logs."
        )
    if output.get("cleanup_error"):
        output["cleanup_error"] = "Remote cleanup could not be confirmed; inspect the target before retrying."
    if isinstance(output.get("native_build"), dict):
        output["native_build"] = {"target": output["native_build"].get("target"),
                                  "built": True}
    if output.get("status") == "INFRASTRUCTURE_ERROR" or \
            output.get("overall_result") == "INFRASTRUCTURE_ERROR":
        if "error" in output:
            output["error"] = "Native infrastructure failure; inspect local run artifacts."
        if "incomplete_reasons" in output:
            output["incomplete_reasons"] = [
                "Native target, build, transport, or cleanup stage failed; inspect local run artifacts."]
    return output


def _verified_native_recording(recording_id: str, result: Any) -> bool:
    if (not isinstance(result, dict) or result.get("game_run_id") != recording_id or
            result.get("native_execution") is not True or
            result.get("execution_validity") != "VALID" or
            result.get("cleanup_verified") is not True or
            result.get("infrastructure_error") is not None):
        return False
    identity = result.get("target_identity")
    cases = result.get("evaluation_cases")
    if (not isinstance(identity, dict) or not game._verified_qnx_identity(identity) or
            not isinstance(cases, list) or not cases):
        return False
    for case in cases:
        if (not isinstance(case, dict) or case.get("cleanup_verified") is not True or
                not isinstance(case.get("trials"), list) or not case["trials"]):
            return False
        counts = case.get("counts", {})
        if (not isinstance(counts, dict) or counts.get("INCONCLUSIVE", 0) != 0 or
                counts.get("INFRASTRUCTURE_ERROR", 0) != 0):
            return False
        for trial in case["trials"]:
            if (not isinstance(trial, dict) or trial.get("native_execution") is not True or
                    trial.get("execution_validity") != "VALID" or
                    trial.get("status") not in {"PASS", "FAIL"} or
                    not isinstance(trial.get("native_output"), str) or
                    "WORKLOAD_START" not in trial["native_output"] or
                    not isinstance(trial.get("target_identity"), dict) or
                    not game._verified_qnx_identity(trial["target_identity"])):
                return False
    return True


class JobManager:
    """Keep one bounded native evaluation active, with cooperative cancellation."""

    ACTIVE_STATES = {"queued", "running", "cancelling"}

    def __init__(self, app: FrontendApp):
        self.app = app
        self.lock = threading.RLock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.current_id: str | None = None
        self.cancel_event: threading.Event | None = None
        self.worker: threading.Thread | None = None

    def start(self, puzzle_id: str, solution: dict[str, Any], mode: str,
              case_id: str | None = None, version: str = "v1",
              design_hash: str | None = None, *, practice: bool = False) -> dict[str, Any]:
        with self.lock:
            try:
                pending_runs = system_plan.pending_remote_runs()
            except system_plan.SystemPlanError as error:
                raise FrontendError(
                    "Pending-run safety state is unreadable; inspect the target and local recovery registry.", 409) from error
            if pending_runs:
                raise FrontendError(
                    f"Unverified QNX run {pending_runs[0]} blocks new native jobs; recover that exact run first.",
                    409)
            current = self.jobs.get(self.current_id) if self.current_id else None
            if current and current["state"] in self.ACTIVE_STATES:
                raise FrontendError("A native evaluation is already active.", 409)
            if current and current.get("result") and not self._cleanup_is_safe(current["result"]):
                raise FrontendError(
                    "The previous native cleanup is unverified; run scoped recovery before retrying.", 409)
            if version == "v2":
                previous = self.app.latest_v2_result(puzzle_id)
                if previous and not self._cleanup_is_safe(previous["result"]):
                    raise FrontendError(
                        "The previous v2 native cleanup is unverified; run scoped recovery before retrying.", 409)
            job_id = uuid.uuid4().hex
            cancellation = threading.Event()
            job = {
                "job_id": job_id,
                "puzzle_id": puzzle_id,
                "version": version,
                "mode": mode,
                "practice": practice,
                "case_id": case_id,
                "design_hash": design_hash,
                "state": "queued",
                "phase": "starting native execution",
                "created_at": time.time(),
                "result": None,
                "message": None,
            }
            self.jobs[job_id] = job
            while len(self.jobs) > MAX_RETAINED_JOBS:
                del self.jobs[next(iter(self.jobs))]
            self.current_id = job_id
            self.cancel_event = cancellation
            worker = threading.Thread(
                target=self._execute,
                args=(job_id, cancellation, puzzle_id, solution, mode, case_id, version),
                name=f"qnx-game-{job_id[:8]}", daemon=True)
            self.worker = worker
            worker.start()
        return self.snapshot(job_id)

    @staticmethod
    def _cleanup_is_safe(result: dict[str, Any]) -> bool:
        if result.get("cleanup_verified") is True:
            return True
        if result.get("engine_version") != 2:
            return False
        unverified_runs = [
            trial.get("run_id")
            for case in result.get("case_results", [])
            for trial in case.get("trials", [])
            if trial.get("cleanup_verified") is not True
        ]
        if not unverified_runs or any(not isinstance(run_id, str) for run_id in unverified_runs):
            return False
        try:
            return all(system_plan.recovery_verified_for_run(run_id) for run_id in unverified_runs)
        except system_plan.SystemPlanError:
            return False

    def _persist_v2_result(self, version: str, result: dict[str, Any], design_hash: str | None) -> None:
        if version != "v2":
            return
        try:
            self.app.persist_v2_result(result, design_hash)
        except (OSError, ValueError):
            traceback.print_exc(file=sys.stderr)

    def _set_phase(self, job_id: str, phase: str) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job and job["state"] in self.ACTIVE_STATES:
                job["phase"] = phase

    def _execute(self, job_id: str, cancellation: threading.Event,
                 puzzle_id: str, solution: dict[str, Any], mode: str,
                 case_id: str | None, version: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            job["state"] = "running"
            practice = job.get("practice", False)
        try:
            if version == "v2":
                assignment = system_plan.load_assignment_by_id(puzzle_id)
                if practice:
                    assignment = _construction_practice(assignment)
                stage_callback = lambda phase: self._set_phase(job_id, phase)
                if mode == "run":
                    native = system_plan.run_case(
                        assignment, solution, case_id, self.app.config_path,
                        cancel_event=cancellation, stage_callback=stage_callback)
                    case_results = [native]
                    cancelled = native.get("cancelled", False)
                    certification = None
                else:
                    native = system_plan.certify(
                        assignment, solution, self.app.config_path,
                        cancel_event=cancellation, stage_callback=stage_callback)
                    case_results = native["case_results"]
                    cancelled = native["certification"].get("cancelled", False)
                    certification = native["certification"]
                counts = {status: sum(case["counts"].get(status, 0) for case in case_results)
                          for status in sorted(system_plan.RESULT_STATUSES)}
                overall = ("INFRASTRUCTURE_ERROR" if counts["INFRASTRUCTURE_ERROR"] else
                           "INCONCLUSIVE" if cancelled or counts["INCONCLUSIVE"] else
                           "FAIL" if counts["FAIL"] else
                           "PASS" if counts["PASS"] else "INCONCLUSIVE")
                safe_result = public_result({
                    "engine_version": 2,
                    "assignment_id": puzzle_id,
                    "contract_revision": assignment.get("contract_revision", 1),
                    "mode": mode,
                    "practice": practice,
                    "overall_result": overall,
                    "cancelled": cancelled,
                    "certified": bool(certification and certification.get("certified")),
                    "native_evidence_only": True,
                    "case_results": case_results,
                    "certification": certification,
                    "cleanup_verified": bool(case_results) and all(
                        trial.get("cleanup_verified", False)
                        for case in case_results for trial in case.get("trials", [])),
                    "design_hash": self.jobs[job_id]["design_hash"],
                })
                if not practice:
                    self._persist_v2_result(version, safe_result, self.jobs[job_id]["design_hash"])
            else:
                puzzle = game.load_puzzle(puzzle_id)
                if mode == "run":
                    case_ids = [case_id] if case_id else None
                    trials = 1
                    persist_progress = False
                else:
                    case_ids = None
                    trials = puzzle["certification_trials"]
                    persist_progress = True
                result = game.run_solution(
                    puzzle, solution, config_path=self.app.config_path, trials=trials,
                    progress_path=self.app.progress_path, persist_progress=persist_progress,
                    case_ids=case_ids, cancel_event=cancellation)
                self.app.register_recording(result.get("game_run_id"))
                safe_result = public_result(result)
            with self.lock:
                job = self.jobs[job_id]
                job["result"] = safe_result
                job["message"] = self._result_message(safe_result)
                job["state"] = "cancelled" if safe_result.get("cancelled") else "complete"
                job["phase"] = "cleanup verified" if safe_result.get("cleanup_verified") else "review cleanup"
        except system_plan.SystemPlanError as error:
            safe_result = public_result({
                "engine_version": 2,
                "assignment_id": puzzle_id,
                "mode": mode,
                "overall_result": "INFRASTRUCTURE_ERROR",
                "cancelled": False,
                "certified": False,
                "native_evidence_only": False,
                "execution_validity": "NOT_STARTED",
                "case_results": [],
                "cleanup_verified": True,
                "error": str(error),
                "design_hash": self.jobs[job_id]["design_hash"],
            })
            if not practice:
                self._persist_v2_result(version, safe_result, self.jobs[job_id]["design_hash"])
            with self.lock:
                job = self.jobs[job_id]
                job["result"] = safe_result
                job["message"] = self._result_message(safe_result)
                job["state"] = "error"
                job["phase"] = "native execution not started"
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            safe_result = public_result({
                "engine_version": 2 if version == "v2" else 1,
                "assignment_id": puzzle_id,
                "mode": mode,
                "overall_result": "INFRASTRUCTURE_ERROR",
                "certified": False,
                "native_evidence_only": False,
                "execution_validity": "INCOMPLETE",
                "case_results": [],
                "cleanup_verified": False,
                "error": f"Native operation failed internally ({type(error).__name__}).",
                "design_hash": self.jobs[job_id]["design_hash"],
            })
            if not practice:
                self._persist_v2_result(version, safe_result, self.jobs[job_id]["design_hash"])
            with self.lock:
                job = self.jobs[job_id]
                job["result"] = safe_result
                job["state"] = "error"
                job["phase"] = "execution could not be started"
                job["message"] = self._result_message(safe_result)
        finally:
            with self.lock:
                if self.current_id == job_id:
                    self.cancel_event = None

    @staticmethod
    def _result_message(result: dict[str, Any]) -> str:
        if (result.get("certification") or {}).get("progress_error"):
            return "Native cases passed, but local certification progress could not be saved."
        if result.get("cancelled"):
            return "Run cancelled; target cleanup was verified." if result.get("cleanup_verified") else \
                "Run cancelled, but cleanup could not be verified."
        if result.get("overall_result") == "INFRASTRUCTURE_ERROR":
            return "Native target unavailable or cleanup failed; this is not an engineering failure."
        if result.get("overall_result") == "INCONCLUSIVE":
            return "Evidence is incomplete; this attempt does not count against the solution."
        return "Native evaluation complete."

    def cancel(self) -> dict[str, Any]:
        with self.lock:
            if not self.current_id:
                raise FrontendError("There is no active native evaluation.", 409)
            job = self.jobs[self.current_id]
            if job["state"] not in self.ACTIVE_STATES or self.cancel_event is None:
                raise FrontendError("There is no active native evaluation to cancel.", 409)
            self.cancel_event.set()
            job["state"] = "cancelling"
            job["phase"] = "stopping workload and verifying cleanup"
            job_id = self.current_id
        return self.snapshot(job_id)

    def shutdown(self) -> None:
        with self.lock:
            worker = self.worker
            if self.current_id and self.cancel_event is not None:
                self.cancel_event.set()
                current = self.jobs[self.current_id]
                if current["state"] in self.ACTIVE_STATES:
                    current["state"] = "cancelling"
                    current["phase"] = "service shutdown / verifying native cleanup"
        if worker and worker.is_alive():
            worker.join()

    def snapshot(self, job_id: str, *, include_result: bool = True) -> dict[str, Any]:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise FrontendError("Native job was not found.", 404)
            result = job.get("result")
            snapshot = {
                "job_id": job["job_id"],
                "puzzle_id": job["puzzle_id"],
                "version": job["version"],
                "mode": job["mode"],
                "practice": job.get("practice", False),
                "case_id": job["case_id"],
                "design_hash": job["design_hash"],
                "state": job["state"],
                "phase": job["phase"],
                "created_at": job["created_at"],
                "message": job["message"],
                "cleanup_verified": result.get("cleanup_verified") if result else None,
                "cleanup_recovered": bool(result and self._cleanup_is_safe(result)),
            }
            if include_result:
                snapshot["result"] = result
            return snapshot

    def current_snapshot(self, *, include_result: bool = True) -> dict[str, Any]:
        with self.lock:
            job_id = self.current_id
            job = self.snapshot(job_id, include_result=include_result) if job_id else None
        try:
            pending_runs = system_plan.pending_remote_runs()
        except system_plan.SystemPlanError:
            pending_runs = ["registry-unreadable"]
        return {"job": job, "pending_run_ids": pending_runs}


class FrontendApp:
    def __init__(self, config_path: Path | None = None,
                 progress_path: Path | None = None,
                 solutions_dir: Path | None = None,
                 recordings_dir: Path | None = None,
                 recordings_index_path: Path | None = None,
                 v2_solutions_dir: Path | None = None,
                 v2_layout_dir: Path | None = None,
                 v2_results_path: Path | None = None):
        config_value = os.environ.get("KERNEL_PANIC_CONFIG")
        progress_value = os.environ.get("KERNEL_PANIC_GAME_PROGRESS")
        solutions_value = os.environ.get("KERNEL_PANIC_GAME_SOLUTIONS")
        self.config_path = config_path or Path(os.path.expandvars(
            os.path.expanduser(config_value or str(phase0.DEFAULT_CONFIG))))
        self.progress_path = progress_path or Path(progress_value) if progress_value else \
            progress_path or game.DEFAULT_PROGRESS
        self.solutions_dir = solutions_dir or Path(solutions_value) if solutions_value else \
            solutions_dir or game.DEFAULT_SOLUTIONS
        self.recordings_dir = recordings_dir or game.ROOT / "artifacts" / "games"
        recordings_value = os.environ.get("KERNEL_PANIC_GAME_RECORDINGS")
        self.recordings_index_path = recordings_index_path or Path(recordings_value) \
            if recordings_value else recordings_index_path or game.LOCAL_GAME_DIR / "recordings.json"
        self.v2_solutions_dir = v2_solutions_dir or system_plan.LOCAL_SOLUTION_DIR
        layout_value = os.environ.get("KERNEL_PANIC_GAME_V2_LAYOUT")
        self.v2_layout_dir = v2_layout_dir or Path(layout_value) if layout_value else \
            v2_layout_dir or ROOT / ".local" / "game_v2" / "layout"
        results_value = os.environ.get("KERNEL_PANIC_GAME_V2_RESULTS")
        self.v2_results_path = v2_results_path or Path(results_value) if results_value else \
            v2_results_path or ROOT / ".local" / "game_v2" / "results" / "latest.json"
        self.v2_draft_lock = threading.Lock()
        self.jobs = JobManager(self)

    def campaign(self) -> dict[str, Any]:
        progress = game.load_progress(self.progress_path)
        assignments = []
        for state in game.campaign_state(progress):
            puzzle = game.load_puzzle(state["puzzle_id"])
            solution_path = self.solutions_dir / f"{state['puzzle_id']}.json"
            try:
                solution = game.load_solution(puzzle, solution_path)
                saved = solution_path.is_file()
            except game.GameError:
                solution = game.construct_initial_solution(puzzle)
                saved = False
            required = [item["puzzle_id"] for item in assignments]
            assignments.append({
                "puzzle_id": state["puzzle_id"],
                "campaign_order": puzzle["campaign_order"],
                "title": puzzle["title"],
                "briefing": puzzle["briefing"],
                "prerequisites": required,
                "blocked_by": [item for item in required if item not in progress["completed_assignments"]],
                "available": state["available"],
                "completed": state["puzzle_id"] in progress["completed_assignments"],
                "has_saved_solution": saved,
                "last_result": progress["last_results"].get(state["puzzle_id"]),
                "saved_changes": solution["changes"] if saved else {},
            })
        completed_v1 = set(progress["completed_assignments"])
        commissioning_ids = [item["puzzle_id"] for item in assignments]
        commissioning_complete = all(item["puzzle_id"] in completed_v1 for item in assignments)
        v2_progress = system_plan.load_progress()
        completed_v2 = set(v2_progress["completed_assignments"])
        construction_campaign = system_plan.load_assignments()
        unfinished_commissioning = [item["puzzle_id"] for item in assignments if item["puzzle_id"] not in completed_v1]
        for assignment in construction_campaign:
            assignment_id = assignment["assignment_id"]
            completed = assignment_id in completed_v2
            required = system_plan.required_prior_orders(assignment, construction_campaign)
            missing = system_plan.missing_prior_orders(assignment, construction_campaign, v2_progress)
            try:
                latest = self.latest_v2_result(assignment_id, contract_revision=assignment.get("contract_revision", 1))
                native_result = latest["result"] if latest else None
            except (FrontendError, ValueError, OSError):
                native_result = None
            assignments.append({
                "puzzle_id": assignment_id,
                "campaign_order": assignment["campaign_order"],
                "title": assignment["title"],
                "briefing": assignment["briefing"],
                "customer": assignment["customer"],
                "section": ("final_assignment" if assignment_id == system_plan.FINALE_ASSIGNMENT_ID else
                            "field_contracts" if assignment["campaign_order"] >= system_plan.FIELD_CONTRACT_START
                            else "customer_work_orders"),
                "prerequisites": commissioning_ids + required,
                "engine_version": 2,
                "available": commissioning_complete and not missing,
                "blocked_by": unfinished_commissioning + missing,
                "completed": completed,
                "requires_revalidation": system_plan.requires_revalidation(assignment, v2_progress),
                "has_saved_solution": self._v2_solution_path(assignment).is_file(),
                "last_result": ({"overall_result": native_result.get("overall_result"),
                                 "mode": native_result.get("mode"),
                                 "certified": native_result.get("certified")}
                                if native_result else None),
                "saved_changes": None,
            })
        for item in assignments:
            item.setdefault("section", "engineer_commissioning")
            item.setdefault("engine_version", 1)
        assignments.sort(key=lambda item: item["campaign_order"])
        current = sum(item["completed"] and not item.get("requires_revalidation") for item in assignments)
        finale = next((item for item in assignments if item["section"] == "final_assignment"), None)
        return {"assignments": assignments,
                "sections": ["engineer_commissioning", "customer_work_orders", "field_contracts", "final_assignment"],
                "completion": {"certified": current, "total": len(assignments),
                               "finished": bool(finale and current == len(assignments))}}

    def assignment(self, puzzle_id: str) -> dict[str, Any]:
        puzzle = game.load_puzzle(puzzle_id)
        state = next((item for item in game.campaign_state(game.load_progress(self.progress_path))
                      if item["puzzle_id"] == puzzle_id), None)
        if state is None:
            raise FrontendError("Assignment is not registered.", 404)
        solution_path = self.solutions_dir / f"{puzzle_id}.json"
        try:
            solution = game.load_solution(puzzle, solution_path)
            has_saved_solution = solution_path.is_file()
        except game.GameError:
            solution = game.construct_initial_solution(puzzle)
            has_saved_solution = False
        return {
            "puzzle": puzzle,
            "available": state["available"],
            "completed": puzzle_id in game.load_progress(self.progress_path)["completed_assignments"],
            "has_saved_solution": has_saved_solution,
            "solution": solution,
        }

    def solution(self, puzzle_id: str) -> dict[str, Any]:
        puzzle = game.load_puzzle(puzzle_id)
        path = self.solutions_dir / f"{puzzle_id}.json"
        try:
            return {"solution": game.load_solution(puzzle, path), "saved": path.is_file()}
        except game.GameError:
            return {"solution": game.construct_initial_solution(puzzle), "saved": False}

    def validate_changes(self, puzzle_id: str, changes: Any) -> dict[str, Any]:
        puzzle = game.load_puzzle(puzzle_id)
        solution = {"schema_version": 1, "puzzle_id": puzzle_id, "changes": changes}
        game.validate_solution(puzzle, solution)
        constraints = game.evaluate_engineering_constraints(puzzle, solution)
        return {"valid": all(item["passed"] for item in constraints),
                "constraints": constraints}

    def save_changes(self, puzzle_id: str, changes: Any) -> dict[str, Any]:
        puzzle = game.load_puzzle(puzzle_id)
        solution = {"schema_version": 1, "puzzle_id": puzzle_id, "changes": changes}
        game.validate_solution(puzzle, solution)
        destination = self.solutions_dir / f"{puzzle_id}.json"
        game.save_solution(puzzle, solution, destination)
        return {"solution": solution, "saved": True}

    @staticmethod
    def _v2_assignment(assignment_id: str | None = None) -> dict[str, Any]:
        return system_plan.load_assignment_by_id(assignment_id or "batch_ledger")

    def _v2_solution_path(self, assignment: dict[str, Any]) -> Path:
        return self.v2_solutions_dir / f"{assignment['assignment_id']}.json"

    def _v2_layout_path(self, assignment: dict[str, Any]) -> Path:
        return self.v2_layout_dir / f"{assignment['assignment_id']}.json"

    @staticmethod
    def _validate_v2_layout(solution: dict[str, Any], layout: Any, *,
                            saved: bool = False) -> dict[str, Any]:
        if not isinstance(layout, dict) or set(layout) != {"schema_version", "positions"}:
            raise FrontendError("Design layout must contain only schema_version and positions.")
        if layout["schema_version"] != 1 or isinstance(layout["schema_version"], bool):
            raise FrontendError("Design layout version is unsupported.")
        positions = layout["positions"]
        if not isinstance(positions, dict) or len(positions) > 14:
            raise FrontendError("Design layout exceeds the component limit.")
        known_ids = ({item["id"] for item in solution["components"]} |
                     {item["id"] for item in solution["endpoints"]} |
                     {item["id"] for item in solution["resources"]})
        for component_id, position in positions.items():
            if not isinstance(component_id, str) or not system_plan.ID_PATTERN.fullmatch(component_id):
                raise FrontendError("Design layout has an invalid component identifier.")
            if component_id not in known_ids and not saved:
                raise FrontendError("Design layout references a component that is not in this draft.")
            if not isinstance(position, dict) or set(position) != {"x", "y"}:
                raise FrontendError(f"Layout position for {component_id} is invalid.")
            for axis in ("x", "y"):
                value = position[axis]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or \
                        not 0 <= value <= 100 or not math.isfinite(value):
                    raise FrontendError(f"Layout {axis} positions must be finite values from 0 to 100.")
        return {"schema_version": 1, "positions": {
            component_id: position for component_id, position in positions.items()
            if component_id in known_ids}}

    @staticmethod
    def _v2_design_hash(solution: dict[str, Any], layout: dict[str, Any]) -> str:
        # Native evidence binds to executable semantics, not canvas coordinates.
        payload = json.dumps(solution, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False)
        return hashlib.sha256(payload.encode("ascii")).hexdigest()[:20]

    def _load_v2_draft(self, assignment: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], bool]:
        solution_path = self._v2_solution_path(assignment)
        if solution_path.is_file():
            solution = system_plan.load_json(solution_path)
            saved = True
        else:
            solution = system_plan.load_json(
                system_plan.SOLUTION_DIR / f"{assignment['initial_solution_id']}.json")
            saved = False
        system_plan.validate_draft_solution(assignment, solution)
        layout_path = self._v2_layout_path(assignment)
        if layout_path.is_file():
            if layout_path.stat().st_size > MAX_V2_LAYOUT_BYTES:
                raise FrontendError("Saved layout exceeds the safe display limit.", 500)
            try:
                layout = json.loads(layout_path.read_text(encoding="utf-8"),
                                    object_pairs_hook=game._pairs_without_duplicates)
            except (OSError, ValueError, json.JSONDecodeError) as error:
                raise FrontendError("Saved design layout is invalid; reset the layout to continue.", 500) from error
            layout = self._validate_v2_layout(solution, layout, saved=True)
        else:
            layout = {"schema_version": 1, "positions": {}}
        return solution, layout, saved

    def v2_assignment(self, assignment_id: str | None = None) -> dict[str, Any]:
        assignment = self._v2_assignment(assignment_id)
        with self.v2_draft_lock:
            solution, layout, saved = self._load_v2_draft(assignment)
        campaign_item = next(item for item in self.campaign()["assignments"]
                             if item["puzzle_id"] == assignment["assignment_id"])
        records = system_plan.load_optimization_records(assignment.get("contract_revision", 1))["assignments"].get(
            assignment["assignment_id"], {})
        public_records = {name: {key: value for key, value in record.items() if key != "solution"}
                          for name, record in records.items()}
        public_assignment = {key: value for key, value in assignment.items()
                             if key not in {"input_cases", "initial_solution_id"}}
        public_assignment["input_cases"] = [
            {"id": case["id"], "inputs": case["inputs"]}
            for case in assignment["input_cases"]]
        public_assignment["required_outputs"] = sorted({
            output_id for case in assignment["input_cases"]
            for output_id in case["expected_outputs"]})
        return {
            "assignment": public_assignment,
            "solution": solution,
            "layout": layout,
            "saved": saved,
            "completed": campaign_item["completed"],
            "requires_revalidation": campaign_item["requires_revalidation"],
            "available": campaign_item["available"],
            "optimization_records": public_records,
            "design_hash": self._v2_design_hash(solution, layout),
        }

    def validate_v2_draft(self, solution: Any, layout: Any,
                          assignment_id: str | None = None) -> dict[str, Any]:
        assignment = self._v2_assignment(assignment_id)
        system_plan.validate_draft_solution(assignment, solution)
        layout = self._validate_v2_layout(solution, layout)
        counts = {
            "workers": len(solution["components"]),
            "endpoints": len(solution["endpoints"]),
            "resources": len(solution["resources"]),
            "operations": sum(len(item["operations"]) for item in solution["components"]),
        }
        errors: list[str] = []
        try:
            system_plan.validate_solution(assignment, solution)
            for case in assignment["input_cases"]:
                system_plan.compose_plan(assignment, solution, case["id"])
        except system_plan.SystemPlanError as error:
            errors.append(str(error))
        return {
            "draft_valid": True,
            "executable": not errors,
            "diagnostics": errors,
            "counts": counts,
            "budget": assignment["budget"],
            "design_hash": self._v2_design_hash(solution, layout),
        }

    def save_v2_draft(self, solution: Any, layout: Any,
                      assignment_id: str | None = None) -> dict[str, Any]:
        assignment = self._v2_assignment(assignment_id)
        system_plan.validate_draft_solution(assignment, solution)
        layout = self._validate_v2_layout(solution, layout)
        solution_path = self._v2_solution_path(assignment)
        layout_path = self._v2_layout_path(assignment)
        with self.v2_draft_lock:
            phase0.write_json_state(solution_path, solution)
            phase0.write_json_state(layout_path, layout)
        return {"saved": True, "design_hash": self._v2_design_hash(solution, layout)}

    def reset_v2_draft(self, assignment_id: str | None = None) -> dict[str, Any]:
        assignment = self._v2_assignment(assignment_id)
        removed = False
        with self.v2_draft_lock:
            for path in (self._v2_solution_path(assignment), self._v2_layout_path(assignment)):
                try:
                    path.unlink()
                    removed = True
                except FileNotFoundError:
                    pass
        return {"reset": True, "removed_saved_design": removed,
                "progress_preserved": True}

    def persist_v2_result(self, result: dict[str, Any], design_hash: str | None) -> None:
        assignment_id = result.get("assignment_id", "batch_ledger")
        path = self._v2_result_path(assignment_id)
        phase0.write_json_state(path, {
            "schema_version": 1,
            "design_hash": design_hash,
            "result": result,
        })

    def _v2_result_path(self, assignment_id: str, contract_revision: int | None = None) -> Path:
        if not isinstance(assignment_id, str) or not PUZZLE_ID.fullmatch(assignment_id):
            raise FrontendError("Unknown v2 assignment identifier.", 400)
        if assignment_id == "batch_ledger":
            return self.v2_results_path
        revision = (self._v2_assignment(assignment_id).get("contract_revision", 1)
                    if contract_revision is None else contract_revision)
        if revision != 1:
            return self.v2_results_path.with_name(f"{assignment_id}-revision-{revision}.json")
        return self.v2_results_path.with_name(f"{assignment_id}.json")

    def latest_v2_result(self, assignment_id: str = "batch_ledger", *,
                         contract_revision: int | None = None) -> dict[str, Any] | None:
        path = self._v2_result_path(assignment_id, contract_revision)
        if not path.is_file():
            return None
        if path.stat().st_size > 2_000_000:
            raise FrontendError("Saved v2 result exceeds the bounded display limit.", 500)
        try:
            document = json.loads(path.read_text(encoding="utf-8"),
                                  object_pairs_hook=game._pairs_without_duplicates)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise FrontendError("Saved v2 result record is invalid.", 500) from error
        if not isinstance(document, dict) or set(document) != {"schema_version", "design_hash", "result"} or \
                document["schema_version"] != 1 or not isinstance(document["result"], dict):
            raise FrontendError("Saved v2 result record has an unsupported structure.", 500)
        return public_result(document)

    def target_status(self) -> dict[str, Any]:
        try:
            config = phase0.load_config(self.config_path)
            host, user, identity, known_hosts = phase0.require_target_config(config)
            details, _ = phase0.wait_for_target_identity(
                phase0.target_destination(config, host, user), identity, known_hosts,
                min(5, phase0.command_timeout(config)), 2)
            return {"state": "READY", "identity": _public_identity(details),
                    "message": "QNX 8.0 identity verified; each native job verifies identity again."}
        except phase0.Phase0Error:
            return {"state": "UNAVAILABLE", "identity": None,
                    "message": "Target is not ready. Check the private local configuration and docs/INSTALLATION.md."}

    def _recording_ids(self) -> list[str] | None:
        indices = []
        for index_path in (self.recordings_index_path, CURATED_RECORDINGS_INDEX):
            try:
                if not index_path.is_file():
                    indices.append([])
                    continue
                if index_path.stat().st_size > MAX_RECORDING_INDEX_BYTES:
                    return None
                data = json.loads(index_path.read_text(encoding="utf-8"),
                                  object_pairs_hook=game._pairs_without_duplicates)
            except (OSError, ValueError, json.JSONDecodeError):
                return None
            if (not isinstance(data, dict) or data.get("schema_version") != 1 or
                    not isinstance(data.get("recording_ids"), list) or
                    len(data["recording_ids"]) > MAX_RECORDING_IDS or
                    any(not isinstance(item, str) or not RECORDING_ID.fullmatch(item)
                        for item in data["recording_ids"]) or
                    len(data["recording_ids"]) != len(set(data["recording_ids"]))):
                return None
            indices.append(data["recording_ids"])
        return list(dict.fromkeys([*indices[1], *indices[0]]))[:MAX_RECORDING_IDS]

    def register_recording(self, recording_id: Any) -> None:
        if not isinstance(recording_id, str) or not RECORDING_ID.fullmatch(recording_id):
            return
        recording_ids = self._recording_ids()
        if recording_ids is None:
            return
        updated = [recording_id, *(item for item in recording_ids if item != recording_id)]
        try:
            phase0.write_json_state(self.recordings_index_path, {
                "schema_version": 1,
                "recording_ids": updated[:MAX_RECORDING_IDS],
            })
        except OSError:
            return

    def recordings(self) -> list[dict[str, Any]]:
        rows = []
        if not self.recordings_dir.is_dir():
            return rows
        recording_ids = self._recording_ids()
        if recording_ids is None:
            return rows
        curated_ids = set()
        try:
            curated_data = json.loads(CURATED_RECORDINGS_INDEX.read_text(encoding="utf-8"),
                                      object_pairs_hook=game._pairs_without_duplicates)
            curated_ids = set(curated_data["recording_ids"])
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            pass
        for recording_id in recording_ids[:30]:
            path = self.recordings_dir / recording_id / "result.json"
            try:
                if path.stat().st_size > MAX_RECORDING_BYTES:
                    continue
                result = json.loads(path.read_text(encoding="utf-8"),
                                    object_pairs_hook=game._pairs_without_duplicates)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(result, dict):
                continue
            verified_native = _verified_native_recording(recording_id, result)
            rows.append({
                "recording_id": recording_id,
                "puzzle_id": result.get("puzzle_id"),
                "overall_result": result.get("overall_result", "UNKNOWN"),
                "native_execution": verified_native,
                "curated_demo": recording_id in curated_ids and verified_native,
                "created_at": recording_id[1:16],
            })
        return rows

    def recording(self, recording_id: str) -> dict[str, Any]:
        if (not RECORDING_ID.fullmatch(recording_id) or
                recording_id not in (self._recording_ids() or [])):
            raise FrontendError("Recording was not found.", 404)
        path = self.recordings_dir / recording_id / "result.json"
        try:
            if path.stat().st_size > MAX_RECORDING_BYTES:
                raise FrontendError("Recording exceeds the safe display limit.", 413)
            value = json.loads(path.read_text(encoding="utf-8"),
                              object_pairs_hook=game._pairs_without_duplicates)
        except FileNotFoundError as error:
            raise FrontendError("Recording was not found.", 404) from error
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise FrontendError("Recording is invalid or unreadable.", 400) from error
        if not isinstance(value, dict):
            raise FrontendError("Recording is invalid.", 400)
        verified_native = _verified_native_recording(recording_id, value)
        if not verified_native:
            value = dict(value)
            value["native_execution"] = False
            value["target_identity"] = None
            value["overall_result"] = "INCONCLUSIVE"
            value["diagnostics"] = [
                "This recording lacks complete verified QNX evidence; it is read-only and cannot establish a native result."]
        return {"recording_id": recording_id, "recording": True,
                "campaign_credit": False,
                "provenance": "VERIFIED_NATIVE_QNX" if verified_native else "UNVERIFIED_RECORDING",
                "result": public_result(value)}

    def handle_get(self, path: str) -> tuple[int, str, bytes]:
        if path == "/api/audio":
            return self._json(200, {"assets": [asset for asset in AUDIO_ASSETS
                                               if (AUDIO_DIRECTORY / asset).is_file()]})
        if path.startswith("/audio/"):
            name = path.removeprefix("/audio/")
            if name not in AUDIO_ASSETS:
                raise FrontendError("Audio asset is unavailable.", 404)
            try:
                with (AUDIO_DIRECTORY / name).open("rb") as asset:
                    data = asset.read(MAX_AUDIO_BYTES + 1)
            except OSError:
                raise FrontendError("Audio asset is unavailable.", 404) from None
            if not 0 < len(data) <= MAX_AUDIO_BYTES:
                raise FrontendError("Audio asset is unavailable.", 404)
            return 200, "audio/wav" if name.endswith(".wav") else "audio/mpeg", data
        if path in STATIC_FILES:
            if path == "/completion" and not self.campaign()["completion"]["finished"]:
                return 403, "text/html; charset=utf-8", (
                    b'<!doctype html><title>Campaign incomplete</title><p>Certify every current Work Order '
                    b'to view the ending.</p><a href="/campaign">Return to campaign</a>')
            filename = STATIC_FILES[path]
            asset = WEB_ROOT / filename
            try:
                data = asset.read_bytes()
            except OSError as error:
                raise FrontendError("Frontend asset is unavailable.", 500) from error
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            return 200, content_type, data
        if path == "/api/health":
            return self._json(200, {"status": "ok", "service": "KERNEL PANIC local workstation"})
        if path == "/api/campaign":
            return self._json(200, self.campaign())
        if path == "/api/target":
            return self._json(200, self.target_status())
        if path == "/api/recordings":
            return self._json(200, {"recordings": self.recordings()})
        if path == "/api/v2/assignment":
            return self._json(200, self.v2_assignment())
        match = re.fullmatch(r"/api/v2/assignments/([A-Za-z0-9_-]{1,31})", path)
        if match:
            return self._json(200, self.v2_assignment(match.group(1)))
        if path == "/api/v2/progress":
            assignment = self._v2_assignment()
            progress = system_plan.load_progress()
            return self._json(200, {
                "assignment_id": assignment["assignment_id"],
                "completed": assignment["assignment_id"] in progress["completed_assignments"],
                "requires_revalidation": system_plan.requires_revalidation(assignment, progress),
            })
        if path == "/api/v2/results/latest":
            return self._json(200, {"latest": self.latest_v2_result()})
        match = re.fullmatch(r"/api/v2/results/([A-Za-z0-9_-]{1,31})", path)
        if match:
            return self._json(200, {"latest": self.latest_v2_result(match.group(1))})
        match = re.fullmatch(r"/api/v2/records/([A-Za-z0-9_-]{1,31})/([a-z_]+)", path)
        if match:
            assignment_id, metric = match.groups()
            assignment = self._v2_assignment(assignment_id)
            records = system_plan.load_optimization_records(assignment.get("contract_revision", 1))["assignments"].get(
                assignment_id, {})
            record = records.get(metric)
            if not isinstance(record, dict) or not isinstance(record.get("solution"), dict):
                raise FrontendError("No native-certified personal design exists for that metric.", 404)
            try:
                solution = system_plan.validate_solution(assignment, record["solution"])
            except system_plan.SystemPlanError as error:
                raise FrontendError("Saved personal-record design no longer validates.", 409) from error
            return self._json(200, {"assignment_id": assignment_id, "metric": metric,
                                    "value": record.get("value"), "solution": solution})
        if path == "/api/jobs/current":
            return self._json(200, self.jobs.current_snapshot())
        if path == "/api/jobs/status":
            return self._json(200, self.jobs.current_snapshot(include_result=False))
        match = re.fullmatch(r"/api/assignments/([A-Za-z0-9_-]{1,31})", path)
        if match:
            return self._json(200, self.assignment(match.group(1)))
        match = re.fullmatch(r"/api/solutions/([A-Za-z0-9_-]{1,31})", path)
        if match:
            return self._json(200, self.solution(match.group(1)))
        match = re.fullmatch(r"/api/recordings/([A-Za-z0-9T_-]{1,40})", path)
        if match:
            return self._json(200, self.recording(match.group(1)))
        match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})", path)
        if match:
            return self._json(200, self.jobs.snapshot(match.group(1)))
        raise FrontendError("Route was not found.", 404)

    def handle_post(self, path: str, body: Any) -> tuple[int, str, bytes]:
        if path == "/api/v2/validate":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            if set(body) not in ({"solution", "layout"}, {"solution", "layout", "assignment_id"}):
                raise FrontendError("v2 validation request has missing or unknown fields.")
            return self._json(200, self.validate_v2_draft(
                body["solution"], body["layout"], body.get("assignment_id") or
                (body["solution"].get("assignment_id") if isinstance(body["solution"], dict) else None)))
        if path == "/api/v2/save":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            if set(body) not in ({"solution", "layout"}, {"solution", "layout", "assignment_id"}):
                raise FrontendError("v2 save request has missing or unknown fields.")
            return self._json(200, self.save_v2_draft(
                body["solution"], body["layout"], body.get("assignment_id") or
                (body["solution"].get("assignment_id") if isinstance(body["solution"], dict) else None)))
        if path == "/api/v2/reset":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            if set(body) not in (set(), {"assignment_id"}):
                raise FrontendError("v2 reset request has unknown fields.")
            return self._json(200, self.reset_v2_draft(body.get("assignment_id")))
        if path == "/api/v2/run":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            required = {"solution", "layout", "case_id"}
            if not required <= body.keys() or body.keys() - required - {"assignment_id", "practice"}:
                raise FrontendError("v2 run request has missing or unknown fields.")
            return self._start_v2_job(body, "run")
        if path == "/api/v2/certify":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            if set(body) not in ({"solution", "layout"}, {"solution", "layout", "assignment_id"}):
                raise FrontendError("v2 certification request has missing or unknown fields.")
            return self._start_v2_job(body, "certify")
        if path == "/api/solutions/validate":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            game._exact_keys(body, {"puzzle_id", "changes"}, "validation request")
            return self._json(200, self.validate_changes(body["puzzle_id"], body["changes"]))
        if path == "/api/solutions/save":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            game._exact_keys(body, {"puzzle_id", "changes"}, "save request")
            return self._json(200, self.save_changes(body["puzzle_id"], body["changes"]))
        if path == "/api/solutions/reset":
            if not isinstance(body, dict):
                raise FrontendError("Expected a JSON object.")
            game._exact_keys(body, {"puzzle_id"}, "reset request")
            with self.jobs.lock:
                job = self.jobs.jobs.get(self.jobs.current_id or "")
                if job and job["state"] in JobManager.ACTIVE_STATES:
                    raise FrontendError("Wait for the active native evaluation before resetting progress.", 409)
                result = game.reset_assignment(body["puzzle_id"], self.progress_path,
                                               self.solutions_dir)
            return self._json(200, result)
        if path == "/api/run":
            game._exact_keys(body, {"puzzle_id", "changes", "case_id"}, "run request")
            return self._start_job(body, "run")
        if path == "/api/certify":
            game._exact_keys(body, {"puzzle_id", "changes"}, "certification request")
            return self._start_job(body, "certify")
        if path == "/api/cancel":
            game._exact_keys(body, set(), "cancel request")
            return self._json(202, self.jobs.cancel())
        raise FrontendError("Route was not found.", 404)

    def _start_job(self, body: dict[str, Any], mode: str) -> tuple[int, str, bytes]:
        puzzle_id = body.get("puzzle_id")
        if not isinstance(puzzle_id, str) or not PUZZLE_ID.fullmatch(puzzle_id):
            raise FrontendError("Unknown assignment identifier.", 400)
        puzzle = game.load_puzzle(puzzle_id)
        if mode == "run":
            case_id = body.get("case_id")
            if not isinstance(case_id, str) or case_id not in {
                    case["case_id"] for case in puzzle["evaluation_cases"]}:
                raise FrontendError("Run requires one valid evaluation case.", 400)
        else:
            case_id = None
        state = next((item for item in game.campaign_state(game.load_progress(self.progress_path))
                      if item["puzzle_id"] == puzzle_id), None)
        if state is None or not state["available"]:
            raise FrontendError("This assignment is locked until the previous assignment is certified.", 403)
        changes = body.get("changes")
        solution = {"schema_version": 1, "puzzle_id": puzzle_id, "changes": changes}
        game.validate_solution(puzzle, solution)
        constraints = game.evaluate_engineering_constraints(puzzle, solution)
        if any(not item["passed"] for item in constraints):
            raise FrontendError("Engineering constraints must pass before native execution.",
                                422, constraints)
        self.save_changes(puzzle_id, changes)
        return self._json(202, self.jobs.start(puzzle_id, solution, mode, case_id))

    def _start_v2_job(self, body: dict[str, Any], mode: str) -> tuple[int, str, bytes]:
        solution = body.get("solution")
        layout = body.get("layout")
        assignment_id = body.get("assignment_id")
        if assignment_id is None and isinstance(solution, dict):
            assignment_id = solution.get("assignment_id")
        if assignment_id is None:
            assignment_id = "batch_ledger"
        if not isinstance(assignment_id, str) or not PUZZLE_ID.fullmatch(assignment_id):
            raise FrontendError("Unknown v2 assignment identifier.", 400)
        practice = body.get("practice", False)
        if type(practice) is not bool or (practice and (mode != "run" or assignment_id != "batch_ledger")):
            raise FrontendError("Practice is available only for a provisional Batch Ledger run.", 400)
        assignment = self._v2_assignment(assignment_id)
        if practice:
            assignment = _construction_practice(assignment)
        if not isinstance(solution, dict) or solution.get("assignment_id") != assignment_id:
            raise FrontendError("Player design does not belong to the selected work order.", 400)
        system_plan.validate_draft_solution(assignment, solution)
        self._validate_v2_layout(solution, layout)
        try:
            system_plan.validate_solution(assignment, solution)
            if mode == "run":
                case_id = body.get("case_id")
                if not isinstance(case_id, str) or case_id not in {
                        case["id"] for case in assignment["input_cases"]}:
                    raise FrontendError("Run requires one trusted input case.", 400)
                system_plan.compose_plan(assignment, solution, case_id)
            else:
                case_id = None
                for case in assignment["input_cases"]:
                    system_plan.compose_plan(assignment, solution, case["id"])
        except system_plan.SystemPlanError as error:
            raise FrontendError(f"Design is not executable: {error}", 422,
                                [{"passed": False, "description": str(error)}]) from error
        campaign_item = next(item for item in self.campaign()["assignments"]
                             if item["puzzle_id"] == assignment_id)
        if not campaign_item["available"]:
            raise FrontendError("This work order is locked until its required assignments are certified.", 403)
        design_hash = self._v2_design_hash(solution, layout)
        return self._json(202, self.jobs.start(
            assignment_id, solution, mode, case_id,
            version="v2", design_hash=design_hash, practice=practice))

    @staticmethod
    def _json(status: int, value: Any) -> tuple[int, str, bytes]:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
        return status, "application/json; charset=utf-8", data


def create_server(app: FrontendApp | None = None,
                  port: int = 8765) -> ThreadingHTTPServer:
    application = app or FrontendApp()

    class RequestHandler(BaseHTTPRequestHandler):
        server_version = "KernelPanicLocal/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, _format: str, *args: Any) -> None:
            return

        def handle(self) -> None:
            try:
                super().handle()
            except (ConnectionError, TimeoutError):
                return

        def _check_origin(self) -> None:
            allowed = {f"127.0.0.1:{self.server.server_port}",
                       f"localhost:{self.server.server_port}"}
            if self.headers.get("Host") not in allowed:
                raise FrontendError("Only localhost requests are accepted.", 403)
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlsplit(origin)
                if parsed.scheme != "http" or parsed.netloc not in allowed:
                    raise FrontendError("Cross-origin requests are not accepted.", 403)

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self'; img-src 'self' data:; object-src 'none'; "
                             "base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _error(self, error: Exception) -> None:
            if isinstance(error, FrontendError):
                status, message, details = error.status, str(error), error.details
            elif isinstance(error, game.GameError):
                status, message, details = 400, str(error), None
            elif isinstance(error, system_plan.SystemPlanError):
                status, message, details = 400, str(error), None
            else:
                status, message, details = 500, "The local service could not complete the request.", None
            payload = {"error": message}
            if details is not None:
                payload["details"] = details
            try:
                self._send(status, "application/json; charset=utf-8",
                           FrontendApp._json(status, payload)[2])
            except (ConnectionError, TimeoutError):
                pass

        def do_GET(self) -> None:
            try:
                self._check_origin()
                status, content_type, body = application.handle_get(urlsplit(self.path).path)
                self._send(status, content_type, body)
            except Exception as error:
                self._error(error)

        def do_POST(self) -> None:
            try:
                self._check_origin()
                if self.headers.get("Transfer-Encoding"):
                    raise FrontendError("Transfer-encoded request bodies are not accepted.", 400)
                if self.headers.get_content_type() != "application/json":
                    raise FrontendError("Content-Type must be application/json.", 415)
                length_text = self.headers.get("Content-Length", "")
                if not length_text.isdecimal():
                    raise FrontendError("Content-Length is required.", 411)
                length = int(length_text)
                if length > MAX_BODY_BYTES:
                    raise FrontendError("Request body exceeds the safe size limit.", 413)
                body = json.loads(self.rfile.read(length).decode("utf-8"),
                                  object_pairs_hook=game._pairs_without_duplicates,
                                  parse_constant=_reject_json_constant)
                status, content_type, output = application.handle_post(urlsplit(self.path).path, body)
                self._send(status, content_type, output)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                self._error(FrontendError(f"Invalid JSON request: {error}", 400))
            except Exception as error:
                self._error(error)

    server = ThreadingHTTPServer(("127.0.0.1", port), RequestHandler)
    server.daemon_threads = True
    server.app = application
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open-browser", action="store_true", help="open the workstation in the default browser")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    server = create_server(port=args.port)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"KERNEL PANIC workstation: {url}", flush=True)
    print("Bound to localhost only. Press Ctrl+C to stop; native jobs keep QNX running.")
    try:
        if args.open_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.app.jobs.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
