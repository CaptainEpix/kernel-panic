# Verification and QNX evidence

The campaign quality candidate certified all fourteen assignments across 43 cases and 50 required native trials on a configured QNX 8.0.0 x86-64 VMware guest. Additional isolated tests exercised alternate designs, deliberate failures, native timeout, cancellation and verified cleanup. The historical acceptance run and the host test suite are separate checks.

## Reproduce locally

Follow the [installation guide](INSTALLATION.md) to configure the QNX SDP 8.0 toolchain and target. The Phase 0 smoke test builds and executes a hello program and two-client IPC demonstration. The browser then runs one assignment case with **Run case** or all required cases with **Certify all cases**. The target and cleanup fields in the result distinguish verified execution from host validation.

Without the SDK or a target, run the included host regression tests:

```powershell
python -m unittest discover -s tests -v
node --test tests/test_campaign_navigation.js tests/test_execution_graph.js tests/test_work_orders.js
```

## Recorded output

These three historical commissioning attempts were run on QNX 8.0.0. Each result contains native output, recorded events, target identity and verified cleanup. They illustrate an unmet engineering objective after valid execution. The browser labels them **Demo**, and replay leaves progress unchanged.

| Assignment | Published recording |
| --- | --- |
| First Shift | [Scheduling evidence](../artifacts/games/g20261212T160904Z-b3d791c6/result.json) |
| Critical Section | [Mutex and priority evidence](../artifacts/games/g20261212T160937Z-8954419d/result.json) |
| Special Delivery | [Native request and reply evidence](../artifacts/games/g20261212T161014Z-f5bcaa57/result.json) |

The construction sample records a native Inspection Latch starter attempt. Its
workers and operations completed, and Evaluation identified missing customer
outputs. [QNX identity and verdict](../artifacts/verification/inspection-latch-starter.json) · [Original event stream](../artifacts/verification/inspection-latch-starter.jsonl)

The native sources show the actual QNX execution paths. Commissioning uses native scheduling, `pthread` synchronization and QNX IPC. The construction executor uses `ChannelCreate`, `MsgSend`, `MsgReceive` and `MsgReply` alongside the pthread primitives. [Commissioning engine](../native/workload_engine.c) · [Construction executor](../native/system_executor_v2.c)
