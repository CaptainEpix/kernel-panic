# Observe priority inversion and inheritance on QNX 8.0

Run a controlled three-thread QNX experiment, toggle one mutex protocol, and inspect the resulting priority and event order. This is the same engineering principle taught by KERNEL PANIC's **Critical Section** commissioning exercise. No gameplay completion is required for the command-line experiment.

## The experiment

| Thread | Requested FIFO priority | Responsibility |
| --- | --- | --- |
| `low_holder` | 20 | Lock the shared mutex and perform bounded work. |
| `high_waiter` | 50 | Attempt the same mutex after the holder takes it. |
| `medium_competitor` | 40 | Start unrelated CPU work once the urgent thread is waiting. |

The high-priority thread depends on the low-priority holder to release the resource. On the one-vCPU test target, the medium-priority thread can delay the holder while the high-priority thread is blocked. This is priority inversion. With `PTHREAD_PRIO_INHERIT`, the holder can temporarily run at the highest waiting priority, finish its critical work, and free the mutex. The thread still has to do that work, and the urgent thread still waits for the lock. [QNX mutex protocol reference](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutexattr_setprotocol.html)

## Run both configurations

Complete the [native smoke test](../INSTALLATION.md#connect-an-existing-qnx-target) first. Use a QNX 8.0 x86-64 target with one virtual CPU for the closest comparison. From the project root, run the two shipped workload definitions separately. The runner builds the C executor if needed, deploys the bounded workload, and checks native identity and cleanup.

```powershell
python scripts\workload.py run config\workloads\priority_no_inheritance.json --config .local\phase0.json
python scripts\workload.py run config\workloads\priority_inheritance.json --config .local\phase0.json
```

The control is expected to return exit code `1` after **valid native execution** because the expected inherited priority and completion order are absent. The inheritance configuration is expected to exit `0`. Before comparing either result, check `native_execution`, `target_identity.verified_qnx_8_0`, `cleanup_verified`, and the trial's `execution_validity`. Infrastructure errors and inconclusive results provide no comparison. Both definitions use the same workers and work, and differ in the mutex setting and workload identifier.

## Read the recorded observations

Copy the `run_id` in each command's JSON response and inspect `artifacts/workloads/<run_id>/trial-001/events.jsonl`. The project also provides a [sanitized excerpt of both native runs](../../artifacts/verification/priority-inheritance-codelab.json).

1. Find `MUTEX_ACQUIRED` by `low_holder`, then `MUTEX_ATTEMPT` by `high_waiter`. They establish that the holder had the lock when the waiter tried it.
2. Find the holder's second `SCHED_OBSERVED`, after the wait began. In the collected control its requested and sampled priorities were both 20. With inheritance, the request was still 20 and the sample was 50.
3. Compare the `CPU_COMPLETE` markers for the holder and the medium-priority worker. The competitor finished first in the control. The holder finished first with inheritance. In both runs the waiter subsequently acquired and released the mutex.

The application timestamps surround user-space instrumentation. In particular, the unlock marker can be logged after the waiter has already run because the holder records that marker after its unlock call returns. Use the priority sample and completion order for this exercise. The trace does not establish exact residency, preemption boundaries, or a latency guarantee for other hardware and loads.

## Connect the result to your own QNX code

In [`workload_engine.c`](../../native/workload_engine.c), the mutex setup sets the protocol with `pthread_mutexattr_setprotocol` before `pthread_mutex_init`. The native workers use explicit `SCHED_FIFO` scheduling attributes and call `pthread_mutex_lock` and `pthread_mutex_unlock`. `observe_priority` obtains a sample via `pthread_getschedparam` and reads QNX `sched_curpriority`. Log the requested priority separately when instrumenting a comparable application. [QNX scheduling parameter reference](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/s/sched_param.html)

For the graphical version, open **Critical Section** after finishing First Shift. Use the guided resource exercise and compare the holder's priority sample and the order of work completions in the execution graph. The command-line experiment above is independent of the campaign's saved designs and certification requirements.
