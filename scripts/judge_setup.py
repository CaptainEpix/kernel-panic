"""Guide local installation and verify the existing native deployment path."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from urllib.error import URLError
from urllib.request import urlopen

import phase0
import recorded_demo
import system_plan


ROOT = phase0.ROOT
STATE = ROOT / ".local" / "installer-verification.json"
PORT = 8765


class SetupError(RuntimeError):
    pass


def local_path(value):
    return Path(os.path.expandvars(value.strip().strip('"'))).expanduser().resolve()


def find_openssh():
    if os.name == "nt" and not all(shutil.which(tool) for tool in ("ssh", "scp")):
        path = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "OpenSSH"
        if all((path / name).is_file() for name in ("ssh.exe", "scp.exe")):
            os.environ["PATH"] = str(path) + os.pathsep + os.environ.get("PATH", "")
    return all(shutil.which(tool) for tool in ("ssh", "scp"))


def find_sdk(root=None):
    locations = [root] if root else [
        os.environ.get("QNX_SDP_HOME"),
        Path.home() / "qnx800",
        Path.home() / "qnx800sdp",
        Path("C:/qnx800"),
    ]
    if not root and (compiler := shutil.which("qcc")):
        locations.extend(Path(compiler).parents)
    for location in filter(None, locations):
        base = local_path(str(location))
        env = base / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")
        platform_host = "win64" if os.name == "nt" else "linux"
        compiler = base / "host" / platform_host / "x86_64" / "usr" / "bin" / (
            "qcc.exe" if os.name == "nt" else "qcc")
        if env.is_file() and compiler.is_file():
            return base, compiler
    return None


def qsc_available():
    if shutil.which("qnxsoftwarecenter") or shutil.which("qnxsoftwarecenter_clt"):
        return True
    roots = [Path.home(), Path(os.environ.get("ProgramFiles", "C:/Program Files")),
             Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))]
    return any((root / directory / "qnxsoftwarecenter.exe").is_file()
               for root in roots for directory in ("qnx", "qnx/qnxsoftwarecenter",
                                                   "QNX Software Center", "qnxsoftwarecenter"))


def config_fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_verification(path):
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        return state if state.get("config_sha256") == config_fingerprint(path) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def application_status():
    try:
        with urlopen(f"http://127.0.0.1:{PORT}/api/jobs/status", timeout=1) as response:
            return json.load(response)
    except (OSError, URLError, ValueError):
        return None


def target_probe(config):
    host, user, key, known = phase0.require_target_config(config)
    destination = phase0.target_destination(config, host, user)
    result = phase0.ssh_run(destination, key, known, "uname -a && uname -s && uname -r && uname -p",
                            timeout=8, operation="checking target")
    if result.returncode:
        error = (result.stderr or "").lower()
        if "host key" in error or "identification has changed" in error:
            raise SetupError("Host key mismatch or unknown key. Verify the fingerprint on the guest console.")
        if "permission denied" in error or "load key" in error:
            raise SetupError("SSH authentication failed. Check the user, key, and guest authorized_keys.")
        raise SetupError("Target unreachable. Start the guest and check its IP, SSH port and private network.")
    lines = result.stdout.splitlines()
    details = phase0.parse_target_identity("\n".join(lines[:-1]))
    if lines[-1].strip().lower() not in ("x86_64", "amd64"):
        raise SetupError("Target identity verified, but this build requires QNX x86-64.")
    return details["release"]


def config_or_error(path):
    if not path.is_file():
        raise SetupError("Native gameplay unavailable. Connect a QNX target in Setup-KernelPanic.cmd or launch the demo.")
    try:
        config = phase0.load_config(path)
        phase0.require_target_config(config)
    except phase0.Phase0Error:
        raise SetupError("Check the private target configuration, OpenSSH, identity path and known_hosts file.") from None
    return config


def create_config(path, sdk, host, port, user, identity, known, remote, vmx=None, vmrun=None):
    if path.is_relative_to(ROOT) and not path.is_relative_to(ROOT / ".local"):
        raise SetupError("Choose an ignored .local path or a private path outside the checkout.")
    if path.exists():
        raise SetupError("Configuration already exists. Reuse it, edit it privately, or select another --config path.")
    if not sdk:
        raise SetupError("SDP not detected. Enter its installation root containing qnxsdp-env.bat and qcc.")
    if host == "192.0.2.10":
        raise SetupError("Enter the actual target address shown in the guest, rather than the example address.")
    config = json.loads((ROOT / "config" / "phase0.example.json").read_text(encoding="utf-8"))
    for key in ("vmware_vmx", "vmrun", "qemu", "mkqnximage"):
        config.pop(key, None)
    if vmx or vmrun:
        if not vmx or not vmx.is_file() or vmx.suffix.lower() != ".vmx" or not vmrun or not vmrun.is_file():
            raise SetupError("Optional VMware startup needs both an existing .vmx and vmrun.exe.")
        config.update(vmware_vmx=str(vmx), vmrun=str(vmrun))
    config.update(qcc=str(sdk[1]), target_host=host, target_port=port, target_user=user,
                  identity_file=str(identity), known_hosts_file=str(known),
                  remote_base_dir=phase0.safe_remote_base(remote))
    phase0.require_target_config(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(config, file, indent=2)
        file.write("\n")


def configure(path):
    if path.is_file():
        print("Using the existing private target configuration.")
        return
    detected = find_sdk()
    prompt = "SDP root (Enter for the detected installation): " if detected else "SDP install directory: "
    root = input(prompt).strip()
    sdk = find_sdk(root) if root else detected
    host = input("Target private IPv4 address or hostname: ").strip()
    port = int(input("SSH port [22]: ").strip() or "22")
    user = input("QNX SSH user [root]: ").strip() or "root"
    identity = local_path(input("Dedicated SSH private key file path: "))
    known = local_path(input("Verified known_hosts file path: "))
    remote = input("Remote deployment directory [/tmp/kernel-panic]: ").strip() or "/tmp/kernel-panic"
    vmx_text = input("Optional VMware .vmx path, or Enter to start the target yourself: ").strip()
    vmx = local_path(vmx_text) if vmx_text else None
    vmrun = None
    if vmx:
        detected_vmrun = phase0.find_vmrun({})
        vmrun_text = input("vmrun.exe path (Enter for detected tool): ").strip()
        if vmrun_text or detected_vmrun:
            vmrun = local_path(vmrun_text or detected_vmrun)
    create_config(path, sdk, host, port, user, identity, known, remote, vmx, vmrun)
    print("Saved private target configuration.")


def diagnose(path):
    openssh = find_openssh()
    config_exists = path.is_file()
    state = read_verification(path)
    print(f"Windows and architecture: {platform.system()} {platform.version()} / {platform.machine()}")
    print(f"Python executable: {Path(sys.executable).name} {platform.python_version()}")
    print(f"OpenSSH client and SCP: {'found' if openssh else 'missing; install the Windows OpenSSH Client'}")
    print(f"QNX Software Center: {'found' if qsc_available() else 'not detected in standard locations'}")
    print(f"VMware vmrun: {'found' if phase0.find_vmrun({}) else 'not detected; optional for an existing target'}")
    print(f"Private target configuration: {'found' if config_exists else 'missing'}")
    print("Recorded demonstration available. Run Launch-Demo.cmd.")
    config = {}
    if config_exists:
        try:
            config = phase0.load_config(path)
        except phase0.Phase0Error:
            print("Private JSON is unreadable; correct the file or select another --config.")
    sdk = find_sdk()
    try:
        compiler = phase0.find_executable(config, "qcc", "qcc") or (str(sdk[1]) if sdk else None)
        cfg = {**config, "qcc": compiler} if compiler else {}
        ready = bool(compiler and (os.name != "nt" or phase0.qnx_sdk_environment_batch(cfg)))
        probe = phase0.run_qnx_tool(cfg, [compiler, "-Vgcc_ntox86_64", "--version"], 15) if ready else None
        print(f"SDP environment: {'found' if ready else 'not detected'}")
        print(f"x86-64 compiler: {'responded' if probe and probe.returncode == 0 else 'not verified'}")
    except (OSError, phase0.Phase0Error):
        print("SDP environment or compiler unavailable. Check the installation root and activation in QSC.")
    if config:
        try:
            config_or_error(path)
            release = target_probe(config)
            print(f"Target identity and pinned SSH: verified QNX {release} x86-64")
        except SetupError as error:
            print(f"Native gameplay unavailable. {error}")
        except (OSError, phase0.Phase0Error):
            print("Native gameplay unavailable. Verify SSH connectivity and QNX 8.0 x86-64 identity.")
    print(f"Native builds: {'verified' if state.get('built') else 'no current setup verification'}")
    print(f"Native smoke and cleanup: {'verified' if state.get('smoke') else 'no current setup verification'}")
    print(f"Local workstation on port {PORT}: {'responding' if application_status() is not None else 'not running'}")


def verify(path):
    find_openssh()
    config = config_or_error(path)
    fingerprint = config_fingerprint(path)
    jobs = application_status() or {}
    if (jobs.get("job") or {}).get("state") in {"queued", "running", "cancelling"}:
        raise SetupError("A local workstation job is active. Wait for its cleanup before verifying setup.")
    if jobs.get("pending_run_ids") or system_plan.pending_remote_runs():
        raise SetupError("Pending native cleanup. Follow the exact-ID recovery instructions before verifying setup.")
    phase0.write_json_state(STATE, {"config_sha256": fingerprint, "built": False, "smoke": False})
    release = target_probe(config)
    print(f"Pinned SSH and QNX {release} x86-64 identity verified.", flush=True)
    try:
        phase0.build(config)
        system_plan.build_native(config)
    except (phase0.Phase0Error, system_plan.SystemPlanError, OSError):
        raise SetupError("Native build failed. Verify the installed x86-64 compiler and active SDK license.") from None
    phase0.write_json_state(STATE, {"config_sha256": fingerprint, "built": True, "smoke": False})
    print("Native builds complete. Running QNX hello and two-client IPC smoke test…", flush=True)
    result = phase0.run_native(config, None, 0, phase0.DEFAULT_EXPECTED_RESULTS.copy())
    if not all(result.get(key) is True for key in ("passed", "native_execution", "cleanup_confirmed")):
        raise SetupError("Native smoke or cleanup was not verified. Check the private smoke artifacts and recovery guide.")
    phase0.write_json_state(STATE, {"config_sha256": fingerprint, "built": True, "smoke": True})
    cpus = (result.get("characterization") or {}).get("cpu_count")
    print("Native gameplay verified. Native hello, IPC replies and deployment cleanup passed.")
    if cpus != 1:
        print("Use one target CPU for the controlled scheduling experiments.")


def launch(path, no_browser=False):
    find_openssh()
    config = config_or_error(path)
    target_probe(config)
    if not read_verification(path).get("smoke"):
        print("This configuration has no installer smoke-test record. Use Setup to verify native builds and cleanup.")
    env = {**os.environ, "KERNEL_PANIC_CONFIG": str(path)}
    command = [sys.executable, str(ROOT / "scripts" / "frontend.py")]
    if not no_browser:
        command.append("--open-browser")
    return subprocess.call(command, env=env, cwd=ROOT)


def menu(path):
    while True:
        print("\nKERNEL PANIC setup\n1. Recorded demonstration\n2. Connect an existing QNX target"
              "\n3. Complete guided Windows installation\n4. Diagnose or repair\n5. Exit")
        choice = input("Choose 1–5: ").strip()
        try:
            if choice == "1":
                recorded_demo.main([])
            elif choice == "2":
                find_openssh()
                configure(path)
                verify(path)
                if input("Launch now? [Y/n]: ").strip().lower() != "n":
                    launch(path)
            elif choice == "3":
                subprocess.Popen(["notepad.exe", str(ROOT / "docs" / "INSTALLATION.md")])
                print("Follow Path C. Return here after vendor installation and target startup, then choose 2.")
            elif choice == "4":
                diagnose(path)
            elif choice == "5":
                return 0
        except SetupError as error:
            print(error)
        except (phase0.Phase0Error, system_plan.SystemPlanError, OSError, ValueError):
            print("Setup could not complete. Check supplied paths and values, then consult the installation guide.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("menu", "demo", "configure", "verify", "diagnose", "launch"))
    parser.add_argument("--config", type=local_path,
                        default=local_path(os.environ.get("KERNEL_PANIC_CONFIG", str(phase0.DEFAULT_CONFIG))))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "demo":
            return recorded_demo.main(["--no-browser"] if args.no_browser else [])
        if args.action == "menu":
            return menu(args.config)
        if args.action == "launch":
            return launch(args.config, args.no_browser)
        if args.action == "configure":
            find_openssh()
        {"diagnose": diagnose, "configure": configure, "verify": verify}[args.action](args.config)
    except SetupError as error:
        print(error, file=sys.stderr)
        return 2
    except (phase0.Phase0Error, system_plan.SystemPlanError, OSError, ValueError, EOFError):
        print("Setup could not complete. Check supplied paths, connectivity and the installation guide.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
