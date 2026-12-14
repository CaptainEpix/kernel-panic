#!/usr/bin/env python3
"""Build and validate native QNX Phase 0 programs over SSH."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / ".local" / "phase0.json"
SOURCE_FILES = (
    ROOT / "native" / "hello.c",
    ROOT / "native" / "characterize.c",
    ROOT / "native" / "ipc_server.c",
    ROOT / "native" / "ipc_client.c",
    ROOT / "native" / "workload_engine.c",
)
PROTOCOL_HEADER = ROOT / "native" / "ipc_protocol.h"
DEFAULT_EXPECTED_RESULTS = [42, 49]
CLIENT_PATTERN = re.compile(
    r"^CLIENT pid=(\d+) input=(-?\d+) result=(-?\d+) ipc_roundtrip_ns=(\d+)$",
    re.MULTILINE,
)
SERVER_PATTERN = re.compile(r"^SERVER request=(\d+) input=(-?\d+) result=(-?\d+)$", re.MULTILINE)
SERVER_DISCONNECT_PATTERN = re.compile(
    r"^SERVER disconnect=(\d+) scoid=(\d+)$", re.MULTILINE
)
READY_PATTERN = re.compile(r"^READY pid=(\d+) chid=(\d+)$", re.MULTILINE)
CHARACTERIZATION_PATTERN = re.compile(
    r"^KERNEL_PANIC_CHARACTERIZATION cpu_count=(-?\d+) "
    r"monotonic_resolution_ns=(\d+) "
    r"timer_sample_count=(\d+) timer_period_ns=(\d+) "
    r"wake_min_ns=(\d+) wake_median_ns=(\d+) wake_p95_ns=(\d+) "
    r"wake_p99_ns=(\d+) wake_max_ns=(\d+)$",
    re.MULTILINE,
)
VERSION_80_PATTERN = re.compile(r"^8\.0(?:\.|$)")


class Phase0Error(Exception):
    """An expected CLI failure with an explicit exit status."""

    def __init__(
        self,
        message: str,
        exit_code: int = 2,
        stdout: str = "",
        stderr: str = "",
    ):
        super().__init__(message)
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise Phase0Error(f"cannot read config {path}: {error}") from error
    if not isinstance(value, dict):
        raise Phase0Error("config must contain a JSON object")
    return value


def find_executable(config: dict[str, Any], key: str, default: str) -> str | None:
    configured = config.get(key, default)
    if not isinstance(configured, str) or not configured.strip():
        return None
    configured = os.path.expandvars(os.path.expanduser(configured))
    candidate = Path(configured)
    if candidate.is_file():
        return str(candidate.resolve())
    return shutil.which(configured)


def get_version(executable: str | None, args: list[str]) -> dict[str, Any]:
    if executable is None:
        return {"available": False, "path": None, "version": None}
    try:
        result = subprocess.run(
            [executable, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"available": True, "path": executable, "version": None, "error": str(error)}
    output = (result.stdout + result.stderr).strip()
    return {
        "available": result.returncode == 0,
        "path": executable,
        "version": output.splitlines()[0] if output else None,
        "detail": output,
        "exit_code": result.returncode,
    }


def get_qnx_compiler_version(config: dict[str, Any], executable: str | None) -> dict[str, Any]:
    if executable is None:
        return {"available": False, "path": None, "version": None}
    try:
        result = run_qnx_tool(config, [executable, "--version"], timeout=15)
    except Phase0Error as error:
        return {"available": False, "path": executable, "version": None, "error": str(error)}
    output = (result.stdout + result.stderr).strip()
    return {
        "available": result.returncode == 0,
        "path": executable,
        "version": output.splitlines()[0] if output else None,
        "detail": output,
        "exit_code": result.returncode,
    }


def ubuntu_release() -> str | None:
    release_file = Path("/etc/os-release")
    if not release_file.is_file():
        return None
    for line in release_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("ID="):
            distribution = line.partition("=")[2].strip().strip('"')
        elif line.startswith("VERSION_ID="):
            version = line.partition("=")[2].strip().strip('"')
    if "distribution" in locals() and distribution == "ubuntu":
        return version if "version" in locals() else None
    return None


def find_vmrun(config: dict[str, Any]) -> str | None:
    executable = find_executable(config, "vmrun", "vmrun")
    if executable is not None:
        return executable
    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(variable)
            if base:
                candidate = Path(base) / "VMware" / "VMware Workstation" / "vmrun.exe"
                if candidate.is_file():
                    return str(candidate.resolve())
    return None


def windows_file_version(path: str) -> str | None:
    if os.name != "nt":
        return None
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if powershell is None:
        return None
    literal_path = path.replace("'", "''")
    command = f"(Get-Item -LiteralPath '{literal_path}').VersionInfo.ProductVersion"
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = result.stdout.strip()
    return version if result.returncode == 0 and version else None


def vmware_tool_inventory(config: dict[str, Any]) -> dict[str, Any]:
    executable = find_vmrun(config)
    if executable is None:
        return {"available": False, "path": None, "version": None, "control_plane_available": False}
    try:
        help_result = subprocess.run(
            [executable, "-h"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        list_result = subprocess.run(
            [executable, "-T", "ws", "list"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {
            "available": True,
            "path": executable,
            "version": None,
            "control_plane_available": False,
            "error": str(error),
        }
    help_output = help_result.stdout + help_result.stderr
    version_match = re.search(r"(?im)^VMware vmrun version ([^\r\n]+)", help_output)
    list_output = list_result.stdout + list_result.stderr
    count_match = re.search(r"Total running VMs:\s*(\d+)", list_output)
    return {
        "available": Path(executable).is_file() and list_result.returncode == 0,
        "path": executable,
        "version": (
            version_match.group(1).strip()
            if version_match
            else windows_file_version(executable)
        ),
        "control_plane_available": list_result.returncode == 0,
        "running_vm_count": int(count_match.group(1)) if count_match else None,
        "probe_exit_code": list_result.returncode,
    }


def inventory(config: dict[str, Any]) -> dict[str, Any]:
    qcc = find_executable(config, "qcc", "qcc")
    qemu = find_executable(config, "qemu", "qemu-system-x86_64")
    mkqnximage = find_executable(config, "mkqnximage", "mkqnximage")
    git = shutil.which("git")
    ssh = shutil.which("ssh")
    scp = shutil.which("scp")
    python = sys.executable
    os_name = platform.system()
    ubuntu_version = ubuntu_release()
    qsti_supported = os_name == "Linux" and ubuntu_version in {"22.04", "24.04"}
    tools = {
        "qnx_qcc": get_qnx_compiler_version(config, qcc),
        "qemu": get_version(qemu, ["--version"]),
        "python": get_version(python, ["--version"]),
        "git": get_version(git, ["--version"]),
        "ssh": get_version(ssh, ["-V"]),
        "scp": {"available": scp is not None, "path": scp},
        "mkqnximage": {"available": mkqnximage is not None, "path": mkqnximage},
    }
    config_ready, config_notes = target_config_status(config)
    return {
        "host": {
            "os": platform.platform(),
            "system": os_name,
            "release": platform.release(),
            "architecture": platform.machine(),
            "ubuntu_version": ubuntu_version,
        },
        "qnx_environment": {
            name: os.environ.get(name)
            for name in (
                "QNX_BASE",
                "QNX_HOST",
                "QNX_TARGET",
                "QNX_CONFIGURATION",
                "QNX_CONFIGURATION_EXCLUSIVE",
                "QCC_CONF_PATH",
            )
        },
        "tools": tools,
        "virtualization": {
            "vmware_workstation": vmware_tool_inventory(config),
            "vmware_machine": vmware_machine_configuration(config),
            "qemu_optional": tools["qemu"],
        },
        "qnx_qemu_qsti": {
            "supported_on_this_host": qsti_supported,
            "required_host_os": "Ubuntu 22.04 or Ubuntu 24.04",
        },
        "target_configuration": {"configured": config_ready, "notes": config_notes},
        "readiness": {
            "cross_compiler": tools["qnx_qcc"]["available"],
            "ssh_transport": tools["ssh"]["available"] and tools["scp"]["available"],
            "target_configured": config_ready,
        },
    }


def target_config_status(config: dict[str, Any]) -> tuple[bool, list[str]]:
    notes: list[str] = []
    host = config.get("target_host")
    user = config.get("target_user")
    identity = config.get("identity_file")
    if not isinstance(host, str) or not host.strip():
        notes.append("target_host is not set")
    if not isinstance(user, str) or not user.strip():
        notes.append("target_user is not set")
    if not isinstance(identity, str) or not identity.strip():
        notes.append("identity_file is not set")
    elif not Path(os.path.expandvars(os.path.expanduser(identity))).is_file():
        notes.append("identity_file does not exist")
    known_hosts = config.get("known_hosts_file")
    if known_hosts and not Path(os.path.expandvars(os.path.expanduser(str(known_hosts)))).is_file():
        notes.append("known_hosts_file does not exist")
    return not notes, notes


def is_qnx_80(sysname: str, release: str) -> bool:
    return sysname.strip() == "QNX" and VERSION_80_PATTERN.match(release.strip()) is not None


def parse_client_records(*outputs: str) -> list[dict[str, int]]:
    records: list[dict[str, int]] = []
    for output in outputs:
        records.extend(
            {
                "pid": int(pid),
                "input": int(value),
                "result": int(result),
                "ipc_roundtrip_ns": int(latency),
            }
            for pid, value, result, latency in CLIENT_PATTERN.findall(output)
        )
    return records


def parse_characterization(output: str) -> dict[str, int | bool]:
    match = CHARACTERIZATION_PATTERN.search(output)
    if match is None:
        raise Phase0Error("native characterization output did not match the expected format", 1)
    values = [int(value) for value in match.groups()]
    record: dict[str, int | bool] = {
        "cpu_count": values[0],
        "monotonic_resolution_ns": values[1],
        "timer_sample_count": values[2],
        "timer_period_ns": values[3],
        "wake_min_ns": values[4],
        "wake_median_ns": values[5],
        "wake_p95_ns": values[6],
        "wake_p99_ns": values[7],
        "wake_max_ns": values[8],
    }
    if record["cpu_count"] < 1:
        raise Phase0Error("native characterization could not read the online CPU count", 1)
    if record["monotonic_resolution_ns"] < 1 or record["timer_sample_count"] < 1:
        raise Phase0Error("native characterization reported invalid timer measurements", 1)
    return record


def vmware_vmx_file(config: dict[str, Any], required: bool = False) -> Path | None:
    value = config.get("vmware_vmx")
    if not isinstance(value, str) or not value.strip():
        if required:
            raise Phase0Error("set vmware_vmx in the local config to control the VMware target")
        return None
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_file():
        raise Phase0Error(f"VMware VMX file does not exist: {path}")
    return path.resolve()


def vmware_machine_configuration(config: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "vmware_vmx_path": None,
        "configured_guest_vcpus": None,
        "configured_guest_memory_mb": None,
        "configured_guest_memory_bytes": None,
    }
    path = vmware_vmx_file(config)
    if path is None:
        return record
    content = path.read_text(encoding="utf-8", errors="replace")
    cpu_match = re.search(r'(?m)^numvcpus\s*=\s*"(\d+)"\s*$', content)
    memory_match = re.search(r'(?m)^memsize\s*=\s*"(\d+)"\s*$', content)
    if cpu_match is None or memory_match is None:
        raise Phase0Error(f"VMX file does not specify numvcpus and memsize: {path}")
    memory_mb = int(memory_match.group(1))
    record.update(
        {
            "vmware_vmx_path": str(path.resolve()),
            "configured_guest_vcpus": int(cpu_match.group(1)),
            "configured_guest_memory_mb": memory_mb,
            "configured_guest_memory_bytes": memory_mb * 1024 * 1024,
        }
    )
    return record


def summarize_measurements(values: list[int]) -> dict[str, int]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)

    def percentile(percent: int) -> int:
        return ordered[((len(ordered) * percent + 99) // 100) - 1]

    return {
        "count": len(ordered),
        "min": ordered[0],
        "median": ordered[(len(ordered) - 1) // 2],
        "p95": percentile(95),
        "p99": percentile(99),
        "max": ordered[-1],
        "mean": sum(ordered) // len(ordered),
    }


def summarize_repeats(runs: list[dict[str, Any]]) -> dict[str, Any]:
    characterizations = [run["characterization"] for run in runs]
    client_latencies = [
        client["ipc_roundtrip_ns"]
        for run in runs
        for client in run["clients"]
    ]
    cpu_counts = [int(record["cpu_count"]) for record in characterizations]
    memory_sizes = [
        int(record["configured_guest_memory_bytes"])
        for record in characterizations
        if record.get("configured_guest_memory_bytes") is not None
    ]
    clock_resolutions = [int(record["monotonic_resolution_ns"]) for record in characterizations]
    return {
        "guest_configuration": {
            "cpu_count_values": sorted(set(cpu_counts)),
            "configured_guest_memory_bytes_values": sorted(set(memory_sizes)),
            "monotonic_resolution_ns_values": sorted(set(clock_resolutions)),
            "consistent_across_runs": (
                len(set(cpu_counts)) == 1
                and len(set(memory_sizes)) == 1
                and len(set(clock_resolutions)) == 1
            ),
        },
        "timer_wakeup_overrun_ns": {
            "sample_count_per_run": [int(record["timer_sample_count"]) for record in characterizations],
            "per_run_p95_summary": summarize_measurements(
                [int(record["wake_p95_ns"]) for record in characterizations]
            ),
            "per_run_max_summary": summarize_measurements(
                [int(record["wake_max_ns"]) for record in characterizations]
            ),
        },
        "ipc_roundtrip_ns": summarize_measurements(client_latencies),
    }


def compare_results(records: list[dict[str, int]], expected: list[int]) -> list[str]:
    errors: list[str] = []
    if len(records) != len(expected):
        errors.append(f"expected {len(expected)} client result(s), received {len(records)}")
    if len({record["pid"] for record in records}) != len(records):
        errors.append("client PIDs are not independent")
    for index, (record, expected_result) in enumerate(zip(records, expected), start=1):
        if record["result"] != expected_result:
            errors.append(
                f"client {index} returned {record['result']}, expected {expected_result}"
            )
        if record["result"] != record["input"] + 7:
            errors.append(f"client {index} result does not match the defined input + 7 operation")
    return errors


def verify_server_records(records: list[dict[str, int]]) -> list[str]:
    actual = sorted((record["input"], record["result"]) for record in records)
    expected = [(35, 42), (42, 49)]
    if actual != expected:
        return ["server did not log both expected native calculations"]
    return []


def verify_server_disconnect_records(records: list[dict[str, int]]) -> list[str]:
    if [record["disconnect"] for record in records] != [1, 2]:
        return ["server did not confirm both native client disconnects"]
    return []


def load_expectations(path: Path | None) -> list[int]:
    if path is None:
        return DEFAULT_EXPECTED_RESULTS.copy()
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise Phase0Error(f"cannot read expectations {path}: {error}") from error
    values = content.get("expected_results") if isinstance(content, dict) else None
    if (
        not isinstance(values, list)
        or len(values) != 2
        or any(not isinstance(value, int) or isinstance(value, bool) for value in values)
    ):
        raise Phase0Error("expectations file must contain two integer expected_results")
    return values


def run_process(command: list[str] | str, timeout: float,
                cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    display_command = (command[0] if isinstance(command, list) and command else
                       command.split(maxsplit=1)[0] if isinstance(command, str) and command else
                       "empty command")
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        stdout = captured_output(error.stdout)
        stderr = captured_output(error.stderr)
        detail = ""
        if stdout:
            detail += f"; partial stdout: {stdout.rstrip()}"
        if stderr:
            detail += f"; partial stderr: {stderr.rstrip()}"
        raise Phase0Error(
            f"command timed out after {timeout:g}s: {display_command}{detail}",
            3,
            stdout,
            stderr,
        ) from error
    except OSError as error:
        raise Phase0Error(f"could not start {display_command}: {error}") from error


def captured_output(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return value or ""


def require_success(result: subprocess.CompletedProcess[str], operation: str) -> str:
    if result.returncode != 0:
        detail = (result.stdout + result.stderr).strip()
        raise Phase0Error(f"{operation} failed (exit {result.returncode}): {detail}", 1)
    return result.stdout.strip()


def command_timeout(config: dict[str, Any]) -> int:
    value = config.get("command_timeout_seconds", 20)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > 300:
        raise Phase0Error("command_timeout_seconds must be an integer from 1 to 300")
    return value


def target_ready_timeout(config: dict[str, Any]) -> int:
    value = config.get("target_ready_timeout_seconds", 300)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > 900:
        raise Phase0Error("target_ready_timeout_seconds must be an integer from 1 to 900")
    return value


def compiler_or_fail(config: dict[str, Any]) -> str:
    compiler = find_executable(config, "qcc", "qcc")
    if compiler is None:
        raise Phase0Error("QNX qcc was not found; install/activate QNX SDP 8.0 or set qcc in config")
    return compiler


def qnx_sdk_environment_batch(config: dict[str, Any]) -> Path:
    configured_home = os.environ.get("QNX_SDP_HOME")
    if configured_home:
        candidate = Path(os.path.expandvars(os.path.expanduser(configured_home))) / "qnxsdp-env.bat"
        if candidate.is_file():
            return candidate
    compiler = Path(compiler_or_fail(config))
    for parent in compiler.parents:
        candidate = parent / "qnxsdp-env.bat"
        if candidate.is_file():
            return candidate
    raise Phase0Error(
        "could not locate qnxsdp-env.bat; set QNX_SDP_HOME or repair the configured QNX qcc path")


def run_qnx_tool(config: dict[str, Any], command: list[str],
                 timeout: float) -> subprocess.CompletedProcess[str]:
    if os.name != "nt" or (os.environ.get("QNX_HOST") and os.environ.get("QNX_TARGET")):
        return run_process(command, timeout=timeout)
    environment_batch = qnx_sdk_environment_batch(config)
    compiler_command_line = subprocess.list2cmdline(command)
    command_line = (f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /q /s /c '
                    f'""{environment_batch}" && {compiler_command_line}"')
    return run_process(command_line, timeout=timeout)


def run_qnx_compiler(config: dict[str, Any], source: Path, output: Path,
                     timeout: float) -> subprocess.CompletedProcess[str]:
    command = compiler_command(compiler_or_fail(config), source, output)
    return run_qnx_tool(config, command, timeout)


def compiler_command(compiler: str, source: Path, output: Path) -> list[str]:
    return [
        compiler,
        "-Vgcc_ntox86_64",
        str(source.relative_to(ROOT)),
        "-o",
        str(output.relative_to(ROOT)),
    ]


def build(config: dict[str, Any]) -> dict[str, Any]:
    compiler = compiler_or_fail(config)
    missing = [str(path.relative_to(ROOT)) for path in (*SOURCE_FILES, PROTOCOL_HEADER) if not path.is_file()]
    if missing:
        raise Phase0Error(f"native source file(s) missing: {', '.join(missing)}")
    build_dir = ROOT / "build"
    build_dir.mkdir(exist_ok=True)
    built: dict[str, Any] = {"compiler": compiler, "target": "gcc_ntox86_64", "executables": {}}
    for source in SOURCE_FILES:
        output = build_dir / source.stem
        result = run_qnx_compiler(config, source, output, timeout=120)
        if result.returncode != 0:
            raise Phase0Error(
                f"qcc failed for {source.name}: {(result.stdout + result.stderr).strip()}", 1
            )
        if not output.is_file():
            raise Phase0Error(f"qcc reported success but did not create {output}", 1)
        built["executables"][source.stem] = str(output)
    return built


def safe_remote_base(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith("/tmp/"):
        raise Phase0Error("remote_base_dir must be an absolute directory under /tmp")
    if not re.fullmatch(r"/tmp/[A-Za-z0-9._/-]+", value):
        raise Phase0Error("remote_base_dir contains unsupported characters")
    if any(part in {".", ".."} for part in value.split("/")):
        raise Phase0Error("remote_base_dir must not contain dot path components")
    return value.rstrip("/")


def require_target_config(config: dict[str, Any]) -> tuple[str, str, str, str | None]:
    host = config.get("target_host")
    user = config.get("target_user")
    identity = config.get("identity_file")
    if not all(isinstance(item, str) and item.strip() for item in (host, user, identity)):
        raise Phase0Error("set target_host, target_user, and identity_file in the local config")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", host) or not re.fullmatch(r"[A-Za-z0-9_.-]+", user):
        raise Phase0Error("target_host/target_user contains unsupported characters")
    target_port(config)
    identity_path = Path(os.path.expandvars(os.path.expanduser(identity)))
    if not identity_path.is_file():
        raise Phase0Error(f"SSH identity file does not exist: {identity_path}")
    ssh = shutil.which("ssh")
    scp = shutil.which("scp")
    if ssh is None or scp is None:
        raise Phase0Error("OpenSSH ssh and scp are required for target transport")
    known_hosts_value = config.get("known_hosts_file")
    known_hosts: str | None = None
    if known_hosts_value:
        known_hosts_path = Path(os.path.expandvars(os.path.expanduser(str(known_hosts_value))))
        if not known_hosts_path.is_file():
            raise Phase0Error(f"known_hosts_file does not exist: {known_hosts_path}")
        known_hosts = str(known_hosts_path)
    return host, user, str(identity_path), known_hosts


def target_port(config: dict[str, Any]) -> int:
    port = config.get("target_port", 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise Phase0Error("target_port must be an integer from 1 to 65535")
    return port


def target_destination(config: dict[str, Any], host: str, user: str) -> str:
    port = target_port(config)
    return f"{user}@{host}:{port}" if port != 22 else f"{user}@{host}"


def ssh_options(identity: str, known_hosts: str | None) -> list[str]:
    options = [
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "MACs=hmac-sha2-256",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-i",
        identity,
    ]
    if known_hosts:
        # OpenSSH parses this option a second time, after argv decoding.
        path = Path(known_hosts).resolve().as_posix()
        if '"' in path or any(ord(char) < 32 for char in path):
            raise Phase0Error("known_hosts_file contains unsupported characters")
        options.extend(["-o", f'UserKnownHostsFile="{path}"'])
    return options


def ssh_run(
    destination: str,
    identity: str,
    known_hosts: str | None,
    remote_command: str,
    timeout: float,
    operation: str = "SSH command",
    retries: int = 0,
) -> subprocess.CompletedProcess[str]:
    address, _, port = destination.partition(":")
    command = [
        shutil.which("ssh") or "ssh",
        "-n",
        *ssh_options(identity, known_hosts),
        *(["-p", port] if port else []),
        address,
        remote_command,
    ]
    for attempt in range(retries + 1):
        try:
            return run_process(command, timeout=timeout)
        except Phase0Error as error:
            if error.exit_code != 3 or attempt == retries:
                raise Phase0Error(
                    f"{operation}: {error}", error.exit_code, error.stdout, error.stderr
                ) from error
            time.sleep(0.5)
    raise Phase0Error(f"{operation}: SSH retry loop ended unexpectedly")


def parse_target_identity(output: str) -> dict[str, Any]:
    lines = output.splitlines()
    if len(lines) < 3:
        raise Phase0Error("target identity response did not contain uname -a, -s, and -r", 1)
    system_name, release = lines[-2].strip(), lines[-1].strip()
    identity = {
        "uname_a": "\n".join(lines[:-2]),
        "sysname": system_name,
        "release": release,
        "verified_qnx_8_0": is_qnx_80(system_name, release),
    }
    if not identity["verified_qnx_8_0"]:
        raise Phase0Error(
            f"target is not independently verified as QNX 8.0: {system_name} {release}", 1
        )
    return identity


def vmware_running_vmx_paths(vmrun: str, timeout: float = 15) -> list[str]:
    result = run_process([vmrun, "-T", "ws", "list"], timeout=timeout)
    output = require_success(result, "listing VMware virtual machines")
    lines = output.splitlines()
    return [line.strip() for line in lines[1:] if line.strip()]


def vmware_vmx_is_running(vmrun: str, vmx_file: Path, timeout: float = 15) -> bool:
    return vmware_vmx_in_running_paths(vmware_running_vmx_paths(vmrun, timeout), vmx_file)


def vmware_vmx_in_running_paths(paths: list[str], vmx_file: Path) -> bool:
    expected = os.path.normcase(str(vmx_file.resolve()))
    return any(os.path.normcase(os.path.abspath(path)) == expected for path in paths)


def ensure_vmware_target_started(config: dict[str, Any], startup_timeout: float = 120) -> bool:
    if not isinstance(startup_timeout, (int, float)) or isinstance(startup_timeout, bool) or startup_timeout < 1:
        raise Phase0Error("VMware startup timeout must be a positive number of seconds")
    vmx_file = vmware_vmx_file(config)
    if vmx_file is None:
        return False
    vmrun = find_vmrun(config)
    if vmrun is None:
        raise Phase0Error("VMware vmrun.exe is unavailable; set vmrun in the local config")
    started_at = time.monotonic()
    deadline = started_at + startup_timeout
    if vmware_vmx_is_running(vmrun, vmx_file, min(15, startup_timeout)):
        return False
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Phase0Error("VMware startup deadline expired while checking target state", 3)
    result = run_process(
        [vmrun, "-T", "ws", "start", str(vmx_file), "nogui"],
        timeout=remaining,
    )
    require_success(result, "starting VMware QNX target")
    return True


def wait_for_target_identity(
    destination: str,
    identity: str,
    known_hosts: str | None,
    command_limit: int,
    timeout: int,
    cancel_check: Any | None = None,
) -> tuple[dict[str, Any], str]:
    deadline = time.monotonic() + timeout
    last_error: str | None = None
    remote_command = "uname -a && uname -s && uname -r"
    while time.monotonic() < deadline:
        if cancel_check is not None:
            cancel_check()
        remaining = max(0.1, deadline - time.monotonic())
        try:
            result = ssh_run(
                destination,
                identity,
                known_hosts,
                remote_command,
                timeout=min(command_limit, 5, remaining),
                operation="waiting for QNX target identity",
            )
        except Phase0Error as error:
            if error.exit_code != 3:
                raise
            last_error = str(error)
        else:
            if result.returncode == 0:
                target_identity = parse_target_identity(result.stdout)
                return target_identity, result.stdout
            details = (result.stdout + result.stderr).strip()
            lowered = details.lower()
            if "host key verification failed" in lowered or "permission denied" in lowered:
                raise Phase0Error(f"SSH target authentication/host-key failure: {details}", 1)
            last_error = f"SSH exit {result.returncode}: {details}"
        if cancel_check is not None:
            cancel_check()
        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
    suffix = f"; last attempt: {last_error}" if last_error else ""
    raise Phase0Error(f"QNX target did not become ready within {timeout}s{suffix}", 3)


def scp_upload_many(
    sources: list[Path],
    destination: str,
    identity: str,
    known_hosts: str | None,
    remote_directory: str,
    timeout: float,
    retries: int = 1,
) -> None:
    address, _, port = destination.partition(":")
    command = [
        shutil.which("scp") or "scp",
        *ssh_options(identity, known_hosts),
        *(["-P", port] if port else []),
        *(str(source) for source in sources),
        f"{address}:{remote_directory}/",
    ]
    names = ", ".join(source.name for source in sources)
    for attempt in range(retries + 1):
        try:
            result = run_process(command, timeout=timeout)
            break
        except Phase0Error as error:
            if error.exit_code != 3 or attempt == retries:
                raise Phase0Error(
                    f"SCP upload of {names}: {error}",
                    error.exit_code,
                    error.stdout,
                    error.stderr,
                ) from error
            time.sleep(0.5)
    else:
        raise Phase0Error(f"SCP upload of {names} retry loop ended unexpectedly")
    require_success(result, f"SCP upload of {names}")


def write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")


def write_json_state(path: Path, document: Any) -> None:
    """Replace a complete local state file without exposing a partial write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def server_start_command(remote_dir: str, startup_delay: int) -> str:
    pid_file = f"{remote_dir}/server.pid"
    startup_arg = f" --startup-delay {startup_delay}" if startup_delay else ""
    child_command = (
        f"exec ./ipc_server --pid-file {shlex.quote(pid_file)}{startup_arg} "
        "> server.log 2>&1 < /dev/null"
    )
    return (
        f"cd {shlex.quote(remote_dir)} || exit 1; "
        "if [ -f server.launch ]; then "
        "echo SERVER_ALREADY_LAUNCHED; exit 0; fi; "
        ": > server.launch; "
        f"on -d /bin/sh -c {shlex.quote(child_command)}"
    )


