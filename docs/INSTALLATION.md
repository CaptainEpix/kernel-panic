# Installation, configuration, and recovery

## Supported and tested setup

The native release checks use Windows 10 22H2 (build 19045), Python 3.12.10, Windows OpenSSH 9.5p2, QNX SDP 8.0.0, and a one-vCPU QNX 8.0.0 x86-64 guest on VMware Workstation Pro 26.0.1 with a private host-only network. Python 3.10 is the application minimum. Python's standard library and a current Web Audio-capable browser provide the runtime. Node.js is optional for JavaScript tests.

QEMU, physical targets, and Linux native development are unverified release configurations. The SSH transport can reach an existing compatible target, independent of its VM lifecycle. The official QNX QSTI for QEMU targets Ubuntu 22.04/24.04, and this project makes no Windows QEMU claim. Keep existing Windows hypervisor and security features enabled. [QNX downloads and setup](https://www.qnx.com/getqnx)

## Connect an existing QNX target

1. Obtain and activate [QNX SDP 8.0 directly from QNX](https://www.qnx.com/getqnx). The build uses the installed `qcc` and its `gcc_ntox86_64` variant. Initialize the SDP environment with the vendor's script or configure the installed compiler path and `QNX_SDP_HOME`.
2. Boot a compatible QNX 8.0 x86-64 target. Provide a reachable OpenSSH server on a private network, a key accepted by the target account, and a private `known_hosts` file containing the verified guest host key. The host requires `ssh` and `scp` on `PATH`. The configured account must be able to use the scheduler settings and POSIX/QNX IPC facilities in the workloads and write under `remote_base_dir`.
3. Create a machine-local configuration from the template.

   ```powershell
   New-Item -ItemType Directory -Force .local | Out-Null
   Copy-Item config\phase0.example.json .local\phase0.json
   ```

   Replace `target_host`, `target_user`, `identity_file`, and `known_hosts_file` with your target's private settings. Set `qcc` to an absolute compiler path or leave `qcc` if it is on `PATH`. The template host is a documentation address. When the target is already booted and managed externally, the build, smoke test, and application do not need the VMware lifecycle command or VM path. Leave the local config untracked, or point `KERNEL_PANIC_CONFIG` to a private external file.
4. Build the native tools and run the smoke test from the repository root.

   ```powershell
   python scripts\phase0.py --config .local\phase0.json build
   python scripts\phase0.py --config .local\phase0.json run
   python scripts\system_plan.py build --config .local\phase0.json
   scripts\launch_game.cmd
   ```

   `build` cross-compiles the QNX hello, IPC and commissioning tools. The smoke test verifies target identity and performs real native hello and two-client IPC work. Read its output and confirm successful client replies and cleanup. A separate command builds the construction executor. The workstation cross-builds and deploys the appropriate native runner when required. Open the printed `http://127.0.0.1:8765/` URL.

## Use the tested VMware setup

Install VMware Workstation separately and set `vmware_vmx` and `vmrun` in the local config for your licensed guest. The optional lifecycle and inventory commands are:

```powershell
python scripts\phase0.py --config .local\phase0.json check
python scripts\phase0.py --config .local\phase0.json vm-start
```

`check` inventories host tools and configuration. It also reports the availability of optional VM tools. `vm-start` boots or reuses the configured VM and waits for verified QNX identity. If you already have an independently managed target, use the smoke test to verify it. QNX SDP files, target images, activation data, VMware files, and compiled native binaries are obtained or built separately. [QNX license options](https://qnx.software/en/developers/get-started/qnx-everywhere/licensing)

## Profiles and host tests

Separate writable checkouts have separate `.local/game/` and `.local/game_v2/` state. To use the same guest from several checkouts, run one workload at a time and point `KERNEL_PANIC_GAME_V2_PENDING_RUNS` and `KERNEL_PANIC_GAME_V2_RECOVERY` to the same private registries. The bundled audio is local, and browsers may require a click before playing. Audio and the recorded demo need no QNX connection.

```powershell
python -m unittest discover -s tests
node --test tests/test_audio.js tests/test_campaign_navigation.js tests/test_execution_graph.js tests/test_work_orders.js
```

[Offline quick start](EVALUATOR_QUICK_START.md#recorded-demonstration) · [Verification](VERIFICATION.md)

## Recovery

1. Check the network, target identity, SSH key, and pinned host key before running again.
2. If QNX is managed by VMware, use `vm-start` to wait for the target identity checks.
3. If v2 cleanup remains unverified, use `python scripts\system_plan.py recover-run --help` to recover the exact pending run ID. Keep that recovery record. Do not kill unrelated processes or delete a pending record to force a retry.
4. Inspect local evidence beneath `artifacts/` if a case returns no verdict. An unavailable target does not count as a failed engineering design. Once all native work has completed, `python scripts\phase0.py --config .local\phase0.json vm-stop` stops the configured VMware target if desired.
