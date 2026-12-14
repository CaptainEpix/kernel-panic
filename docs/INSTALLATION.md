# Install KERNEL PANIC

Choose one path. **A** is the fastest way to see a genuine QNX run. **B** connects a target you already use. **C** walks through vendor installation on Windows before returning to B.

| Path | You need |
| --- | --- |
| [A. Recorded demonstration](#a-recorded-demonstration) | Python 3.10 or later and a browser. |
| [B. Existing QNX target](#connect-an-existing-qnx-target) | Python, a browser, OpenSSH Client, an activated QNX SDP 8.0 with the x86-64 compiler, and a running private QNX 8.0 x86-64 target. |
| [C. Complete guided Windows installation](#c-complete-guided-windows-installation) | A 64-bit Windows development PC, access to the official vendor installers, and space for the SDK and VM. |

## Get the source

- **Without Git**: Open the [KERNEL PANIC repository](https://github.com/CaptainEpix/kernel-panic), choose **Code > Download ZIP**, and use **Extract All** in File Explorer. Open the extracted folder containing `Setup-KernelPanic.cmd`. Use a writable directory such as `Documents/Kernel Panic`. Spaces are supported.
- **With Git**: Run these commands in PowerShell.

  ```powershell
  git clone https://github.com/CaptainEpix/kernel-panic.git "Kernel Panic"
  Set-Location "Kernel Panic"
  ```

The source archive with integrated audio is about 19 MiB compressed. The tested development stack is Windows 10 22H2 x64, Python 3.12.10, Windows OpenSSH 9.5p2, QNX SDP and QNX OS 8.0.0, and VMware Workstation Pro 26.0.1 with one guest CPU. Windows 11 is also listed by QNX for current release components. A clean Windows 11 installation, physical target, and QEMU were outside game installation verification. Optional development tools include Git, Node.js, FFmpeg, and WSL. [QNX SDP release notes](https://www.qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/8.0.5_prod_release_notes/8.0.5_rn.html)

## A. Recorded demonstration

1. Install Python if needed using [the Python instructions below](#install-python-and-openssh).
2. Double-click **Launch-Demo.cmd**. From PowerShell, run `./Launch-Demo.cmd`. If a browser does not open, copy the printed address. It is a local loopback URL with an available port.
3. Select **First Shift**, **Critical Section**, or **Special Delivery** by Work Order and choose **Play**. Use **Pause**, **Step**, or the scrubber to follow worker lanes. **Event recorder** shows exact recorded timestamps.
4. Close the terminal with **Ctrl+C** when finished.

With Python already installed on another host, run `python scripts/recorded_demo.py` from the checkout. Use `--no-browser` to print the URL for manual opening. The viewer plays genuine historical application events. It has no native execution, profile, saved design or certification routes. Gameplay audio is available in the full workstation.

## Connect an existing QNX target

1. Start your compatible target. Have its private IPv4 address or resolvable hostname, SSH port, user, dedicated identity file, and pinned `known_hosts` file ready. On the guest console, `uname -s`, `uname -r` and `uname -p` should report `QNX`, an `8.0.x` release, and `x86_64`. Use one target CPU for the controlled scheduling lessons. Ensure the account can launch workloads with explicit FIFO priorities, use POSIX mutexes and native IPC, transfer files with OpenSSH SCP/SFTP, and write under its dedicated `/tmp` path. See [Pin the guest SSH key](#pin-the-guest-ssh-key) if this is a new target.
2. Double-click **Setup-KernelPanic.cmd**, choose **2**, and follow the prompts. For the SDP root, use the directory containing `qnxsdp-env.bat`, such as `C:/Users/you/qnx800`. Enter your key's **file path**. If you already manage the VM or physical target, leave the VMware path empty. The default deployment directory is `/tmp/kernel-panic`. Use a dedicated directory for this game installation.
3. Setup writes `.local/phase0.json` once, checks pinned SSH and target identity, builds the commissioning and construction executors, and runs the QNX hello and two-client IPC smoke test. Expect **Native gameplay verified** only after cleanup is verified. Choose **Launch** when offered or run `./Launch-KernelPanic.cmd` later. Choose **Begin training** on a fresh game profile.
4. If setup stops for a missing prerequisite, finish that stage and run the same menu entry again. Existing configuration and profiles are kept. Use `./Diagnose-KernelPanic.cmd` for a sanitized status report. The report masks local paths, raw SSH output, credentials, and license values.

Existing environments can use the same commands directly. In these examples `python` means Python 3.10 or later. Use `py -3` if that is the installed launcher.

```powershell
python scripts/judge_setup.py configure
python scripts/judge_setup.py verify
python scripts/judge_setup.py diagnose
./Launch-KernelPanic.cmd
```

An existing external config can be selected with `--config "C:/private/qnx-lab.json"` on the setup tools or `KERNEL_PANIC_CONFIG`. The existing `./scripts/launch_game.cmd` still launches the workstation at `http://127.0.0.1:8765/` with the default or inherited config.

The existing native commands remain available. Run these from the checkout root with the target awake.

```powershell
python scripts/phase0.py --config .local/phase0.json build
python scripts/system_plan.py build --config .local/phase0.json
python scripts/phase0.py --config .local/phase0.json run
```

For a manually managed VMware guest, start it through Workstation. If you supplied both `vmware_vmx` and `vmrun`, you may explicitly run `python scripts/phase0.py --config .local/phase0.json vm-start` before verifying. Use `vm-stop` only for that configured guest after all jobs and cleanup have finished.

## C. Complete guided Windows installation

### Install Python and OpenSSH

1. From [Python downloads for Windows](https://www.python.org/downloads/windows/), select a supported 64-bit Windows installer. Python 3.12 is the tested line. Open the downloaded installer and select **Add python.exe to PATH** if offered, then **Install Now**. Open a new terminal and check `py -3 --version` or `python --version`. On systems with Microsoft WinGet, the optional command is `winget install --exact --id Python.Python.3.12 --source winget`; review the package prompt. The launcher can also find registered Python installations outside PATH.
2. Run `ssh -V` and `Get-Command scp.exe`. If missing, open **Settings**, search for **Optional features**, choose **Add/View features**, select **OpenSSH Client**, and install it. The alternative from an administrator PowerShell window is `Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0`. Open a fresh terminal to check again. The Windows computer only needs the client. [Microsoft OpenSSH installation](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse)

### Acquire and activate the SDK

1. Open [Get QNX](https://www.qnx.com/getqnx), create or sign into myQNX, and request the applicable **QNX Everywhere / QNX SDP 8.0** license. Use the license assignment or activation instructions in the myQNX account. Enter your credentials only in the vendor interface. [QNX license options](https://qnx.software/en/developers/get-started/qnx-everywhere/licensing)
2. Download **QNX Software Center 2.0 – Windows Hosts** from the [QNX Software Center download page](https://www.qnx.com/download/group.html?programid=29178). You can keep downloads in any private folder. Compare the installer to the vendor-published hash for that exact build. If shown as SHA-256, compare with `Get-FileHash -LiteralPath 'C:/Downloads/qnx-setup.exe' -Algorithm SHA256` using the actual filename. Optionally run the project's `./scripts/Check-VendorInstaller.ps1` from a PowerShell terminal with the actual installer filename and the SHA-256 value published by the vendor. The checker verifies known publisher and product metadata when available and never launches installers. If verification is inconclusive, recheck against the official vendor source before opening it.
   ```powershell
   $installer = Read-Host 'Path to the downloaded QNX installer'
   $vendorSha = Read-Host 'SHA-256 from the official QNX download page'
   ./scripts/Check-VendorInstaller.ps1 -Path $installer -Product QNX -VendorSha256 $vendorSha
   ```

3. Open the verified installer yourself, review the agreement, install, and open **QNX Software Center**. Sign in and confirm the license appears or activate it using QSC's license management screen. The vendor's unattended install accepts the EULA automatically. This setup uses interactive vendor installation. [QSC installation options](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.inst_larg_org/topic/create_headless_installation_windows.html)
4. In QSC choose **Add Installation** and select **QNX Software Development Platform 8.0** from the licensed products. Select Windows host tools and x86-64 target components. Include `qcc`, the x86-64 GCC variant, and image-generation components for a VMware target. Review QSC's package and disk estimates before installation. Use a distinct SDK directory and preserve existing installed versions. Baseline and component availability depend on the license and selected patch set. The exact QSC CLI product selection for this licensed account was not independently verified, so the guide uses the product wizard. [QNX SDP installation wizard](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/install_qnx_sdp.html)
5. In **Command Prompt** rather than PowerShell, initialize and confirm the actual compiler. Substitute the directory selected in QSC.

   ```cmd
   call "%USERPROFILE%\qnx800\qnxsdp-env.bat"
   qcc -Vgcc_ntox86_64 --version
   mkqnximage --help
   ```

### Create a private VMware target

1. Acquire **VMware Workstation Pro for Windows** from the [Broadcom Support Portal](https://support.broadcom.com/). Verify publisher/signature or vendor checksum before opening the installer. Keep Windows Hyper-V, WSL, Docker and security settings as configured. In Workstation, keep the QNX guest on a host-only network such as **VMnet1**.
2. Generate an **x86-64 VMware QNX OS image** locally from your licensed SDP. The official tool creates the VMX and virtual disk from installed packages. Create a new directory outside the source tree. In the same Command Prompt initialized above, run:

   ```cmd
   mkdir "%USERPROFILE%\QNX VMs\Kernel Panic"
   cd /d "%USERPROFILE%\QNX VMs\Kernel Panic"
   mkqnximage --type=vmware --arch=x86_64 --hostname=kp-qnx --build
   ```

   If the build reports missing imaging packages, add the requested reference-image and target components through QSC and repeat in the same dedicated directory. Open the generated `local\vmware_files\vmware.vmx` in Workstation (**File > Open**). If your patch set lays it out differently, use `dir /s /b *.vmx` in the new image directory to find it. Keep the generated virtual disk attached. [QNX mkqnximage utility](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html)
3. Before powering on, open **VM > Settings**. Set **Processors** to one processor and one core, and **Network Adapter** to **Host-only** with **Connect at power on**. Keep the image's generated memory and disk settings unless Workstation or QNX reports a specific requirement. The native acceptance target used one vCPU. The minimal fresh-image memory, disk footprint and unattended VM build were not measured. Keep the guest off external networks. QNX documents default accounts on generated images. Change any default passwords that you retain while the guest remains on the private network. [Generated image access and defaults](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html)
4. Boot and read the guest console. Run `ifconfig -a` on the guest to find its private IPv4 address, and `uname -s; uname -r; uname -p` for identity. Confirm the guest includes and runs `sshd` and accepts SCP/SFTP. Use a dedicated SSH identity and verify the host key as shown below. For a custom image, use the QNX image tooling and your administrator's procedure to install and start its SSH service. No inbound Windows or router firewall rule is needed.
5. Return to [Path B](#connect-an-existing-qnx-target). Use **Diagnose or repair** to identify problems, then choose **Connect an existing QNX target**.

### Pin the guest SSH key

1. On Windows, if there is no dedicated key, create one below. `ssh-keygen` prompts before replacing any existing key. Choose a different filename if one already exists. The project's strict unattended SSH transport cannot prompt for a passphrase or use an agent, so use a dedicated locally protected key supported by that transport. Limit it to your isolated guest.

   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE/.ssh" | Out-Null
   $labKey = "$env:USERPROFILE/.ssh/kernel-panic-ed25519"
   if (!(Test-Path -LiteralPath $labKey) -and !(Test-Path -LiteralPath "$labKey.pub")) {
       ssh-keygen -t ed25519 -f $labKey
   }
   Get-Content -LiteralPath "$labKey.pub"
   ```

2. On the private guest console, sign in as the intended account and add the **public** line to that account's `~/.ssh/authorized_keys`, preserving any existing entries. Use `mkdir -p ~/.ssh`, `chmod 700 ~/.ssh`, edit with `vi ~/.ssh/authorized_keys`, then `chmod 600 ~/.ssh/authorized_keys`. Fingerprint the guest host key using the configured public host-key file, for example `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. If your guest uses a different `HostKey`, use the corresponding public file and algorithm.
3. In PowerShell, read the key advertised at the private address. Compare the output fingerprint with the guest console before you copy the candidate to a new trusted file. Change the port if necessary. OpenSSH will use `[address]:port` entries for nondefault ports.

   ```powershell
   $qnxAddress = Read-Host 'Private QNX address'
   $qnxPort = 22
   $candidateKey = "$env:TEMP/kernel-panic-hostkey-$([guid]::NewGuid()).txt"
   ssh-keyscan -p $qnxPort -t ed25519 $qnxAddress | Set-Content -LiteralPath $candidateKey -Encoding ascii
   ssh-keygen -lf $candidateKey
   ```

   After an exact fingerprint match, copy the candidate to an unused filename such as `$env:USERPROFILE/.ssh/kernel-panic-known-hosts`. Enter that path and the private identity path in Setup. On a key change, confirm a legitimate rebuild or key rotation at the guest console before pinning the new key. The game always uses strict verification. [Microsoft OpenSSH key management](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)

## Recovery

| Symptom | Action |
| --- | --- |
| The launcher cannot find Python | Install 3.10+ or run the Python entry point from your explicitly selected interpreter. Reopen the terminal after installation. |
| SDP exists but compiler fails | In Command Prompt run the SDK's real `qnxsdp-env.bat` and `qcc -Vgcc_ntox86_64 --version`. Check QSC activation and x86-64 components. Specify the actual SDK root if detection misses it. |
| PowerShell blocks a downloaded script | Extract the ZIP, inspect the source, and if Windows marked the project scripts as downloaded, individually unblock trusted setup scripts through **Properties > Unblock**. You can also use the Python commands above from an existing terminal. |
| Target times out | Boot the guest, check `ifconfig -a`, host-only adapter and SSH service. Confirm the port from the host with `Test-NetConnection -ComputerName <address> -Port <port>`. |
| Unknown host key or authentication denied | Check the fingerprint and that the selected user's public key is in its private guest account. Avoid placing secret material in diagnostics. |
| Compiler and SSH work, but the run has no verdict | Check explicit FIFO priority, deployment write/execute access, and SFTP support. Inspect your local smoke evidence under `artifacts/runs`. Infrastructure failures award no campaign credit. |
| Pending v2 cleanup | Use `python scripts/system_plan.py recover-run --help` and recover the exact pending run ID. Preserve the record and verify completion before retrying. |
| Workstation address in use | Reuse the open local workstation or close its terminal after all jobs finish. For another checkout, use `./scripts/launch_game.cmd --port 8766`. |

Each checkout has its own `.local/game/` and `.local/game_v2/` profiles. If two checkouts use the same guest, run one workload at a time and share the private pending and recovered registries through `KERNEL_PANIC_GAME_V2_PENDING_RUNS` and `KERNEL_PANIC_GAME_V2_RECOVERY`. Browsers may require interaction before game audio starts.

[Evaluator quick start](EVALUATOR_QUICK_START.md) · [Verification](VERIFICATION.md) · [Deployment assessment](DEPLOYMENT_ASSESSMENT.md)