def client_start_command(
    remote_dir: str, name: str, server_pid: int, channel_id: int, value: int
) -> str:
    pid_file = f"{name}.pid"
    log_file = f"{name}.log"
    launch_marker = f"{name}.launch"
    child_command = (
        f"exec ./ipc_client {server_pid} {channel_id} {value} "
        f"--pid-file {shlex.quote(pid_file)} "
        f"> {shlex.quote(log_file)} 2>&1 < /dev/null"
    )
    return (
        f"cd {shlex.quote(remote_dir)} || exit 1; "
        f"if [ -f {shlex.quote(launch_marker)} ]; then "
        f"echo {shlex.quote(name.upper() + '_ALREADY_LAUNCHED')}; exit 0; fi; "
        f": > {shlex.quote(launch_marker)}; "
        f"on -d /bin/sh -c {shlex.quote(child_command)}"
    )


def server_log_command(remote_dir: str) -> str:
    return f"cat {shlex.quote(remote_dir + '/server.log')} 2>/dev/null || true"


def start_vmware_target(config: dict[str, Any],
                       cancel_check: Any | None = None) -> dict[str, Any]:
    host, user, identity, known_hosts = require_target_config(config)
    vmx_file = vmware_vmx_file(config, required=True)
    vm_started = ensure_vmware_target_started(config)
    target_identity, _ = wait_for_target_identity(
        target_destination(config, host, user),
        identity,
        known_hosts,
        command_timeout(config),
        target_ready_timeout(config),
        cancel_check,
    )
    return {
        "passed": True,
        "vm_started_by_harness": vm_started,
        "vmware_vmx_path": str(vmx_file),
        "target_identity": target_identity,
    }


