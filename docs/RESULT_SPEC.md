# Native workload result contract, version 1

`config/result.schema.json` describes structured run results and event records. The engine writes application-instrumented JSON Lines; the host saves those raw records as `trial-NNN/events.jsonl`, writes native stdout/stderr separately, evaluates observed events, and creates `result.json`. Synthetic evaluator fixtures are clearly marked `synthetic_host_test_only` and are not evidence of QNX execution.

## Event record

Each event is a JSON object with:

| Field | Meaning |
|---|---|
| `schema_version` | Integer `1`. |
| `run_id` | Unique per-trial ID shared by all native processes in that trial. |
| `worker_id` | Configured worker ID, or `engine` for workload-level lifecycle events. |
| `event` | One of the event names listed below. |
| `t_ns` | Nanoseconds from the QNX guest's `CLOCK_MONOTONIC` domain. Server and client processes share this clock; it is not wall time and is not reset between runs. |
| `requested_priority` | Configured priority, or `-1` where no worker request applies. |
| `actual_priority` | `sched_curpriority` observed through `pthread_getschedparam`; `-1` means unavailable. Evaluator completeness requires observations for ready/scheduling events. |
| `policy` | Observed policy name where available. |
| `detail` | Short operation-specific value (for example `shared_resource`, `sync_request`, `thread_start`, or `ok`). |

Lifecycle/operation event names include `WORKLOAD_START`, `WORKER_CREATE`, `WORKER_READY`, `WORKER_RELEASED`, `SCHED_OBSERVED`, `CPU_START`, `CPU_COMPLETE`, `MUTEX_ATTEMPT`, `MUTEX_ACQUIRED`, `MUTEX_RELEASED`, `IPC_SEND_ATTEMPT`, `MESSAGE_RECEIVED`, `MESSAGE_REPLY`, `IPC_COMPLETE`, `WORKER_COMPLETE`, `WORKER_ERROR`, and `WORKLOAD_COMPLETE`.

Events are buffered in a fixed-size per-process array and serialized after execution. Separate-process events are combined on the host and correlated by run ID. They are instrumented application events, not a kernel trace; scheduling and timing values include guest/host virtualization and instrumentation overhead.

## Result concepts and statuses

The evaluator reports three independent dimensions:

1. **Execution validity**: `VALID` means all configured workers have event evidence, successful completion records, workload completion, required priority observations, and no instrumented worker errors; `INVALID` means a complete event stream contains an execution error; `INCOMPLETE` means required evidence is missing; `NOT_RUN` means infrastructure prevented a native trial.
2. **Puzzle satisfaction**: `SATISFIED`, `NOT_SATISFIED`, `INCONCLUSIVE`, or `NOT_EVALUATED`, based only on native event evidence and configured objectives.
3. **Performance metrics**: event-span elapsed nanoseconds and observed CPU-work intervals/median where available. Metrics do not determine objective satisfaction unless an explicit broad duration objective is present.

Trial `status` values:

- `PASS`: complete native evidence and every configured objective passed.
- `FAIL`: complete native evidence, but at least one configured objective failed.
- `INCONCLUSIVE`: incomplete/missing telemetry or completion data; do not automatically count against the player.
- `INFRASTRUCTURE_ERROR`: build, target identity, transport, deployment, or cleanup prevented a valid trial.

Repeated-run `summary.counts` reports all four values separately; unfavorable trials are never silently dropped. CLI exit codes are 0 when all trials pass, 1 when complete trials fail an objective, 3 when one or more trials are inconclusive, and 4 for infrastructure/cleanup errors. Invalid JSON/specification returns 2.

## Run-result shape

The top-level run result includes `result_schema_version`, `run_id`, `workload_id`, `experiment`, `native_execution`, verified `target_identity`, the per-trial result array, a summary with trial count/status counts/timing range, and `infrastructure_error` (null when absent). Per-trial results contain objective pass/fail records, execution validity, puzzle satisfaction, unexpected error events, performance metrics, native-execution marker, and target identity. Raw event/log files are separate artifacts referenced by the run/trial directory structure.

`timeout-test` produces a related result record with the unique test/run ID, target identity, stall duration, PID-scoped cleanup action, `cleanup_verified`, and `PASS`/`FAIL`/`INFRASTRUCTURE_ERROR`. Its server is intentionally left blocked in `MsgReceive`; the host checks the process command line against the unique ID before signaling it and verifies that the process and PID file are gone.
