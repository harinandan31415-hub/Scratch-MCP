from __future__ import annotations

import importlib.util
import json
import os
import shutil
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
    def test_runtime_dependency_smoke_resolves_package_metadata_without_exports_subpaths(self) -> None:
        smoke_test = (
            ROOT / "tools" / "test_runtime_dependency_setup.py"
        ).read_text(encoding="utf-8")

        self.assertIn("function packageMetadata(packageSpecifier, expectedPackageName)", smoke_test)
        self.assertIn("fs.realpathSync(require.resolve(packageSpecifier))", smoke_test)
        self.assertIn(
            "packageMetadata('penguinmod-vm', 'scratch-vm')",
            smoke_test,
        )
        for package_name in (
            "scratch-vm",
            "penguinmod-vm",
            "@turbowarp/packager",
            "@turbowarp/scaffolding",
            "playwright",
        ):
            self.assertNotIn(
                f"require.resolve('{package_name}/package.json')",
                smoke_test,
            )

    def test_screenshot_uses_exported_scaffolding_min_entry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
            result = client.setup(
                install=False,
                include_penguinmod=False,
                include_packager=False,
                include_scaffolding=False,
            )
            generated_sidecar = Path(result["sidecar_js"]).read_text(
                encoding="utf-8"
            )

        self.assertIn(
            "require.resolve('@turbowarp/scaffolding/min')",
            generated_sidecar,
        )
        self.assertNotIn(
            "require.resolve('@turbowarp/scaffolding/dist/scaffolding-min.js')",
            generated_sidecar,
        )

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
                with self.assertRaisesRegex(ValueError, "exact registry version pins"):
                    client.setup(install=True)

    def test_penguinmod_vm_uses_official_git_repository_and_full_commit_pin(self) -> None:
        commit = "b57dd370602d2d7b800df7811f8144154e372141"
        with tempfile.TemporaryDirectory() as td:
            client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
            with patch.dict(
                "os.environ",
                {
                    "SCRATCH_MCP_PENGUINMOD_VM_GIT_REF": commit,
                    "SCRATCH_MCP_LINKEDOM_VERSION": "0.18.15",
                },
                clear=False,
            ):
                result = client.setup(
                    install=False,
                    include_penguinmod=True,
                    include_packager=False,
                )

            expected = (
                "git+https://github.com/PenguinMod/PenguinMod-Vm.git#"
                + commit
            )
            self.assertEqual(result["dependencies"]["penguinmod-vm"], expected)
            self.assertEqual(result["dependencies"]["linkedom"], "0.18.15")
            package = json.loads(
                (Path(result["runtime_dir"]) / "package.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(package["dependencies"]["penguinmod-vm"], expected)
            self.assertEqual(package["dependencies"]["linkedom"], "0.18.15")
            generated_sidecar = (
                Path(result["runtime_dir"]) / "sidecar.js"
            ).read_text(encoding="utf-8")
            self.assertIn("globalThis.DOMParser = DOMParser", generated_sidecar)
            self.assertIn("globalThis.window = parseHTML(", generated_sidecar)
            self.assertIn("globalThis.location = new URL(", generated_sidecar)

    def test_penguinmod_vm_rejects_a_moving_branch_or_short_commit(self) -> None:
        for ref in ("develop", "b57dd370602d", "not-a-commit"):
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as td:
                client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
                with patch.dict(
                    "os.environ",
                    {"SCRATCH_MCP_PENGUINMOD_VM_GIT_REF": ref},
                    clear=False,
                ):
                    with self.assertRaisesRegex(ValueError, "40-character commit SHA"):
                        client.setup(
                            install=False,
                            include_penguinmod=True,
                            include_packager=False,
                        )

    def test_install_generates_lock_and_uses_npm_ci(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[list[str]] = []

            def fake_run(command, **kwargs):
                commands.append(list(command))
                if "--package-lock-only" in command:
                    (Path(kwargs["cwd"]) / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )

                if "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )

                if "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(command, 0, stdout="ok\n", stderr="")

            def fake_which(name):
                return f"/fake/{name}" if name in {"npm", "node"} else None

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                result = client.setup(install=True)

            self.assertTrue(result["npm_installed"])
            self.assertTrue(result["lockfile_present"])
            self.assertTrue(result["reproducible"])
            self.assertFalse(result["npm_lifecycle_scripts_enabled"])
            self.assertEqual(result["npm_lifecycle_scripts_policy"], "disabled_by_default")
            self.assertEqual(len(commands), 2)
            self.assertIn("--package-lock-only", commands[0])
            self.assertIn("ci", commands[1])
            self.assertIn("--ignore-scripts", commands[1])
            package = json.loads((runtime / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(package["dependencies"]["scratch-vm"], "1.2.3")
            self.assertEqual(package["dependencies"]["@turbowarp/packager"], "2.3.4")





    def test_host_opt_in_enables_npm_lifecycle_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[list[str]] = []

            def fake_run(command, **kwargs):
                commands.append(list(command))
                if "--package-lock-only" in command:
                    (Path(kwargs["cwd"]) / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                elif "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(command, 0, stdout="ok\\n", stderr="")

            def fake_which(name):
                return f"/fake/{name}" if name in {"npm", "node"} else None

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "1",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                result = client.setup(install=True)

            self.assertTrue(result["npm_lifecycle_scripts_enabled"])
            self.assertEqual(result["npm_lifecycle_scripts_policy"], "host_opt_in")
            ci_command = next(command for command in commands if "ci" in command)
            self.assertNotIn("--ignore-scripts", ci_command)
    def test_bubblewrap_mode_splits_networked_download_from_offline_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[tuple[list[str], dict[str, object]]] = []

            def fake_run(command, **kwargs):
                commands.append((list(command), dict(kwargs)))
                if "--package-lock-only" in command:
                    (Path(kwargs["cwd"]) / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                elif "ci" in command:
                    self.assertIn("--ignore-scripts", command)
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                elif command[0] == "/usr/bin/bwrap":
                    for namespace_flag in (
                        "--unshare-user", "--unshare-ipc", "--unshare-pid",
                        "--unshare-net", "--unshare-uts", "--unshare-cgroup-try",
                        "--disable-userns",
                    ):
                        self.assertIn(namespace_flag, command)
                    self.assertNotIn("--unshare-all", command)
                    self.assertIn("--clearenv", command)
                    self.assertIn("--offline", command)
                    self.assertEqual(
                        kwargs.get("pass_fds"),
                        tuple(kwargs["pass_fds"]),
                    )
                    self.assertTrue(kwargs["pass_fds"])
                return subprocess.CompletedProcess(command, 0, stdout="ok\\n", stderr="")

            def fake_which(name):
                return {
                    "npm": "/usr/bin/npm",
                    "node": "/usr/bin/node",
                    "bwrap": "/usr/bin/bwrap",
                }.get(name)

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_PENGUINMOD_VM_GIT_REF": "b57dd370602d2d7b800df7811f8144154e372141",
                "SCRATCH_MCP_LINKEDOM_VERSION": "0.18.15",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "1",
                "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX": "bubblewrap",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                result = client.setup(install=True, include_penguinmod=True)

            self.assertTrue(result["npm_lifecycle_scripts_enabled"])
            self.assertTrue(result["npm_lifecycle_scripts_sandboxed"])
            self.assertEqual(result["dependencies"]["linkedom"], "0.18.15")
            self.assertEqual(
                result["dependencies"]["penguinmod-vm"],
                "git+https://github.com/PenguinMod/PenguinMod-Vm.git#"
                "b57dd370602d2d7b800df7811f8144154e372141",
            )
            self.assertEqual(
                result["npm_lifecycle_scripts_sandbox_policy"],
                "linux_bubblewrap_network_isolated",
            )
            self.assertEqual(result["npm_lifecycle_scripts_policy"], "host_opt_in")
            self.assertEqual(len(commands), 3)
            ci_index = next(i for i, (cmd, _) in enumerate(commands) if "ci" in cmd)
            sandbox_index = next(i for i, (cmd, _) in enumerate(commands) if cmd[0] == "/usr/bin/bwrap")
            self.assertLess(ci_index, sandbox_index)
            self.assertIn("--ignore-scripts", commands[ci_index][0])
            sandbox_command, sandbox_kwargs = commands[sandbox_index]
            self.assertEqual(sandbox_command[-4:], ["rebuild", "--offline", "--no-audit", "--no-fund"])
            self.assertTrue(sandbox_kwargs["pass_fds"])

    def test_bubblewrap_mode_fails_closed_when_launcher_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "1",
                "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX": "bubblewrap",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which",
                side_effect=lambda name: "/usr/bin/node" if name == "node" else None,
            ), patch.object(LEGACY.subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "bubblewrap"):
                    client.setup(install=True)
            run.assert_not_called()

    def test_npm_lockfile_generation_cannot_follow_runtime_child_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            outside = base / "outside"
            outside.mkdir()
            external_lock = outside / "package-lock.json"
            external_lock.write_text("external sentinel", encoding="utf-8")
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[tuple[list[str], dict[str, object]]] = []

            def fake_run(command, **kwargs):
                commands.append((list(command), dict(kwargs)))
                if "--package-lock-only" in command:
                    link = runtime / "package-lock.json"
                    try:
                        link.symlink_to(external_lock)
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"File symlinks are unavailable: {exc}")
                    # Simulate npm opening its lockfile by pathname after the
                    # host's preflight checks have completed.
                    (Path(kwargs["cwd"]) / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )

                if "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )

                if "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(
                    command, 0, stdout="ok\n", stderr=""
                )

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

            self.assertEqual(
                external_lock.read_text(encoding="utf-8"),
                "external sentinel",
                "npm lockfile generation must not write through a raced runtime-root symlink",
            )
            self.assertFalse((runtime / "package-lock.json").is_symlink())
            self.assertEqual(
                json.loads((runtime / "package-lock.json").read_text(encoding="utf-8"))["lockfileVersion"],
                3,
            )
            self.assertTrue(result["lockfile_present"])
            self.assertEqual(len(commands), 2)
            lock_cwd = commands[0][1]["cwd"]
            ci_cwd = commands[1][1]["cwd"]
            self.assertNotEqual(Path(lock_cwd).resolve(), runtime.resolve())
            self.assertNotEqual(Path(ci_cwd).resolve(), runtime.resolve())



    def test_rename_directory_in_directory_publishes_staged_node_modules(self) -> None:
        import scratch_mcp.security.paths as PATHS

        if os.name != "posix" or not PATHS.descriptor_relative_io_available():
            self.skipTest("This test requires POSIX descriptor-relative directory operations")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "runtime"
            root.mkdir()
            root_anchor = PATHS.open_directory_anchor(root, writable=True)
            staging_name, staging_anchor = PATHS.create_temporary_directory_anchor(
                root_anchor, prefix=".install-stage-"
            )
            try:
                staged_modules = Path(staging_anchor.path) / "node_modules"
                (staged_modules / "scratch-vm").mkdir(parents=True)
                marker = staged_modules / "scratch-vm" / "package.json"
                marker.write_text('{"name":"scratch-vm"}', encoding="utf-8")

                PATHS.rename_directory_in_directory(
                    staging_anchor, "node_modules", root_anchor, "node_modules"
                )

                self.assertEqual(
                    (root / "node_modules" / "scratch-vm" / "package.json").read_text(encoding="utf-8"),
                    '{"name":"scratch-vm"}',
                )
                self.assertFalse(staged_modules.exists())
            finally:
                staging_anchor.close()
                PATHS.remove_tree_in_directory(
                    root, staging_name, anchor=root_anchor, missing_ok=True,
                    close_anchor=False,
                )
                root_anchor.close()

    def test_npm_ci_fails_closed_on_runtime_node_modules_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            outside = base / "outside"
            outside_modules = outside / "node_modules"
            outside_modules.mkdir(parents=True)
            sentinel = outside_modules / "keep.txt"
            sentinel.write_text("external sentinel", encoding="utf-8")
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[tuple[list[str], dict[str, object]]] = []

            def fake_run(command, **kwargs):
                commands.append((list(command), dict(kwargs)))
                cwd = Path(kwargs["cwd"])
                if "--package-lock-only" in command:
                    (cwd / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                elif "ci" in command:
                    # Race the live destination after all setup preflight checks.
                    link = runtime / "node_modules"
                    try:
                        link.symlink_to(outside_modules, target_is_directory=True)
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"Directory symlinks are unavailable: {exc}")
                    installed = cwd / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(
                    command, 0, stdout="ok\n", stderr=""
                )

            def fake_which(name):
                return f"/fake/{name}" if name in {"npm", "node"} else None

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(OSError):
                    client.setup(install=True)

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "external sentinel")
            self.assertFalse((outside_modules / "scratch-vm").exists())
            self.assertEqual(len(commands), 2)
            self.assertNotEqual(Path(commands[1][1]["cwd"]).resolve(), runtime.resolve())

    def test_runtime_subprocess_cwd_fallback_is_disabled_in_strict_mode(self) -> None:
        runtime = Path(tempfile.gettempdir()) / "scratch-mcp-runtime-fallback"
        anchor = object()
        with patch.object(
            LEGACY, "_directory_anchor_subprocess_cwd",
            side_effect=LEGACY._PathPolicyError("procfs unavailable"),
        ):
            with patch.dict("os.environ", {"SCRATCH_MCP_PATH_MODE": "legacy"}, clear=False):
                self.assertEqual(
                    LEGACY._runtime_subprocess_cwd_kwargs(runtime, anchor),
                    {"cwd": str(runtime)},
                )
            with patch.dict("os.environ", {"SCRATCH_MCP_PATH_MODE": "strict"}, clear=False):
                with self.assertRaisesRegex(RuntimeError, "handle-backed"):
                    LEGACY._runtime_subprocess_cwd_kwargs(runtime, anchor)

    def test_node_sidecar_start_uses_legacy_cwd_when_native_directory_handles_unavailable(self) -> None:
        runtime = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(runtime, ignore_errors=True))
        (runtime / "sidecar.js").write_text("// sidecar", encoding="utf-8")
        (runtime / "node_modules").mkdir()
        client = LEGACY.NodeSidecarClient(str(runtime))

        class FakeProcess:
            def __init__(self):
                self.stdin = None
                self.stdout = None

            @staticmethod
            def poll():
                return 0

        fake_process = FakeProcess()
        env = {"SCRATCH_MCP_PATH_MODE": "legacy"}
        with patch.dict("os.environ", env, clear=False), patch.object(
            LEGACY.shutil, "which", return_value="/fake/node"
        ), patch.object(
            LEGACY, "_descriptor_relative_io_available", return_value=False
        ), patch.object(
            LEGACY, "_native_windows_handle_io_available", return_value=False
        ), patch.object(
            LEGACY, "_open_directory_anchor"
        ) as open_anchor, patch.object(
            LEGACY.subprocess, "Popen", return_value=fake_process
        ) as popen, patch.object(LEGACY.threading, "Thread") as thread:
            client._ensure_started()

        open_anchor.assert_not_called()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["/fake/node", str(runtime / "sidecar.js")])
        self.assertEqual(kwargs["cwd"], str(runtime))
        self.assertNotIn("pass_fds", kwargs)
        thread.assert_called_once()
        client.close()

    def test_node_sidecar_process_starts_from_anchored_runtime_directory(self) -> None:
        runtime = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(runtime, ignore_errors=True))
        (runtime / "sidecar.js").write_text("// sidecar", encoding="utf-8")
        (runtime / "node_modules").mkdir()
        client = LEGACY.NodeSidecarClient(str(runtime))

        class FakeProcess:
            def __init__(self):
                self.stdin = None
                self.stdout = None

            @staticmethod
            def poll():
                return 0

        fake_process = FakeProcess()
        env = {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(runtime.parent)}
        with patch.dict("os.environ", env, clear=False), patch.object(
            LEGACY.shutil, "which", return_value="/fake/node"
        ), patch.object(
            LEGACY.subprocess, "Popen", return_value=fake_process
        ) as popen, patch.object(LEGACY.threading, "Thread") as thread:
            client._ensure_started()

        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["/fake/node", "sidecar.js"])
        self.assertTrue(str(kwargs["cwd"]).startswith("/proc/self/fd/"))
        self.assertIn("pass_fds", kwargs)
        self.assertTrue(kwargs["pass_fds"])
        thread.assert_called_once()
        client.close()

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



    def test_npm_subprocess_working_directory_tracks_retained_runtime_root(self) -> None:
        import scratch_mcp.security.paths as paths
        import sys

        if not paths.descriptor_relative_io_available():
            self.skipTest("This process-cwd race test requires POSIX directory descriptors")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            anchor = paths.open_directory_anchor(runtime)
            try:
                cwd, pass_fds = paths.directory_anchor_subprocess_cwd(anchor)
                self.assertTrue(cwd.startswith("/proc/self/fd/"))
                self.assertIn(anchor.descriptor, pass_fds)

                moved = base / "runtime-original"
                runtime.rename(moved)
                runtime.mkdir()
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from pathlib import Path; Path('cwd-marker.txt').write_text('anchored', encoding='utf-8')",
                    ],
                    cwd=cwd,
                    pass_fds=pass_fds,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(
                    (moved / "cwd-marker.txt").read_text(encoding="utf-8"),
                    "anchored",
                )
                self.assertFalse((runtime / "cwd-marker.txt").exists())
            finally:
                anchor.close()

    def test_npm_setup_passes_retained_runtime_cwd_to_subprocesses(self) -> None:
        import scratch_mcp.security.paths as paths

        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            client = LEGACY.NodeSidecarClient(str(runtime))
            commands: list[tuple[list[str], dict[str, object]]] = []

            def fake_run(command, **kwargs):
                commands.append((list(command), dict(kwargs)))
                if "--package-lock-only" in command:
                    (Path(kwargs["cwd"]) / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                if "ci" in command:
                    installed = Path(kwargs["cwd"]) / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(
                    command, 0, stdout="ok\n", stderr=""
                )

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
            self.assertEqual(len(commands), 2)
            for _command, kwargs in commands:
                self.assertEqual(kwargs["cwd"].startswith("/proc/self/fd/"), True)
                self.assertIn("pass_fds", kwargs)
                self.assertTrue(kwargs["pass_fds"])

    def test_setup_rejects_runtime_root_symlink_escape_in_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            external_file = outside / "keep.txt"
            external_file.write_text("outside sentinel", encoding="utf-8")
            runtime_link = workspace / "runtime"
            try:
                runtime_link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Directory symlinks are unavailable: {exc}")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict("os.environ", env, clear=False):
                client = LEGACY.NodeSidecarClient(str(runtime_link))
                with self.assertRaises(PermissionError):
                    client.setup(install=False)

            self.assertEqual(external_file.read_text(encoding="utf-8"), "outside sentinel")
            self.assertFalse((outside / "sidecar.js").exists())

    def test_setup_rejects_runtime_parent_symlink_swap_after_authorization(self) -> None:
        import os
        import scratch_mcp.security.paths as paths

        if not paths.descriptor_relative_io_available():
            self.skipTest("This race test requires POSIX descriptor-relative directory handles")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            parent = workspace / "runtime-parent"
            parent.mkdir()
            outside_parent = outside / "runtime-parent"
            outside_parent.mkdir()
            runtime = parent / "sidecar"
            moved_parent = workspace / "runtime-parent-original"
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            original_open = paths._open_directory_fd
            swapped = False

            def swap_parent_before_open(path, *, create=False, create_mode=0o777):
                nonlocal swapped
                if Path(path) == runtime and not swapped:
                    parent.rename(moved_parent)
                    parent.symlink_to(outside_parent, target_is_directory=True)
                    swapped = True
                return original_open(
                    path, create=create, create_mode=create_mode
                )

            with patch.dict("os.environ", env, clear=False):
                client = LEGACY.NodeSidecarClient(str(runtime))
                with patch.object(
                    paths, "_open_directory_fd", side_effect=swap_parent_before_open
                ):
                    with self.assertRaises((PermissionError, OSError)):
                        client.setup(install=False)

            self.assertTrue(swapped)
            self.assertFalse((outside_parent / "sidecar.js").exists())
            self.assertFalse((outside_parent / "package.json").exists())

    def test_setup_creates_runtime_root_through_directory_handles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "missing" / "runtime" / "sidecar"
            client = LEGACY.NodeSidecarClient(str(runtime))
            with patch.object(
                Path, "mkdir",
                side_effect=AssertionError("runtime setup must not use Path.mkdir"),
            ):
                result = client.setup(install=False)

            self.assertTrue(runtime.is_dir())
            self.assertTrue((runtime / "sidecar.js").is_file())
            self.assertTrue((runtime / "package.json").is_file())
            self.assertEqual(Path(result["runtime_dir"]), runtime)
            if os.name == "posix":
                self.assertEqual(runtime.stat().st_mode & 0o777, 0o700)


class WindowsAppContainerSidecarSetupTests(unittest.TestCase):
    def test_appcontainer_mode_runs_offline_rebuild_with_readonly_npm_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            node_root = root / "node"
            npm_root = node_root / "node_modules" / "npm"
            npm_cli = npm_root / "bin" / "npm-cli.js"
            node_root.mkdir()
            npm_cli.parent.mkdir(parents=True)
            (npm_root / "lib").mkdir()
            (npm_root / "node_modules").mkdir()
            node_path = node_root / "node.exe"
            npm_cmd = node_root / "npm.cmd"
            node_path.write_text("trusted test node placeholder", encoding="utf-8")
            npm_cmd.write_text("@echo off\\r\\n", encoding="utf-8")
            npm_cli.write_text("// trusted test npm cli placeholder\\n", encoding="utf-8")
            (npm_root / "package.json").write_text(
                json.dumps({"name": "npm", "version": "10.0.0"}),
                encoding="utf-8",
            )
            client = LEGACY.NodeSidecarClient(str(root / "runtime"))
            commands: list[tuple[list[str], dict[str, object]]] = []
            sandbox_calls: list[dict[str, object]] = []

            def fake_run(command, **kwargs):
                commands.append((list(command), dict(kwargs)))
                cwd = Path(kwargs["cwd"])
                if "--package-lock-only" in command:
                    (cwd / "package-lock.json").write_text(
                        json.dumps({"lockfileVersion": 3, "packages": {}}),
                        encoding="utf-8",
                    )
                elif "ci" in command:
                    installed = cwd / "node_modules" / "scratch-vm"
                    installed.mkdir(parents=True, exist_ok=True)
                    (installed / "package.json").write_text(
                        json.dumps({"name": "scratch-vm", "version": "1.2.3"}),
                        encoding="utf-8",
                    )
                return subprocess.CompletedProcess(
                    command, 0, stdout="ok\\n", stderr=""
                )

            def fake_appcontainer(**kwargs):
                captured = dict(kwargs)
                copied_tree = Path(kwargs["read_only_directory_copies"][0][1])
                try:
                    shutil.copytree(
                        kwargs["read_only_directory_copies"][0][0],
                        copied_tree,
                        dirs_exist_ok=True,
                        copy_function=shutil.copyfile,
                    )
                    captured["toolchain_node_was_present"] = Path(
                        kwargs["executable"]
                    ).is_file()
                    captured["toolchain_npm_cli_was_present"] = Path(
                        kwargs["arguments"][0]
                    ).is_file()
                    sandbox_calls.append(captured)
                    return subprocess.CompletedProcess(
                        [kwargs["executable"], *kwargs["arguments"]],
                        0,
                        stdout="sandboxed rebuild ok\\n",
                        stderr="",
                    )
                finally:
                    if copied_tree.exists():
                        shutil.rmtree(copied_tree)

            def fake_which(name):
                return {
                    "node": str(node_path),
                    "npm": str(npm_cmd),
                }.get(name)

            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "1",
                "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX": "appcontainer",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.sys, "platform", "win32"
            ), patch.object(
                LEGACY.shutil, "which", side_effect=fake_which
            ), patch.object(
                LEGACY.subprocess, "run", side_effect=fake_run
            ), patch.object(
                LEGACY, "_run_windows_appcontainer_process", side_effect=fake_appcontainer,
                create=True,
            ):
                result = client.setup(install=True)

            self.assertTrue(result["npm_installed"])
            self.assertTrue(result["npm_lifecycle_scripts_enabled"])
            self.assertTrue(result["npm_lifecycle_scripts_sandboxed"])
            self.assertEqual(
                result["npm_lifecycle_scripts_sandbox_policy"],
                "windows_appcontainer_network_isolated",
            )
            self.assertEqual(len(commands), 2)
            ci_command = next(command for command, _ in commands if "ci" in command)
            self.assertIn("--ignore-scripts", ci_command)
            self.assertEqual(len(sandbox_calls), 1)

            sandbox = sandbox_calls[0]
            copied_npm_root = Path(sandbox["read_only_directory_copies"][0][1])
            toolchain = copied_npm_root.parent
            copied_npm_cli = Path(sandbox["arguments"][0])
            self.assertEqual(toolchain.name, "toolchain")
            self.assertEqual(Path(sandbox["executable"]), node_path)
            self.assertEqual(toolchain.parent, working if "working" in locals() else toolchain.parent)
            self.assertTrue(sandbox["toolchain_node_was_present"])
            self.assertTrue(sandbox["toolchain_npm_cli_was_present"])
            self.assertEqual(copied_npm_cli, copied_npm_root / "bin" / "npm-cli.js")
            self.assertFalse(copied_npm_root.exists())
            self.assertEqual(
                [(Path(source), Path(destination)) for source, destination in sandbox["read_only_directory_copies"]],
                [(npm_root, copied_npm_root)],
            )
            self.assertFalse(copied_npm_cli.is_relative_to(npm_root))
            self.assertEqual(
                sandbox["arguments"][1:],
                ["rebuild", "--offline", "--no-audit", "--no-fund"],
            )
            working = Path(sandbox["working_directory"])
            self.assertEqual(
                [Path(path) for path in sandbox["readable_directories"]],
                [working, node_root],
            )
            self.assertEqual(
                Path(sandbox["writable_directories"][0]),
                working / "node_modules",
            )
            self.assertEqual(sandbox.get("recursive_readable_directories", []), [])
            readable_files = {Path(path) for path in sandbox["readable_files"]}
            self.assertIn(working / "package.json", readable_files)
            self.assertIn(working / "package-lock.json", readable_files)
            self.assertNotIn(npm_cli, readable_files)
            self.assertNotIn(npm_root / "package.json", readable_files)

    def test_appcontainer_mode_fails_closed_on_non_windows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LEGACY.NodeSidecarClient(str(Path(td) / "runtime"))
            env = {
                "SCRATCH_MCP_SCRATCH_VM_VERSION": "1.2.3",
                "SCRATCH_MCP_PACKAGER_VERSION": "2.3.4",
                "SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS": "1",
                "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX": "appcontainer",
            }
            with patch.dict("os.environ", env, clear=False), patch.object(
                LEGACY.sys, "platform", "linux"
            ), patch.object(LEGACY.subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "supported only on Windows"):
                    client.setup(install=True)
            run.assert_not_called()

if __name__ == "__main__":
    unittest.main()