def stop_vmware_target(config: dict[str, Any]) -> dict[str, Any]:
    vmx_file = vmware_vmx_file(config, required=True)
    vmrun = find_vmrun(config)
    if vmrun is None:
        raise Phase0Error("VMware vmrun.exe is unavailable; set vmrun in the local config")
    if not vmware_vmx_is_running(vmrun, vmx_file):
        return {"passed": True, "already_stopped": True, "vmware_vmx_path": str(vmx_file)}

    host, user, identity, known_hosts = require_target_config(config)
    destination = target_destination(config, host, user)
    command_limit = command_timeout(config)
    target_identity, _ = wait_for_target_identity(
        destination,
        identity,
        known_hosts,
        command_limit,
        target_ready_timeout(config),
    )
    shutdown_timeout = config.get("shutdown_timeout_seconds", 180)
    if (
        not isinstance(shutdown_timeout, int)
        or isinstance(shutdown_timeout, bool)
        or shutdown_timeout < 10
        or shutdown_timeout > 600
    ):
        raise Phase0Error("shutdown_timeout_seconds must be an integer from 10 to 600")
    shutdown_result = ssh_run(
        destination,
        identity,
        known_hosts,
        "shutdown -b -S system",
        timeout=command_limit,
        operation="requesting orderly QNX shutdown",
    )
    deadline = time.monotonic() + shutdown_timeout
    unavailable_since: float | None = None
    while time.monotonic() < deadline:
        remaining = max(0.1, deadline - time.monotonic())
        try:
            probe = ssh_run(
                destination,
                identity,
                known_hosts,
                "uname -s && uname -r",
                timeout=min(command_limit, 5, remaining),
                operation="waiting for QNX shutdown",
            )
            target_available = probe.returncode == 0
        except Phase0Error as error:
            if error.exit_code != 3:
                raise
            target_available = False
        if target_available:
            unavailable_since = None
        elif unavailable_since is None:
            unavailable_since = time.monotonic()
        elif time.monotonic() - unavailable_since >= 5:
            break
        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
    else:
        raise Phase0Error(
            f"QNX target remained reachable after {shutdown_timeout}s; VMware was not powered off",
            3,
        )

    vmrun_result = run_process(
        [vmrun, "-T", "ws", "stop", str(vmx_file), "hard"],
        timeout=60,
    )
    require_success(vmrun_result, "stopping the already-shut-down VMware guest")
    if vmware_vmx_is_running(vmrun, vmx_file):
        raise Phase0Error("vmrun reported success but the VMware guest is still running", 1)
    return {
        "passed": True,
        "already_stopped": False,
        "shutdown_command_exit_code": shutdown_result.returncode,
        "vmware_vmx_path": str(vmx_file),
        "target_identity": target_identity,
        "vm_stopped": True,
    }


