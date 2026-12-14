# Local workstation API

The commissioning workstation can call `scripts/game.py` as a development CLI or import `scripts.game` as a Python module. Puzzle definitions are immutable campaign data under `config/puzzles/`; player solutions are separate and local. The module functions `load_puzzle`, `construct_initial_solution`, `validate_solution`, `evaluate_engineering_constraints`, `build_workload_spec`, `load_solution`, `save_solution`, `run_solution`, `campaign_state`, and `reset_assignment` are the intended frontend-independent interface.

## CLI gameplay loop

```powershell
python scripts\game.py list
python scripts\game.py inspect assignment_01_first_shift
python scripts\game.py init assignment_01_first_shift
python scripts\game.py validate assignment_01_first_shift
python scripts\game.py run assignment_01_first_shift --config .local\phase0.json --trials 1 --summary
python scripts\game.py progress
```

Use `set <puzzle-id> --parameter <id> --value <value>` for each chosen adjustment. The game parses values according to the trusted parameter type. `run` deploys and executes each evaluation case against the configured QNX target, prints a JSON result, writes local progress, and returns `0` for `PASS`, `1` for `FAIL`, `3` for `INCONCLUSIVE`, and `4` for `INFRASTRUCTURE_ERROR`. Contract and argument errors return `2`. Assignment 02 stays locked until a verified native pass of Assignment 01. Assignment 03 requires Assignment 02. Completed assignments can be replayed. `--progress-file <path>` selects a separate local progress record for isolated acceptance runs. `reset <puzzle-id>` clears that assignment's saved default solution/result and later completion records.

## Local browser API

Launch from the repository root:

```powershell
scripts\launch_game.cmd
```

Open `http://127.0.0.1:8765`. The service binds only to `127.0.0.1`, serves static files from `web/`, uses same-origin JSON routes with strict field/size validation and a restrictive Content Security Policy, and does not expose target addresses, SSH identities, SDK paths, or credentials. Commissioning requests accept the trusted puzzle ID, editable parameter changes and a case ID for Run. Construction requests accept a bounded declarative plan and layout. Both use campaign-owned cases, requirements and trial counts. The browser has no third-party or network dependency.

| Route | Request / result |
|---|---|
| `GET /api/campaign` | Assignment availability, prerequisites, certification, and total current-contract completion. |
| `GET /api/audio` and `GET /audio/{filename}` | Optional allowlisted game audio served from the installed application. |
| `GET /api/assignments/{puzzle_id}` | Trusted briefing, constraints, fixed workload pattern, objective text, and current local solution. |
| `GET /api/target` | Verified QNX 8.0 identity or a safe unavailable/setup message; the native job verifies identity again. |
| `POST /api/solutions/validate` | `{ "puzzle_id": "â€¦", "changes": { â€¦ } }`; validates editable IDs/types/ranges and engineering constraints. |
| `POST /api/solutions/save` / `GET /api/solutions/{puzzle_id}` | Save/load only validated player parameters under `.local/game/solutions/`. |
| `POST /api/solutions/reset` | Reset the assignment and dependent campaign progress using the existing game API. |
| `POST /api/run` | `{ "puzzle_id": "â€¦", "case_id": "â€¦", "changes": { â€¦ } }`; one selected native case, one trial, never awards progress. |
| `POST /api/certify` | `{ "puzzle_id": "â€¦", "changes": { â€¦ } }`; all trusted evaluation cases and the puzzle's `certification_trials` policy. |
| `POST /api/cancel` / `GET /api/jobs/{job_id}` | Cooperative cancellation/status for the single active native job; cancellation runs run-ID/PID-scoped cleanup. |
| `GET /api/recordings` / `GET /api/recordings/{recording_id}` | Bounded local evidence listing and read-only event replay; response explicitly sets `campaign_credit: false`. |

`Run` results are always provisional, even if the selected case passes. Only a complete native `Certify` that satisfies every mandatory case can call the authoritative progress writer. The server serializes jobs; if cleanup is unverified it rejects another native job until the operator inspects the target. Closing the server requests cancellation and waits for cleanup. The guest VM remains running between attempts.

Replay discovery uses a bounded local index at `.local/game/recordings.json` for results created through the browser job manager, plus the explicitly curated index in `config/recorded_demo_index.json`. Return to design restores the commissioning draft that was open before replay.

`evaluation_cases[].stage_timings_ms` reports build/cache, VM start, target identity, deployment, remote startup/wait, telemetry retrieval/parsing, engine/game evaluation, cancellation-watchdog action, and cleanup durations. `native_execution_event_span_ns` is an application-event span from the QNX clock, not CPU residency. Process-wait and telemetry-fetch wall intervals can overlap; do not sum them as disjoint time. `execution_timing.total_wall_ms` is the overall host duration, including result/progress persistence.

