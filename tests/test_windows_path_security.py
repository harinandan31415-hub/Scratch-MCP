from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scratch_mcp.security import PathPolicyError
import scratch_mcp.security.paths as paths


@unittest.skipUnless(os.name == "nt", "Native Windows handle tests require Windows.")
class WindowsPathSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.workspace = base / "workspace"
        self.outside = base / "outside"
        self.workspace.mkdir()
        self.outside.mkdir()
        self.env = patch.dict(
            os.environ,
            {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
            },
            clear=False,
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def _native_component_opener(self):
        opener = getattr(paths, "_windows_open_relative_component", None)
        self.assertTrue(
            callable(opener),
            "Windows path operations must use a native handle-relative component opener.",
        )
        self.assertTrue(
            paths.native_windows_handle_io_available(),
            "The native Windows handle-relative backend must be available on Windows.",
        )
        return opener

    def _create_file_symlink(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"File symlink creation is unavailable: {exc}")

    def _create_directory_symlink(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Directory symlink creation is unavailable: {exc}")

    def test_native_backend_opens_regular_file(self) -> None:
        self._native_component_opener()
        target = self.workspace / "project.sb3"
        target.write_bytes(b"workspace project")

        with paths.open_authorized_file(target) as stream:
            self.assertEqual(stream.read(), b"workspace project")

    def test_final_reparse_swap_after_authorization_is_rejected(self) -> None:
        original_open = self._native_component_opener()
        target = self.workspace / "project.sb3"
        external = self.outside / "secret.sb3"
        target.write_bytes(b"workspace project")
        external.write_bytes(b"external secret")
        swapped = False

        def swap_before_component_open(parent_handle, name, *, directory):
            nonlocal swapped
            if name == target.name and not directory and not swapped:
                swapped = True
                target.unlink()
                self._create_file_symlink(target, external)
            return original_open(parent_handle, name, directory=directory)

        with patch.object(
            paths, "_windows_open_relative_component", side_effect=swap_before_component_open
        ):
            with self.assertRaises((PathPolicyError, OSError)):
                with paths.open_authorized_file(target) as stream:
                    stream.read()

        self.assertTrue(swapped)
        self.assertEqual(external.read_bytes(), b"external secret")

    def test_parent_reparse_swap_after_authorization_is_rejected(self) -> None:
        original_open = self._native_component_opener()
        parent = self.workspace / "projects"
        parent.mkdir()
        external = self.outside / "projects"
        external.mkdir()
        target = parent / "project.sb3"
        outside_file = external / "project.sb3"
        target.write_bytes(b"workspace project")
        outside_file.write_bytes(b"external secret")
        moved_parent = self.workspace / "projects-authorized"
        swapped = False

        def swap_before_component_open(parent_handle, name, *, directory):
            nonlocal swapped
            if name == parent.name and directory and not swapped:
                swapped = True
                parent.rename(moved_parent)
                self._create_directory_symlink(parent, external)
            return original_open(parent_handle, name, directory=directory)

        with patch.object(
            paths, "_windows_open_relative_component", side_effect=swap_before_component_open
        ):
            with self.assertRaises((PathPolicyError, OSError)):
                with paths.open_authorized_file(target) as stream:
                    stream.read()

        self.assertTrue(swapped)
        self.assertEqual(outside_file.read_bytes(), b"external secret")


if __name__ == "__main__":
    unittest.main()