def run_native(
    config: dict[str, Any],
    timeout_override: int | None,
    stall_server: int,
    expectations: list[int],
) -> dict[str, Any]:
    host, user, identity, known_hosts = require_target_config(config)
    ssh = shutil.which("ssh")
    scp = shutil.which("scp")
    if ssh is None or scp is None:
        raise Phase0Error("OpenSSH ssh and scp are required for target transport")
    build_dir = ROOT / "build"
    executables = [
        build_dir / "hello",
        build_dir / "characterize",
        build_dir / "ipc_server",
        build_dir / "ipc_client",
    ]
    if any(not item.is_file() for item in executables):
        raise Phase0Error("build executables first with: python scripts/phase0.py build")

    timeout = config.get("run_timeout_seconds", 30) if timeout_override is None else timeout_override
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1 or timeout > 300:
        raise Phase0Error("run timeout must be an integer from 1 to 300 seconds")
    if stall_server < 0 or stall_server > 60:
        raise Phase0Error("stall-server must be from 0 to 60 seconds")
    base_dir = safe_remote_base(config.get("remote_base_dir", "/tmp/kernel-panic-phase0"))
    command_limit = command_timeout(config)
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    remote_dir = f"{base_dir}/{run_id}"
    destination = target_destination(config, host, user)
    local_run_dir = ROOT / "artifacts" / "runs" / run_id
    local_run_dir.mkdir(parents=True, exist_ok=False)
    result_data: dict[str, Any] = {
        "run_id": run_id,
        "native_execution": False,
        "vm_started_by_harness": False,
        "host": destination,
        "target_identity": None,
        "hello_output": None,
        "characterization": None,
        "clients": [],
        "server_disconnects": [],
        "expected_results": expectations,
        "passed": False,
        "cleanup_confirmed": False,
        "errors": [],
    }
    cleanup_command = (
        f"d={shlex.quote(remote_dir)}; "
        "for f in server.pid client-1.pid client-2.pid; do "
        "if [ -f \"$d/$f\" ]; then "
        "p=$(cat \"$d/$f\" 2>/dev/null); "
        "case \"$p\" in ''|*[!0-9]*) continue ;; esac; "
        "kill -TERM \"$p\" 2>/dev/null || true; sleep 1; "
        "if kill -0 \"$p\" 2>/dev/null; then kill -KILL \"$p\" 2>/dev/null || true; sleep 1; fi; "
        "if kill -0 \"$p\" 2>/dev/null; then echo \"PROCESS_STILL_RUNNING:$f:$p\"; exit 1; fi; "
        "fi; done; "
        "rm -f \"$d/server.launch\" \"$d/server.pid\" \"$d/server.log\" "
        "\"$d/client-1.launch\" \"$d/client-1.pid\" \"$d/client-1.log\" "
        "\"$d/client-2.launch\" \"$d/client-2.pid\" \"$d/client-2.log\" "
        "\"$d/hello\" \"$d/characterize\" \"$d/ipc_server\" \"$d/ipc_client\"; "
        "rmdir \"$d\" 2>/dev/null || true; echo CLEANUP_CONFIRMED"
    )
    did_upload = False
    run_error: Phase0Error | None = None
    try:
        result_data["vm_started_by_harness"] = ensure_vmware_target_started(config)
        target_identity, identity_output = wait_for_target_identity(
            destination,
            identity,
            known_hosts,
            command_limit,
            target_ready_timeout(config),
        )
        write_text(local_run_dir / "target_identity.log", identity_output)
        result_data["target_identity"] = target_identity

        did_upload = True
        mkdir_result = ssh_run(
            destination,
            identity,
            known_hosts,
            f"mkdir -p {shlex.quote(remote_dir)}",
            timeout=command_limit,
            operation="creating isolated target run directory",
            retries=1,
        )
        require_success(mkdir_result, "creating isolated target run directory")
        scp_upload_many(executables, destination, identity, known_hosts, remote_dir, command_limit)
        chmod_result = ssh_run(
            destination,
            identity,
            known_hosts,
            f"cd {shlex.quote(remote_dir)} && chmod 755 hello characterize ipc_server ipc_client",
            timeout=command_limit,
            operation="setting native executable permissions",
            retries=1,
        )
        require_success(chmod_result, "marking native executables runnable")

        try:
            hello_result = ssh_run(
                destination,
                identity,
                known_hosts,
                f"cd {shlex.quote(remote_dir)} && ./hello",
                timeout=command_limit,
                operation="running native hello executable",
                retries=1,
            )
        except Phase0Error as error:
            if error.stdout or error.stderr:
                write_text(local_run_dir / "hello.log", error.stdout + error.stderr)
            raise
        write_text(local_run_dir / "hello.log", hello_result.stdout + hello_result.stderr)
        hello_output = require_success(hello_result, "running native hello executable")
        if "KERNEL_PANIC_HELLO sysname=QNX release=8.0" not in hello_output:
            raise Phase0Error("hello output did not confirm native QNX 8.0 uname data", 1)
        result_data["hello_output"] = hello_output
        result_data["native_execution"] = True

        try:
            characterization_result = ssh_run(
                destination,
                identity,
                known_hosts,
                f"cd {shlex.quote(remote_dir)} && ./characterize",
                timeout=command_limit,
                operation="running native characterization",
                retries=1,
            )
        except Phase0Error as error:
            if error.stdout or error.stderr:
                write_text(
                    local_run_dir / "characterization.log", error.stdout + error.stderr
                )
            raise
        write_text(
            local_run_dir / "characterization.log",
            characterization_result.stdout + characterization_result.stderr,
        )
        characterization_output = require_success(
            characterization_result, "running native characterization"
        )
        characterization = parse_characterization(characterization_output)
        characterization.update(vmware_machine_configuration(config))
        configured_vcpus = characterization["configured_guest_vcpus"]
        if configured_vcpus is not None and configured_vcpus != characterization["cpu_count"]:
            raise Phase0Error(
                "native CPU count does not match the VMware VMX vCPU configuration", 1
            )
        result_data["characterization"] = characterization

        start_command = server_start_command(remote_dir, stall_server)
        start_result = ssh_run(
            destination,
            identity,
            known_hosts,
            start_command,
            timeout=command_limit,
            operation="starting native IPC server",
            retries=1,
        )
        require_success(start_result, "starting native IPC server")

        ready: tuple[int, int] | None = None
        deadline = time.monotonic() + timeout
        server_output = ""
        last_poll_error: str | None = None
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                log_result = ssh_run(
                    destination,
                    identity,
                    known_hosts,
                    server_log_command(remote_dir),
                    timeout=min(command_limit, 5, remaining),
                    operation="polling native IPC server log",
                )
            except Phase0Error as error:
                if error.exit_code != 3:
                    raise
                last_poll_error = str(error)
            else:
                server_output = log_result.stdout
                ready_match = READY_PATTERN.search(server_output)
                if ready_match:
                    ready = (int(ready_match.group(1)), int(ready_match.group(2)))
                    break
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        if ready is None:
            write_text(local_run_dir / "server.log", server_output)
            suffix = f"; last SSH poll: {last_poll_error}" if last_poll_error else ""
            raise Phase0Error(f"IPC server did not become ready within {timeout}s{suffix}", 3)

        server_pid, channel_id = ready
        clients = [("client-1", 35, 42), ("client-2", 42, 49)]
        client_outputs: dict[str, str] = {}
        deadline = time.monotonic() + timeout
        for name, value, _ in clients:
            remaining = max(0.1, deadline - time.monotonic())
            start_client_result = ssh_run(
                destination,
                identity,
                known_hosts,
                client_start_command(remote_dir, name, server_pid, channel_id, value),
                timeout=min(command_limit, remaining),
                operation=f"starting native {name}",
            )
            require_success(start_client_result, f"starting native {name}")

        completed_clients = False
        last_poll_error = None
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                log_result = ssh_run(
                    destination,
                    identity,
                    known_hosts,
                    server_log_command(remote_dir),
                    timeout=min(command_limit, 5, remaining),
                    operation="polling native IPC completion",
                )
            except Phase0Error as error:
                if error.exit_code != 3:
                    raise
                last_poll_error = str(error)
            else:
                server_output = log_result.stdout
                completed_disconnects = [
                    int(number) for number, _ in SERVER_DISCONNECT_PATTERN.findall(server_output)
                ]
                if (
                    len(SERVER_PATTERN.findall(server_output)) >= len(clients)
                    and completed_disconnects == list(range(1, len(clients) + 1))
                ):
                    completed_clients = True
                    break
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        if not completed_clients:
            write_text(local_run_dir / "server.log", server_output)
            suffix = f"; last SSH poll: {last_poll_error}" if last_poll_error else ""
            raise Phase0Error(f"native clients did not complete within {timeout}s{suffix}", 3)

        for name, _, _ in clients:
            client_log_result = ssh_run(
                destination,
                identity,
                known_hosts,
                f"cat {shlex.quote(remote_dir + '/' + name + '.log')}",
                timeout=command_limit,
                operation=f"collecting native {name} log",
                retries=1,
            )
            client_outputs[name] = require_success(
                client_log_result, f"collecting native {name} log"
            )
            write_text(local_run_dir / f"{name}.log", client_log_result.stdout + client_log_result.stderr)

        collected_server = ssh_run(
            destination,
            identity,
            known_hosts,
            f"cat {shlex.quote(remote_dir + '/server.log')}",
            timeout=command_limit,
            operation="collecting IPC server log",
            retries=1,
        )
        server_output = require_success(collected_server, "collecting IPC server log")
        write_text(local_run_dir / "server.log", server_output)
        client_records = parse_client_records(*(client_outputs[name] for name, _, _ in clients))
        result_data["clients"] = client_records
        server_records = [
            {"request": int(number), "input": int(value), "result": int(result)}
            for number, value, result in SERVER_PATTERN.findall(server_output)
        ]
        result_data["server_requests"] = server_records
        server_disconnects = [
            {"disconnect": int(number), "scoid": int(scoid)}
            for number, scoid in SERVER_DISCONNECT_PATTERN.findall(server_output)
        ]
        result_data["server_disconnects"] = server_disconnects
        result_data["errors"].extend(compare_results(client_records, expectations))
        if [record["input"] for record in client_records] != [35, 42]:
            result_data["errors"].append("client input values were not the two independent test requests")
        result_data["errors"].extend(verify_server_records(server_records))
        result_data["errors"].extend(verify_server_disconnect_records(server_disconnects))
        if len(client_records) != 2:
            result_data["errors"].append("native client result count was not two")
        result_data["passed"] = not result_data["errors"]
        if result_data["errors"]:
            run_error = Phase0Error("native result verification failed: " + "; ".join(result_data["errors"]), 1)
    except Phase0Error as error:
        run_error = error
        result_data["errors"].append(str(error))
        if error.stdout or error.stderr:
            result_data["partial_output"] = {"stdout": error.stdout, "stderr": error.stderr}
    finally:
        if did_upload:
            for remote_name in ("server.log", "client-1.log", "client-2.log"):
                local_log = local_run_dir / remote_name
                if local_log.exists():
                    continue
                try:
                    log_result = ssh_run(
                        destination,
                        identity,
                        known_hosts,
                        f"cat {shlex.quote(remote_dir + '/' + remote_name)} 2>/dev/null || true",
                        timeout=min(command_limit, 5),
                        operation=f"collecting remote log {remote_name}",
                        retries=1,
                    )
                    if log_result.returncode == 0 and log_result.stdout:
                        write_text(local_log, log_result.stdout + log_result.stderr)
                except Phase0Error:
                    pass
            try:
                cleanup_result = ssh_run(
                    destination,
                    identity,
                    known_hosts,
                    cleanup_command,
                    timeout=max(command_limit, 5) + 5,
                    operation="cleaning up remote target processes",
                    retries=1,
                )
                cleanup_output = cleanup_result.stdout + cleanup_result.stderr
                result_data["cleanup_confirmed"] = (
                    cleanup_result.returncode == 0 and "CLEANUP_CONFIRMED" in cleanup_result.stdout
                )
            except Phase0Error as error:
                cleanup_output = str(error)
                result_data["cleanup_confirmed"] = False
            write_text(local_run_dir / "cleanup.log", cleanup_output)
            if not result_data["cleanup_confirmed"]:
                result_data["errors"].append("remote process cleanup was not confirmed; inspect cleanup.log")
                result_data["passed"] = False
                previous_error = f"; prior error: {run_error}" if run_error else ""
                run_error = Phase0Error(f"remote process cleanup was not confirmed{previous_error}", 4)

        result_data["finished_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        write_text(local_run_dir / "result.json", json.dumps(result_data, indent=2) + "\n")

    if run_error is not None:
        raise Phase0Error(f"{run_error} (run evidence: {local_run_dir})", run_error.exit_code)
    return {**result_data, "evidence_directory": str(local_run_dir)}


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(os.environ.get("KERNEL_PANIC_CONFIG", str(DEFAULT_CONFIG))),
        help="local JSON config (default: .local/phase0.json; may be set via KERNEL_PANIC_CONFIG)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("check", help="inventory host dependencies and target configuration")
    subparsers.add_parser("build", help="compile the native x86-64 QNX programs with qcc")
    subparsers.add_parser("vm-start", help="start VMware target if needed and wait for QNX 8.0 identity")
    subparsers.add_parser("vm-stop", help="shut QNX down cleanly and stop the VMware target")
    run_parser = subparsers.add_parser("run", help="deploy and execute the native hello and IPC demonstration")
    run_parser.add_argument("--timeout", type=int, help="native run deadline in seconds")
    run_parser.add_argument(
        "--stall-server",
        type=int,
        default=0,
        help="test cleanup by delaying server startup (0-60s); combines with --timeout",
    )
    run_parser.add_argument(
        "--expectations-file",
        type=Path,
        help="JSON fixture/config with two expected_results integers",
    )
    run_parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="run independent native demonstrations sequentially (1-100)",
    )
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.action == "check":
            report = inventory(config)
            print(json.dumps(report, indent=2))
            ready = all(report["readiness"].values())
            return 0 if ready else 2
        if args.action == "build":
            built = build(config)
            print(json.dumps({"passed": True, **built}, indent=2))
            return 0
        if args.action == "vm-start":
            print(json.dumps(start_vmware_target(config), indent=2))
            return 0
        if args.action == "vm-stop":
            print(json.dumps(stop_vmware_target(config), indent=2))
            return 0
        if args.expectations_file:
            expected_results = load_expectations(args.expectations_file)
        else:
            expected_results = DEFAULT_EXPECTED_RESULTS.copy()
        if args.repeat < 1 or args.repeat > 100:
            raise Phase0Error("repeat must be from 1 to 100")
        runs: list[dict[str, Any]] = []
        for _ in range(args.repeat):
            runs.append(run_native(config, args.timeout, args.stall_server, expected_results))
        report: dict[str, Any]
        if args.repeat == 1:
            report = runs[0]
        else:
            report = {
                "passed": all(run["passed"] and run["cleanup_confirmed"] for run in runs),
                "repeat_count": len(runs),
                "native_execution": all(run["native_execution"] for run in runs),
                "characterization_summary": summarize_repeats(runs),
                "runs": runs,
            }
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] else 1
    except Phase0Error as error:
        print(json.dumps({"passed": False, "error": str(error), "exit_code": error.exit_code}, indent=2))
        return error.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
