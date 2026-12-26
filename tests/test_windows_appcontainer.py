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

fs.writeFileSync(marker, 'network-attempt-started');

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
                "const { spawn } = require('child_process');\\n"
                + "const fs = require('fs');\\n"
                + f"const code = {repr(child_code)};\\n"
                + "const marker = " + repr(str(marker)) + ";\\n"
                + "const child = spawn(process.execPath, ['-e', code, "
                + repr(str(secret)) + ", "
                + repr(str(port)) + ", marker, "
                + repr(str(stage_write_attempt))
                + "], { stdio: 'inherit', windowsHide: true });\\n"
                + "const timer = setTimeout(() => {\\n"
                + "  if (!fs.existsSync(marker)) process.exit(53);\\n"
                + "  const state = fs.readFileSync(marker, 'utf8');\\n"
                + "  if (state !== 'network-attempt-started' && state !== 'appcontainer-child-ok') process.exit(54);\\n"
                + "  // Exit the parent; the outer Job Object terminates any still-blocked child.\\n"
                + "  process.exit(0);\\n"
                + "}, 7000);\\n"
                + "child.once('error', error => { clearTimeout(timer); console.error(error); process.exit(51); });\\n"
                + "child.once('exit', (status, signal) => {\\n"
                + "  clearTimeout(timer);\\n"
                + "  if (status === 0) process.exit(0);\\n"
                + "  if (status === null) process.exit(52);\\n"
                + "  process.exit(status);\\n"
                + "});\\n",
                encoding="utf-8",
            )

            # Copy only the trusted Node runtime files needed by this probe into
            # the private staging tree. This avoids changing ACLs on the global
            # hosted-toolcache path or its unrelated ancestors.
            toolchain = staging / "toolchain"
            toolchain.mkdir()
            for source in node_root.iterdir():
                if source.is_file() and not source.is_symlink():
                    shutil.copy2(source, toolchain / source.name)
            isolated_node = toolchain / node_path.name
            self.assertTrue(isolated_node.is_file(), "The isolated Node executable must exist.")

            result = run_windows_appcontainer_process(
                executable=str(isolated_node),
                arguments=[str(probe)],
                working_directory=str(staging),
                readable_directories=[str(staging)],
                writable_directories=[str(modules)],
                readable_files=[str(probe)],
                recursive_readable_directories=[str(toolchain)],
                timeout=20,
            )

            self.assertEqual(
                result.returncode,
                0,
                msg=f"AppContainer node probe failed: stdout={result.stdout!r} stderr={result.stderr!r}",
            )
            self.assertIn(
                marker.read_text(encoding="utf-8"),
                {"network-attempt-started", "appcontainer-child-ok"},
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
