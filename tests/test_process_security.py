from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from scratch_mcp.security.process import (  # noqa: E402
    ProcessSandboxError,
    build_linux_bubblewrap_command,
    _copy_appcontainer_read_only_directory,
    _windows_appcontainer_path_grants,
)


class AppContainerReadOnlyCopyTests(unittest.TestCase):
    def test_copies_nested_regular_files_into_an_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "destination"
            nested = source / "lib" / "nested"
            nested.mkdir(parents=True)
            destination.mkdir()
            (source / "package.json").write_text('{"name":"npm"}', encoding="utf-8")
            (nested / "entry.js").write_text("module.exports = 1;\\n", encoding="utf-8")

            _copy_appcontainer_read_only_directory(source, destination)

            self.assertEqual(
                (destination / "package.json").read_text(encoding="utf-8"),
                '{"name":"npm"}',
            )
            self.assertEqual(
                (destination / "lib" / "nested" / "entry.js").read_text(encoding="utf-8"),
                "module.exports = 1;\\n",
            )

    def test_rejects_source_symlinks_instead_of_following_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "destination"
            source.mkdir()
            destination.mkdir()
            outside = root / "outside.txt"
            outside.write_text("must-not-copy", encoding="utf-8")
            link = source / "redirected.txt"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Symlink creation is unavailable on this runner: {exc}")

            with self.assertRaisesRegex(ProcessSandboxError, "link or reparse point"):
                _copy_appcontainer_read_only_directory(source, destination)
            self.assertFalse((destination / "redirected.txt").exists())


