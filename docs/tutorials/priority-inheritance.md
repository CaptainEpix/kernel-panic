# When High Priority Isn't Enough

**A Hands-On Guide to Priority Inversion and Priority Inheritance on QNX 8.0**

A robot controller needs to read calibration data before issuing its next command. A maintenance thread holds the mutex that protects the data. A third thread is running unrelated diagnostics. The controller has the highest priority. Which thread actually determines when it can proceed?

**Allow 20–30 minutes** after target setup. Run the same workload with priority inheritance off and on. Compare the event times to see how long the controller waited in each run, then change the workload and test your prediction. The terminal lab stands on its own. The graphical walkthrough and IPC experiment are optional.

## Before you start

- Use a writable checkout, Python 3.10 or later, and basic familiarity with C or the command line. The commands below use Windows PowerShell.
- For the live lab, follow [Install or connect an existing QNX target](../INSTALLATION.md#connect-an-existing-qnx-target) and complete its native smoke test. You'll need QNX SDP 8.0, a reachable QNX 8.0 x86-64 target, and a private key-based SSH/SCP configuration at `.local/phase0.json`. The toolchain executes on the host and the compiled workload executes on the target.
- Use **one guest vCPU**. The controlled competition in this lab depends on the threads sharing a single CPU. The test used a one-vCPU VMware guest. An unrestricted multicore target can run diagnostics alongside maintenance and produce a different ordering. Use a dedicated lab guest and wait for any active workload to finish first.
- The target account must be allowed to create `SCHED_FIFO` threads at priorities 20 through 50, configure the mutex, and deploy and run under the configured remote directory. These priorities are within the default unprivileged range in QNX 8.0. If thread creation or scheduling reports a permissions error, check the target's configured priority limits and account permissions. [QNX scheduling priority levels](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_Scheduling_priority.html)

**Following without a target?** Inspect the [historical Critical Section events](../../artifacts/games/g20261212T160937Z-8954419d/result.json), the [two screenshots](#watch-the-same-experiment-in-the-workstation), and the [trial data](assets/experiment-results/qnx-native-trials.json). To play back the historical recording in the browser, follow the [recorded demonstration quick start](../EVALUATOR_QUICK_START.md#recorded-demonstration) and choose the **Critical Section** recording in the demo viewer. These are earlier native observations. Playback runs no new QNX workload and awards no campaign credit.

## 1. Predict what happens

A **runnable** thread is eligible to use a CPU. A thread **blocked** on a mutex has to wait for the lock. An owned mutex can be acquired only after its owner unlocks it. On one CPU under the policy used here, QNX selects the highest-priority runnable thread. A higher-priority thread becoming runnable can interrupt a lower-priority running thread. [QNX thread scheduling](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_SCHEDULING.html) · [QNX scheduling policies](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.prog/topic/overview_SCHEDS.html)

| Role in the lab | Thread in the trace | Configured FIFO priority |
| --- | --- | --- |
| Controller asking for the lock | `high_waiter` | 50 |
| Diagnostics doing unrelated work | `medium_competitor` | 40 |
| Maintenance holding the lock | `low_holder` | 20 |

The workload sets up the same sequence in both runs. Maintenance acquires the mutex. The controller attempts to acquire it. Diagnostics becomes eligible to run during the contention.

Write down three predictions before executing anything. Can the controller use the CPU to finish its request while it is blocked? Which thread has to do work before the controller can acquire the mutex? If maintenance and diagnostics are both runnable at their configured priorities, whose `CPU_COMPLETE` marker should appear first?

## 2. Run the control with inheritance disabled

In the repository root, build the native runner and run the supplied control three times. Keep the JSON response on screen and write down its top-level `run_id`.

```powershell
python scripts\workload.py build --config .local\phase0.json
python scripts\workload.py run config\workloads\priority_no_inheritance.json --config .local\phase0.json --trials 3
```

The [control definition](../../config/workloads/priority_no_inheritance.json) explicitly selects `PTHREAD_PRIO_NONE`. It gives maintenance 4,000,000 bounded work units and diagnostics 80,000,000. A work unit is one iteration of the lab's bounded arithmetic loop. The command is expected to exit `1` because it evaluates both runs against the desired priority and completion order. Check that `native_execution`, `target_identity.verified_qnx_8_0`, and `cleanup_verified` are true and the three trials have `execution_validity: VALID`. An infrastructure error or an inconclusive trial gives you no comparison for that trial. [QNX mutex protocol reference](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutexattr_setprotocol.html)

## 3. Read the trace and explain the delay

Open `artifacts/workloads/<run_id>/trial-001/events.jsonl`, using the top-level run ID. A JSON line is one application observation with a thread, event name, configured priority, sampled priority, and timestamp. Work through these four observations.

1. `low_holder` reaches `MUTEX_ACQUIRED`. This establishes ownership before the controller attempts the lock.
2. `high_waiter` emits `MUTEX_ATTEMPT` before calling `pthread_mutex_lock()` and `MUTEX_ACQUIRED` after the call returns. Record the two `t_ns` values.
3. Find the holder's `SCHED_OBSERVED` entry with `detail: mutex_contention`. Compare `requested_priority` (the configured base priority) and `actual_priority` (the effective priority sampled by the native thread).
4. Read both `CPU_COMPLETE` markers. Explain which worker finished before the holder and why that could delay the controller.

<details>
<summary>Check your explanation after reading the trace</summary>

With inheritance disabled, the holder remains at priority 20. While the controller is blocked on the mutex, priority-40 diagnostics can run ahead of the holder. The holder must still finish its critical work to release the mutex, so diagnostics can indirectly delay the priority-50 controller. This is **priority inversion**. For a controller with a time budget, the unrelated diagnostic workload can consume part of the budget even when the controller has the highest assigned priority.

![Conceptual order without inheritance. The controller waits while diagnostics runs ahead of the lower-priority mutex holder.](assets/priority-inversion-concept.svg)

*Conceptual scheduling order for the single-CPU scenario. The widths are illustrative.*

</details>

## 4. Change the mutex protocol

Suppose maintenance could temporarily run at the waiting controller's priority while it holds the contended mutex. Predict who would win the next scheduling decision between maintenance and diagnostics. What would the holder's contention sample show?

On QNX, a mutex initialized with `PTHREAD_PRIO_INHERIT` can give its owner the priority of the highest-priority thread waiting on it. The holder keeps its configured base priority. The kernel adjusts its effective priority as inheritance conditions change. Other contended mutexes can continue to affect that priority after one lock is released. [QNX mutex priority protocols](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutexattr_setprotocol.html)

The lab selects `PTHREAD_PRIO_INHERIT` for `inherit` and `PTHREAD_PRIO_NONE` for `none`. The following excerpt is from [`initialize_shared()`](../../native/workload_engine.c#L486-L515).

```c
if (pthread_mutexattr_init(&attributes) != 0) {
    return -1;
}
result = pthread_mutexattr_setprotocol(&attributes, protocol);
if (result == 0) {
    result = pthread_mutex_init(&shared->resource, &attributes);
}
pthread_mutexattr_destroy(&attributes);
if (result != 0) {
    fprintf(stderr, "initializing workload mutex protocol: %s\n", strerror(result));
    return -1;
}
```

Initialize the attribute object first, set the protocol, then use those attributes to initialize the mutex itself. Check the return values before allowing threads to use the mutex. The attributes can be destroyed after initialization because the mutex has already taken on the setting. The native runner checks thread creation and lock/unlock operations and joins started workers before destroying the mutex and condition variable on its completed path. [Mutex initialization](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutex_init.html) · [Mutex destruction](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutex_destroy.html)

## 5. Rerun and compare

The [second definition](../../config/workloads/priority_inheritance.json) uses the same priorities, policy, operations, gates, workload sizes, instrumentation, and target configuration. Its mutex option is `true`, and the runner selects `PTHREAD_PRIO_INHERIT`. The workload ID also differs for result tracking.

```powershell
python scripts\workload.py run config\workloads\priority_inheritance.json --config .local\phase0.json --trials 3
```

Expect exit `0` on the tested single-CPU setup. Record the second top-level `run_id`. Substitute your two IDs below. The supplied [comparison script](compare-mutex-runs.py) reads the local evidence and reports the priority sample, completion order, and attempt-to-acquisition interval for every trial with verified native evidence.

```powershell
$control = Read-Host 'Top-level run_id from the control'
$inherit = Read-Host 'Top-level run_id from the inheritance run'
python docs\tutorials\compare-mutex-runs.py $control $inherit
```

Compare the two priority samples and identify who finished first. Compute `MUTEX_ACQUIRED.t_ns − MUTEX_ATTEMPT.t_ns` for the controller in each trial and divide by 1,000,000 for milliseconds. This **attempt-to-acquisition interval** covers the application markers immediately before the lock attempt and after acquisition. It includes instrumentation and scheduling overhead. It does not measure exact time in a kernel blocked state.

<details>
<summary>Compare with the measured QNX 8.0.0 results</summary>

All six primary trials below ran on the same one-vCPU QNX 8.0.0 x86-64 VMware guest with verified cleanup. The sample is the holder's contention observation. The timing cells show all three trials, in run order.

| Mutex protocol | Base → sampled holder priority | First recorded `CPU_COMPLETE` | Controller attempt to acquisition, ms | Engineering verdicts |
| --- | --- | --- | --- | --- |
| `PTHREAD_PRIO_NONE` | 20 → 20 each time | Diagnostics, 3/3 | 113.924, 153.608, 116.521 (median 116.521) | 3 fail |
| `PTHREAD_PRIO_INHERIT` | 20 → 50 each time | Maintenance, 3/3 | 5.488, 5.628, 5.887 (median 5.628) | 3 pass |

At the point of the sample the holder ran at the controller's priority. Diagnostics at priority 40 had less opportunity to compete with the holder during the critical work. The controller still waited for the critical work and lock handoff. [Sanitized trial events, metadata and hashes](assets/experiment-results/qnx-native-trials.json)

![Conceptual order with inheritance. The holder finishes at inherited priority before diagnostics, allowing the controller to acquire the mutex.](assets/priority-inheritance-concept.svg)

*Conceptual scheduling order for the single-CPU scenario. Measured event timestamps are in the evidence file.*

</details>

When reading the event order, note that `MUTEX_RELEASED` is logged **after** `pthread_mutex_unlock()` returns. The waiter can run, acquire the mutex, and log its own event before the holder can log the release. An application marker establishes an observation at that point in the code. The trace does not establish exact CPU residency, preemption boundaries, or a worst-case response-time bound. Treat the differences you see here as evidence for this workload on this target.

## 6. Lift the hood

Follow the path from the workload definition to the native events.

1. [`scripts/workload.py`](../../scripts/workload.py) validates the bounded workload, builds `workload_engine.c` with the installed QNX cross-compiler when needed, verifies the target, and deploys via SSH/SCP. The runtime avoids unbounded user code. The [installation guide](../INSTALLATION.md#connect-an-existing-qnx-target) documents the `qcc` x86-64 build profile.
2. [`configure_thread()`](../../native/workload_engine.c#L287-L307) and [`create_thread()`](../../native/workload_engine.c#L461-L483) set explicit scheduling attributes using `PTHREAD_EXPLICIT_SCHED`, `SCHED_FIFO` and `sched_priority`. `pthread_create` receives those attributes. The startup barrier keeps workers from entering the workload before all three report ready. [QNX scheduling attributes](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.getting_started/topic/s1_procs_Thread_attributes_scheduling.html)
3. [`run_worker_operation()`](../../native/workload_engine.c#L356-L445) uses condition variables and predicates to sequence contention. The holder sets `holder_has_resource` only after acquiring the lock. The waiter logs the attempt, sets `waiter_attempting`, and enters `pthread_mutex_lock`. The holder and competitor wait for that predicate before their work. The flag is published just before the lock call. On the controlled one-vCPU FIFO setup the high-priority waiter can continue into the lock call ahead of either lower-priority worker. This sequence uses synchronization gates rather than timing sleeps.
4. [`observe_priority()`](../../native/workload_engine.c#L200-L208) calls `pthread_getschedparam()` and samples QNX `sched_curpriority`. QNX distinguishes this effective priority from the assigned `sched_priority`. The holder records the sample after contention starts. The engine timestamps events with `CLOCK_MONOTONIC`. [`pthread_getschedparam`](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_getschedparam.html) · [QNX `sched_param`](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/s/sched_param.html)
5. [`run_thread_workload()`](../../native/workload_engine.c#L517-L560) joins threads, emits completion, writes events, and destroys the local synchronization objects. The host runner verifies run-scoped target cleanup separately. Check both execution validity and cleanup before drawing conclusions.

## 7. Try it yourself

Reduce only the diagnostics loop to **20,000,000 work units**. Predict which attempt-to-acquisition interval should be more sensitive to the shorter competition, and whether the first worker to finish should change. Create local variants so the checked-in controls stay reproducible.

```powershell
New-Item -ItemType Directory -Force .local/codelab | Out-Null
foreach ($mode in @('priority_no_inheritance', 'priority_inheritance')) {
    $lab = Get-Content "config/workloads/$mode.json" -Raw | ConvertFrom-Json
    $diagnostics = $lab.workers | Where-Object { $_.id -eq 'medium_competitor' }
    $diagnostics.operations[0].units = 20000000
    $lab | ConvertTo-Json -Depth 20 |
        Set-Content ".local/codelab/${mode}_short.json" -Encoding ascii
}
python scripts\workload.py run .local/codelab/priority_no_inheritance_short.json --config .local\phase0.json --trials 2
python scripts\workload.py run .local/codelab/priority_inheritance_short.json --config .local\phase0.json --trials 2
```

Run the comparison script with the two new IDs. Explain both the elapsed interval and the observed ordering.

<details>
<summary>Check the prediction after running</summary>

With inheritance off, shortening the competing work reduces the time the owner may wait behind it. With inheritance on, the owner still gets the temporary boost and can finish first, so the unrelated workload size has less direct effect on the observed attempt-to-acquisition interval. On this guest, the two shortened control brackets were 32.261 and 33.208 ms. The inherited brackets were 7.140 and 5.337 ms. The sampled holder priorities and first completion order remained as in the primary comparison. VM scheduling and instrumentation can vary between trials. [All variation trials](assets/experiment-results/qnx-native-trials.json)

</details>

## Watch the same experiment in the workstation

Run `scripts\launch_game.cmd` with the same live target configuration. In a fresh campaign, follow **Begin training** and certify **First Shift** to open **Critical Section**. This unlock is needed only for the graphical exercise. In Critical Section, accept the Work Order. Choose **Routine diagnostics** and, if guided assistance is active, use **Training & help → Skip guided assistance** to see the full controls. Confirm the target indicator shows verified QNX.

1. In **Parameter Inspector**, keep **Mutex priority inheritance** at `false` and keep Diagnostics at base priority 40. Select **Run case**. After playback, close Evaluation. The controller's lock attempt and diagnostics completion can be inspected on the graph. Use **Scrub events** to find Maintenance's second **Priority sampled** marker, after Controller attempts the lock. The lower graph readout shows the observed priority. **Event recorder** lists the `mutex_contention` detail and both priority values.
2. Change only **Mutex priority inheritance** to `true` and run the same case. Compare the same event, then step forward to see which worker finishes first. Use the **Event recorder** for timestamped history. **Run case** is sufficient for this observation. The two examples below used provisional runs and did not award campaign certification.

![Actual Critical Section graph with inheritance disabled. The selected Maintenance contention sample shows requested 20 and observed 20.](assets/native-execution-screenshots/critical-section-control.webp)

*Native control run. Diagnostics has already completed when the highlighted Maintenance sample reports observed priority 20. The dashed wait marker represents application events.*

![Actual Critical Section graph with inheritance enabled. The selected Maintenance contention sample shows requested 20 and observed 50.](assets/native-execution-screenshots/critical-section-inheritance.webp)

*Native inheritance run, same case. The highlighted Maintenance sample reports observed priority 50 while its configured priority is 20. [Screenshot-run evidence](assets/experiment-results/critical-section-browser.json)*

## Beyond mutexes, message-driven priority

A QNX client issuing `MsgSend()` waits until the server handles and replies to the request. A client may first be SEND-blocked until `MsgReceive()` accepts the message, then REPLY-blocked until `MsgReply()` completes the transaction. The normal channel applies the sender's priority to the receiving thread. `_NTO_CHF_FIXED_PRIORITY` disables this behavior for that channel. QNX also documents a server-boost case when there is no receiver waiting. Here the observation is specifically the server's sample after `MsgReceive()`, and the inherited priority need not revert at `MsgReply()`. [MsgSend](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgsend.html) · [MsgReceive](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgreceive.html) · [MsgReply](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgreply.html) · [ChannelCreate](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html) · [QNX message priority walkthrough](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.getting_started/topic/s1_msg_Priority_inheritance_trick.html)

Run both configurations using the same target.

```powershell
python scripts\workload.py run config/workloads/message_fixed_priority.json --config .local\phase0.json --trials 2
python scripts\workload.py run config/workloads/message_inheritance.json --config .local\phase0.json --trials 2
```

Find `MESSAGE_RECEIVED`, then the server's `SCHED_OBSERVED` entry with detail `after_MsgReceive`. In both fixed-priority trials the server stayed at its base of 20 and background priority-35 work completed first. In both normal-channel trials the server sampled priority 45, matching the client, and finished its CPU work first. Both configurations performed verified native exchanges, including replies, and cleaned up. The fixed-priority run exits `1` because the priority and ordering checks fail. This experiment shares the dependency pattern from the mutex lab. Its inheritance is driven by the channel and receiving thread, while the first lab's inheritance was driven by mutex ownership and a waiting locker. The same mechanism appears in KERNEL PANIC's **Special Delivery** commissioning exercise. [Native implementation](../../native/workload_engine.c#L843-L886) · [IPC trial evidence](assets/experiment-results/qnx-native-trials.json)

## What you can take back to a real system

You reproduced a priority inversion, changed the mutex protocol, and verified the effect with real QNX evidence. In a real design, look for a high-priority thread that depends on work done by a lower-priority resource owner. Priority inheritance can limit interference from intermediate-priority threads. Long critical sections, lock ordering, deadlock prevention, processor allocation, and worst-case execution-time analysis still matter. [QNX System Architecture scheduling guide](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_SCHEDULING.html) · [Further experiments in KERNEL PANIC](../../README.md)

Written during the QNX Global Hackathon submission period on December 14, 2026. OpenAI Codex assisted the codelab writing, source review, and verification tooling. The results above came from native QNX runs.
