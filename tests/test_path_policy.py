from __future__ import annotations

import os
import tempfile
import unittest
import warnings
from unittest.mock import patch
from pathlib import Path

from scratch_mcp.security import PathPolicy, PathPolicyError
from scratch_mcp.security.paths import (
    atomic_output_file,
    atomic_output_file_in_directory,
    descriptor_relative_io_available,
    exclusive_output_file,
    native_windows_handle_io_available,
    open_authorized_file,
    path_policy_status,
    resolve_configured_path,
)


class PathPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        self.policy = PathPolicy([self.workspace])

    def test_accepts_existing_file_inside_workspace(self) -> None:
        target = self.workspace / "project.sb3"
        target.write_bytes(b"project")
        self.assertEqual(self.policy.authorize("project.sb3", kind="file", must_exist=True), target.resolve())

    def test_accepts_new_output_path_inside_workspace(self) -> None:
        target = self.policy.authorize("exports/new-project.sb3", kind="file")
        self.assertEqual(target, (self.workspace / "exports" / "new-project.sb3").resolve())
        self.assertFalse(target.exists())

    def test_rejects_absolute_path_outside_workspace(self) -> None:
        target = self.outside / "secret.txt"
        target.write_text("outside", encoding="utf-8")
        with self.assertRaises(PathPolicyError):
            self.policy.authorize(target, kind="file", must_exist=True)

    def test_rejects_relative_parent_traversal(self) -> None:
        with self.assertRaises(PathPolicyError):
            self.policy.authorize("../outside/secret.txt")

    def test_rejects_symlink_escape(self) -> None:
        link = self.workspace / "escape"
        try:
            link.symlink_to(self.outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are unavailable in this environment")
        with self.assertRaises(PathPolicyError):
            self.policy.authorize(link / "new-file.txt")

    def test_allows_symlink_that_resolves_inside_workspace(self) -> None:
        actual = self.workspace / "actual.txt"
        actual.write_text("safe", encoding="utf-8")
        link = self.workspace / "alias.txt"
        try:
            link.symlink_to(actual)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are unavailable in this environment")
        self.assertEqual(self.policy.authorize(link, kind="file", must_exist=True), actual.resolve())

    def test_rejects_wrong_existing_object_kind(self) -> None:
        directory = self.workspace / "folder"
        directory.mkdir()
        with self.assertRaises(PathPolicyError):
            self.policy.authorize(directory, kind="file", must_exist=True)
        file = self.workspace / "ordinary.txt"
        file.write_text("x", encoding="utf-8")
        with self.assertRaises(PathPolicyError):
            self.policy.authorize(file, kind="directory", must_exist=True)

    def test_rejects_fifo(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO creation is unavailable on this platform")
        fifo = self.workspace / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(PathPolicyError):
            self.policy.authorize(fifo, must_exist=True)

    def test_missing_required_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.policy.authorize("missing.sb3", kind="file", must_exist=True)

    def test_rejects_empty_and_nul_paths(self) -> None:
        for path in ("", "   ", "bad\x00name"):
            with self.subTest(path=repr(path)), self.assertRaises(PathPolicyError):
                self.policy.authorize(path)

    def test_requires_existing_workspace_roots(self) -> None:
        with self.assertRaises(PathPolicyError):
            PathPolicy([self.base / "does-not-exist"])

    def test_requires_at_least_one_workspace_root(self) -> None:
        with self.assertRaises(PathPolicyError):
            PathPolicy([])

    def test_multiple_roots_allow_absolute_paths_in_either(self) -> None:
        policy = PathPolicy([self.workspace, self.outside])
        outside_file = self.outside / "allowed.txt"
        outside_file.write_text("ok", encoding="utf-8")
        self.assertEqual(policy.authorize(outside_file, must_exist=True), outside_file.resolve())


    def test_environment_legacy_mode_preserves_v4_resolution(self) -> None:
        outside_file = self.outside / "legacy.txt"
        outside_file.write_text("ok", encoding="utf-8")
        with patch.dict(os.environ, {"SCRATCH_MCP_PATH_MODE": "legacy"}, clear=False):
            os.environ.pop("SCRATCH_MCP_WORKSPACE_ROOTS", None)
            self.assertEqual(resolve_configured_path(outside_file), outside_file.resolve())

    def test_environment_strict_mode_authorizes_only_workspace(self) -> None:
        inside = self.workspace / "inside.sb3"
        inside.write_bytes(b"x")
        env = {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)}
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(resolve_configured_path("inside.sb3"), inside.resolve())
            with self.assertRaises(PathPolicyError):
                resolve_configured_path(self.outside / "outside.sb3")

    def test_environment_strict_mode_fails_without_roots(self) -> None:
        with patch.dict(os.environ, {"SCRATCH_MCP_PATH_MODE": "strict"}, clear=False):
            os.environ.pop("SCRATCH_MCP_WORKSPACE_ROOTS", None)
            with self.assertRaises(PathPolicyError):
                resolve_configured_path("project.sb3")

    def test_environment_warn_mode_allows_escape_with_warning(self) -> None:
        env = {"SCRATCH_MCP_PATH_MODE": "warn", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)}
        with patch.dict(os.environ, env, clear=False), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = resolve_configured_path(self.outside / "legacy.sb3")
        self.assertEqual(result, (self.outside / "legacy.sb3").resolve())
        self.assertTrue(caught)

    def test_status_reports_effective_policy(self) -> None:
        env = {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)}
        with patch.dict(os.environ, env, clear=False):
            status = path_policy_status()
        self.assertEqual(status["mode"], "strict")
        self.assertTrue(status["enforced"])
        self.assertTrue(status["roots_valid"])
        expected_backend = (
            "posix_descriptor_relative"
            if descriptor_relative_io_available()
            else "windows_handle_relative"
            if os.name == "nt" and native_windows_handle_io_available()
            else "best_effort_path_identity"
        )
        self.assertEqual(status["filesystem_io_backend"], expected_backend)
        self.assertEqual(
            status["handle_relative_io_available"],
            expected_backend != "best_effort_path_identity",
        )



    @unittest.skipUnless(
        descriptor_relative_io_available(),
        "Descriptor-relative no-follow I/O is unavailable on this platform",
    )
    def test_open_authorized_file_rejects_final_symlink_swap_after_directory_open(self) -> None:
        target = self.workspace / "project.sb3"
        target.write_bytes(b"workspace project")
        external = self.outside / "secret.sb3"
        external.write_bytes(b"external secret")
        original_open = os.open
        swapped = False

        def racing_open(path, flags, *args, **kwargs):
            nonlocal swapped
            if path == target.name and kwargs.get("dir_fd") is not None and not swapped:
                swapped = True
                target.unlink()
                target.symlink_to(external)
            return original_open(path, flags, *args, **kwargs)

        env = {
            "SCRATCH_MCP_PATH_MODE": "strict",
            "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
        }
        with patch.dict(os.environ, env, clear=False), patch(
            "scratch_mcp.security.paths.os.open", side_effect=racing_open
        ):
            with self.assertRaises(OSError):
                with open_authorized_file(target) as stream:
                    stream.read()

        self.assertTrue(swapped)
        self.assertEqual(external.read_bytes(), b"external secret")

    @unittest.skipUnless(
        descriptor_relative_io_available(),
        "Descriptor-relative no-follow I/O is unavailable on this platform",
    )
    def test_atomic_output_rejects_parent_symlink_swap_before_temp_creation(self) -> None:
        output_dir = self.workspace / "exports"
        output_dir.mkdir()
        external_target = self.outside / "should-not-exist.sb3"
        original_open = os.open
        swapped = False

        def racing_open(path, flags, *args, **kwargs):
            nonlocal swapped
            if path == output_dir.name and kwargs.get("dir_fd") is not None and not swapped:
                swapped = True
                output_dir.rename(self.workspace / "exports-original")
                output_dir.symlink_to(self.outside, target_is_directory=True)
            return original_open(path, flags, *args, **kwargs)

        env = {
            "SCRATCH_MCP_PATH_MODE": "strict",
            "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
        }
        with patch.dict(os.environ, env, clear=False), patch(
            "scratch_mcp.security.paths.os.open", side_effect=racing_open
        ):
            with self.assertRaises(OSError):
                with atomic_output_file(output_dir / "should-not-exist.sb3") as stream:
                    stream.write(b"must not escape")

        self.assertTrue(swapped)
        self.assertFalse(external_target.exists())
        self.assertFalse((self.workspace / "exports-original" / "should-not-exist.sb3").exists())

    def test_exclusive_output_file_refuses_existing_destination(self) -> None:
        destination = self.workspace / "backup.sb3"
        destination.write_bytes(b"existing")
        env = {
            "SCRATCH_MCP_PATH_MODE": "strict",
            "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
        }
        with patch.dict(os.environ, env, clear=False):
            with self.assertRaises(FileExistsError):
                with exclusive_output_file(destination) as stream:
                    stream.write(b"replacement")
        self.assertEqual(destination.read_bytes(), b"existing")


    def test_atomic_output_in_host_directory_replaces_child_symlink_without_following_target(self) -> None:
        runtime = self.base / "runtime"
        runtime.mkdir()
        destination = runtime / "sidecar.js"
        external = self.outside / "sidecar.js"
        external.write_text("external sentinel", encoding="utf-8")
        try:
            destination.symlink_to(external)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"File symlink creation is unavailable: {exc}")

        with patch.dict(
            os.environ,
            {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)},
            clear=False,
        ):
            with atomic_output_file_in_directory(runtime, "sidecar.js") as stream:
                stream.write(b"generated sidecar")

        self.assertFalse(destination.is_symlink())
        self.assertEqual(destination.read_bytes(), b"generated sidecar")
        self.assertEqual(external.read_text(encoding="utf-8"), "external sentinel")

    def test_atomic_output_in_directory_rejects_path_bearing_child_names(self) -> None:
        for name in ("", ".", "..", "../escape", "subdir/file", "subdir" + chr(92) + "file", "C:escape", chr(0)):
            with self.subTest(name=repr(name)), self.assertRaises(PathPolicyError):
                with atomic_output_file_in_directory(self.workspace, name) as stream:
                    stream.write(b"not created")

    @unittest.skipUnless(
        descriptor_relative_io_available(),
        "Descriptor-relative no-follow I/O is unavailable on this platform",
    )
    def test_atomic_output_in_directory_replaces_symlink_swapped_before_relative_rename(self) -> None:
        runtime = self.base / "runtime"
        runtime.mkdir()
        destination = runtime / "package.json"
        external = self.outside / "package.json"
        external.write_text("external sentinel", encoding="utf-8")
        original_rename = os.rename
        swapped = False

        def racing_rename(source, target, *args, **kwargs):
            nonlocal swapped
            if target == "package.json" and kwargs.get("dst_dir_fd") is not None and not swapped:
                destination.symlink_to(external)
                swapped = True
            return original_rename(source, target, *args, **kwargs)

        with patch("scratch_mcp.security.paths.os.rename", side_effect=racing_rename):
            with atomic_output_file_in_directory(runtime, "package.json") as stream:
                stream.write(b'{"safe": true}')

        self.assertTrue(swapped)
        self.assertFalse(destination.is_symlink())
        self.assertEqual(destination.read_text(encoding="utf-8"), '{"safe": true}')
        self.assertEqual(external.read_text(encoding="utf-8"), "external sentinel")


    def test_unlink_file_in_directory_removes_final_symlink_not_target(self) -> None:
        from scratch_mcp.security.paths import unlink_file_in_directory

        link = self.workspace / "batch.snapshot"
        external = self.outside / "external.snapshot"
        external.write_bytes(b"external sentinel")
        try:
            link.symlink_to(external)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"File symlink creation is unavailable: {exc}")

        env = {
            "SCRATCH_MCP_PATH_MODE": "strict",
            "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
        }
        with patch.dict(os.environ, env, clear=False):
            unlink_file_in_directory(self.workspace, link.name)

        self.assertFalse(link.is_symlink())
        self.assertEqual(external.read_bytes(), b"external sentinel")

    @unittest.skipUnless(
        descriptor_relative_io_available(),
        "Descriptor-relative no-follow I/O is unavailable on this platform",
    )
    def test_unlink_file_in_directory_uses_retained_directory_after_path_swap(self) -> None:
        from scratch_mcp.security.paths import unlink_file_in_directory

        work_dir = self.workspace / ".scratch-mcp-edit-test"
        moved_dir = self.workspace / ".scratch-mcp-edit-moved"
        work_dir.mkdir()
        snapshot = work_dir / "batch.snapshot"
        snapshot.write_bytes(b"private snapshot")
        external = self.outside / snapshot.name
        external.write_bytes(b"external sentinel")
        original_unlink = os.unlink
        swapped = False

        def racing_unlink(name, *args, **kwargs):
            nonlocal swapped
            if name == snapshot.name and kwargs.get("dir_fd") is not None and not swapped:
                work_dir.rename(moved_dir)
                try:
                    work_dir.symlink_to(self.outside, target_is_directory=True)
                except (OSError, NotImplementedError) as exc:
                    raise unittest.SkipTest(
                        f"Directory symlink creation is unavailable: {exc}"
                    )
                swapped = True
            return original_unlink(name, *args, **kwargs)

        env = {
            "SCRATCH_MCP_PATH_MODE": "strict",
            "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace),
        }
        try:
            with patch.dict(os.environ, env, clear=False), patch(
                "scratch_mcp.security.paths.os.unlink", side_effect=racing_unlink
            ):
                unlink_file_in_directory(work_dir, snapshot.name)

            self.assertTrue(swapped)
            self.assertFalse((moved_dir / snapshot.name).exists())
            self.assertEqual(external.read_bytes(), b"external sentinel")
        finally:
            if work_dir.is_symlink():
                work_dir.unlink()
            if moved_dir.exists():
                import shutil
                shutil.rmtree(moved_dir)


if __name__ == "__main__":
    unittest.main()
