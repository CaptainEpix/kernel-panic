# Evaluator quick start

## Recorded demonstration

1. Install Python 3.10 or later. Clone the repository or extract the source ZIP to a writable directory.
2. From the checkout root, run `scripts\launch_game.cmd` on Windows, or `python scripts/frontend.py` if Python is already on `PATH`. Open `http://127.0.0.1:8765/`.
3. On a fresh profile, choose **Open workstation without guidance** and **Accept Work Order**. On a returning profile, select **First Shift** on the campaign map and enter the Work Order. The direct URL is `http://127.0.0.1:8765/?assignment=assignment_01_first_shift`.
4. Under **Local Recordings**, choose an item marked **Demo** and select **Load recording**. Choose **Play** on the execution graph or inspect the Event Recorder. **Return to design** restores your draft.

The demos came from genuine QNX 8.0 runs and are included in the repository. This procedure replays recorded evidence, requires no QNX connection, executes no new native workload, and awards no campaign credit or optimization record. [Published recordings](VERIFICATION.md#recorded-demonstrations)

## Native gameplay

Install the [QNX SDP](https://www.qnx.com/getqnx) and configure a running QNX 8.0 x86-64 target you can authenticate to with pinned SSH/SCP. You can use an existing compatible target. See the [installation guide](INSTALLATION.md#connect-an-existing-qnx-target) for the private JSON configuration and smoke test.

Launch the game and choose **Begin training** for the guided lessons. **Run case** executes one trusted case on the target. **Certify all cases**, available in Evaluation, runs the full set and can award campaign credit. A failure to verify or clean up a native workload prevents certification. [Recovery](INSTALLATION.md#recovery)
