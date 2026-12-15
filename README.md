# KERNEL PANIC

**Build a concurrent system, run it on QNX 8.0, and find out why the safety check finished late.**

At Axiom Systems, your first job is to tune thread priorities on a production line. By the time the harbor reopens, you’ll be designing systems of your own with mutexes and synchronous message passing. Inspect recorded events to see where work stalled, then test your next design on the target.

Inspired by *TIS-100* and *SHENZHEN I/O*.

QNX Global Hackathon entry · **Developer Tooling & Host Tools**

![KERNEL PANIC campaign map at 8 of 14 Work Orders, with two field-contract branches converging at Harbor Exchange](docs/media/campaign.webp)

**[▶ Watch the competition trailer](https://www.youtube.com/watch?v=TwgUoIZ4aZU)** · **[Open the recorded browser preview](https://captainepix.github.io/kernel-panic/)** · **[Hands-on QNX codelab](docs/tutorials/priority-inheritance.md)**

The browser preview replays historical QNX 8.0 recordings. It does not run QNX or award campaign credit.

[Build and play on QNX](docs/INSTALLATION.md) · [Inspect native evidence](docs/VERIFICATION.md) · [Recorded demonstration quick start](docs/EVALUATOR_QUICK_START.md#recorded-demonstration)

## From commissioning to Harbor Exchange

The campaign has **14 Work Orders and 43 distinct trusted test cases**. Interactive commissioning lessons introduce the workstation and the concepts. Qualification opens a graphical construction workstation, then two branches of field contracts converge at Harbor Exchange. The campaign map tracks certification and recertification, and the last Work Order unlocks a dedicated ending.

Each Work Order explains what the customer needs. Assemble a system from threads, operations, shared resources, connections, and dependencies. Run one case to see the recorded events animate across the schematic and execution graph. **Run case** gives a provisional result. **Certify all cases** checks the design across the trusted cases and can award campaign credit and personal optimization records.

Many construction orders accept more than one architecture. The editor uses a bounded vocabulary of validated operations, with trusted inputs, output checks, and behavioral constraints. The workstation brings together configuration, native deployment, evidence capture, and evaluation. It also has a soundtrack, execution cues, independent audio controls, and mute.

| Construction workstation | Recorded native execution |
| --- | --- |
| ![Batch Ledger guided practice in the construction editor, with the canvas, component inspector and the published ledger total in the execution graph](docs/media/construction.webp) | ![Telemetry Router playback drawing QNX message exchanges between sensor, router and reporter lanes](docs/media/playback.webp) |

[View a commissioning certification report](docs/media/certification.webp)

## What players learn

Players build intuition for concurrency by changing a design and observing how it behaves. They practice scheduling and priorities, priority inversion and inheritance, mutex ownership, protected shared state, synchronous IPC, and dependencies and data flow. Functional checks ask whether a system produced the right result. Behavioral checks ask how it got there. The animation makes execution ordering and sampled priorities inspectable, and repeatable cases support debugging and optimization. Axiom certifications are accomplishments within the game.

## Why QNX?

- [Commissioning engine](native/workload_engine.c) translates bounded teaching workloads to POSIX threads and scheduling attributes. It samples scheduling priority with `pthread_getschedparam`, configures `PTHREAD_PRIO_INHERIT` with `pthread_mutexattr_setprotocol`, and uses native mutex operations and QNX messaging.
- [Construction executor](native/system_executor_v2.c) executes host-composed systems and configures real QNX channels via `ChannelCreate` and `ConnectAttach`. Sync IPC uses `MsgSend`, `MsgReceive`, and `MsgReply`. Protected storage updates execute inside native pthread mutex regions.
- [Host harness](scripts/phase0.py), [commissioning runner](scripts/workload.py), and [construction composer](scripts/system_plan.py) cross-compile native C with x86-64 `qcc`, deploy using SSH/SCP, check target identity, and evaluate the collected evidence. The [workstation server](scripts/frontend.py) binds to loopback.

The graph animates application events and paired application-level spans. CPU residency, exact preemption boundaries, and complete kernel scheduling state are outside the recorded evidence. Native timing measurements in the tested VMware guest carry no hard-real-time guarantee.

## Try it

**Recorded demonstration.** Open the [recorded browser preview](https://captainepix.github.io/kernel-panic/), or run `Launch-Demo.cmd` from a writable checkout. The read-only recording viewer opens directly in the browser. Follow the [recorded demonstration quick start](docs/EVALUATOR_QUICK_START.md#recorded-demonstration) to replay genuine historical QNX evidence without installing the SDK. Replay is read-only and awards no certification.

**Native gameplay.** Run `Setup-KernelPanic.cmd` to connect a licensed QNX 8.0 x86-64 target, then `Launch-KernelPanic.cmd` to play. The tested setup uses Windows 10, Python 3.12, QNX SDP 8.0, VMware Workstation, and key-based OpenSSH. The [installation guide](docs/INSTALLATION.md) covers prerequisites, an existing-target shortcut, build, smoke test, launch, and exact-ID cleanup recovery.

## Verification and documentation

- [Verification and native evidence](docs/VERIFICATION.md) covers build and test results, target identity, and genuine QNX captures.
- [**When High Priority Isn't Enough**](docs/tutorials/priority-inheritance.md) is a hands-on QNX 8.0 codelab with repeated mutex experiments, native evidence, and an optional synchronous IPC comparison.
- [Architecture](docs/ARCHITECTURE.md), [host API](docs/FRONTEND_CONTRACT.md), and [operation reference](docs/OPERATION_REFERENCE.md) explain how the workstation, validators, and executors fit together.
- [Documentation index](docs/README.md) · [Release notes](docs/RELEASE_NOTES.md)

## Development and acknowledgements

CaptainEpix originated the concept, directed design, reviewed implementations, manually playtested the game, selected and approved the audio, and approved the trailer.

- ChatGPT assisted design research and planning.
- JetBrains Junie Lite contributed during earlier implementation.
- OpenAI Codex assisted implementation, test automation, verification, and release preparation.
- Anthropic Claude (Claude Code) assisted the final editorial pass and the final release integration and publication. It also produced the [competition trailer](https://www.youtube.com/watch?v=TwgUoIZ4aZU) under the owner's direction: it captured gameplay and live QNX runs from isolated QA profiles, typeset the source and terminal excerpts, and edited and mastered the video. The trailer has no narration, synthetic voice, or generated imagery.
- ElevenLabs generated the soundtrack and sound effects, which the owner selected. The trailer reuses the same approved soundtrack; no audio was generated for it.

All gameplay, execution, and evaluation run locally without LLM inference or an AI service account.

The game draws design inspiration from Zachtronics. Axiom Systems is fictional. KERNEL PANIC is an independent project.

## License

The original software and documentation are under the [MIT License](LICENSE). The ElevenLabs music and sound effects in the game and the trailer have separate terms and are not covered by the MIT License. Obtain QNX, the SDK, and any target environment directly from their providers. [Asset licenses](ASSET_LICENSES.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)
