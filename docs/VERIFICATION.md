# Verification and QNX evidence

## Release candidate results

The release candidate was exercised in a separate Windows checkout with the existing licensed QNX 8.0.0 x86-64 target on VMware. The compiler used QNX SDP 8.0 and the `gcc_ntox86_64` target profile. Host testing used Windows 10, Python 3.12.10, and Chromium for the actual application. An independent clean-machine SDK installation was outside this test.

| Check | Result |
| --- | --- |
| Native build | `phase0.py build` and `system_plan.py build` completed using QNX `qcc`. |
| Native smoke | `phase0.py check`, `vm-start`, and `run` succeeded. The native hello program and both QNX IPC clients completed, target identity was verified, and cleanup was confirmed. |
| Full campaign | All 14 orders certified across 43 distinct trusted cases and 50 required trials. The sweep used isolated QA designs and progress. |
| Codelab | The mutex control had valid native execution and failed the inheritance/order predicates. The inheritance run passed and sampled the holder at the waiting thread's priority. Both cleaned up successfully. |
| Host and browser regressions | 84 Python tests and 29 Node tests passed in the proposed Windows source tree. Development also passed 171 host tests. Ubuntu under WSL ran 83 of the 84 public Python tests with one Windows-specific test skipped. WSL native gameplay was outside this check. |
| Application and audio | Fresh onboarding, recorded demo with no QNX connection, the branching map, construction, certification, installed audio, persistent audio preferences, and the ending were checked in the browser. Both approved loops are 44.1-kHz PCM, and the prior audio verification rendered three exact repetitions per loop. |

The [sanitized release evidence summary](../artifacts/verification/hackathon-native-summary.json) lists current build/smoke outcomes and per-trial native event types, verdicts, verified cleanup, and hashes of the parsed events. Reviewer designs and full traces with later solutions remain outside the public tree. Timeout and cancellation were verified in the preceding compatible gameplay and audio phases. The final full sweep recertified the fourteen orders but did not repeat the dedicated timeout and cancellation trials.

## Recorded demonstrations

These three historical, target-backed commissioning runs produced genuine application events. They show unmet objectives with valid native execution. The workstation offers them as **Demo** recordings. Replay never grants campaign credit.

| Assignment | Recorded evidence |
| --- | --- |
| First Shift | [Scheduling result and events](../artifacts/games/g20261212T160904Z-b3d791c6/result.json) |
| Critical Section | [Mutex and priority result and events](../artifacts/games/g20261212T160937Z-8954419d/result.json) |
| Special Delivery | [Native message exchange result and events](../artifacts/games/g20261212T161014Z-f5bcaa57/result.json) |

The construction evidence records an earlier compatible Inspection Latch starter attempt. Evaluation used the observed outputs and reported unmet requirements. [QNX identity and verdict](../artifacts/verification/inspection-latch-starter.json) · [Application event stream](../artifacts/verification/inspection-latch-starter.jsonl)

See the [priority inheritance codelab](tutorials/qnx-priority-inheritance.md) for a reproducible native comparison and [its genuine sanitized events](../artifacts/verification/priority-inheritance-codelab.json).

## Reproduce the checks

[Install or connect to a licensed QNX target](INSTALLATION.md) for the native smoke and gameplay checks. Use the [recorded quick start](EVALUATOR_QUICK_START.md#recorded-demonstration) to inspect evidence using only the host.

```powershell
python -m unittest discover -s tests
node --test tests/test_audio.js tests/test_campaign_navigation.js tests/test_execution_graph.js tests/test_work_orders.js
```

The [commissioning engine](../native/workload_engine.c) and [construction executor](../native/system_executor_v2.c) make the native pthread and QNX IPC calls directly. The graphical lanes show observed application events and bounded spans. They do not establish CPU residency, exact preemption intervals, or VMware timing guarantees.
