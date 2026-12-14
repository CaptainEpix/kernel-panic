# Installation, configuration, and recovery

## Supported and tested setup

The fully exercised native development setup is Windows 10 22H2 (build 19045),
QNX SDP 8.0.0, VMware Workstation Pro 26.0.1, a one-vCPU/1024-MiB QNX 8.0 x86-64
guest on a private host-only network, Python 3.12.10, and Windows OpenSSH
9.5p2. These are the versions recorded for this project; they are not minimum
versions guaranteed to work. A separate clean Windows machine has not been
tested. Other Windows versions, hypervisors, and guest configurations are
unverified.

QEMU is not a tested release target. The transport uses SSH/SCP and is
independent of the hypervisor, but this does not establish that the official
QNX QSTI for QEMU, Windows QEMU, or QEMU VM lifecycle is supported. Do not
disable Hyper-V, WSL2, Windows Hypervisor Platform, Docker Desktop, or host
security features to use this project.

## Host-only demonstration

Install Python 3.10 or later. The runtime uses the standard library. Clone the
repository or extract the source ZIP, then run:

```powershell
scripts\launch_game.cmd
```

Open the printed loopback URL. The curated commissioning demos replay locally
without an SDK or a running target. Campaign credit requires native certification.

## Native prerequisites

The evaluator must independently obtain and install QNX SDP 8.0 under the
license terms offered by QNX, plus VMware Workstation (or another separately
configured native QNX target). The project does not contain any QNX SDK,
target image, license, generated executable, or VMware disk. The QNX toolchain
must be initialized using its installed environment scripts; the host harness
locates the compiler and invokes the documented x86-64 target variant.

Configure the target with a private host-only network, a reachable SSH server,
and key-based noninteractive SSH/SCP access. Generate or obtain the guest and
host keys through the normal secure setup process. Pin the guest host key in a
private known-hosts file; do not disable host-key checking.

## Machine-local configuration

Copy the placeholder template and edit it locally:

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
Copy-Item config\phase0.example.json .local\phase0.json
```

Set `qcc` to the installed x86-64 QNX compiler executable (or ensure `qcc` is
available on `PATH`), and set `vmrun`, `vmware_vmx`, `target_host`,
`target_user`, `identity_file`, and `known_hosts_file` for the evaluator's
machine. `target_host` must be the private guest address. The build harness
initializes the SDK through `qnxsdp-env.bat`, found from `QNX_SDP_HOME` or the
configured compiler's SDK location. Keep the private config and key files
outside version control; `.local/` is ignored. Alternatively, set
`KERNEL_PANIC_CONFIG` to a private external JSON configuration file. Never put
credentials or a real guest address into the example template or public issue
reports.

For isolated play, use a separate writable source checkout. By default, v1
progress and designs live under `.local/game/` and v2 state lives under
`.local/game_v2/`. When multiple checkouts use the same QNX guest, run one
native workload at a time and point `KERNEL_PANIC_GAME_V2_PENDING_RUNS` and
`KERNEL_PANIC_GAME_V2_RECOVERY` to the same private registries for that guest.

The native harness accepts bounded command, readiness, shutdown, and workload
timeouts from the config. It verifies QNX 8.0 identity before deployment and
again for each native job. It uses run-scoped remote process records; cleanup
failure blocks further native work until the documented `recover-run` command
confirms cleanup for the exact run ID.

## Diagnostics and native smoke test

From the repository root:

```powershell
python scripts\phase0.py --config .local\phase0.json check
python scripts\phase0.py --config .local\phase0.json vm-start
python scripts\phase0.py --config .local\phase0.json build
python scripts\phase0.py --config .local\phase0.json run
python scripts\system_plan.py build --config .local\phase0.json
```

`check` returns bounded structured JSON for required host tools and target
configuration; it does not prove the guest is running or reachable. `vm-start`
performs bounded VM startup/readiness and QNX 8.0 identity checks. A nonzero
result identifies the failed stage. `build` cross-compiles the original Phase
0 hello and IPC programs. The final command cross-builds the v2 executor. The Phase 0 `run` command
deploys and executes those programs on QNX and writes local evidence beneath
`artifacts/runs/`. The `native_execution`, `target_identity`, actual program
output, and `cleanup_confirmed` fields must support the result; host tests or
fixtures are not native evidence.

To check the graphical API and host contracts without a native target:

```powershell
python -m unittest discover -s tests -v
node --test tests/test_campaign_navigation.js tests/test_execution_graph.js tests/test_work_orders.js
```

Node.js is needed only for the JavaScript test command. The included tests exercise
host behavior. Use the native smoke test and verified recordings to inspect QNX
execution. [Verification](VERIFICATION.md)

## Recovery

1. Run `check` and read the first failed readiness item.
2. Confirm VMware reports the intended guest powered on, the host-only address
   is current, and TCP/SSH is reachable without an interactive password prompt.
3. Confirm the configured key and pinned `known_hosts` file match the target.
4. Run `vm-start` to wait for bounded QNX 8.0 identity verification. Do not
   replace identity checks with a ping or a host-side mock.
5. If a prior v2 run reports cleanup as unverified, use
   `python scripts\system_plan.py recover-run --help` and recover only the
   exact pending run ID. Do not delete the pending-run record or kill unrelated
   target processes.
6. Inspect that run's local evidence directory and logs before retrying. If
   the configured guest cannot be reached or identity fails, stop and resolve
   the target configuration; use recordings only as clearly labeled demos.

To stop the VM intentionally, use `python scripts\phase0.py --config
.local\phase0.json vm-stop` after active native work has completed.
