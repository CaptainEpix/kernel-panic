# Composed system-plan and player-solution specification

## Version boundaries

KERNEL PANIC now has three deliberately separate execution paths:

| Version | Contract/runtime | Purpose |
|---|---|---|
| v1 | `config/workload.schema.json`, `native/workload_engine.c`, `scripts/workload.py` | Three established scheduling, mutex-inversion, and separate-process IPC experiments used by the current campaign and frontend. |
| Phase 4A prototype | `config/construction/`, `native/construction_prototype.c`, `scripts/construction.py` | Narrow, allow-listed feasibility prototype; not a generic interpreter. |
| v2 | `config/composed_system_plan_v2.schema.json`, `config/player_solution_v2.schema.json`, `native/system_executor_v2.c`, `scripts/system_plan.py` | Generic bounded composition of QNX threads, typed operations, optional mutex resources, and optional synchronous message endpoints. |

The v1 graphical game remains an independently playable commissioning section and fallback. The campaign UI merges the original v1 IDs with v2 customer work orders, while each runtime, solution contract, and progress store remains versioned and separate. The graphical construction editor remains the v2 client; Python composition/evaluation is authoritative.

## Trust and execution flow

1. A trusted assignment definition (for example `config/puzzles_v2/assignment_05_shared_actuator.json`) owns its campaign order, customer identity, work order, expected outputs, input cases, operation allow-list, objectives, starter system, and resource budgets. The construction campaign contains qualification orders 04–06 and field contracts 07–14. A field contract can declare earlier field prerequisites. Browser navigation and headless certification both check the same trusted prerequisites after commissioning and qualification. See `config/puzzle_definition_v2.schema.json`.
2. A player solution (`schema_version: 2`) contains only the assignment ID and the player's thread/component definitions, operation sequences, endpoint connections, and mutex resources. It cannot contain puzzle objectives, expected outputs, trusted input ranges, or custom budgets. `config/player_solution_v2.schema.json` describes this format.
3. `scripts/system_plan.py` strictly validates player data, composes it with one immutable trusted input case and its budgets, then translates the composed plan into the bounded `KP2` token file consumed by the guest. The internal token file is transport, not a second player-facing language.
4. `native/system_executor_v2.c` independently parses and bounds that file, then creates actual QNX pthread workers, native mutexes, and QNX channels/connections as declared. The guest never interprets JSON, shell text, C, or player source code.
5. The host retrieves the native JSONL event buffer, independently verifies target identity, completeness and cleanup, then evaluates trusted functional and behavioral objectives from observed records. A plan alone can never earn completion.

The v2 result model separates engineering-constraint checks, native execution validity, mandatory objective satisfaction, and performance measurements. `config/system_result_v2.schema.json` describes per-trial and batch result records; the v1 result schema remains unchanged. Status is `PASS`, `FAIL`, `INCONCLUSIVE`, or `INFRASTRUCTURE_ERROR`. Incomplete telemetry, event overflow, an external timeout, or unverifiable target execution is not counted as a player failure.

## Plan shape and stable identifiers

The composed plan schema is `config/composed_system_plan_v2.schema.json`. Top-level fields are:

- `schema_version`: exactly `2`.
- `workload_id`: derived from the trusted assignment.
- `duration_limit_ms`, `event_capacity`, and `budgets`: copied from trusted campaign data; player data cannot relax them.
- `locked_inputs`: one complete trusted case, containing named inclusive integer ranges only. Expected results are never sent to the native executor.
- `components`: 1–8 pthread workers. Each has a stable `id`, `kind: "thread"`, priority, `SCHED_FIFO` or `SCHED_RR`, `start_after` dependencies, and a finite ordered `operations` list.
- `endpoints`: zero or more `qnx_msg` channels, each with a stable server, declared clients, and `channel_priority` set to `inherit` or `fixed_priority`.
- `resources`: zero or more named mutexes with priority protocol `none` or `inherit`.

Runtime-wide limits are eight components, eight endpoints, four mutexes, 32 shared slots, 16 operations per worker, 64 operations total, 2,048 events, and 20,000 ms. Each trusted assignment may use a smaller budget, independently enforced by host and native parsers. IDs use `[A-Za-z0-9_-]{1,31}` and are unique among components, endpoints, resources, and inputs in the composed case. Local integer values are scoped to one worker; they are not executable names or paths.

Every operation is a finite typed object from the enumerated set in `docs/OPERATION_REFERENCE.md`. There are no loops, branches, expression evaluators, arbitrary constants, dynamic file paths, or user-supplied commands. A local value is a non-negative signed-64-bit integer produced by a trusted-input read, calculation, IPC receive, or mutex-protected shared load. Values must be defined before use and cannot be redefined within a worker.

`start_after` names components that must finish before the dependent worker begins its operation list. Dependencies must refer to existing workers and form an acyclic graph. The executor creates all workers before releasing the common ready barrier; dependencies are then enforced with native condition-variable synchronization. This is completion ordering, not a host-side scheduler.

## Native topology semantics

