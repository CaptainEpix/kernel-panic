# v2 native operation reference

All operations are enumerated, compiled C implementations in `native/system_executor_v2.c`. Plans contain typed operands and identifiers only. Local values are non-negative signed 64-bit integers scoped to a single worker. The guest validates numeric ranges and references again after the host validator; unknown operations and values are rejected, never interpreted.

## Input and calculation

| Operation | Exact fields | Effect and bounds |
|---|---|---|
| `load_input` | `op`, `input_id`, `field`, `output_id` | Copies the trusted inclusive range's `start` or `end` (`field` is exactly `start` or `end`) into a local integer. It does not expose a trusted expected output. |
| `sum_range` | `op`, `input_id`, `output_id` | Iteratively sums every integer in the named inclusive trusted range. Host and native limits currently require `0 <= start <= end <= 1,000,000`; the result is checked against signed 64-bit range. Cost depends on range length. |
| `arithmetic_series_sum` | `op`, `input_id`, `output_id` | Computes the mathematically equivalent inclusive range sum using the arithmetic-series formula, dividing an even factor before multiplication. This has a different computational cost from `sum_range`; neither operation supplies the answer as a player literal. |
| `add_values` | `op`, `left_id`, `right_id`, `output_id` | Adds two defined local integers after checking signed 64-bit overflow. |
| `bounded_work` | `op`, `units` | Performs a deterministic bounded native CPU loop (`1..200,000` units). This is instrumentation/competition work only and does not satisfy a functional output objective. |

## IPC

| Operation | Exact fields | Effect and roles |
|---|---|---|
| `ipc_send` | `op`, `endpoint_id`, `value_id` | Allowed only on a declared endpoint client. Sends the defined integer synchronously with native QNX `MsgSend`; the client blocks until the server replies. Reply magic, status, and payload must match. |
| `ipc_receive` | `op`, `endpoint_id`, `output_id` | Allowed only on the endpoint's single server worker. Performs native QNX `MsgReceive`, validates the bounded message record, and defines the received integer locally. |
| `ipc_reply` | `op`, `endpoint_id` | Allowed only on the server after a matching receive. Uses native `MsgReply` to return the same integer payload. One endpoint supports the declared client set; repeated receive/reply operations are bounded by operation count. |

The host evaluator compares endpoint IDs and payload values across `IPC_SEND_ATTEMPT`, `MESSAGE_RECEIVED`, `MESSAGE_REPLY`, and `IPC_COMPLETE`. It does not infer a reply merely from the presence of `ipc_reply` in the input plan.

## Shared resources

| Operation | Exact fields | Effect and static requirement |
|---|---|---|
| `mutex_lock` | `op`, `resource_id` | Acquires the declared native pthread mutex and records the acquisition attempt and success. |
| `mutex_unlock` | `op`, `resource_id` | Releases the mutex held by the current worker. Host and guest require balanced non-nested lock scopes. |
| `shared_add` | `op`, `resource_id`, `slot_id`, `value_id` | Adds a defined local integer into the named shared slot while that resource's mutex is held. Checks overflow and uses a bounded slot table. |
| `shared_load` | `op`, `resource_id`, `slot_id`, `output_id` | Reads an initialized shared slot while its mutex is held and defines a local integer. Host validation requires a declared writer and dependency ordering so reads cannot run before writers complete. |

After a successful `shared_add`, the executor emits a `RESOURCE_UPDATE` application event with worker ID, operation index, resource ID, slot ID, and the added value. It is emitted after the protected write succeeds; it is evidence from application instrumentation, not a kernel mutex trace.

The `priority_protocol` on each trustedly bounded mutex is `none` or `inherit`, mapped to `PTHREAD_PRIO_NONE` or `PTHREAD_PRIO_INHERIT`. No player-provided resource name is used as a path or OS object name.

## Functional publication and lifecycle

| Operation | Exact fields | Effect |
|---|---|---|
| `publish_output` | `op`, `output_id`, `value_id` | Emits a functional-output event containing the value observed in the worker's local store. The host checks ID, value, missing outputs, and duplicates against trusted puzzle data. |

Workers complete implicitly after their finite operation sequence. Native lifecycle telemetry includes creation, common-barrier readiness/release, requested/observed scheduling state, operation start/completion, worker completion/error, and workload completion. Operation indices and stable component/resource/endpoint IDs allow later UI selection. `CPU_START`/`CPU_COMPLETE` timestamps measure application operations; they are not kernel CPU-occupancy records.

## Unsupported in v2

Separate process components, dynamic allocation, arbitrary loops/branches, file/network I/O, arbitrary system calls, timers, recovery supervisors, user constants, custom code, and player shell commands are not supported. The schema rejects process workers and unknown operations. Assignments requiring these facilities need an explicitly bounded native extension and independent target-backed tests before their contracts can advertise them.