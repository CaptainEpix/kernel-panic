import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from scripts import game, phase0, system_plan
from scripts.frontend import (
    CURATED_RECORDINGS_INDEX,
    FrontendApp,
    FrontendError,
    create_server,
    public_result,
)


ROOT = Path(__file__).resolve().parents[1]


class FrontendHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        registry = mock.patch.object(system_plan, "PENDING_RUNS_PATH", root / "pending-runs.json")
        registry.start()
        self.addCleanup(registry.stop)
        v2_progress = mock.patch.object(system_plan, "PROGRESS_PATH", root / "v2-progress.json")
        v2_progress.start()
        self.addCleanup(v2_progress.stop)
        self.progress = root / "progress.json"
        self.solutions = root / "solutions"
        self.recordings = root / "recordings"
        self.v2_solutions = root / "game-v2-solutions"
        self.v2_layouts = root / "game-v2-layouts"
        self.app = FrontendApp(config_path=root / "private-phase0.json",
                               progress_path=self.progress,
                               solutions_dir=self.solutions,
                               recordings_dir=self.recordings,
                               recordings_index_path=root / "recordings-index.json",
                               v2_solutions_dir=self.v2_solutions,
                               v2_layout_dir=self.v2_layouts,
                               v2_results_path=root / "v2-results" / "latest.json")
        self.server = create_server(self.app, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def send(self, path, method="GET", body=None, headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers=headers or ({"Content-Type": "application/json"} if data is not None else {}))
        for attempt in range(2):
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    payload = response.read()
                    content_type = response.headers.get("Content-Type")
                    return (response.status,
                            json.loads(payload) if "json" in content_type else payload,
                            response.headers)
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read()), error.headers
            except urllib.error.URLError:
                if attempt or not self.thread.is_alive():
                    raise
                time.sleep(0.05)

    def test_server_is_loopback_and_campaign_contract_has_only_player_data(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, payload, headers = self.send("/api/campaign")
        self.assertEqual(status, 200)
        assignments = payload["assignments"]
        self.assertEqual([item["campaign_order"] for item in assignments], list(range(1, 15)))
        self.assertEqual([item["puzzle_id"] for item in assignments if item["available"]],
                         ["assignment_01_first_shift"])
        self.assertEqual([item["section"] for item in assignments[6:]],
                         ["field_contracts"] * 7 + ["final_assignment"])
        self.assertEqual(assignments[-1]["prerequisites"], [item["puzzle_id"] for item in assignments[:-1]])
        self.assertEqual(payload["completion"], {"certified": 0, "total": 14, "finished": False})
        self.assertEqual(self.send("/campaign")[0], 200)
        self.assertNotIn("identity_file", json.dumps(payload))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy"))

    def test_optional_audio_assets_are_served_only_from_the_private_allowlist(self):
        audio = Path(self.temporary.name) / "audio"
        with mock.patch("scripts.frontend.AUDIO_DIRECTORY", audio):
            self.assertEqual(self.send("/api/audio")[1], {"assets": []})
            self.assertEqual(self.send("/audio/title.wav")[0], 404)
            audio.mkdir()
            (audio / "title.wav").write_bytes(b"RIFF test asset")
            (audio / "private.json").write_text("{}", encoding="utf-8")
            self.assertEqual(self.send("/api/audio")[1], {"assets": ["title.wav"]})
            status, data, headers = self.send("/audio/title.wav")
            self.assertEqual((status, data, headers["Content-Type"]), (200, b"RIFF test asset", "audio/wav"))
            self.assertEqual(self.send("/audio/private.json")[0], 404)
            self.assertEqual(self.send("/audio/../private.json")[0], 404)

    def test_curated_native_recordings_are_read_only_and_never_grant_credit(self):
        recording_id = self.app._recording_ids()[0]
        recording_dir = self.recordings / recording_id
        recording_dir.mkdir(parents=True)
        (recording_dir / "result.json").write_text(json.dumps({
            "game_run_id": recording_id,
            "puzzle_id": "assignment_01_first_shift",
            "overall_result": "PASS",
            "native_execution": True,
        }), encoding="utf-8")

        status, payload, _ = self.send("/api/recordings")
        self.assertEqual(status, 200)
        self.assertFalse(next(item for item in payload["recordings"]
                              if item["recording_id"] == recording_id)["curated_demo"])
        status, payload, _ = self.send(f"/api/recordings/{recording_id}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["provenance"], "UNVERIFIED_RECORDING")
        self.assertFalse(payload["result"]["native_execution"])
        self.assertEqual(payload["result"]["overall_result"], "INCONCLUSIVE")
        self.assertFalse(payload["campaign_credit"])

        identity = {"sysname": "QNX", "release": "8.0.0", "verified_qnx_8_0": True}
        (recording_dir / "result.json").write_text(json.dumps({
            "game_run_id": recording_id,
            "puzzle_id": "assignment_01_first_shift",
            "overall_result": "PASS",
            "native_execution": True,
            "execution_validity": "VALID",
            "cleanup_verified": True,
            "infrastructure_error": None,
            "target_identity": identity,
            "evaluation_cases": [{
                "case_id": "steady_shift", "cleanup_verified": True,
                "counts": {"INCONCLUSIVE": 0, "INFRASTRUCTURE_ERROR": 0},
                "trials": [{"native_execution": True, "execution_validity": "VALID",
                            "status": "PASS", "native_output": "WORKLOAD_START",
                            "target_identity": identity}],
            }],
        }), encoding="utf-8")
        status, payload, _ = self.send("/api/recordings")
        self.assertEqual(status, 200)
        self.assertTrue(next(item for item in payload["recordings"]
                             if item["recording_id"] == recording_id)["curated_demo"])
        status, payload, _ = self.send(f"/api/recordings/{recording_id}")
        self.assertEqual(status, 200)
        self.assertTrue(payload["recording"])
        self.assertFalse(payload["campaign_credit"])
        self.assertEqual(payload["provenance"], "VERIFIED_NATIVE_QNX")

    def test_present_curated_bundle_records_are_complete_native_evidence(self):
        app = FrontendApp(config_path=self.app.config_path,
                          recordings_dir=ROOT / "artifacts" / "games",
                          recordings_index_path=self.app.recordings_index_path)
        curated_ids = json.loads(CURATED_RECORDINGS_INDEX.read_text(encoding="utf-8"))["recording_ids"]
        if not all((app.recordings_dir / recording_id / "result.json").is_file()
                   for recording_id in curated_ids):
            self.skipTest("curated result files are supplied by the release ZIP, not the source checkout")
        curated = [row for row in app.recordings() if row["curated_demo"]]
        self.assertEqual(len(curated), len(curated_ids))
        self.assertTrue(all(row["native_execution"] for row in curated))

    def test_customer_orders_unlock_sequentially_only_after_prior_certifications(self):
        v1_ids = [item["puzzle_id"] for item in game.list_puzzles()]
        states = [{"puzzle_id": puzzle_id, "title": puzzle_id, "campaign_order": index + 1,
                   "available": index == 0, "completed": False, "last_result": None}
                  for index, puzzle_id in enumerate(v1_ids)]
        v1_progress = {"schema_version": 1, "completed_assignments": v1_ids,
                       "last_results": {}, "completion_evidence": {}}
        qualification = ["batch_ledger", "shared_actuator", "telemetry_router"]
        expected = [
            ([], [True, False, False]),
            (["batch_ledger"], [True, True, False]),
            (["batch_ledger", "shared_actuator"], [True, True, True]),
            (qualification, [True, True, True, True]),
            (qualification + ["signal_marshalling"], [True, True, True, True, True, True]),
            (qualification + ["signal_marshalling", "cold_start"], [True, True, True, True, True, True, True]),
        ]
        for completed_v2, expected_customer_availability in expected:
            v2_progress = {"schema_version": 1, "completed_assignments": completed_v2,
                           "last_certification": None}
            with self.subTest(completed_v2=completed_v2), \
                    mock.patch.object(game, "load_progress", return_value=v1_progress), \
                    mock.patch.object(game, "campaign_state", return_value=states), \
                    mock.patch.object(system_plan, "load_progress", return_value=v2_progress):
                result = self.app.campaign()
            customer_orders = [item for item in result["assignments"]
                               if item["engine_version"] == 2]
            self.assertEqual([item["available"] for item in customer_orders],
                             expected_customer_availability + [False] * (11 - len(expected_customer_availability)))

    def test_field_branches_have_independent_unlocks_and_a_shared_final_order(self):
        v1_ids = [item["puzzle_id"] for item in game.list_puzzles()]
        v1_progress = {"schema_version": 1, "completed_assignments": v1_ids,
                       "last_results": {}, "completion_evidence": {}}
        campaign = system_plan.load_assignments()
        self.assertEqual(system_plan.required_prior_orders(campaign[-1], campaign)[-2:],
                         ["relay_station", "inspection_latch"])
        states = [{"puzzle_id": puzzle_id, "available": True} for puzzle_id in v1_ids]
        finished = ["batch_ledger", "shared_actuator", "telemetry_router", "signal_marshalling",
                    "meter_exchange", "twin_dispatch", "relay_station"]
        with mock.patch.object(game, "load_progress", return_value=v1_progress), \
                mock.patch.object(game, "campaign_state", return_value=states), \
                mock.patch.object(system_plan, "load_progress", return_value={"completed_assignments": finished}):
            orders = self.app.campaign()["assignments"]
            self.assertTrue(next(item for item in orders if item["puzzle_id"] == "cold_start")["available"])
            self.assertEqual(orders[-1]["blocked_by"],
                             ["meter_exchange", "cold_start", "silo_snapshot", "twin_dispatch", "inspection_latch"])
            self.assertFalse(orders[-1]["available"])
            with self.assertRaises(system_plan.SystemPlanError):
                system_plan.assert_work_order_unlocked(campaign[-1])

    def test_finale_enforces_every_current_contract_in_both_native_entry_points(self):
        v1_ids = [item["puzzle_id"] for item in game.list_puzzles()]
        v1_progress = {"completed_assignments": v1_ids, "last_results": {}}
        states = [{"puzzle_id": puzzle_id, "available": True} for puzzle_id in v1_ids]
        campaign = system_plan.load_assignments()
        finale = campaign[-1]
        completed = [item["assignment_id"] for item in campaign[:-1]]
        history = {item["assignment_id"]: {str(item.get("contract_revision", 1)): {
            "assignment_id": item["assignment_id"], "contract_revision": item.get("contract_revision", 1),
            "certified": True}} for item in campaign}
        progress = {"completed_assignments": completed, "certifications_by_contract": history}
        starter = system_plan.load_json(system_plan.SOLUTION_DIR / f"{finale['initial_solution_id']}.json")
        body = {"solution": starter, "layout": {"schema_version": 1, "positions": {}},
                "assignment_id": finale["assignment_id"]}
        with mock.patch.object(game, "load_progress", return_value=v1_progress), \
                mock.patch.object(game, "campaign_state", return_value=states), \
                mock.patch.object(system_plan, "load_progress", return_value=progress):
            for missing in (None, "signal_marshalling", "meter_exchange"):
                with self.subTest(missing=missing):
                    progress["completed_assignments"] = [item for item in completed if item != missing]
                    summary = self.app.campaign()
                    self.assertFalse(summary["completion"]["finished"])
                    self.assertEqual(summary["assignments"][-1]["available"], missing is None)
                    if missing is None:
                        system_plan.assert_work_order_unlocked(finale)
                    else:
                        with self.assertRaises(system_plan.SystemPlanError):
                            system_plan.assert_work_order_unlocked(finale)
                        self.assertEqual(self.send("/api/v2/certify", "POST", body)[0], 403)
            progress["completed_assignments"] = completed + [finale["assignment_id"]]
            self.assertEqual(self.app.handle_get("/completion")[0], 200)
            del history["meter_exchange"]["2"]
            summary = self.app.campaign()
            self.assertFalse(summary["completion"]["finished"])
            self.assertEqual(summary["assignments"][-1]["blocked_by"], ["meter_exchange"])
            earlier = next(item for item in summary["assignments"] if item["puzzle_id"] == "meter_exchange")
            self.assertTrue(earlier["available"] and earlier["completed"] and earlier["requires_revalidation"])
            self.assertEqual(self.app.handle_get("/completion")[0], 403)
            self.assertEqual(self.send("/api/v2/certify", "POST", body)[0], 403)
            with self.assertRaises(system_plan.SystemPlanError):
                system_plan.assert_work_order_unlocked(finale)

    def test_field_contract_page_exposes_the_brief_and_inputs_without_answer_values(self):
        status, data, _ = self.send("/api/v2/assignments/signal_marshalling")
        self.assertEqual(status, 200)
        self.assertFalse(data["available"])
        assignment = data["assignment"]
        self.assertIn("release stamp", assignment["objective_summary"])
        self.assertIn("release_stamp", assignment["required_outputs"])
        self.assertTrue(all(set(case) == {"id", "inputs"} for case in assignment["input_cases"]))
        self.assertNotIn("initial_solution_id", assignment)
        self.assertEqual(self.send("/desktop.css")[0], 200)

    def test_cross_origin_and_non_local_host_are_rejected(self):
        port = self.server.server_port
        status, _, _ = self.send("/api/health", headers={"Host": f"example.test:{port}"})
        self.assertEqual(status, 403)
        status, _, _ = self.send("/api/health", headers={
            "Origin": f"http://example.test:{port}"})
        self.assertEqual(status, 403)

    def test_unknown_request_fields_and_locked_assignments_cannot_start_jobs(self):
        status, payload, _ = self.send("/api/run", "POST", {
            "puzzle_id": "assignment_01_first_shift", "case_id": "steady_shift",
            "changes": {}, "command": "not accepted"})
        self.assertEqual(status, 400)
        self.assertIn("unknown", payload["error"])

        status, payload, _ = self.send("/api/certify", "POST", {
            "puzzle_id": "assignment_02_critical_section", "changes": {}})
        self.assertEqual(status, 403)
        self.assertIn("locked", payload["error"])

    def test_invalid_priorities_and_engineering_constraints_are_rejected(self):
        status, _, _ = self.send("/api/run", "POST", {
            "puzzle_id": "assignment_01_first_shift", "case_id": "steady_shift",
            "changes": {"safety_priority": 100}})
        self.assertEqual(status, 400)

        status, payload, _ = self.send("/api/certify", "POST", {
            "puzzle_id": "assignment_01_first_shift",
            "changes": {"strategy": "work_budget", "safety_priority": 30}})
        self.assertEqual(status, 400)
        self.assertIn("unknown", payload["error"])

    def test_save_load_and_reset_use_only_the_local_solution_store(self):
        changes = {"safety_priority": 50, "production_priority": 30, "quality_priority": 20}
        status, payload, _ = self.send("/api/solutions/save", "POST", {
            "puzzle_id": "assignment_01_first_shift", "changes": changes})
        self.assertEqual(status, 200)
        self.assertEqual(payload["solution"]["changes"], changes)

        status, payload, _ = self.send("/api/solutions/assignment_01_first_shift")
        self.assertEqual(status, 200)
        self.assertTrue(payload["saved"])
        self.assertEqual(payload["solution"]["changes"], changes)

        status, payload, _ = self.send("/api/solutions/reset", "POST", {
            "puzzle_id": "assignment_01_first_shift"})
        self.assertEqual(status, 200)
        self.assertFalse((self.solutions / "assignment_01_first_shift.json").exists())
        self.assertEqual(payload["reset_assignment"], "assignment_01_first_shift")

    def test_unavailable_target_does_not_expose_local_configuration_paths(self):
        with mock.patch.object(phase0, "require_target_config",
                               side_effect=phase0.Phase0Error("secret C:\\private\\id_key")):
            payload = self.app.target_status()
        self.assertEqual(payload["state"], "UNAVAILABLE")
        self.assertIn("docs/INSTALLATION.md", payload["message"])
        self.assertNotIn("id_key", json.dumps(payload))

    def test_recording_is_labeled_and_never_changes_campaign_progress(self):
        recording_id = "g20261210T040710Z-d35cd5d3"
        destination = self.recordings / recording_id
        destination.mkdir(parents=True)
        (destination / "result.json").write_text(json.dumps({
            "puzzle_id": "assignment_01_first_shift",
            "overall_result": "PASS", "native_execution": True,
            "evaluation_cases": [],
        }), encoding="utf-8")
        (self.app.recordings_index_path).write_text(json.dumps({
            "schema_version": 1, "recording_ids": [recording_id],
        }), encoding="utf-8")
        status, payload, _ = self.send(f"/api/recordings/{recording_id}")
        self.assertEqual(status, 200)
        self.assertTrue(payload["recording"])
        self.assertFalse(payload["campaign_credit"])
        self.assertFalse(self.progress.exists())
        self.assertEqual(game.load_progress(self.progress)["completed_assignments"], [])

        unregistered_id = "g20261210T041734Z-90e4e932"
        unregistered = self.recordings / unregistered_id
        unregistered.mkdir()
        (unregistered / "result.json").write_text(json.dumps({
            "puzzle_id": "assignment_01_first_shift", "overall_result": "PASS",
        }), encoding="utf-8")
        status, _, _ = self.send(f"/api/recordings/{unregistered_id}")
        self.assertEqual(status, 404)

    def test_job_manager_serializes_runs_and_passes_cancel_token(self):
        started = threading.Event()
        puzzle = game.load_puzzle("assignment_01_first_shift")
        solution = game.construct_initial_solution(puzzle)

        def wait_for_cancel(_puzzle, _solution, **kwargs):
            started.set()
            kwargs["cancel_event"].wait(timeout=2)
            return {"overall_result": "INCONCLUSIVE", "cleanup_verified": True,
                    "cancelled": kwargs["cancel_event"].is_set(), "target_identity": None}

        with mock.patch.object(game, "run_solution", side_effect=wait_for_cancel) as run:
            job = self.app.jobs.start(puzzle["puzzle_id"], solution, "run", "steady_shift")
            self.assertTrue(started.wait(timeout=1))
            with self.assertRaises(FrontendError) as active_error:
                self.app.jobs.start(puzzle["puzzle_id"], solution, "run", "steady_shift")
            self.assertEqual(active_error.exception.status, 409)
            self.app.jobs.cancel()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                snapshot = self.app.jobs.snapshot(job["job_id"])
                if snapshot["state"] == "cancelled":
                    break
                time.sleep(.01)

        self.assertEqual(snapshot["state"], "cancelled")
        self.assertTrue(snapshot["result"]["cleanup_verified"])
        run.assert_called_once()

    def test_v2_workstation_assets_and_assignment_do_not_disclose_expected_answers(self):
        status, page, _ = self.send("/construction")
        self.assertEqual(status, 200)
        self.assertIn(b"System canvas", page)
        self.assertIn(b"Run case", page)
        self.assertIn(b'href="/workstation.css"', page)
        self.assertIn(b'src="/work-orders.js"', page)
        status, script, _ = self.send("/construction.js")
        self.assertEqual(status, 200)
        self.assertIn(b"/api/v2/${mode}", script)
        self.assertIn(b"const cleanupBlocked = !busy && (", script)
        self.assertIn(b"function duplicateOperation(worker, index)", script)
        self.assertIn(b"event.ctrlKey", script)
        self.assertIn(b"CUSTOMER CONTRACT ACCEPTED", script)
        self.assertIn(b"Certified \xc2\xb7 Customer accepted the design", script)
        status, page_css, _ = self.send("/construction.css")
        self.assertEqual(status, 200)
        self.assertIn(b"timeline-axis", page_css)
        self.assertIn(b"operation-summary", page_css)

        status, page, _ = self.send("/")
        self.assertEqual(status, 200)
        self.assertIn(b"work-order-dialog", page)
        self.assertIn(b"qualification-dialog", page)
        self.assertIn(b"/training.js", page)
        self.assertIn(b'href="/workstation.css"', page)
        self.assertIn(b'src="/work-orders.js"', page)
        self.assertEqual(self.send("/work-orders.js")[0], 200)
        status, shared_css, _ = self.send("/workstation.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--graph-cursor", shared_css)
        status, guide, _ = self.send("/training.js")
        self.assertEqual(status, 200)
        self.assertIn(b"Begin training", guide)
        status, app_css, _ = self.send("/app.css")
        self.assertEqual(status, 200)
        self.assertIn(b"min-height: 681px", app_css)

        status, payload, _ = self.send("/api/v2/assignment")
        self.assertEqual(status, 200)
        self.assertEqual(payload["assignment"]["assignment_id"], "batch_ledger")
        self.assertNotIn("initial_solution_id", payload["assignment"])
        self.assertNotIn("expected_outputs", json.dumps(payload))
        self.assertNotIn("solution_fixtures", json.dumps(payload))
        self.assertEqual(len(payload["assignment"]["input_cases"]), 4)
        self.assertEqual(payload["assignment"]["required_outputs"], ["ledger_total"])
        status, shared, _ = self.send("/api/v2/assignments/shared_actuator")
        self.assertEqual(status, 200)
        self.assertEqual(shared["assignment"]["assignment_id"], "shared_actuator")
        self.assertEqual(set(shared["assignment"]["required_outputs"]), {
            "actuator_state", "contribution_north", "contribution_south"})
        self.assertFalse(shared["available"])
        self.assertNotIn("expected_outputs", json.dumps(shared))
        self.assertNotIn("expected_outputs", json.dumps(payload))
        with mock.patch.object(system_plan, "load_optimization_records",
                               return_value={"schema_version": 1, "assignments": {}}):
            status, _, _ = self.send("/api/v2/records/shared_actuator/worker_count")
        self.assertEqual(status, 404)

    def test_v2_drafts_save_load_reset_and_keep_visual_layout_separate(self):
        status, payload, _ = self.send("/api/v2/assignment")
        self.assertEqual(status, 200)
        solution = payload["solution"]
        layout = {"schema_version": 1, "positions": {"left_calculator": {"x": 14, "y": 28}}}

        status, validated, _ = self.send("/api/v2/validate", "POST", {
            "solution": solution, "layout": layout})
        self.assertEqual(status, 200)
        self.assertTrue(validated["draft_valid"])
        self.assertTrue(validated["executable"], validated["diagnostics"])
        self.assertNotIn("expected_outputs", json.dumps(validated))
        moved_layout = {"schema_version": 1,
                        "positions": {"left_calculator": {"x": 82, "y": 61}}}
        status, moved, _ = self.send("/api/v2/validate", "POST", {
            "solution": solution, "layout": moved_layout})
        self.assertEqual(status, 200)
        self.assertEqual(moved["design_hash"], validated["design_hash"],
                         "Canvas placement does not change native execution semantics.")

        status, saved, _ = self.send("/api/v2/save", "POST", {
            "solution": solution, "layout": layout})
        self.assertEqual(status, 200)
        self.assertTrue(saved["saved"])
        self.assertTrue((self.v2_solutions / "batch_ledger.json").is_file())
        self.assertTrue((self.v2_layouts / "batch_ledger.json").is_file())

        status, loaded, _ = self.send("/api/v2/assignment")
        self.assertEqual(status, 200)
        self.assertTrue(loaded["saved"])
        self.assertEqual(loaded["layout"], layout)

        status, reset, _ = self.send("/api/v2/reset", "POST", {})
        self.assertEqual(status, 200)
        self.assertTrue(reset["progress_preserved"])
        self.assertFalse((self.v2_solutions / "batch_ledger.json").exists())
        self.assertFalse((self.v2_layouts / "batch_ledger.json").exists())

    def test_v2_rejects_objective_edits_bad_layouts_and_invalid_native_requests(self):
        assignment = system_plan.load_assignment()
        solution = system_plan.load_json(
            system_plan.SOLUTION_DIR / "batch_ledger_initial.json")
        layout = {"schema_version": 1, "positions": {}}

        modified = dict(solution)
        modified["mandatory_objectives"] = []
        status, payload, _ = self.send("/api/v2/validate", "POST", {
            "solution": modified, "layout": layout})
        self.assertEqual(status, 400)
        self.assertIn("unknown", payload["error"].lower())

        bad_layout = {"schema_version": 1, "positions": {"../../outside": {"x": 1, "y": 2}}}
        status, _, _ = self.send("/api/v2/save", "POST", {
            "solution": solution, "layout": bad_layout})
        self.assertEqual(status, 400)

        invalid_solution = json.loads(json.dumps(solution))
        invalid_solution["components"][0]["priority"] = 99
        with mock.patch.object(self.app.jobs, "start") as start:
            status, _, _ = self.send("/api/v2/run", "POST", {
                "solution": invalid_solution, "layout": layout, "case_id": "short_lots"})
        self.assertEqual(status, 400)
        start.assert_not_called()

        status, _, _ = self.send("/api/v2/certify", "POST", {
            "solution": solution, "layout": layout, "objectives": []})
        self.assertEqual(status, 400)

    def test_v2_incomplete_draft_is_saveable_but_never_native_executable(self):
        status, payload, _ = self.send("/api/v2/assignment")
        self.assertEqual(status, 200)
        incomplete = dict(payload["solution"])
        incomplete["components"] = []
        layout = {"schema_version": 1, "positions": {}}

        status, validation, _ = self.send("/api/v2/validate", "POST", {
            "solution": incomplete, "layout": layout})
        self.assertEqual(status, 200)
        self.assertTrue(validation["draft_valid"])
        self.assertFalse(validation["executable"])
        self.assertTrue(validation["diagnostics"])

        status, saved, _ = self.send("/api/v2/save", "POST", {
            "solution": incomplete, "layout": layout})
        self.assertEqual(status, 200)
        self.assertTrue(saved["saved"])
        with mock.patch.object(self.app.jobs, "start") as start:
            status, _, _ = self.send("/api/v2/run", "POST", {
                "solution": incomplete, "layout": layout, "case_id": "short_lots"})
        self.assertEqual(status, 422)
        start.assert_not_called()

    def test_v2_native_job_routes_through_existing_plan_runner(self):
        assignment = system_plan.load_assignment()
        solution = system_plan.load_json(
            system_plan.SOLUTION_DIR / "batch_ledger_initial.json")
        layout = {"schema_version": 1, "positions": {}}
        fake_trial = {
            "status": "PASS", "cleanup_verified": True, "native_events": [],
            "target_identity": {"sysname": "QNX", "release": "8.0.0", "verified_qnx_8_0": True},
            "objectives": [], "engineering_constraints": [], "incomplete_reasons": [],
            "performance_metrics": {},
        }
        fake_batch = {
            "case_id": "short_lots", "counts": {"PASS": 1, "FAIL": 0,
                "INCONCLUSIVE": 0, "INFRASTRUCTURE_ERROR": 0},
            "trials": [fake_trial], "artifact_directory": "artifacts/fixture",
        }

        def fake_run(_assignment, _solution, case_id, _config, **kwargs):
            kwargs["stage_callback"]("Executing native workload")
            return {**fake_batch, "case_id": case_id}

        campaign = {"assignments": [{"puzzle_id": "batch_ledger", "available": True}]}
        with mock.patch.object(self.app, "campaign", return_value=campaign), \
                mock.patch.object(system_plan, "pending_remote_runs", return_value=[]), \
                mock.patch.object(system_plan, "run_case", side_effect=fake_run) as runner:
            status, payload, _ = self.send("/api/v2/run", "POST", {
                "solution": solution, "layout": layout, "case_id": "short_lots"})
            self.assertEqual(status, 202)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                result = self.app.jobs.snapshot(payload["job_id"])
                if result["state"] in {"complete", "error"}:
                    break
                time.sleep(.01)

        self.assertEqual(result["state"], "complete", result["message"])
        self.assertEqual(result["version"], "v2")
        self.assertEqual(result["result"]["overall_result"], "PASS")
        self.assertTrue(result["result"]["cleanup_verified"])
        runner.assert_called_once()
        status, latest, _ = self.send("/api/v2/results/latest")
        self.assertEqual(status, 200)
        self.assertEqual(latest["latest"]["result"]["overall_result"], "PASS")

    def test_batch_ledger_practice_runs_without_overwriting_customer_result(self):
        solution = system_plan.load_json(system_plan.SOLUTION_DIR / "batch_ledger_initial.json")
        draft = {"solution": solution, "layout": {"schema_version": 1, "positions": {}},
                 "assignment_id": "batch_ledger", "practice": True}
        prior = {"assignment_id": "batch_ledger", "overall_result": "PASS", "cleanup_verified": True}
        self.app.persist_v2_result(prior, "customer")
        batch = {"counts": {"FAIL": 1}, "trials": [{"status": "FAIL", "cleanup_verified": True}]}
        campaign = {"assignments": [{"puzzle_id": "batch_ledger", "available": True}]}
        with mock.patch.object(self.app, "campaign", return_value=campaign), \
                mock.patch.object(system_plan, "run_case", return_value=batch) as run_case, \
                mock.patch.object(system_plan, "certify") as certify:
            self.assertEqual(self.send("/api/v2/certify", "POST", draft)[0], 400)
            status, job, _ = self.send("/api/v2/run", "POST", {**draft, "case_id": "short_lots"})
            self.assertEqual(status, 202)
            self.app.jobs.worker.join(timeout=3)
            result = self.app.jobs.snapshot(job["job_id"])
        self.assertEqual(result["state"], "complete")
        self.assertTrue(result["practice"])
        self.assertEqual(result["result"]["overall_result"], "FAIL")
        self.assertEqual(self.app.latest_v2_result()["result"], prior)
        run_case.assert_called_once()
        practice_contract = run_case.call_args.args[0]
        self.assertEqual(practice_contract["input_cases"][0]["expected_outputs"], {"ledger_total": 17})
        self.assertNotIn("input_calculations_before_output",
                         {item["type"] for item in practice_contract["mandatory_objectives"]})
        customer_contract = system_plan.load_assignment_by_id("batch_ledger")
        self.assertEqual(customer_contract["input_cases"][0]["expected_outputs"], {"ledger_total": 404})
        certify.assert_not_called()

    def test_schematic_playback_assets_and_exact_native_value(self):
        for path, needle in (("/playback.js", b"Recorded QNX playback"),
                             ("/execution-graph.js", b"graph-scrubber"),
                             ("/playback.css", b".schematic-playback")):
            status, _, body = self.app.handle_get(path)
            self.assertEqual(status, 200)
            self.assertIn(needle, body)
        original = {"native_events": [{"event": "FUNCTIONAL_OUTPUT", "value": 9007199254740993}]}
        public = public_result(original)
        self.assertEqual(public["native_events"][0]["value_text"], "9007199254740993")
        self.assertNotIn("value_text", original["native_events"][0])

    def test_v2_unverified_cleanup_blocks_another_native_job(self):
        job_id = "a" * 32
        self.app.jobs.jobs[job_id] = {
            "job_id": job_id, "puzzle_id": "batch_ledger", "version": "v2",
            "mode": "run", "case_id": "short_lots", "design_hash": "a" * 20,
            "state": "error", "phase": "cleanup unverified", "created_at": time.time(),
            "message": "cleanup is unverified",
            "result": {"engine_version": 2, "cleanup_verified": False,
                       "case_results": [{"trials": [{"run_id": "kp4b-0123456789ab",
                                                        "cleanup_verified": False}]}]},
        }
        self.app.jobs.current_id = job_id
        with mock.patch.object(system_plan, "recovery_verified_for_run", return_value=False):
            with self.assertRaises(FrontendError) as error:
                self.app.jobs.start("batch_ledger", {}, "run", "short_lots",
                                    version="v2", design_hash="b" * 20)
        self.assertEqual(error.exception.status, 409)

    def test_persistent_pending_run_blocks_v1_and_v2_job_start(self):
        pending = "kp4b-012345abcdef"
        with mock.patch.object(system_plan, "pending_remote_runs", return_value=[pending]):
            for version in ("v1", "v2"):
                with self.subTest(version=version):
                    with self.assertRaises(FrontendError) as error:
                        self.app.jobs.start("batch_ledger", {}, "run", "short_lots",
                                            version=version)
                    self.assertEqual(error.exception.status, 409)
                    self.assertIn(pending, str(error.exception))

    def test_current_job_api_includes_durable_pending_run_state(self):
        with mock.patch.object(system_plan, "pending_remote_runs",
                               return_value=["kp4b-012345abcdef"]):
            status, payload, _ = self.send("/api/jobs/current")
        self.assertEqual(status, 200)
        self.assertIsNone(payload["job"])
        self.assertEqual(payload["pending_run_ids"], ["kp4b-012345abcdef"])

    def test_campaign_uses_v2_result_summary_and_skips_unreadable_drafts(self):
        assignment = system_plan.load_assignment()
        draft_path = self.app._v2_solution_path(assignment)
        draft_path.parent.mkdir()
        draft_path.write_text("{invalid", encoding="utf-8")
        self.app.persist_v2_result({
            "assignment_id": "batch_ledger", "overall_result": "FAIL",
            "mode": "run", "certified": False,
        }, "saved-design")
        status, payload, _ = self.send("/api/campaign")
        self.assertEqual(status, 200)
        entry = next(row for row in payload["assignments"] if row["puzzle_id"] == "batch_ledger")
        self.assertEqual(entry["last_result"], {"overall_result": "FAIL", "mode": "run", "certified": False})

    def test_revised_order_preserves_old_draft_records_and_completion(self):
        assignment = system_plan.load_assignment_by_id("meter_exchange")
        assignment_id = assignment["assignment_id"]
        draft = system_plan.load_json(system_plan.SOLUTION_DIR / "meter_exchange_initial.json")
        operations = draft["components"][0]["operations"]
        while len(operations) <= assignment["budget"]["max_total_operations"]:
            operations.append({"op": "load_input", "input_id": "offset", "field": "start",
                               "output_id": f"extra_{len(operations)}"})
        layout = {"schema_version": 1, "positions": {draft["components"][0]["id"]: {"x": 20, "y": 30}}}
        root = self.progress.parent
        progress_path = root / "legacy-v2.json"
        records_path = root / "records.json"
        phase0.write_json_state(progress_path, {"schema_version": 1,
                                               "completed_assignments": ["meter_exchange"]})
        phase0.write_json_state(records_path, {"schema_version": 1, "assignments": {
            "meter_exchange": {"static_operation_count": {"value": len(operations), "solution": draft}},
        }})
        historical_result = self.app._v2_result_path(assignment_id, contract_revision=1)
        phase0.write_json_state(historical_result, {"schema_version": 1, "design_hash": "old",
                                                   "result": {"overall_result": "PASS", "certified": True}})
        originals = {path: path.read_bytes() for path in (progress_path, records_path, historical_result)}
        with mock.patch.object(system_plan, "PROGRESS_PATH", progress_path), \
                mock.patch.object(system_plan, "RECORDS_PATH", records_path):
            self.app.save_v2_draft(draft, layout, assignment_id)
            status, data, _ = self.send("/api/v2/assignments/meter_exchange")
            self.assertEqual(status, 200)
            self.assertEqual(data["solution"], draft)
            self.assertEqual(data["layout"], layout)
            self.assertTrue(data["completed"])
            self.assertTrue(data["requires_revalidation"])
            self.assertEqual(data["optimization_records"], {})
            self.assertFalse(self.app.validate_v2_draft(draft, layout, assignment_id)["executable"])
            self.assertIsNone(self.app.latest_v2_result(assignment_id))
            self.app.persist_v2_result({"assignment_id": assignment_id, "overall_result": "FAIL"}, "new")
            self.assertEqual(self.app.latest_v2_result(assignment_id)["result"]["overall_result"], "FAIL")
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_build_failure_is_retryable_without_remote_recovery(self):
        assignment = system_plan.load_assignment()
        solution = system_plan.load_json(system_plan.SOLUTION_DIR / "batch_ledger_initial.json")
        body = {"assignment_id": "batch_ledger", "solution": solution,
                "case_id": assignment["input_cases"][0]["id"],
                "layout": {"schema_version": 1, "positions": {}}}
        campaign = {"assignments": [{"puzzle_id": "batch_ledger", "available": True}]}
        with mock.patch.object(self.app, "campaign", return_value=campaign), \
                mock.patch.object(system_plan, "build_native", side_effect=phase0.Phase0Error("qcc missing")):
            for _ in range(2):
                status, job, _ = self.send("/api/v2/run", "POST", body)
                self.assertEqual(status, 202, job)
                for attempt in range(50):
                    _, payload, _ = self.send(f"/api/jobs/{job['job_id']}")
                    if payload["state"] == "error":
                        break
                    time.sleep(0.01)
                self.assertEqual(payload["state"], "error")
                self.assertEqual(payload["result"]["overall_result"], "INFRASTRUCTURE_ERROR")
                self.assertEqual(payload["result"]["execution_validity"], "NOT_STARTED")
                self.assertTrue(payload["result"]["cleanup_verified"])
                self.assertFalse(payload["result"]["certified"])
        self.assertEqual(system_plan.pending_remote_runs(), [])

    def test_job_status_omits_large_result_but_preserves_cleanup_state(self):
        job_id = "a" * 32
        result = {"engine_version": 2, "cleanup_verified": True, "case_results": [{"trials": [1, 2]}]}
        self.app.jobs.current_id = job_id
        self.app.jobs.jobs[job_id] = {
            "job_id": job_id, "puzzle_id": "batch_ledger", "version": "v2",
            "mode": "certify", "case_id": None, "design_hash": None, "state": "complete",
            "phase": "cleanup verified", "created_at": 0, "message": None, "result": result,
        }
        status, summary, _ = self.send("/api/jobs/status")
        self.assertEqual(status, 200)
        self.assertNotIn("result", summary["job"])
        self.assertTrue(summary["job"]["cleanup_verified"])
        self.assertTrue(summary["job"]["cleanup_recovered"])
        self.assertEqual(self.send(f"/api/jobs/{job_id}")[1]["result"], result)


if __name__ == "__main__":
    unittest.main()