- **Workers:** threads in one native QNX process. v2 does not provide process isolation or process-supervision semantics. The v1 separate-process IPC experiments remain unchanged.
- **Resources:** a declared mutex is initialized with `pthread_mutexattr_setprotocol()` and is acquired/released by explicit operations. Shared add/load instructions require the corresponding mutex to be held. The host rejects statically unbalanced or nested locking and disallows blocking work while holding a resource.
- **Endpoints:** `ChannelCreate()` is called only for declared endpoints. The server worker executes `ipc_receive` and `ipc_reply`; only workers listed in `clients` may execute `ipc_send`. Each connection is made with `ConnectAttach`, and requests use synchronous `MsgSend`. `inherit` uses normal message-driven priority inheritance; `fixed_priority` maps to `_NTO_CHF_FIXED_PRIORITY`. The two settings are not treated as mutex inheritance.
- **Synchronization:** worker start dependencies use actual pthread condition variables. IPC and mutex waits use native QNX APIs. The host watchdog and run-ID/PID-scoped cleanup are independent of guest-side execution.
- **Timing:** event `t_ns` values are derived from `CLOCK_MONOTONIC` with a common per-run origin. The event array is bounded in memory and serialized after normal worker completion. A forced termination preserves the flushed start marker and any available output, but can leave later buffered events unavailable. Event-buffer overflow invalidates completion evidence.

`RESOURCE_UPDATE` is emitted only after the native shared-slot write completes while holding the declared mutex; it carries the worker, operation index, resource ID, and contribution value. Application events are not kernel scheduler traces. No interval in the frontend may be labelled CPU residency, preemption, or a full scheduling trace unless a real kernel trace supplies that evidence.

## Evaluation cases and outputs

Trusted assignments provide multiple locked input cases and expected output maps. Host composition selects one complete case per native run; the target receives the integer ranges but not the expected answer. `publish_output` records an observed native integer with a stable output ID. The host requires exactly one output record per required output and compares it with that case's trusted expected value.

Behavioral objectives consume event records: all workers completed; all sent messages were received/replied/completed with matching payloads; required completion order; and no unexpected errors. `serialized_contributions` verifies distinct, exactly-once source output events and an aggregate published after either (a) matching protected `RESOURCE_UPDATE` events bracketed by native mutex-acquired/released events or (b) source-matched synchronous send/receive/reply/completion events. `message_routes` requires each named source output to be sent by its publishing worker, received and replied to by the declared endpoint server, completed by its source, and followed by a trusted aggregate from a reporting server. `input_calculations_before_output` uses worker and operation IDs on `CPU_COMPLETE` events to require the correct native range calculation for every named trusted input before the specified `FUNCTIONAL_OUTPUT`; it does not prescribe worker allocation or a communication mechanism. These objectives never use component names or a recognized plan template as proof. A functionally wrong or behaviorally incomplete but well-formed plan is an execution-valid `FAIL`; a runtime deadlock or missing completion is `INCONCLUSIVE` if a complete result cannot be obtained. Performance figures are reported separately and are not narrow progression thresholds.

Optimization records are written only after every native certification trial passes with verified QNX 8.0 identity, complete native events, and verified cleanup. Each metric retains its own best and the declarative solution/design hash. Structural counts and observed native metrics are not collapsed into a score; a host fixture, Run result, replay, or failed/inconclusive trial cannot update records.

An `output_order` objective declares at least two groups of required output IDs. Each named output must be recorded once, and every record in a group must precede every record in the following group. Order within a group is free. The host evaluates the order of the validated native publication records. The plan can use any allowed worker arrangement.

Revised contracts use `contract_revision`. Objectives that require provenance follow the operands of completed operations through the validated plan and native evidence. A protected aggregate must consume the recorded deposits. A routed report must use the attributable receipts. The snapshot objective ties each published review to a protected value released by the inspector. Equal-valued packets can share a channel when the native receive and reply records and client send windows establish attribution.

Earlier completion continues to grant access. Current certificates, latest result records and personal bests are tracked by contract revision. The editor retains older drafts and layouts, including drafts that now need changes to pass validation.

## Headless workflow

```powershell
python scripts/system_plan.py list
python scripts/system_plan.py inspect
python scripts/system_plan.py init
python scripts/system_plan.py validate --solution .local/game_v2/solutions/batch_ledger.json --case short_lots
python scripts/system_plan.py run --case short_lots --config .local/phase0.json
python scripts/system_plan.py certify --config .local/phase0.json
python scripts/system_plan.py progress
```

After `init`, edit the local JSON solution in a text editor. `run` tests one selected case. `certify` executes all trusted cases and stores local progress after every required native trial passes. `reset` restores the incomplete or unsuccessful starter. Use `--solution <path>` to run a different saved solution. QNX acceptance requires target identity, complete native output, and verified scoped cleanup.

The Python `run_case(..., cancel_event=...)` and `certify(..., cancel_event=...)` APIs accept a cooperative event object exposing `is_set()`. Cancellation stops further certification cases, retrieves any available partial native events, runs the same run-ID/PID-scoped cleanup as a deadline, and returns `INCONCLUSIVE`; it cannot create progress. The CLI's `--timeout-ms` remains an independent watchdog, not a cancellation substitute.
