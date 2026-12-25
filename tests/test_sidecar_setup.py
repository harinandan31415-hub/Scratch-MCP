from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_sidecar_under_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
import sys
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class SidecarSetupTests(unittest.TestCase):
    def test_install_requires_exact_dependency_pins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
            with patch.dict("os.environ", {}, clear=False):
                for name in (
                    "SCRATCH_MCP_SCRATCH_VM_VERSION",
                    "SCRATCH_MCP_PACKAGER_VERSION",
                ):
                    import os
                    os.environ.pop(name, None)
                with self.assertRaisesRegex(ValueError, "exact x.y.z"):
                    client.setup(install=True)

    def test_install_generates_lock_and_uses_npm_ci(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[list[str]] = []

            def fake_run(command, **kwargs):
                commands.append(list(command))
                if "--package-lock-only" in command:
                    (runtime / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(command, 0, stdout="ok\n", stderr="")

            def fake_which(name):
                return f"/fake/{name}" if name in {"npm", "node"} else None

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                result = client.setup(install=True)

            self.assertTrue(result["npm_installed"])
            self.assertTrue(result["lockfile_present"])
            self.assertTrue(result["reproducible"])
            self.assertEqual(len(commands), 2)
            self.assertIn("--package-lock-only", commands[0])
            self.assertIn("ci", commands[1])
            package = json.loads((runtime / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(package["dependencies"]["scratch-vm"], "1.2.3")
            self.assertEqual(package["dependencies"]["@turbowarp/packager"], "2.3.4")

    def test_existing_runtime_without_lockfile_remains_loadable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td)
            (runtime / "sidecar.js").write_text("// sidecar", encoding="utf-8")
            (runtime / "node_modules").mkdir()
            client = LEGACY.NodeSidecarClient(str(runtime))
            with patch.object(LEGACY.shutil, "which", return_value="/fake/node"):
                self.assertTrue(client.is_ready())



    def test_setup_rejects_child_symlink_swapped_after_runtime_path_check(self) -> None:
        for child_name in ("sidecar.js", "package.json"):
            with self.subTest(child=child_name), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                runtime = base / "runtime"
                outside = base / "outside"
                runtime.mkdir()
                outside.mkdir()
                target = outside / child_name
                target.write_text("outside sentinel", encoding="utf-8")
                link = runtime / child_name
                client = LEGACY.NodeSidecarClient(str(runtime))
                original_resolver = client._runtime_child_path
                swapped = False

                def resolve_then_swap(name: str) -> Path:
                    nonlocal swapped
                    resolved = original_resolver(name)
                    if name == child_name and not swapped:
                        try:
                            link.symlink_to(target)
                        except (OSError, NotImplementedError) as exc:
                            self.skipTest(f"File symlink creation is unavailable: {exc}")
                        swapped = True
                    return resolved

                with patch.object(
                    client, "_runtime_child_path", side_effect=resolve_then_swap
                ):
                    client.setup(install=False)

                self.assertTrue(swapped)
                self.assertEqual(target.read_text(encoding="utf-8"), "outside sentinel")
                self.assertFalse(link.is_symlink())
                if child_name == "sidecar.js":
                    self.assertEqual(
                        link.read_text(encoding="utf-8"), LEGACY._NODE_SIDECAR_JS
                    )
                else:
                    package = json.loads(link.read_text(encoding="utf-8"))
                    self.assertEqual(package["name"], "scratch-mcp-runtime-sidecar")

    def test_setup_rejects_runtime_child_symlinks_that_escape_runtime_root(self) -> None:
        for child_name in ("sidecar.js", "package.json", "package-lock.json", "node_modules"):
            with self.subTest(child=child_name), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                runtime = base / "runtime"
                outside = base / "outside"
                runtime.mkdir()
                outside.mkdir()
                link = runtime / child_name

                if child_name == "node_modules":
                    target = outside / "modules"
                    target.mkdir()
                    try:
                        link.symlink_to(target, target_is_directory=True)
                    except (OSError, NotImplementedError):
                        self.skipTest("Directory symlinks are unavailable")
                else:
                    target = outside / child_name
                    target.write_text("outside sentinel", encoding="utf-8")
                    try:
                        link.symlink_to(target)
                    except (OSError, NotImplementedError):
                        self.skipTest("File symlinks are unavailable")

                client = LEGACY.NodeSidecarClient(str(runtime))
                with self.assertRaises(PermissionError):
                    client.setup(install=False)

                if child_name != "node_modules":
                    self.assertEqual(target.read_text(encoding="utf-8"), "outside sentinel")

if __name__ == "__main__":
    unittest.main()
