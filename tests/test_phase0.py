import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.phase0 import (
    Phase0Error,
    ROOT,
    compare_results,
    client_start_command,
    compiler_command,
    inventory,
    is_qnx_80,
    load_expectations,
    parse_characterization,
    parse_client_records,
    parse_target_identity,
    qnx_sdk_environment_batch,
    run_qnx_compiler,
    run_process,
    server_start_command,
    server_log_command,
    ensure_vmware_target_started,
    ssh_options,
    ssh_run,
    summarize_repeats,
    target_ready_timeout,
    verify_server_disconnect_records,
    verify_server_records,
    vmware_vmx_in_running_paths,
    wait_for_target_identity,
    write_json_state,
)


class LocalStateTests(unittest.TestCase):
    def test_failed_atomic_replace_preserves_saved_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "profile" / "progress.json"
            write_json_state(path, {"completed": []})
            original = path.read_bytes()
            with patch.object(Path, "replace", side_effect=OSError("write unavailable")):
                with self.assertRaises(OSError):
                    write_json_state(path, {"completed": ["first_shift"]})
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])


class BuildCommandTests(unittest.TestCase):
    def test_compiler_uses_relative_paths_when_repository_path_has_spaces(self):
        with tempfile.TemporaryDirectory() as temporary, patch(
                "scripts.phase0.ROOT", Path(temporary) / "Kernel Panic") as spaced_root:
            spaced_root.mkdir()
            command = compiler_command("qcc", spaced_root / "native" / "hello.c",
                                       spaced_root / "build" / "hello")

        self.assertEqual(command[2], str(Path("native") / "hello.c"))
        self.assertEqual(command[4], str(Path("build") / "hello"))
        self.assertFalse(Path(command[2]).is_absolute())
        self.assertFalse(Path(command[4]).is_absolute())

    def test_sdk_environment_batch_is_discovered_from_private_home_setting(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            sdk_home = Path(temporary_directory)
            environment_batch = sdk_home / "qnxsdp-env.bat"
            environment_batch.touch()
            with patch.dict(os.environ, {"QNX_SDP_HOME": str(sdk_home)}):
                self.assertEqual(qnx_sdk_environment_batch({}), environment_batch)

    @patch("scripts.phase0.run_process")
    @patch("scripts.phase0.qnx_sdk_environment_batch")
    @patch("scripts.phase0.compiler_or_fail", return_value=r"C:\qnx800\host\x86_64\qcc.exe")
    def test_windows_compiler_command_initializes_sdk_with_bounded_timeout(
        self, compiler_mock, environment_mock, run_process_mock
    ):
        if os.name != "nt":
            self.skipTest("The Windows QNX SDK initializer is a batch file.")
        environment_mock.return_value = Path(r"C:\qnx800\qnxsdp-env.bat")
        run_process_mock.return_value = subprocess.CompletedProcess([], 0, "", "")
        source = ROOT / "native" / "hello.c"
        output = ROOT / "build" / "hello"
        with patch.dict(os.environ, {"COMSPEC": r"C:\Windows\System32\cmd.exe"}, clear=True):
            run_qnx_compiler({}, source, output, timeout=37)
        command = run_process_mock.call_args.args[0]
        self.assertIn("qnxsdp-env.bat", command)
        self.assertIn("qcc.exe", command)
        self.assertEqual(run_process_mock.call_args.kwargs["timeout"], 37)

    @patch("scripts.phase0.subprocess.run", side_effect=subprocess.TimeoutExpired("cmd.exe", 2))
    def test_string_process_commands_keep_timeout_error_bounded(self, run_process_mock):
        with self.assertRaises(Phase0Error) as captured:
            run_process("cmd.exe /d /c qcc", timeout=2)
        self.assertEqual(captured.exception.exit_code, 3)


class RemoteLaunchTests(unittest.TestCase):
    def test_ssh_uses_host_key_verification_and_target_compatible_mac(self):
        options = ssh_options("identity", "known-hosts")

        self.assertIn("StrictHostKeyChecking=yes", options)
        self.assertIn("MACs=hmac-sha2-256", options)
        self.assertIn("IdentitiesOnly=yes", options)
        self.assertIn("IdentityAgent=none", options)
        self.assertNotIn("ServerAliveInterval=5", options)

    @patch("scripts.phase0.time.sleep")
    @patch("scripts.phase0.run_process")
    def test_ssh_retries_only_after_a_timeout(self, run_process_mock, sleep_mock):
        run_process_mock.side_effect = [
            Phase0Error("temporary SSH timeout", 3),
            subprocess.CompletedProcess([], 0, "QNX\n", ""),
        ]

        result = ssh_run(
            "root@192.0.2.1",
            "identity",
            "known-hosts",
            "uname -s",
            timeout=1,
            retries=1,
        )

        self.assertEqual(result.stdout, "QNX\n")
        self.assertEqual(run_process_mock.call_count, 2)
        self.assertEqual(run_process_mock.call_args_list[0].args[0][1], "-n")
        sleep_mock.assert_called_once_with(0.5)

    def test_server_launcher_detaches_child_and_redirects_streams(self):
        command = server_start_command("/tmp/kernel-panic-phase0/run", 3)

        self.assertIn("on -d /bin/sh -c", command)
        self.assertIn("exec ./ipc_server --pid-file /tmp/kernel-panic-phase0/run/server.pid", command)
        self.assertIn("--startup-delay 3", command)
        self.assertIn("SERVER_ALREADY_LAUNCHED", command)
        self.assertIn("server.launch", command)
        self.assertIn("> server.log 2>&1 < /dev/null", command)
        self.assertNotIn(" & ", command)

    def test_client_launcher_detaches_and_redirects_independent_process(self):
        command = client_start_command("/tmp/kernel-panic-phase0/run", "client-1", 1234, 1, 35)

        self.assertIn("on -d /bin/sh -c", command)
        self.assertIn(
            "exec ./ipc_client 1234 1 35 --pid-file client-1.pid "
            "> client-1.log 2>&1 < /dev/null",
            command,
        )
        self.assertIn("client-1.launch", command)
        self.assertNotIn(" & ", command)

    def test_server_log_poll_is_a_simple_remote_read(self):
        command = server_log_command("/tmp/kernel-panic-phase0/run")

        self.assertIn("cat /tmp/kernel-panic-phase0/run/server.log", command)
        self.assertNotIn("grep", command)
        self.assertNotIn("sleep", command)


class TargetIdentityTests(unittest.TestCase):
    def test_accepts_qnx_8_patch_releases(self):
        self.assertTrue(is_qnx_80("QNX", "8.0.0"))
        self.assertTrue(is_qnx_80("QNX", "8.0.5"))

    def test_rejects_non_qnx_and_other_release_lines(self):
        self.assertFalse(is_qnx_80("Linux", "8.0.0"))
        self.assertFalse(is_qnx_80("QNX", "7.1.0"))
        self.assertFalse(is_qnx_80("QNX", "8.1.0"))

    def test_qemu_is_optional_for_harness_readiness(self):
        report = inventory({})

        self.assertIn("qemu_optional", report["virtualization"])
        self.assertNotIn("qemu", report["readiness"])

    def test_inventory_uses_initialized_sdk_context_for_qcc_version(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            compiler = Path(temporary_directory) / "qcc.exe"
            compiler.touch()
            config = {"qcc": str(compiler)}
            with patch("scripts.phase0.run_qnx_tool", return_value=subprocess.CompletedProcess(
                    [], 0, "QNX qcc 8.0.0", "")) as run_tool, \
                    patch("scripts.phase0.vmware_tool_inventory", return_value={}), \
                    patch("scripts.phase0.get_version", return_value={"available": True}):
                report = inventory(config)
        self.assertTrue(report["tools"]["qnx_qcc"]["available"])
        self.assertEqual(report["tools"]["qnx_qcc"]["version"], "QNX qcc 8.0.0")
        run_tool.assert_called_once_with(config, [str(compiler), "--version"], timeout=15)


class TargetReadinessTests(unittest.TestCase):
    def test_target_identity_parser_requires_qnx_8(self):
        identity = parse_target_identity("QNX noname 8.0.0 x86pc x86_64\nQNX\n8.0.0\n")

        self.assertTrue(identity["verified_qnx_8_0"])
        with self.assertRaises(Phase0Error):
            parse_target_identity("Linux host 8.0.0\nLinux\n8.0.0\n")

    @patch("scripts.phase0.time.sleep")
    @patch("scripts.phase0.ssh_run")
    def test_target_readiness_retries_until_qnx_identity_is_available(
        self, ssh_run_mock, sleep_mock
    ):
        ssh_run_mock.side_effect = [
            subprocess.CompletedProcess([], 255, "", "connect timed out"),
            subprocess.CompletedProcess(
                [], 0, "QNX noname 8.0.0 x86pc x86_64\nQNX\n8.0.0\n", ""
            ),
        ]

        identity, output = wait_for_target_identity(
            "root@192.0.2.1", "identity", "known-hosts", command_limit=5, timeout=10
        )

        self.assertTrue(identity["verified_qnx_8_0"])
        self.assertIn("QNX", identity["uname_a"])
        self.assertIn("8.0.0", output)
        self.assertEqual(ssh_run_mock.call_count, 2)
        sleep_mock.assert_called_once_with(2.0)

    def test_target_readiness_timeout_has_a_bounded_default(self):
        self.assertEqual(target_ready_timeout({}), 300)
        self.assertEqual(target_ready_timeout({"target_ready_timeout_seconds": 45}), 45)
        with self.assertRaises(Phase0Error):
            target_ready_timeout({"target_ready_timeout_seconds": True})

    def test_vmware_running_list_matches_the_configured_vmx(self):
        vmx_file = ROOT / "external" / "qnx.vmx"

        self.assertTrue(vmware_vmx_in_running_paths([str(vmx_file)], vmx_file))
        self.assertFalse(vmware_vmx_in_running_paths(["C:/other/guest.vmx"], vmx_file))

    @patch("scripts.phase0.run_process")
    @patch("scripts.phase0.vmware_vmx_is_running", return_value=False)
    @patch("scripts.phase0.find_vmrun", return_value="vmrun.exe")
    @patch("scripts.phase0.vmware_vmx_file")
    def test_vmware_target_autostart_uses_vmrun_when_stopped(
        self, vmx_file_mock, find_vmrun_mock, running_mock, run_process_mock
    ):
        vmx_file = ROOT / "external" / "qnx.vmx"
        vmx_file_mock.return_value = vmx_file
        run_process_mock.return_value = subprocess.CompletedProcess([], 0, "", "")

        self.assertTrue(ensure_vmware_target_started({"vmware_vmx": str(vmx_file)}))
        self.assertEqual(
            run_process_mock.call_args.args[0],
            ["vmrun.exe", "-T", "ws", "start", str(vmx_file), "nogui"],
        )

    @patch("scripts.phase0.run_process")
    @patch("scripts.phase0.vmware_vmx_is_running", return_value=False)
    @patch("scripts.phase0.find_vmrun", return_value="vmrun.exe")
    @patch("scripts.phase0.vmware_vmx_file")
    def test_vmware_start_respects_remaining_preflight_timeout(
        self, vmx_file_mock, find_vmrun_mock, running_mock, run_process_mock
    ):
        vmx_file = ROOT / "external" / "qnx.vmx"
        vmx_file_mock.return_value = vmx_file
        run_process_mock.return_value = subprocess.CompletedProcess([], 0, "", "")

        self.assertTrue(ensure_vmware_target_started(
            {"vmware_vmx": str(vmx_file)}, startup_timeout=7))

        self.assertEqual(running_mock.call_args.args[2], 7)
        self.assertLessEqual(run_process_mock.call_args.kwargs["timeout"], 7)

    def test_vmware_start_rejects_nonpositive_or_boolean_timeout(self):
        for value in (0, -1, True):
            with self.subTest(value=value), self.assertRaises(Phase0Error):
                ensure_vmware_target_started({}, startup_timeout=value)


class NativeMeasurementTests(unittest.TestCase):
    def test_client_parser_preserves_native_ipc_latency(self):
        records = parse_client_records(
            "CLIENT pid=12 input=35 result=42 ipc_roundtrip_ns=15300\n"
        )

        self.assertEqual(records[0]["ipc_roundtrip_ns"], 15300)

    def test_characterization_parser_and_repeat_summary(self):
        output = (
            "KERNEL_PANIC_CHARACTERIZATION cpu_count=1 monotonic_resolution_ns=1 "
            "timer_sample_count=250 "
            "timer_period_ns=1000000 wake_min_ns=1000 wake_median_ns=3000 "
            "wake_p95_ns=8000 wake_p99_ns=12000 wake_max_ns=15000\n"
        )
        characterization = parse_characterization(output)
        runs = [
            {
                "characterization": {
                    **characterization,
                    "configured_guest_memory_bytes": 1073741824,
                },
                "clients": [{"ipc_roundtrip_ns": 15000}, {"ipc_roundtrip_ns": 17000}],
            },
            {
                "characterization": {
                    **characterization,
                    "configured_guest_memory_bytes": 1073741824,
                },
                "clients": [{"ipc_roundtrip_ns": 16000}, {"ipc_roundtrip_ns": 18000}],
            },
        ]

        summary = summarize_repeats(runs)

        self.assertTrue(summary["guest_configuration"]["consistent_across_runs"])
        self.assertEqual(summary["ipc_roundtrip_ns"]["count"], 4)
        self.assertEqual(summary["timer_wakeup_overrun_ns"]["per_run_p95_summary"]["max"], 8000)


class ResultValidationTests(unittest.TestCase):
    def test_incorrect_expected_fixture_fails_comparison(self):
        fixture = Path(__file__).parent / "fixtures" / "incorrect_expected.json"
        expected = load_expectations(fixture)
        # Synthetic records exercise the host-side comparator only; they are not target logs.
        records = [
            {"pid": 101, "input": 35, "result": 42},
            {"pid": 102, "input": 42, "result": 49},
        ]

        errors = compare_results(records, expected)

        self.assertEqual(expected, [42, 999])
        self.assertTrue(any("expected 999" in error for error in errors))

    def test_duplicate_client_pid_is_not_independent(self):
        records = [
            {"pid": 101, "input": 35, "result": 42},
            {"pid": 101, "input": 42, "result": 49},
        ]

        errors = compare_results(records, [42, 49])

        self.assertIn("client PIDs are not independent", errors)

    def test_server_results_are_independent_of_concurrent_arrival_order(self):
        records = [
            {"request": 1, "input": 42, "result": 49},
            {"request": 2, "input": 35, "result": 42},
        ]

        self.assertEqual(verify_server_records(records), [])

    def test_server_must_confirm_both_client_disconnects(self):
        records = [
            {"disconnect": 1, "scoid": 101},
            {"disconnect": 2, "scoid": 102},
        ]

        self.assertEqual(verify_server_disconnect_records(records), [])
        self.assertTrue(verify_server_disconnect_records(records[:1]))


class HostTimeoutTests(unittest.TestCase):
    def test_local_command_timeout_has_nonzero_status(self):
        with self.assertRaises(Phase0Error) as raised:
            run_process(
                [sys.executable, "-c", "import time; print('started', flush=True); time.sleep(3)"],
                timeout=1,
            )

        self.assertEqual(raised.exception.exit_code, 3)
        self.assertIn("started", raised.exception.stdout)


if __name__ == "__main__":
    unittest.main()