class LinuxProcessSandboxCommandTests(unittest.TestCase):
    def test_builds_networkless_allowlist_command_from_inherited_directory_fd(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            descriptor = os.open(
                temporary, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                command, pass_fds = build_linux_bubblewrap_command(
                    bubblewrap_executable="/usr/bin/bwrap",
                    npm_executable="/usr/bin/env",
                    node_executable="/usr/bin/env",
                    staging_descriptor=descriptor,
                    platform="linux",
                )
            finally:
                os.close(descriptor)

        self.assertEqual(pass_fds, (descriptor,))
        for required_namespace in (
            "--unshare-user", "--unshare-ipc", "--unshare-pid",
            "--unshare-net", "--unshare-uts", "--unshare-cgroup-try",
            "--disable-userns",
        ):
            self.assertIn(required_namespace, command)
        self.assertNotIn("--unshare-all", command)
        self.assertIn("--new-session", command)
        self.assertIn("--die-with-parent", command)
        self.assertIn("--ro-bind", command)
        self.assertIn("/usr", command)
        self.assertIn("--tmpfs", command)
        self.assertIn("--clearenv", command)
        self.assertEqual(command[command.index("--cap-drop") + 1], "ALL")
        playwright_skip_index = command.index("PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD")
        self.assertEqual(command[playwright_skip_index - 1], "--setenv")
        self.assertEqual(command[playwright_skip_index + 1], "1")
        self.assertIn("--setenv", command)
        self.assertIn("HOME", command)
        self.assertIn("--bind", command)
        bind_index = command.index("--bind")
        self.assertEqual(command[bind_index + 1], f"/proc/self/fd/{descriptor}")
        self.assertEqual(command[bind_index + 2], "/work")
        self.assertEqual(command[command.index("--chdir") + 1], "/work")
        self.assertEqual(command[-4:], ["rebuild", "--offline", "--no-audit", "--no-fund"])
        self.assertEqual(command[command.index("--") + 1], str(Path("/usr/bin/env").resolve()))

    def test_rejects_non_linux_platforms(self) -> None:
        with self.assertRaisesRegex(ProcessSandboxError, "only on Linux"):
            build_linux_bubblewrap_command(
                bubblewrap_executable="/usr/bin/bwrap",
                npm_executable="/usr/bin/env",
                node_executable="/usr/bin/env",
                staging_descriptor=0,
                platform="win32",
            )

    def test_rejects_executables_outside_the_read_only_system_mounts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            descriptor = os.open(
                temporary, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                with self.assertRaisesRegex(ProcessSandboxError, "outside the sandbox"):
                    build_linux_bubblewrap_command(
                        bubblewrap_executable="/usr/bin/bwrap",
                        npm_executable="/usr/bin/env",
                        node_executable="/home/example/.nvm/node",
                        staging_descriptor=descriptor,
                        platform="linux",
                    )
            finally:
                os.close(descriptor)

    def test_real_npm_rebuild_runs_local_install_hook_offline_in_sandbox(self) -> None:
        import json
        import subprocess
        import shutil

        if sys.platform != "linux":
            self.skipTest("bubblewrap npm integration is Linux-only")
        bwrap = shutil.which("bwrap")
        npm = Path("/usr/bin/npm")
        node = Path("/usr/bin/node")
        if not bwrap or not npm.is_file() or not node.is_file():
            if os.environ.get("SCRATCH_MCP_REQUIRE_LIVE_BWRAP") == "1":
                self.fail("CI requires bubblewrap plus system-installed /usr/bin/npm and /usr/bin/node")
            self.skipTest("bubblewrap or system Node.js/npm is unavailable")

        with tempfile.TemporaryDirectory(prefix="scratch-mcp-npm-rebuild-") as temporary:
            staging = Path(temporary)
            package = staging / "node_modules" / "scratch-mcp-local-hook"
            package.mkdir(parents=True)
            (staging / "package.json").write_text(
                json.dumps({
                    "name": "scratch-mcp-rebuild-fixture",
                    "version": "1.0.0",
                    "private": True,
                    "dependencies": {"scratch-mcp-local-hook": "1.0.0"},
                }),
                encoding="utf-8",
            )
            (package / "package.json").write_text(
                json.dumps({
                    "name": "scratch-mcp-local-hook",
                    "version": "1.0.0",
                    "scripts": {"install": "node install.js"},
                }),
                encoding="utf-8",
            )
            (package / "install.js").write_text(
                "require('fs').writeFileSync('sandbox-hook-ran.txt', 'ran');\n",
                encoding="utf-8",
            )

            descriptor = os.open(
                staging, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                command, pass_fds = build_linux_bubblewrap_command(
                    bubblewrap_executable=bwrap,
                    npm_executable=str(npm),
                    node_executable=str(node),
                    staging_descriptor=descriptor,
                )
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    close_fds=True,
                    shell=False,
                    pass_fds=pass_fds,
                    env=os.environ.copy(),
                )
            finally:
                os.close(descriptor)

            self.assertEqual(
                result.returncode,
                0,
                msg=f"sandboxed npm rebuild failed: stdout={result.stdout!r} stderr={result.stderr!r}",
            )
            self.assertEqual(
                (package / "sandbox-hook-ran.txt").read_text(encoding="utf-8"),
                "ran",
            )

    def test_rejects_a_file_descriptor_instead_of_a_directory(self) -> None:
        with tempfile.NamedTemporaryFile() as temporary:
            descriptor = os.open(temporary.name, os.O_RDONLY)
            try:
                with self.assertRaisesRegex(ProcessSandboxError, "refer to a directory"):
                    build_linux_bubblewrap_command(
                        bubblewrap_executable="/usr/bin/bwrap",
                        npm_executable="/usr/bin/env",
                        node_executable="/usr/bin/env",
                        staging_descriptor=descriptor,
                        platform="linux",
                    )
            finally:
                os.close(descriptor)



class LinuxBubblewrapLiveIntegrationTests(unittest.TestCase):
    """Exercise real bubblewrap boundaries; CI installs bwrap and requires this test."""

    def test_live_sandbox_hides_host_and_network_but_keeps_staging_writable(self) -> None:
        import shutil
        import socket
        import subprocess

        if sys.platform != "linux":
            self.skipTest("bubblewrap live integration is Linux-only")
        bwrap = shutil.which("bwrap")
        python = Path("/usr/bin/python3")
        if not bwrap or not python.is_file():
            if os.environ.get("SCRATCH_MCP_REQUIRE_LIVE_BWRAP") == "1":
                self.fail("CI requires bubblewrap and /usr/bin/python3 for live sandbox validation")
            self.skipTest("bubblewrap or the system Python interpreter is unavailable")

        with tempfile.TemporaryDirectory(prefix="scratch-mcp-bwrap-live-") as temporary:
            staging = Path(temporary) / "staging"
            staging.mkdir()
            host_file = Path.home() / f".scratch-mcp-host-probe-{os.getpid()}"
            host_file.write_text("host-only", encoding="utf-8")
            self.addCleanup(lambda: host_file.unlink(missing_ok=True))

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            self.addCleanup(listener.close)
            port = listener.getsockname()[1]

            probe = staging / "probe.sh"
            probe.write_text(
                "#!/bin/sh\n"
                "set -eu\n"
                "test ! -e \"$1\"\n"
                "if env | grep -q '^SCRATCH_MCP_TEST_HOST_SECRET='; then exit 40; fi\n"
                "test \"$HOME\" = /tmp\n"
                "test ! -e \"/proc/$2\"\n"
                "if touch /usr/.scratch-mcp-live-probe 2>/dev/null; then "
                "rm -f /usr/.scratch-mcp-live-probe; exit 41; fi\n"
                "printf sandbox-ok > /work/result.txt\n"
                "python3 -c 'import socket,sys; s=socket.socket(); s.settimeout(1)\n"
                "try: s.connect((\"127.0.0.1\", int(sys.argv[1])))\n"
                "except OSError: sys.exit(0)\n"
                "sys.exit(42)' \"$3\"\n"
                "exit 0\n",
                encoding="utf-8",
            )

            descriptor = os.open(
                staging, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                command, pass_fds = build_linux_bubblewrap_command(
                    bubblewrap_executable=bwrap,
                    npm_executable="/usr/bin/env",
                    node_executable=str(python),
                    staging_descriptor=descriptor,
                )
                # Replace only the final command. All namespace, mount,
                # environment and descriptor arguments come from production code.
                command = command[:command.index("--") + 1] + [
                    "/bin/sh", "/work/probe.sh", str(host_file),
                    str(os.getpid()), str(port),
                ]
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    close_fds=True,
                    shell=False,
                    pass_fds=pass_fds,
                    env={
                        **os.environ,
                        "SCRATCH_MCP_TEST_HOST_SECRET": "must-not-cross-boundary",
                    },
                )
            finally:
                os.close(descriptor)

            self.assertEqual(
                result.returncode,
                0,
                msg=f"bubblewrap integration failed: stdout={result.stdout!r} stderr={result.stderr!r}",
            )
            self.assertEqual((staging / "result.txt").read_text(encoding="utf-8"), "sandbox-ok")
            self.assertEqual(host_file.read_text(encoding="utf-8"), "host-only")



class WindowsAppContainerAclSerializationTests(unittest.TestCase):
    def test_overlapping_grant_lifetimes_are_serialized(self) -> None:
        active = 0
        peak_active = 0
        state_lock = threading.Lock()
        first_entered = threading.Event()
        second_attempting = threading.Event()
        second_entered = threading.Event()
        release_first = threading.Event()
        errors: list[BaseException] = []

        class FakePathGrant:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self):
                nonlocal active, peak_active
                with state_lock:
                    active += 1
                    peak_active = max(peak_active, active)
                return self

            def __exit__(self, exc_type, exc, tb):
                nonlocal active
                with state_lock:
                    active -= 1
                return False

        def first_worker() -> None:
            try:
                with _windows_appcontainer_path_grants(
                    "test-appcontainer-sid",
                    [(Path.cwd(), 0x00120089, False, False, True)],
                ):
                    first_entered.set()
                    if not release_first.wait(5):
                        raise AssertionError("Timed out holding the first ACL grant scope.")
            except BaseException as exc:
                errors.append(exc)

        def second_worker() -> None:
            try:
                second_attempting.set()
                with _windows_appcontainer_path_grants(
                    "test-appcontainer-sid",
                    [(Path.cwd(), 0x00120089, False, False, True)],
                ):
                    second_entered.set()
            except BaseException as exc:
                errors.append(exc)

        with patch(
            "scratch_mcp.security.process._WindowsAppContainerPathGrant",
            FakePathGrant,
        ):
            first = threading.Thread(target=first_worker)
            second = threading.Thread(target=second_worker)
            first.start()
            self.assertTrue(first_entered.wait(2), "The first ACL scope did not start.")
            second.start()
            self.assertTrue(second_attempting.wait(2), "The second ACL scope did not start waiting.")
            try:
                self.assertFalse(
                    second_entered.wait(0.15),
                    "A second run entered while the first run's ACL snapshot was live.",
                )
            finally:
                release_first.set()
            first.join(5)
            second.join(5)

        self.assertFalse(first.is_alive(), "The first ACL worker did not finish.")
        self.assertFalse(second.is_alive(), "The second ACL worker did not finish.")
        self.assertEqual(errors, [])
        self.assertEqual(peak_active, 1)


if __name__ == "__main__":
    unittest.main()
