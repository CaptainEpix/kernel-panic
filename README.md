# KERNEL PANIC

**An engineering puzzle game built around real QNX execution.** Design systems in the Axiom Systems workstation, watch the recorded behavior, and certify designs against customer work orders.

The campaign has fourteen assignments and 43 trusted test cases. Three commissioning exercises teach scheduling, mutex priority inheritance, and separate-process synchronous IPC. Three qualification orders introduce graphical system construction. Eight independent field contracts extend those tools through publication sequencing, startup dependencies, shared storage, and multi-stage message routing.

Run a single test case to watch the recorded QNX events on the schematic and execution graph. **Certify all cases** in Evaluation checks the same design against every required case. Certification requires complete, verified target evidence. Recorded runs remain read-only and never unlock progress.

## Try it

The source bundle includes genuine historical QNX recordings for offline use. The Local Recordings list labels them **Demo**. Replay can be inspected without starting a native job or changing campaign credit.

1. Install Python 3.10 or later on Windows.
2. Clone this repository or extract its source ZIP to a writable folder.
3. Run `scripts\launch_game.cmd` and open the loopback URL printed in the console.
4. Choose a recorded demo or follow the native configuration steps in the [evaluator quick start](docs/EVALUATOR_QUICK_START.md).

The web backend binds to `127.0.0.1` only. It needs no Internet connection and has no arbitrary command or source-code execution endpoint.

## Native play

Native gameplay requires your own QNX SDP 8.0 installation and licensed QNX target. The tested setup uses Windows 10 22H2, QNX SDP 8.0.0 with the `gcc_ntox86_64` target, VMware Workstation Pro 26.0.1, a host-only x86-64 QNX guest, and Windows OpenSSH. Configure the SDK, VM and SSH settings before running the commands below. [Installation and recovery](docs/INSTALLATION.md)

Run the bounded environment check, compiler build, and native Phase 0 smoke test:

```powershell
python scripts\phase0.py --config .local\phase0.json check
python scripts\phase0.py --config .local\phase0.json build
python scripts\phase0.py --config .local\phase0.json run
```

Then start `scripts\launch_game.cmd`, select an unlocked assignment, and use Run for a single-case experiment or Certify for the required campaign cases. Only complete verified native certification can unlock the next order.

## How it works

- The v1 commissioning engine uses QNX scheduling, POSIX threads/mutex protocols, and native synchronous message passing between separate processes.
- The v2 construction engine interprets a strictly validated bounded plan in native C threads, with actual QNX mutexes, channels, messages, and typed operations. It does not accept player-provided C, shell commands, or scripts.
- Python validates player designs, composes the declarative plan, starts and bounds native execution, evaluates the returned evidence against trusted puzzle contracts, and maintains local progress.
- The event recorder shows application-instrumented events, not a complete kernel scheduling trace. VMware timing is not a hard-real-time guarantee.

Run the included host tests with `python -m unittest discover -s tests -v`. With Node.js installed, run `node --test tests/test_campaign_navigation.js tests/test_execution_graph.js tests/test_work_orders.js`. The verification notes identify native and host coverage and link to recorded QNX output. [Verification](docs/VERIFICATION.md)

## Project and release notes

- [Documentation index](docs/README.md)
- [Evaluator quick start](docs/EVALUATOR_QUICK_START.md) · [Campaign](docs/CAMPAIGN_DESIGN.md) · [Architecture](docs/ARCHITECTURE.md)

## License

KERNEL PANIC’s original code, assets and documentation are available under the MIT License. QNX, VMware and other separately installed software retain their own terms. [MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
