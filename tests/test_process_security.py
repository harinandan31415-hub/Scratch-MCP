from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from scratch_mcp.security.process import (  # noqa: E402
    ProcessSandboxError,
    build_linux_bubblewrap_command,
)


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
        self.assertIn("--unshare-all", command)
        self.assertIn("--new-session", command)
        self.assertIn("--die-with-parent", command)
        self.assertIn("--ro-bind", command)
        self.assertIn("/usr", command)
        self.assertIn("--tmpfs", command)
        self.assertIn("--clearenv", command)
        self.assertEqual(command[command.index("--cap-drop") + 1], "ALL")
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


if __name__ == "__main__":
    unittest.main()