The development checkout's `scripts/phase3_matrix.py` runs the fixed Phase 3 acceptance matrix on verified QNX and writes a structured summary without writing campaign progress. The distributed application uses the player-facing Run and Certify actions.

## Unified campaign and v2 work orders

`GET /api/campaign` combines the v1 commissioning assignments (01â€“03), the v2 qualification assignments (04â€“06), and the v2 field contracts (07â€“14). Each entry carries `engine_version`, section, campaign order, completion, saved-draft, availability, and a summary-only recent result. v2 entries expose `blocked_by` prerequisites and `requires_revalidation` for earlier certificates. Earlier completion keeps ordinary downstream access. Harbor Exchange and the ending require current certification on all predecessor contracts. Work order 04 requires all v1 native certifications. Orders 05â€“07 follow in sequence, and the remaining field orders use two prerequisite branches that meet at order 14. The v1 and v2 progress, drafts, layouts, and results use separate local stores. The `/campaign` map uses the trusted prerequisite sets. The server gates `/completion` on certification of all current contracts.

| Route | Request / result |
|---|---|
| `GET /api/v2/assignments/{assignment_id}` | Trusted v2 briefing, permitted inputs, budgets, editable declarative plan, visual layout, availability, completion, and metric summaries; never expected outputs. |
| `POST /api/v2/validate`, `/api/v2/save`, `/api/v2/reset` | Validate or save a v2 plan/layout, or reset a draft by stable assignment ID. The Python composer determines whether a draft is executable. |
| `POST /api/v2/run` | One selected trusted input case; provisional and cannot award progress or a personal record. |
| `POST /api/v2/certify` | All trusted cases; only complete, verified QNX 8.0 PASS evidence with verified cleanup can unlock campaign progress or update personal bests. |
| `GET /api/v2/results/{assignment_id}` | Last read-only result for the current contract revision, labeled stale if its design hash no longer matches. |
| `GET /api/v2/records/{assignment_id}/{metric}` | Reopens a validated player design associated with one independently tracked certified metric; re-running certification is still required. |

## Result model

The machine-readable result is described by `config/game_result.schema.json`. Its top-level fields are:

- `overall_result`: `PASS`, `FAIL`, `INCONCLUSIVE`, or `INFRASTRUCTURE_ERROR`.
- `engineering_constraints`: per-constraint validity, applicability, observed value, and diagnostic.
- `execution_validity`: `VALID`, `INVALID`, `INCOMPLETE`, or `NOT_RUN`, independent from puzzle satisfaction.
- `native_execution` and `target_identity`: true only when the shared QNX runner confirms target-backed execution; the identity includes system name, release, uname output, and verified status.
- `behavioral_objectives`: per-case objective results and pass/fail/inconclusive trial counts. A behavioral PASS comes from observed events/output, never from the solution configuration.
- `evaluation_cases[].trials[]`: raw native event objects, completion order, observed requested/effective priorities, relevant mutex/IPC event subset, native output, metrics, and artifact-directory reference. Full original JSONL and output files remain in `artifacts/workloads/<run-id>/`.
- `performance_metrics`: architecture changes, priority-change counts/deltas, completion consistency, event-span distributions, and IPC response-latency distributions. These do not override the behavioral result.
- `end_to_end_latency_ms`: host elapsed time across workload validation, target preparation/deployment, all cases/trials, evidence collection, and evaluation; it is not the guest's CPU time.

Timing/event spans are `CLOCK_MONOTONIC` application measurements and do not constitute a kernel scheduling trace or hard real-time guarantee. Consumers should use the objective/case status fields, not infer completion from an individual priority option, a single timestamp, or an optional metric. `INCONCLUSIVE` and `INFRASTRUCTURE_ERROR` must be shown as retry/availability states rather than a wrong answer. A cancelled partial execution remains `INCONCLUSIVE`/`INCOMPLETE`; if a verified target process reached its readiness output, that native provenance is retained without claiming complete telemetry.

## Local persistence

Default solution files are `.local/game/solutions/<puzzle-id>.json`; `progress.json` stores availability/completion, latest result summaries, and separate completion evidence references. Each complete frontend result is also saved at `artifacts/games/<game-run-id>/result.json`; original per-trial event and native-output files remain under the referenced `artifacts/workloads/<run-id>/` directories. The `run --summary` option prints case/objective summaries and the saved result path instead of duplicating all events in the terminal. No account, external database, online service, online leaderboard, or remote frontend exists; the current graphical frontend and API are local-only. Local progress is a user-owned convenience record, not a tamper-proof credential or server authority.
