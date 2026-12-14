import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frontend
import judge_setup
import phase0
import recorded_demo


class JudgeSetupTests(unittest.TestCase):
    def test_config_with_spaces_and_custom_port_is_private_and_non_overwriting(self):
        with tempfile.TemporaryDirectory(prefix="kernel panic setup ") as directory:
            folder = Path(directory)
            path = folder / ".local" / "phase0.json"
            sdk = folder / "SDK root"
            key = folder / "dedicated key"
            known = folder / "known hosts"
            key.touch()
            known.touch()
            with patch.object(phase0.shutil, "which", side_effect=lambda name: name):
                judge_setup.create_config(path, (sdk, sdk / "qcc.exe"), "qnx-lab", 2222, "root",
                                          key, known, "/tmp/judge-setup")
                config = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(config["target_port"], 2222)
                self.assertEqual(config["known_hosts_file"], str(known))
                self.assertNotIn("vmware_vmx", config)
                with self.assertRaisesRegex(judge_setup.SetupError, "already exists"):
                    judge_setup.create_config(path, None, "other", 22, "root", key, known, "/tmp/other")
                self.assertEqual(config, json.loads(path.read_text(encoding="utf-8")))

    def test_custom_port_used_for_both_transports(self):
        done = subprocess.CompletedProcess([], 0, "", "")
        with tempfile.TemporaryDirectory(prefix="kernel panic ssh ") as directory:
            known = Path(directory) / "known hosts"
            destination = phase0.target_destination({"target_port": 2222}, "qnx-lab", "root")
            with patch.object(phase0, "run_process", return_value=done) as run:
                phase0.ssh_run(destination, "key", str(known), "uname -s", 5)
                ssh = run.call_args.args[0]
                phase0.scp_upload_many([Path("file")], destination, "key", str(known), "/tmp/setup", 5)
                scp = run.call_args.args[0]
        self.assertEqual(ssh[-4:], ["-p", "2222", "root@qnx-lab", "uname -s"])
        self.assertEqual(scp[-4:], ["-P", "2222", "file", "root@qnx-lab:/tmp/setup/"])
        self.assertIn("StrictHostKeyChecking=yes", ssh)
        self.assertIn(f'UserKnownHostsFile="{known.resolve().as_posix()}"', scp)
        with self.assertRaises(phase0.Phase0Error):
            phase0.target_port({"target_port": True})

    def test_recorded_server_exposes_only_curated_evidence_and_no_native_routes(self):
        with frontend.create_server(recorded_demo.RecordedDemo(), port=0) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with urlopen(base + "/recordings.json", timeout=3) as reply:
                    rows = json.load(reply)["recordings"]
                with urlopen(base + "/", timeout=3) as reply:
                    self.assertIn(b"read-only", reply.read())
                self.assertEqual(len(rows), 3)
                for row in rows:
                    self.assertEqual(row["capture"]["provenance"], "VERIFIED_NATIVE_QNX")
                    self.assertFalse(row["capture"]["campaign_credit"])
                for route in ("/api/target", "/api/campaign", "/api/solutions/example", "/audio/title.wav"):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(base + route, timeout=3).close()
                    self.assertEqual(error.exception.code, 404)
                request = Request(base + "/api/certify", data=b"{}",
                                  headers={"Content-Type": "application/json"})
                with self.assertRaises(HTTPError) as error:
                    urlopen(request, timeout=3).close()
                self.assertEqual(error.exception.code, 405)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
