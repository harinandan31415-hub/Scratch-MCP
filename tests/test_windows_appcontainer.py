from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scratch_mcp.security.process import (
    ProcessSandboxError,
    run_windows_appcontainer_process,
    _windows_appcontainer_acl_lock,
)


@unittest.skipUnless(os.name == "nt", "Windows AppContainer integration requires Windows.")
class WindowsAppContainerIntegrationTests(unittest.TestCase):
    def test_npm_lifecycle_and_child_process_are_confined_without_network(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Windows AppContainer CI requires Node.js.")
        node_path = Path(node).resolve(strict=True)
        node_root = node_path.parent
        npm_root = node_root / "node_modules" / "npm"
        npm_cli = npm_root / "bin" / "npm-cli.js"
        self.assertTrue(npm_cli.is_file(), "Windows AppContainer CI requires the bundled npm CLI.")

        with tempfile.TemporaryDirectory(prefix="scratch-mcp-appcontainer-") as temporary:
            base = Path(temporary)
            staging = base / "staging"
            modules = staging / "node_modules"
            package = modules / "scratch-mcp-appcontainer-probe"
            staging.mkdir()
            package.mkdir(parents=True)

            outside = base / "outside"
            outside.mkdir()
            secret = outside / "host-secret.txt"
            secret.write_text("must-not-be-readable", encoding="utf-8")
            stage_write_attempt = staging / "host-write-attempt.txt"
            marker = package / "appcontainer-hook-proof.txt"

            project_name = "scratch-mcp-appcontainer-host"
            (staging / "package.json").write_text(
                json.dumps({
                    "name": project_name,
                    "version": "1.0.0",
                    "private": True,
                }),
                encoding="utf-8",
            )
            (staging / "package-lock.json").write_text(
                json.dumps({
                    "name": project_name,
                    "version": "1.0.0",
                    "lockfileVersion": 3,
                    "requires": True,
                    "packages": {
                        "": {"name": project_name, "version": "1.0.0"},
                    },
                }),
                encoding="utf-8",
            )
            (package / "package.json").write_text(
                json.dumps({
                    "name": "scratch-mcp-appcontainer-probe",
                    "version": "1.0.0",
                    "scripts": {"install": "node install.js"},
                }),
                encoding="utf-8",
            )

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(0.25)
            port = listener.getsockname()[1]
            self.addCleanup(listener.close)

            install_script = (
                "const fs = require('fs');\n"
                "const net = require('net');\n"
                + f"const secret = {json.dumps(str(secret))};\n"
                + f"const stageWriteAttempt = {json.dumps(str(stage_write_attempt))};\n"
                + f"const marker = {json.dumps(str(marker))};\n"
                + f"const port = {port};\n"
                + "let fileDenied = false;\n"
                + "try { fs.readFileSync(secret); } catch (error) {\n"
                + "  fileDenied = error.code === 'EACCES' || error.code === 'EPERM';\n"
                + "}\n"
                + "if (!fileDenied) process.exit(41);\n"
                + "if (process.env.SCRATCH_MCP_HOST_SECRET !== undefined) process.exit(42);\n"
                + "let stageWriteDenied = false;\n"
                + "try { fs.writeFileSync(stageWriteAttempt, 'escaped'); } catch (error) {\n"
                + "  stageWriteDenied = error.code === 'EACCES' || error.code === 'EPERM';\n"
                + "}\n"
                + "if (!stageWriteDenied) process.exit(43);\n"
                + "const socket = new net.Socket();\n"
                + "socket.once('connect', () => { socket.destroy(); process.exit(44); });\n"
                + "const passed = () => { fs.writeFileSync(marker, 'appcontainer-npm-hook-ok'); process.exit(0); };\n"
                + "socket.once('error', passed);\n"
                + "socket.once('timeout', () => { socket.destroy(); passed(); });\n"
                + "socket.setTimeout(1500);\n"
                + "socket.connect(port, '127.0.0.1');\n"
            )
            (package / "install.js").write_text(install_script, encoding="utf-8")

            # Keep the Node executable and its DLLs private, but use the
            # trusted host npm package in place with a temporary read-only
            # AppContainer grant to that exact package directory.
            toolchain = staging / "toolchain"
            toolchain.mkdir()
            isolated_node_files = []
            for source in node_root.iterdir():
                metadata = source.lstat()
                if source.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
                    self.fail(f"Unexpected reparse point in Node runtime: {source.name}")
                if source.is_file():
                    destination = toolchain / source.name
                    shutil.copy2(source, destination)
                    isolated_node_files.append(str(destination))
            for current, directories, filenames in os.walk(
                npm_root, topdown=True, followlinks=False
            ):
                for name in [*directories, *filenames]:
                    entry = Path(current) / name
                    metadata = entry.lstat()
                    if entry.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
                        self.fail(f"Unexpected reparse point in npm runtime: {entry}")
            npm_read_roots = [
                npm_root / "bin",
                npm_root / "lib",
                npm_root / "node_modules",
            ]
            for runtime_directory in npm_read_roots:
                self.assertTrue(
                    runtime_directory.is_dir(),
                    f"Required npm runtime directory is missing: {runtime_directory}",
                )
            isolated_node = toolchain / node_path.name
            isolated_npm_cli = npm_cli
            self.assertTrue(isolated_node.is_file())
            self.assertTrue(isolated_npm_cli.is_file())

            # The hook is launched by npm through cmd.exe and a child Node
            # process, so these checks cover inherited AppContainer confinement.
            import unittest.mock

            with unittest.mock.patch.dict(
                os.environ, {"SCRATCH_MCP_HOST_SECRET": "host-only-secret"}
            ):
                result = run_windows_appcontainer_process(
                    executable=str(isolated_node),
                    arguments=[
                        str(isolated_npm_cli),
                        "rebuild",
                        "--offline",
                        "--no-audit",
                        "--no-fund",
                    ],
                    working_directory=str(staging),
                    readable_directories=[str(staging)],
                    writable_directories=[str(modules)],
                    readable_files=[
                        str(staging / "package.json"),
                        str(staging / "package-lock.json"),
                        str(npm_root / "package.json"),
                        str(npm_cli),
                        *isolated_node_files,
                    ],
                    recursive_readable_directories=[
                        str(path) for path in npm_read_roots
                    ],
                    timeout=90,
                )

            self.assertEqual(
                result.returncode,
                0,
                msg=(
                    "AppContainer npm rebuild failed: "
                    f"stdout={result.stdout!r} stderr={result.stderr!r}"
                ),
            )
            self.assertEqual(
                marker.read_text(encoding="utf-8"),
                "appcontainer-npm-hook-ok",
                "The install hook must run inside AppContainer with the expected restrictions.",
            )
            self.assertFalse(stage_write_attempt.exists())
            self.assertEqual(secret.read_text(encoding="utf-8"), "must-not-be-readable")
            with self.assertRaises(socket.timeout):
                listener.accept()

    def test_acl_mutex_serializes_other_server_processes(self) -> None:
        source_root = str(Path(__file__).resolve().parents[1] / "src")
        child_code = (
            "import sys; sys.path.insert(0, " + json.dumps(source_root) + ")\\n"
            "import time\\n"
            "from scratch_mcp.security.process import _windows_appcontainer_acl_lock\\n"
            "print('ready', flush=True)\\n"
            "with _windows_appcontainer_acl_lock():\\n"
            "    print('mutex-acquired', flush=True)\\n"
        )
        with _windows_appcontainer_acl_lock():
            child = subprocess.Popen(
                [sys.executable, "-c", child_code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertEqual(child.stdout.readline().strip(), "ready")
            with self.assertRaises(subprocess.TimeoutExpired):
                child.wait(timeout=0.2)

        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(
            child.returncode,
            0,
            msg=f"Cross-process ACL mutex child failed: stdout={stdout!r} stderr={stderr!r}",
        )
        self.assertEqual(stdout.strip(), "mutex-acquired")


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
