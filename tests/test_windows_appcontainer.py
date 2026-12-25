from __future__ import annotations

import json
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
    def test_real_npm_hook_and_child_process_are_confined_without_network(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Windows AppContainer CI requires Node.js.")
        node_path = Path(node).resolve(strict=True)
        node_root = node_path.parent
        npm_cli = node_root / "node_modules" / "npm" / "bin" / "npm-cli.js"
        self.assertTrue(npm_cli.is_file(), f"npm CLI is missing: {npm_cli}")
        npm_cli = npm_cli.resolve(strict=True)
        self.assertTrue(npm_cli.is_relative_to(node_root))

        with tempfile.TemporaryDirectory(prefix="scratch-mcp-appcontainer-") as temporary:
            base = Path(temporary)
            staging = base / "staging"
            modules = staging / "node_modules"
            package = modules / "scratch-mcp-appcontainer-hook"
            outside = base / "outside"
            staging.mkdir()
            modules.mkdir()
            package.mkdir()
            outside.mkdir()

            secret = outside / "host-secret.txt"
            secret.write_text("must-not-be-readable", encoding="utf-8")
            marker = package / "child-proof.txt"
            stage_write_attempt = staging / "host-write-attempt.txt"

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(0.25)
            port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            (staging / "package.json").write_text(
                json.dumps({
                    "name": "scratch-mcp-appcontainer-test",
                    "version": "1.0.0",
                    "private": True,
                    "dependencies": {"scratch-mcp-appcontainer-hook": "1.0.0"},
                }),
                encoding="utf-8",
            )
            (package / "package.json").write_text(
                json.dumps({
                    "name": "scratch-mcp-appcontainer-hook",
                    "version": "1.0.0",
                    "scripts": {"install": "node install.js"},
                }),
                encoding="utf-8",
            )
            child_probe = r"""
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
socket.setTimeout(2000);
socket.connect(port, '127.0.0.1');
"""
            install_source = (
                "const { spawnSync } = require('child_process');\n"
                "const path = require('path');\n"
                "const config = require(path.resolve(__dirname, '../../appcontainer-config.json'));\n"
                f"const childCode = {json.dumps(child_probe)};\n"
                "const child = spawnSync(process.execPath, ['-e', childCode, "
                "config.secret, String(config.port), config.marker, config.stageWriteAttempt], "
                "{ encoding: 'utf8' });\n"
                "if (child.error || child.status !== 0) { "
                "throw new Error('AppContainer child probe failed: ' + "
                "String(child.error || child.status) + '\\n' + child.stderr); }\n"
            )
            (package / "install.js").write_text(install_source, encoding="utf-8")
            (staging / "appcontainer-config.json").write_text(
                json.dumps({
                    "secret": str(secret),
                    "port": port,
                    "marker": str(marker),
                    "stageWriteAttempt": str(stage_write_attempt),
                }),
                encoding="utf-8",
            )

            result = run_windows_appcontainer_process(
                executable=str(node_path),
                arguments=[
                    str(npm_cli), "rebuild", "scratch-mcp-appcontainer-hook",
                    "--offline", "--no-audit", "--no-fund",
                ],
                working_directory=str(staging),
                readable_directories=[str(staging), str(node_root)],
                writable_directories=[str(modules)],
                timeout=90,
                inherited_environment={"SCRATCH_MCP_HOST_SECRET": "must-not-inherit"},
            )

            self.assertEqual(
                result.returncode,
                0,
                msg=f"AppContainer npm rebuild failed: stdout={result.stdout!r} stderr={result.stderr!r}",
            )
            self.assertEqual(marker.read_text(encoding="utf-8"), "appcontainer-child-ok")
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
