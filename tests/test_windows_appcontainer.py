from __future__ import annotations

import os
import shutil
import socket
import tempfile
import unittest
from pathlib import Path

from scratch_mcp.security.process import (
    ProcessSandboxError,
    run_windows_appcontainer_process,
)


@unittest.skipUnless(os.name == "nt", "Windows AppContainer integration requires Windows.")
class WindowsAppContainerIntegrationTests(unittest.TestCase):
    def test_node_and_child_process_are_confined_without_network(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Windows AppContainer CI requires Node.js.")
        node_path = Path(node).resolve(strict=True)
        node_root = node_path.parent

        with tempfile.TemporaryDirectory(prefix="scratch-mcp-appcontainer-") as temporary:
            base = Path(temporary)
            staging = base / "staging"
            modules = staging / "node_modules"
            staging.mkdir()
            modules.mkdir()

            outside = base / "outside"
            outside.mkdir()
            secret = outside / "host-secret.txt"
            secret.write_text("must-not-be-readable", encoding="utf-8")
            stage_write_attempt = staging / "host-write-attempt.txt"
            marker = modules / "child-proof.txt"

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(0.25)
            port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            # This process is launched directly by the AppContainer token.
            # It spawns a second Node process, which must inherit the same
            # AppContainer restrictions.
            child_code = r"""
const fs = require('fs');
const net = require('net');
const secret = process.argv[1];
const port = Number(process.argv[2]);
const marker = process.argv[3];
const stageWriteAttempt = process.argv[4];

let fileDenied = false;
try {
  fs.readFileSync(secret);
} catch (error) {
  fileDenied = error.code === 'EACCES' || error.code === 'EPERM';
}
if (!fileDenied) process.exit(41);
if (process.env.SCRATCH_MCP_HOST_SECRET !== undefined) process.exit(42);

let stageWriteDenied = false;
try {
  fs.writeFileSync(stageWriteAttempt, 'escaped');
} catch (error) {
  stageWriteDenied = error.code === 'EACCES' || error.code === 'EPERM';
}
if (!stageWriteDenied) process.exit(43);

// Prove the child passed its confined filesystem and environment checks.
fs.writeFileSync(marker, 'child-pre-network-ok');

const socket = new net.Socket();
let finished = false;
const finishBlocked = () => {
  if (finished) return;
  finished = true;
  fs.writeFileSync(marker, 'appcontainer-child-ok');
  process.exit(0);
};
socket.once('connect', () => {
  socket.destroy();
  process.exit(44);
});
socket.once('error', finishBlocked);
socket.once('timeout', () => {
  socket.destroy();
  finishBlocked();
});
socket.setTimeout(1500);
socket.connect(port, '127.0.0.1');
"""
            probe = staging / "appcontainer-probe.js"
            probe.write_text(
                "const { spawnSync } = require('child_process');\n"
                f"const code = {repr(child_code)};\n"
                "const child = spawnSync(process.execPath, ['-e', code, "
                + repr(str(secret)) + ", "
                + repr(str(port)) + ", "
                + repr(str(marker)) + ", "
                + repr(str(stage_write_attempt))
                + "], { encoding: 'utf8', timeout: 5000 });\n"
                "if (child.error && child.error.code === 'ETIMEDOUT') {\n"
                + "  if (!require('fs').existsSync(" + repr(str(marker)) + ")) process.exit(53);\n"
                + "  process.exit(0);\n"
                + "}\n"
                "if (child.error) { console.error(child.error); process.exit(51); }\n"
                "if (child.status !== 0) { console.error(child.stderr); process.exit(child.status || 52); }\n",
                encoding="utf-8",
            )

            node_runtime_files = [
                str(path) for path in node_root.iterdir()
                if path.is_file() and not path.is_symlink()
            ]
            result = run_windows_appcontainer_process(
                executable=str(node_path),
                arguments=[str(probe)],
                working_directory=str(staging),
                readable_directories=[str(staging), str(node_root)],
                writable_directories=[str(modules)],
                readable_files=[*node_runtime_files, str(probe)],
                timeout=20,
            )

            self.assertEqual(
                result.returncode,
                0,
                msg=f"AppContainer node probe failed: stdout={result.stdout!r} stderr={result.stderr!r}",
            )
            self.assertIn(
                marker.read_text(encoding="utf-8"),
                {"child-pre-network-ok", "appcontainer-child-ok"},
            )
            self.assertFalse(stage_write_attempt.exists())
            with self.assertRaises(socket.timeout):
                listener.accept()

    def test_rejects_non_windows_execution(self) -> None:
        if os.name == "nt":
            self.skipTest("This assertion is only meaningful off Windows.")
        with self.assertRaisesRegex(ProcessSandboxError, "only on Windows"):
            run_windows_appcontainer_process(
                executable="node",
                arguments=["-e", "process.exit(0)"],
                working_directory=".",
                readable_directories=["."],
                writable_directories=["."],
            )


if __name__ == "__main__":
    unittest.main()
