# KERNEL PANIC architecture

## Scope and trust boundary

The browser workstation serves a fourteen-assignment campaign through a loopback Python service. Commissioning uses the fixed v1 workload engine. Qualification and field orders use the bounded v2 executor. Both receive validated declarative data and execute native workloads on the configured QNX target. The editor exposes typed parameters and operations. [Local API](FRONTEND_CONTRACT.md)

The host is the authority for configuration validation, deployment, timeout enforcement, process-instance cleanup, and result evaluation. The guest is the authority for execution: only events returned from the configured SSH target after QNX 8.0 identity verification can demonstrate native behavior. Synthetic fixtures in `tests/fixtures/` are host evaluator inputs and are never native evidence.

## Commissioning engine and run flow

- `config/workload.schema.json` describes the version-1 JSON shape; `scripts/workload.py` applies stricter cross-field rules, duplicate-key checks, safe identifier checks, and resource bounds.
- `native/workload_engine.c` is one original C executable with `schedule`, `mutex`, `ipc-server`, and `ipc-client` subcommands. The first two run three worker threads in one process. IPC uses separate server and client processes and a competing server thread.
- `scripts/phase0.py` remains the shared compiler, VMware lifecycle, SSH/SCP, and target-identity implementation. `scripts/workload.py` reuses it; QEMU is not a required component.
- Each run uses a random safe run ID and unique remote directory under the configured temporary base. The engine is transferred by SCP, marked executable, and started with QNX `on -d`. Results and raw native logs are collected under `artifacts/workloads/<run-id>/`.
- The host enforces `duration_limit_ms`/`watchdog_ms`, verifies the live process PID against its unique run ID using `pidin`, sends a signal only to that verified PID, verifies termination, and removes only that run's remote directory. The native engine has a 30-second alarm and bounded CPU-work count as a second limit.
- Native JSON Lines telemetry is parsed and evaluated on the host. A trial is counted as a pass only when evidence is complete and every objective is satisfied. Incomplete evidence is `INCONCLUSIVE`; a target/build/transport/cleanup failure is `INFRASTRUCTURE_ERROR`.

## Common workload patterns

The common engine deliberately supports three fixed patterns rather than an extensible operation interpreter:

1. **Scheduling:** three FIFO or round-robin CPU workers are created at explicit priorities and wait at a common release barrier. They then execute bounded CPU loops on the single-vCPU target. Different priorities determine which ready thread runs and therefore which worker completes first.
2. **Mutex priority inversion:** the low-priority worker locks the shared test mutex. The high-priority worker attempts the same mutex and signals that it is blocked; the medium worker then competes for the CPU. `pthread_mutexattr_setprotocol()` selects `PTHREAD_PRIO_NONE` or `PTHREAD_PRIO_INHERIT`. The low worker records its current scheduling priority while contention is active, completes the critical section, and releases the mutex.
3. **Message priority inheritance:** a QNX server process creates a channel and waits in `MsgReceive`; a separately scheduled client sends a synchronous request. The server performs bounded CPU work before `MsgReply`, while a medium-priority thread competes. The server channel either allows normal message-driven priority inheritance or uses `_NTO_CHF_FIXED_PRIORITY` to suppress it.

The schema names dependencies (`depends_on`) for the supported start patterns. They are validated as an acyclic graph and then implemented by the engine's barrier, condition-variable handshakes, and server-ready protocol. The v1 engine intentionally accepts exactly three workers and the experiment-specific role/operation sequences documented in `WORKLOAD_SPEC.md`.

## Telemetry and clock

The engine uses a fixed 256-entry in-memory event array per process. A small mutex protects append operations; it does not print synchronously in CPU loops. Events are serialized as JSON Lines after the worker set completes (or as the process exits through its bounded failure path). Each event contains schema version, run ID, worker ID, event name, `t_ns`, requested and actual priority, policy, and a short detail string.

`t_ns` is derived from QNX `clock_gettime(CLOCK_MONOTONIC)` in nanoseconds. It uses the guest's monotonic clock domain, which is shared by the separate server/client processes; values are not wall-clock timestamps and are not reset to zero for each run. Current priority uses QNX `sched_curpriority` from `pthread_getschedparam`, which reflects priority inheritance while it is in effect; requested/base priority is reported separately. Host evaluation checks for complete required evidence and rejects missing timestamps/priority observations.

