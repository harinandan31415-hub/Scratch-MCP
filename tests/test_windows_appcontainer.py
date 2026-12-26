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
    def test_appcontainer_child_process_and_readonly_runtime_are_confined(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Windows AppContainer CI requires Node.js.")
        node_path = Path(node).resolve(strict=True)
        node_root = node_path.parent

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
            npm_runtime_copy = staging / "toolchain" / "npm-package"
            npm_source = base / "npm-source"
            npm_bin = npm_source / "bin"
            npm_lib = npm_source / "lib"
            npm_bin.mkdir(parents=True)
            npm_lib.mkdir()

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

            # A compact npm-compatible dispatcher exercises the runtime-copy
            # mechanism and inherited child-process restrictions without copying
            # thousands of files from the hosted runner's global npm installation.
            # Real npm lifecycle execution and pinned dependencies are separately
            # covered by the Linux bubblewrap and installer-wiring tests.
            (npm_source / "package.json").write_text(
                json.dumps({"name": "scratch-mcp-appcontainer-npm-fixture", "version": "1.0.0"}),
                encoding="utf-8",
            )
            (npm_lib / "rebuild.js").write_text(
                "const { spawnSync } = require('child_process');\n"
                "const path = require('path');\n"
                "module.exports = function runRebuild() {\n"
                "  const expected = ['rebuild', '--offline', '--no-audit', '--no-fund'];\n"
                "  if (JSON.stringify(process.argv.slice(2)) !== JSON.stringify(expected)) return 51;\n"
                "  const hook = path.join(process.cwd(), 'node_modules', 'scratch-mcp-appcontainer-probe', 'install.js');\n"
                "  const child = spawnSync(process.execPath, [hook], { cwd: process.cwd(), env: process.env, stdio: 'inherit' });\n"
                "  if (child.error) { console.error(child.error); return 52; }\n"
                "  return child.status === null ? 53 : child.status;\n"
                "};\n",
                encoding="utf-8",
            )
            (npm_bin / "npm-cli.js").write_text(
                "process.exit(require('../lib/rebuild.js')());\n",
                encoding="utf-8",
            )

            install_script = (
                "const fs = require('fs');\n"
                "const net = require('net');\n"
                "const path = require('path');\n"
                + f"const secret = {json.dumps(str(secret))};\n"
                + f"const stageWriteAttempt = {json.dumps(str(stage_write_attempt))};\n"
                + f"const npmRuntimeCopy = {json.dumps(str(npm_runtime_copy))};\n"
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
                + "let npmWriteDenied = false;\n"
                + "try { fs.writeFileSync(path.join(npmRuntimeCopy, 'write-attempt.txt'), 'escaped'); } catch (error) {\n"
                + "  npmWriteDenied = error.code === 'EACCES' || error.code === 'EPERM';\n"
                + "}\n"
                + "if (!npmWriteDenied) process.exit(45);\n"
                + "const socket = new net.Socket();\n"
                + "const passed = () => { fs.writeFileSync(marker, 'appcontainer-child-hook-ok'); process.exit(0); };\n"
                + "const networkTimer = setTimeout(() => { socket.destroy(); passed(); }, 1500);\n"
                + "socket.once('connect', () => { clearTimeout(networkTimer); socket.destroy(); process.exit(44); });\n"
                + "socket.once('error', () => { clearTimeout(networkTimer); passed(); });\n"
                + "socket.connect(port, '127.0.0.1');\n"
            )
            (package / "install.js").write_text(install_script, encoding="utf-8")

            # Keep Node's executable and DLLs in private staging. The small
            # npm-compatible runtime fixture is copied by the helper after an empty
            # destination receives its read-only inheritable AppContainer ACE.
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
            isolated_node = toolchain / node_path.name
            isolated_npm_cli = npm_runtime_copy / "bin" / "npm-cli.js"
            self.assertTrue(isolated_node.is_file())
            self.assertFalse(npm_runtime_copy.exists())

            # The dispatcher launches the install hook as a child Node process,
            # so these checks cover inherited AppContainer confinement.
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
                        *isolated_node_files,
                    ],
                    read_only_directory_copies=[
                        (str(npm_source), str(npm_runtime_copy)),
                    ],
                    timeout=90,
                )

            self.assertEqual(
                result.returncode,
                0,
                msg=(
                    "AppContainer child-process harness failed: "
                    f"stdout={result.stdout!r} stderr={result.stderr!r}"
                ),
            )
            self.assertEqual(
                marker.read_text(encoding="utf-8"),
                "appcontainer-child-hook-ok",
                "The child hook must run inside AppContainer with the expected restrictions.",
            )
            self.assertFalse(stage_write_attempt.exists())
            self.assertFalse(npm_runtime_copy.exists())
            self.assertEqual(secret.read_text(encoding="utf-8"), "must-not-be-readable")
            with self.assertRaises(socket.timeout):
                listener.accept()

    def test_acl_mutex_serializes_other_server_processes(self) -> None:
        source_root = str(Path(__file__).resolve().parents[1] / "src")
        child_code = (
            "import sys; sys.path.insert(0, " + json.dumps(source_root) + ")\n"
            "from scratch_mcp.security.process import _windows_appcontainer_acl_lock\n"
            "print('ready', flush=True)\n"
            "with _windows_appcontainer_acl_lock():\n"
            "    print('mutex-acquired', flush=True)\n"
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
