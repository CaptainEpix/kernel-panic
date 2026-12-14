# Evaluator quick start

KERNEL PANIC is a native QNX engineering puzzle game. The offline recordings
are genuine historical QNX results, clearly labeled as demos; replay is
read-only and never grants campaign credit. To play and certify assignments,
the evaluator needs their own compatible, licensed QNX 8.0 installation and
configured QNX target.

## Offline demonstration

1. Install Python 3.10 or later on Windows.
2. Clone the repository or extract the source ZIP to a writable directory.
3. Run `scripts\launch_game.cmd`.
4. Open the printed `http://127.0.0.1:8765/` address.
5. On first launch, choose **Open workstation without guidance** and accept the
   initial Work Order. Select a recording marked **Demo** from Local Recordings and choose **Load
   recording**. Use **Return to design** to restore the current draft.

This mode makes no SSH connection, launches no native workload, and cannot
change assignment availability or personal records.

## Native gameplay

1. Install QNX SDP 8.0 and accept the license directly with QNX. Install
   VMware Workstation separately and create or obtain a private QNX 8.0 x86-64
   guest. See [installation and setup](INSTALLATION.md).
2. Ensure Windows OpenSSH Client is available. The target must be reachable
   over a private host-only network, with noninteractive SSH/SCP authentication
   and a pinned `known_hosts` entry.
3. Copy `config\phase0.example.json` to `.local\phase0.json` and replace every
   example path/address/key with the evaluator's own values. Set `qcc` to the
   installed x86-64 QNX compiler executable (or ensure it is on `PATH`), and
   configure the private VMware and SSH values. Keep this file out of Git and
   do not send it with a bug report.
4. Run the bounded diagnostic:

   ```powershell
   python scripts\phase0.py --config .local\phase0.json check
   ```

   Exit code `0` means the required host tools and target configuration are
   present; `2` means the structured inventory found missing prerequisites.
   This inventory does not prove the VM is currently reachable. `vm-start`
   performs bounded QNX 8.0 identity verification.
5. Run the native smoke test:

   ```powershell
   python scripts\phase0.py --config .local\phase0.json vm-start
   python scripts\phase0.py --config .local\phase0.json build
   python scripts\phase0.py --config .local\phase0.json run
   ```

   The run must report verified QNX 8.0 target identity, the original hello
   output, successful results from both IPC clients, and confirmed cleanup.
6. Launch `scripts\launch_game.cmd`, select an available order, and use Run
   for a provisional single-case experiment. Use Certify only after the design
   is ready; certification executes all required trusted cases and is the only
   mode eligible to unlock the next order.

If the target is unreachable, use the `check` report and follow the recovery
steps in [installation and setup](INSTALLATION.md). Do not use a recorded
result to diagnose an actual target or claim that native execution occurred.