These application-instrumented events describe observed workload behavior. Recording, synchronization, SSH polling, VMware scheduling and host contention introduce measurement overhead. The playback cursor and compressed time display reproduce the order of recorded events. The recorder retains the underlying timestamps.

## Safe operating envelope

- Worker count: exactly 3 in v1; identifiers are unique simple ASCII IDs, at most 31 characters.
- Scheduling policy: `SCHED_FIFO` or `SCHED_RR`; priorities are constrained to 10–50 and checked against the installed target policy range before thread creation.
- CPU work: 1–200,000,000 deterministic loop units per operation.
- Run/watchdog: duration limit 100–29,000 ms; configured watchdog must be at least that duration and no more than 30,000 ms. Guest engine alarm is 30 seconds; host deadline is independent.
- Operations, channels, resource IDs, file names, event capacity, and message integer ranges are bounded and strictly checked. The target receives no user path except fixed generated leaf filenames.
- The harness requires only the configured QNX SSH account/permissions; it does not request privilege escalation or modify guest clock settings, Windows hypervisor features, Docker, or WSL2.

## Official QNX references

- [QNX 8.0 ChannelCreate and `_NTO_CHF_FIXED_PRIORITY`](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html)
- [QNX 8.0 `pthread_mutexattr_setprotocol`](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutexattr_setprotocol.html)
- [QNX 8.0 scheduling policies](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.prog/topic/overview_SCHEDS.html)
- [QNX 8.0 scheduling rules for a single CPU](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.getting_started/topic/s1_procs_Scheduling_rules.html)
- [QNX 8.0 `pthread_getschedparam`](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_getschedparam.html)
- [QNX 8.0 `sched_param`](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/s/sched_param.html)
- [QNX 8.0 clock and timer services](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_Clock.html)

## Construction engine

The v1 architecture above is unchanged and remains the active graphical game's execution boundary. `native/system_executor_v2.c` is a separate executable. It reads a fixed leaf `plan.kp2` token file generated only after `scripts/system_plan.py` has validated and composed the trusted assignment case with the player solution. The target does not parse player JSON or execute arbitrary shell, C, or scripts.

The v2 runtime creates 1–8 actual pthread workers with validated base priority and `SCHED_FIFO`/`SCHED_RR` policy. A common pthread condition-variable barrier releases the created set; `start_after` edges wait for native worker completion. Optional resource declarations initialize native pthread mutexes with `PTHREAD_PRIO_NONE` or `PTHREAD_PRIO_INHERIT`; shared slots are accessed under those mutexes. Optional `qnx_msg` endpoint declarations create QNX channels with `ChannelCreate`, attach declared clients using `ConnectAttach`, and route operation values through `MsgSend`, `MsgReceive`, and `MsgReply`. Channel `fixed_priority` maps to `_NTO_CHF_FIXED_PRIORITY`; this is distinct from mutex protocol selection.

The compiled operation enum is documented in `docs/OPERATION_REFERENCE.md`. It includes trusted range reads, iterative/formula range sums, checked local addition, bounded non-functional CPU work, synchronous send/receive/reply, named mutex lock/unlock, protected shared add/load, output publication, and implicit worker completion. There is no operation interpreter beyond these compiled cases. Host and native checks enforce operation count, input arithmetic limits, reference/role validity, policy/priority ranges, dependency DAG, balanced lock scopes, and bounded event capacity. Runtime deadlocks are not transformed into a simulated result: the independent host deadline terminates only the matching run-ID process.

Native telemetry includes stable component and operation IDs, lifecycle/operation/resource/IPC/output events, monotonic timestamps, requested and observed scheduling data, payload values, and a complete summary. Events are application instrumentation, not a kernel scheduling trace. A normal run serializes its bounded in-memory log after join; forced termination may preserve only the flushed startup event. Incomplete results remain `INCONCLUSIVE` and cannot certify. The v2 host result model retains execution validity, trusted objective results, engineering constraints, performance metrics, native target identity, and raw events separately.

The construction editor at `/construction` uses the same Python composer and evaluator as the headless commands. Board positions are persisted separately from execution plans. Both the schematic and graph render the same selected event from the native recording. [System plan specification](SYSTEM_PLAN_SPEC.md)
