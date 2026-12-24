from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_sidecar_protocol_under_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
import sys
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class FakeProcess:
    def __init__(self, stdout_text: str) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(stdout_text)
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout=None):
        self.returncode = self.returncode if self.returncode is not None else 0
        return self.returncode


class SidecarProtocolTests(unittest.TestCase):
    def make_client(self, td: str, response: str):
        runtime = Path(td)
        (runtime / "sidecar.js").write_text("// test sidecar", encoding="utf-8")
        (runtime / "node_modules").mkdir()
        client = LEGACY.NodeSidecarClient(str(runtime))
        process = FakeProcess(response)
        return client, process

    def test_matches_json_rpc_response_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client, process = self.make_client(td, json.dumps({"id": 1, "result": {"ok": True}}) + "\n")
            with patch.object(LEGACY.shutil, "which", return_value="/fake/node"), patch.object(
                LEGACY.subprocess, "Popen", return_value=process
            ):
                result = client.call("ping")
                self.assertEqual(result, {"ok": True})
                self.assertIn('"method":"ping"', process.stdin.getvalue())
                client.close()

    def test_rejects_mismatched_response_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client, process = self.make_client(td, json.dumps({"id": 999, "result": {}}) + "\n")
            with patch.object(LEGACY.shutil, "which", return_value="/fake/node"), patch.object(
                LEGACY.subprocess, "Popen", return_value=process
            ):
                with self.assertRaisesRegex(RuntimeError, "response ID mismatch"):
                    client.call("ping")
                self.assertEqual(client._proc, None)

    def test_surfaces_sidecar_method_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client, process = self.make_client(td, json.dumps({"id": 1, "error": "blocked"}) + "\n")
            with patch.object(LEGACY.shutil, "which", return_value="/fake/node"), patch.object(
                LEGACY.subprocess, "Popen", return_value=process
            ):
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    client.call("load")
                client.close()

    def test_reports_clean_process_exit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client, process = self.make_client(td, "")
            with patch.object(LEGACY.shutil, "which", return_value="/fake/node"), patch.object(
                LEGACY.subprocess, "Popen", return_value=process
            ):
                with self.assertRaisesRegex(RuntimeError, "exited without a response"):
                    client.call("ping")
                self.assertEqual(client._proc, None)


if __name__ == "__main__":
    unittest.main()
