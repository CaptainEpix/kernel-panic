# Frontend workload specification, version 1

The frontend-facing contract is JSON described by `config/workload.schema.json` and enforced more strictly by `scripts/workload.py validate`. The host accepts a maximum of 32 KiB of UTF-8 JSON, rejects duplicate or unknown keys, and validates every cross-reference before deployment. Validation does not execute the workload. Only a native run with complete QNX telemetry can satisfy a puzzle objective.

## Top-level fields

| Field | Type and bounds | Meaning |
|---|---|---|
| `schema_version` | integer, exactly `1` | Contract version; incompatible future changes require a new version. |
| `workload_id` | `[A-Za-z0-9_-]{1,31}` | Stable display/configuration ID. |
| `experiment` | `scheduling`, `priority_inversion`, or `message_inheritance` | Selects one of the three fixed native patterns. |
| `duration_limit_ms` | integer `100..29000` | Independent host-side overall deadline for each trial. |
| `watchdog_ms` | integer from `duration_limit_ms` through `30000` | Declared guest watchdog limit; the current native executable has a 30-second alarm and the host enforces the tighter deadline. |
| `workers` | exactly three worker objects | Unique IDs, roles, requested priorities, scheduling policies, dependencies, and bounded operations. |
| `options` | experiment-specific object | Mutex protocol, channel protocol, and IPC request value. |
| `objectives` | 1–12 objective objects | Conditions evaluated only against collected native events. |

Every worker has exactly `id`, `type`, `role`, `priority`, `scheduling_policy`, `depends_on`, and `operations`. Supported types are `cpu_thread`, `ipc_server`, and `ipc_client`. Policies are `SCHED_FIFO` and `SCHED_RR`; requested priorities are restricted to 10–50 and checked against the QNX system's installed limits. Worker IDs and roles use the same simple ASCII identifier form. Dependencies must identify other configured workers, be unique, and form an acyclic graph.

## Supported operations

- `{"op":"cpu_work","units":N}` — deterministic bounded CPU work, with `1 <= N <= 200000000`.
- `{"op":"mutex_acquire","resource":"ID"}` and `{"op":"mutex_release","resource":"ID"}` — the fixed shared test mutex in the priority-inversion experiment.
- `{"op":"ipc_receive","channel":"ID"}` and `{"op":"ipc_reply","channel":"ID"}` — the fixed synchronous QNX message server.
- `{"op":"ipc_send","channel":"ID","value":N}` — one synchronous request; the current demonstration reply is `value + 7` and accepted input avoids signed overflow.

No operation is a shell command, executable path, source-code snippet, loop body, or user-defined script. Operation order and worker roles are deliberately restricted to the experiment patterns below.

## Experiment layouts

### Scheduling

Three independent `cpu_thread` workers use role `competitor`; each has exactly one `cpu_work` operation and no dependencies. The engine releases them together after all report ready. Different priority values are the experiment input; completion order and `SCHED_OBSERVED` evidence are measured from QNX. Example configurations: `config/workloads/scheduling_priority.json` and the deliberately reversed priority control `config/workloads/scheduling_swapped.json`.

### Priority inversion

Roles are exactly `holder`, `waiter`, and `competitor` (all `cpu_thread`). The holder operations are mutex acquire, CPU work, mutex release. The waiter acquires/releases the same resource and depends on the holder. The medium competitor runs one CPU operation and depends on the waiter attempting acquisition. Scheduling policies must match and priorities must be `holder < competitor < waiter`.

`options` contains only `{"mutex_priority_inheritance": true|false}`. `true` selects native `PTHREAD_PRIO_INHERIT`; `false` selects `PTHREAD_PRIO_NONE`. Paired examples are `priority_inheritance.json` and `priority_no_inheritance.json`.

### Message inheritance

Roles are exactly `server`, `client`, and `competitor`. The server operations are receive, CPU work, reply; the client has one send to the same channel; the competitor has one CPU-work operation. Client and competitor both depend on server readiness. Scheduling policies must match and priorities must be `server < competitor < client`.

`options` contains exactly `channel_priority_inheritance` (boolean) and `request_value` (32-bit signed integer no greater than `INT32_MAX - 7`). `true` creates a normal QNX channel; `false` sets `_NTO_CHF_FIXED_PRIORITY`. Paired examples are `message_inheritance.json` and `message_fixed_priority.json`.

## Objectives

- `{"type":"required_event","worker_id":"server","event":"MESSAGE_REPLY"}` — named worker emitted the named event.
- `{"type":"observed_priority","worker_id":"server","event":"SCHED_OBSERVED","priority":45}` — an event has the required actual current priority.
- `{"type":"event_order","events":[{"worker_id":"low_holder","event":"CPU_COMPLETE"},{"worker_id":"medium_competitor","event":"CPU_COMPLETE"}]}` — first occurrences have strictly increasing `t_ns` timestamps.
- `{"type":"completion_order","workers":["worker_high","worker_medium","worker_low"]}` — exactly lists all configured workers in successful completion order.
- `{"type":"all_workers_completed"}` — all configured worker IDs have successful `WORKER_COMPLETE` evidence.
- `{"type":"no_unexpected_errors"}` — no `WORKER_ERROR` or non-`ok` completion event appears.
- `{"type":"maximum_worker_count","maximum":3}` — distinct observed `WORKER_CREATE` worker IDs do not exceed the limit.
- `{"type":"maximum_duration_ms","maximum":25000}` — observed event span is within this broad bound. Timing objectives are optional and should be generous on a virtualized host.

If an event is missing or telemetry is incomplete, the trial is `INCONCLUSIVE`; it does not pass based on the input configuration and is not automatically counted against a player. Objective results, execution validity, and performance metrics are separate; see `RESULT_SPEC.md`.

## Validation and run commands

```powershell
python scripts\workload.py validate config\workloads\scheduling_priority.json
cmd.exe /c "call <SDP>\qnxsdp-env.bat && python scripts\workload.py build --config .local\phase0.json"
python scripts\workload.py run config\workloads\scheduling_priority.json --config .local\phase0.json --trials 20
```

Run the same `run` command for each pair of experiment configurations. Each trial independently verifies the configured QNX 8.0 target, deploys the common engine by SSH/SCP, executes it natively, records raw event/log files, evaluates objectives, and performs run-scoped cleanup. See the [installation guide](INSTALLATION.md) for Windows environment setup and [verification](VERIFICATION.md) for published QNX evidence.
