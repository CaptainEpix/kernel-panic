# Evaluator quick start

## Recorded demonstration

1. [Download or clone the source](INSTALLATION.md#get-the-source) and install Python 3.10 or later.
2. Double-click **Launch-Demo.cmd** on Windows, or run `python scripts/recorded_demo.py` from an existing terminal. Open the printed local URL if the browser does not open.
3. Pick a Work Order and press **Play**. Use **Step** or **Event recorder** to inspect exact timestamps.

The demo plays genuine historical QNX 8.0 evidence in a read-only viewer. It needs no SDK, license, or target, and cannot award campaign credit or optimization records. The normal workstation also retains its **Local Recordings** control. [Published recordings](VERIFICATION.md#recorded-demonstrations)

To build or review the static GitHub Pages preview, use the [static export instructions](DEPLOYMENT_ASSESSMENT.md#hosted-recorded-preview).

## Native gameplay

Run **Setup-KernelPanic.cmd** and choose **Connect an existing QNX target** if you already have the SDK and an independently managed QNX 8.0 x86-64 target. The installer verifies pinned SSH, builds the native programs and runs a hello and two-client IPC smoke test. For installation from scratch, follow the [complete guided Windows path](INSTALLATION.md#c-complete-guided-windows-installation).

After setup, run **Launch-KernelPanic.cmd** or use the existing `./scripts/launch_game.cmd` workflow. Choose **Begin training**. **Run case** executes one trusted case on the target. **Certify all cases** in the Evaluation window tests the full contract and can award campaign credit. Unverified native results or cleanup failures cannot certify a design.

[Connect an existing target](INSTALLATION.md#connect-an-existing-qnx-target) · [Recovery](INSTALLATION.md#recovery) · [Hands-on QNX codelab](tutorials/priority-inheritance.md)
