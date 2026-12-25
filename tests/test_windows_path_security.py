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

    def test_status_reports_native_windows_handle_backend(self) -> None:
        self._native_component_opener()
        status = paths.path_policy_status()
        self.assertEqual(status["filesystem_io_backend"], "windows_handle_relative")
        self.assertTrue(status["handle_relative_io_available"])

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

        def swap_before_component_open(
            parent_handle, name, *, directory, create=False, writable=False
        ):
            nonlocal swapped
            if name == target.name and not directory and not swapped:
                swapped = True
                target.unlink()
                self._create_file_symlink(target, external)
            return original_open(
                parent_handle, name, directory=directory,
                create=create, writable=writable,
            )

        with patch.object(
            paths, "_windows_open_relative_component", side_effect=swap_before_component_open
        ):
            with self.assertRaises((PathPolicyError, OSError)):
                with paths.open_authorized_file(target) as stream:
                    stream.read()

        self.assertTrue(swapped)
        self.assertEqual(external.read_bytes(), b"external secret")

    def test_open_directory_handle_blocks_parent_rename_outside_workspace(self) -> None:
        original_open = self._native_component_opener()
        parent = self.workspace / "projects"
        parent.mkdir()
        target = parent / "project.sb3"
        target.write_bytes(b"workspace project")
        moved_parent = self.outside / "moved-projects"
        moved = False

        def move_after_directory_open(
            parent_handle, name, *, directory, create=False, writable=False
        ):
            nonlocal moved
            handle = original_open(
                parent_handle,
                name,
                directory=directory,
                create=create,
                writable=writable,
            )
            if name == parent.name and directory and not moved:
                try:
                    parent.rename(moved_parent)
                    moved = True
                except OSError:
                    moved = False
            return handle

        with patch.object(
            paths,
            "_windows_open_relative_component",
            side_effect=move_after_directory_open,
        ):
            with paths.open_authorized_file(target) as stream:
                self.assertEqual(stream.read(), b"workspace project")

        self.assertFalse(
            moved,
            "An open workspace directory handle must prevent its parent from "
            "being renamed outside the authorized workspace during the operation.",
        )
        self.assertTrue(target.is_file())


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

        def swap_before_component_open(
            parent_handle, name, *, directory, create=False, writable=False
        ):
            nonlocal swapped
            if name == parent.name and directory and not swapped:
                swapped = True
                parent.rename(moved_parent)
                self._create_directory_symlink(parent, external)
            return original_open(
                parent_handle, name, directory=directory,
                create=create, writable=writable,
            )

        with patch.object(
            paths, "_windows_open_relative_component", side_effect=swap_before_component_open
        ):
            with self.assertRaises((PathPolicyError, OSError)):
                with paths.open_authorized_file(target) as stream:
                    stream.read()

        self.assertTrue(swapped)
        self.assertEqual(outside_file.read_bytes(), b"external secret")


    def test_atomic_output_blocks_parent_rename_outside_workspace(self) -> None:
        self._native_component_opener()
        parent = self.workspace / "exports"
        parent.mkdir()
        destination = parent / "project.sb3"
        moved_parent = self.outside / "moved-exports"
        moved = False

        with paths.atomic_output_file(destination) as stream:
            try:
                parent.rename(moved_parent)
                moved = True
            except OSError:
                moved = False
            stream.write(b"complete export")

        self.assertFalse(
            moved,
            "An atomic output must retain a directory handle that prevents the "
            "destination directory from being moved outside the workspace.",
        )
        self.assertEqual(destination.read_bytes(), b"complete export")

    def test_atomic_output_replaces_existing_destination(self) -> None:
        self._native_component_opener()
        destination = self.workspace / "export.bin"
        destination.write_bytes(b"old complete output")

        with paths.atomic_output_file(destination) as stream:
            stream.write(b"new complete output")

        self.assertEqual(destination.read_bytes(), b"new complete output")
        self.assertFalse(any(self.workspace.glob(".export.bin.*.tmp")))

    def test_atomic_output_failure_preserves_previous_destination(self) -> None:
        self._native_component_opener()
        destination = self.workspace / "export.bin"
        destination.write_bytes(b"old complete output")

        with self.assertRaisesRegex(RuntimeError, "injected export failure"):
            with paths.atomic_output_file(destination) as stream:
                stream.write(b"partial replacement")
                raise RuntimeError("injected export failure")

        self.assertEqual(destination.read_bytes(), b"old complete output")
        self.assertFalse(any(self.workspace.glob(".export.bin.*.tmp")))

    def test_atomic_output_rejects_parent_reparse_swap_after_authorization(self) -> None:
        original_open = self._native_component_opener()
        parent = self.workspace / "exports"
        parent.mkdir()
        external = self.outside / "exports"
        external.mkdir()
        destination = parent / "project.sb3"
        moved_parent = self.workspace / "exports-authorized"
        swapped = False

        def swap_before_component_open(
            parent_handle, name, *, directory, create=False, writable=False
        ):
            nonlocal swapped
            if name == parent.name and directory and not swapped:
                swapped = True
                parent.rename(moved_parent)
                self._create_directory_symlink(parent, external)
            return original_open(
                parent_handle, name, directory=directory,
                create=create, writable=writable,
            )

        with patch.object(
            paths, "_windows_open_relative_component", side_effect=swap_before_component_open
        ):
            with self.assertRaises((PathPolicyError, OSError)):
                with paths.atomic_output_file(destination) as stream:
                    stream.write(b"must not escape")

        self.assertTrue(swapped)
        self.assertFalse((external / destination.name).exists())

    def test_atomic_output_replaces_final_reparse_entry_without_following_target(self) -> None:
        original_rename = self._native_component_opener()
        del original_rename
        self.assertTrue(callable(getattr(paths, "_windows_rename_handle", None)))
        destination = self.workspace / "export.bin"
        external = self.outside / "external.bin"
        destination.write_bytes(b"old output")
        external.write_bytes(b"external sentinel")
        external_before = external.read_bytes()
        swapped = False
        rename = paths._windows_rename_handle

        def swap_before_rename(file_handle, parent_handle, destination_name, *, replace_if_exists):
            nonlocal swapped
            if destination_name == destination.name and not swapped:
                swapped = True
                destination.unlink()
                self._create_file_symlink(destination, external)
            return rename(
                file_handle, parent_handle, destination_name,
                replace_if_exists=replace_if_exists,
            )

        with patch.object(paths, "_windows_rename_handle", side_effect=swap_before_rename):
            with paths.atomic_output_file(destination) as stream:
                stream.write(b"new export")

        self.assertTrue(swapped)
        self.assertFalse(destination.is_symlink())
        self.assertEqual(destination.read_bytes(), b"new export")
        self.assertEqual(external.read_bytes(), external_before)

    def test_exclusive_output_refuses_existing_file_and_cleans_failed_creation(self) -> None:
        self._native_component_opener()
        existing = self.workspace / "backup.sb3"
        existing.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            with paths.exclusive_output_file(existing) as stream:
                stream.write(b"must not replace")
        self.assertEqual(existing.read_bytes(), b"original")

        failed = self.workspace / "failed-backup.sb3"
        with self.assertRaisesRegex(RuntimeError, "injected backup failure"):
            with paths.exclusive_output_file(failed) as stream:
                stream.write(b"temporary backup")
                raise RuntimeError("injected backup failure")
        self.assertFalse(failed.exists())

    def test_strict_mode_refuses_windows_path_fallback_when_native_api_is_unavailable(self) -> None:
        target = self.workspace / "project.sb3"
        target.write_bytes(b"project")
        with patch.object(paths, "native_windows_handle_io_available", return_value=False):
            with self.assertRaises(PathPolicyError):
                with paths.open_authorized_file(target):
                    pass
            with self.assertRaises(PathPolicyError):
                with paths.atomic_output_file(self.workspace / "output.bin"):
                    pass
            with self.assertRaises(PathPolicyError):
                with paths.exclusive_output_file(self.workspace / "exclusive.bin"):
                    pass


    def test_runtime_directory_atomic_output_replaces_final_reparse_swap(self) -> None:
        original_opener = self._native_component_opener()
        del original_opener
        runtime = self.workspace / "runtime"
        runtime.mkdir()
        destination = runtime / "sidecar.js"
        external = self.outside / "sidecar.js"
        external.write_text("external sentinel", encoding="utf-8")
        rename = paths._windows_rename_handle
        swapped = False

        def swap_before_rename(file_handle, parent_handle, destination_name, *, replace_if_exists):
            nonlocal swapped
            if destination_name == "sidecar.js" and not swapped:
                self._create_file_symlink(destination, external)
                swapped = True
            return rename(
                file_handle, parent_handle, destination_name,
                replace_if_exists=replace_if_exists,
            )

        with patch.object(paths, "_windows_rename_handle", side_effect=swap_before_rename):
            with paths.atomic_output_file_in_directory(runtime, "sidecar.js") as stream:
                stream.write(b"generated sidecar")

        self.assertTrue(swapped)
        self.assertFalse(destination.is_symlink())
        self.assertEqual(destination.read_bytes(), b"generated sidecar")
        self.assertEqual(external.read_text(encoding="utf-8"), "external sentinel")


    def test_unlink_reparse_entry_without_following_target_and_hold_parent_handle(self) -> None:
        opener = self._native_component_opener()
        del opener
        link = self.workspace / "batch.snapshot"
        external = self.outside / "external.snapshot"
        external.write_bytes(b"external sentinel")
        self._create_file_symlink(link, external)

        mark_for_delete = paths._windows_mark_handle_for_delete
        moved_parent = self.outside / "moved-workspace"
        parent_move_succeeded = False

        def check_parent_is_retained(handle):
            nonlocal parent_move_succeeded
            try:
                self.workspace.rename(moved_parent)
                parent_move_succeeded = True
            except OSError:
                pass
            return mark_for_delete(handle)

        with patch.object(
            paths, "_windows_mark_handle_for_delete",
            side_effect=check_parent_is_retained,
        ):
            paths.unlink_file_in_directory(self.workspace, link.name)

        self.assertFalse(
            parent_move_succeeded,
            "The parent directory handle must prevent a move during relative deletion.",
        )
        self.assertFalse(link.is_symlink())
        self.assertEqual(external.read_bytes(), b"external sentinel")


    def test_recursive_cleanup_removes_directory_reparse_entries_without_following_targets(self) -> None:
        self._native_component_opener()
        work_dir = self.workspace / "transaction"
        nested = work_dir / "nested"
        nested.mkdir(parents=True)
        external = self.outside / "external"
        external.mkdir()
        sentinel = external / "sentinel.txt"
        sentinel.write_text("must survive", encoding="utf-8")
        self._create_directory_symlink(nested / "external-link", external)

        removed = paths.remove_tree_in_directory(self.workspace, work_dir.name)

        self.assertTrue(removed)
        self.assertFalse(work_dir.exists())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "must survive")

    def test_recursive_cleanup_rejects_reparse_point_transaction_root(self) -> None:
        self._native_component_opener()
        external = self.outside / "external"
        external.mkdir()
        sentinel = external / "sentinel.txt"
        sentinel.write_text("must survive", encoding="utf-8")
        link = self.workspace / "transaction-link"
        self._create_directory_symlink(link, external)

        with self.assertRaises((PathPolicyError, OSError)):
            paths.remove_tree_in_directory(self.workspace, link.name)

        self.assertTrue(link.is_symlink())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "must survive")

    def test_recursive_cleanup_fails_closed_without_native_handle_backend(self) -> None:
        work_dir = self.workspace / "transaction"
        work_dir.mkdir()
        (work_dir / "staged.bin").write_bytes(b"staged")
        with patch.object(paths, "native_windows_handle_io_available", return_value=False):
            with self.assertRaises(PathPolicyError):
                paths.remove_tree_in_directory(self.workspace, work_dir.name)
        self.assertTrue((work_dir / "staged.bin").is_file())

    def test_recursive_cleanup_retains_parent_handle_until_tree_is_deleted(self) -> None:
        self._native_component_opener()
        work_dir = self.workspace / "transaction"
        work_dir.mkdir()
        (work_dir / "staged.bin").write_bytes(b"staged")
        moved = self.outside / "moved-workspace"
        parent_move_succeeded = False
        mark_for_delete = paths._windows_mark_handle_for_delete

        def check_parent_is_retained(handle):
            nonlocal parent_move_succeeded
            try:
                self.workspace.rename(moved)
                parent_move_succeeded = True
            except OSError:
                pass
            return mark_for_delete(handle)

        with patch.object(
            paths, "_windows_mark_handle_for_delete",
            side_effect=check_parent_is_retained,
        ):
            paths.remove_tree_in_directory(self.workspace, work_dir.name)

        self.assertFalse(
            parent_move_succeeded,
            "Recursive cleanup must retain the parent directory handle while deleting children.",
        )
        self.assertFalse(work_dir.exists())


    def test_runtime_directory_anchor_creation_holds_native_handle(self) -> None:
        self._native_component_opener()
        runtime = self.workspace / "runtime-root"
        anchor = paths.open_directory_anchor(runtime, create=True)
        self.addCleanup(anchor.close)
        self.assertTrue(runtime.is_dir())
        moved = self.outside / "moved-runtime-root"
        try:
            runtime.rename(moved)
        except OSError:
            moved_succeeded = False
        else:
            moved_succeeded = True
        self.assertFalse(
            moved_succeeded,
            "The retained runtime-root handle must deny delete-sharing while setup uses it.",
        )


    def test_runtime_subprocess_anchor_retains_ancestor_directory_handles(self) -> None:
        self._native_component_opener()
        runtime = self.workspace / "runtime-root"
        runtime.mkdir()
        anchor = paths.open_directory_anchor(runtime)
        self.addCleanup(anchor.close)
        cwd, pass_fds = paths.directory_anchor_subprocess_cwd(anchor)
        self.assertEqual(cwd, str(runtime))
        self.assertEqual(pass_fds, ())

        moved = self.outside / "moved-workspace"
        try:
            self.workspace.rename(moved)
        except OSError:
            moved_succeeded = False
        else:
            moved_succeeded = True
        self.assertFalse(
            moved_succeeded,
            "Subprocess cwd anchors must retain ancestor handles until the child starts.",
        )


    def test_anchored_staging_directory_create_and_file_read_are_handle_relative(self) -> None:
        self._native_component_opener()
        parent_anchor = paths.open_directory_anchor(self.workspace, writable=True)
        staging_name, staging_anchor = paths.create_temporary_directory_anchor(
            parent_anchor, prefix=".npm-stage-"
        )
        staging_path = self.workspace / staging_name
        try:
            self.assertTrue(staging_path.is_dir())
            with paths.atomic_output_file_in_directory(
                staging_anchor, "package-lock.json"
            ) as stream:
                stream.write(b'{"lockfileVersion":3,"packages":{}}')
            with paths.open_file_in_directory(
                staging_anchor, "package-lock.json"
            ) as stream:
                self.assertEqual(
                    stream.read(), b'{"lockfileVersion":3,"packages":{}}'
                )
            moved = self.outside / "moved-npm-stage"
            try:
                staging_path.rename(moved)
                moved_succeeded = True
            except OSError:
                moved_succeeded = False
            self.assertFalse(
                moved_succeeded,
                "The staging directory handle must deny delete-sharing while used by npm.",
            )
        finally:
            staging_anchor.close()
            paths.remove_tree_in_directory(
                self.workspace, staging_name, anchor=parent_anchor
            )


    def test_rename_directory_in_directory_publishes_node_modules_by_handle(self) -> None:
        self._native_component_opener()
        root_anchor = paths.open_directory_anchor(self.workspace, writable=True)
        staging_name, staging_anchor = paths.create_temporary_directory_anchor(
            root_anchor, prefix=".install-stage-"
        )
        modules_handle = None
        modules_anchor = None
        try:
            modules_handle = paths._windows_open_relative_component(
                staging_anchor.handle,
                "node_modules",
                directory=True,
                create=True,
                writable=True,
            )
            paths._windows_close_handle(modules_handle)
            modules_handle = None
            modules_handle = paths._windows_open_relative_component(
                staging_anchor.handle,
                "node_modules",
                directory=True,
                writable=True,
            )
            modules_anchor = paths.DirectoryAnchor(
                staging_anchor.path / "node_modules",
                handle=modules_handle,
            )
            modules_handle = None
            with paths.atomic_output_file_in_directory(
                modules_anchor, "marker.txt"
            ) as stream:
                stream.write(b"installed")
            modules_anchor.close()
            modules_anchor = None

            paths.rename_directory_in_directory(
                staging_anchor, "node_modules", root_anchor, "node_modules"
            )

            self.assertEqual(
                (self.workspace / "node_modules" / "marker.txt").read_bytes(),
                b"installed",
            )
            self.assertFalse((staging_anchor.path / "node_modules").exists())
        finally:
            if modules_anchor is not None:
                modules_anchor.close()
            if modules_handle is not None:
                paths._windows_close_handle(modules_handle)
            staging_anchor.close()
            paths.remove_tree_in_directory(
                self.workspace,
                staging_name,
                anchor=root_anchor,
                missing_ok=True,
                close_anchor=False,
            )
            paths.remove_tree_in_directory(
                self.workspace,
                "node_modules",
                anchor=root_anchor,
                missing_ok=True,
                close_anchor=False,
            )
            root_anchor.close()


if __name__ == "__main__":
    unittest.main()
