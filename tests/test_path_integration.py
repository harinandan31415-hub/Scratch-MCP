from __future__ import annotations

import datetime
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_legacy_under_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
import sys
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)

import scratch_mcp.security.paths as PATHS


class LegacyPathIntegrationTests(unittest.TestCase):
    def test_legacy_mode_remains_backward_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            elsewhere = Path(td) / "elsewhere"
            workspace.mkdir()
            elsewhere.mkdir()
            target = elsewhere / "project.sb3"
            target.write_bytes(b"x")
            env = {"SCRATCH_MCP_PATH_MODE": "legacy"}
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("SCRATCH_MCP_WORKSPACE_ROOTS", None)
                self.assertEqual(LEGACY.ensure_file_path(str(target)), target)

    def test_strict_mode_is_enforced_by_central_helper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            elsewhere = Path(td) / "elsewhere"
            workspace.mkdir()
            elsewhere.mkdir()
            inside = workspace / "project.sb3"
            outside = elsewhere / "project.sb3"
            inside.write_bytes(b"x")
            outside.write_bytes(b"x")
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                self.assertEqual(LEGACY.ensure_file_path(str(inside)), inside)
                with self.assertRaises(PermissionError):
                    LEGACY.ensure_file_path(str(outside))

    def test_server_status_discloses_path_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": td,
            }
            with patch.dict(os.environ, env, clear=False):
                status = LEGACY._impl_server_status()
        self.assertTrue(status["security_modules_available"])
        self.assertTrue(status["archive_validation_available"])
        self.assertTrue(status["extension_url_validation_available"])
        self.assertEqual(status["path_security"]["mode"], "strict")
        self.assertTrue(status["path_security"]["enforced"])


    def test_project_store_rejects_unsafe_zip_member_and_preserves_unknown_data(self) -> None:
        import json
        import zipfile

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.sb3"
            with zipfile.ZipFile(bad, "w") as archive:
                archive.writestr("project.json", json.dumps({"targets": []}))
                archive.writestr("../escape.txt", "bad")
            with self.assertRaises(ValueError):
                LEGACY.ProjectStore.load(str(bad))

            good = Path(td) / "good.sb3"
            unknown = b"editor-specific metadata"
            with zipfile.ZipFile(good, "w") as archive:
                archive.writestr("project.json", json.dumps({"targets": []}))
                archive.writestr("vendor/metadata.bin", unknown)
            project, assets = LEGACY.ProjectStore.load(str(good))
            self.assertIn("vendor/metadata.bin", assets)
            self.assertEqual(assets["vendor/metadata.bin"], unknown)
            LEGACY.ProjectStore.save_atomic(str(good), project, assets, create_backup=False)
            _, saved_assets = LEGACY.ProjectStore.load(str(good))
            self.assertEqual(saved_assets["vendor/metadata.bin"], unknown)

    @staticmethod
    def _write_minimal_project(path: Path) -> None:
        project = {
            "targets": [{
                "isStage": True,
                "name": "Stage",
                "variables": {},
                "lists": {},
                "blocks": {},
                "comments": {},
                "costumes": [],
                "sounds": [],
            }],
            "monitors": [],
            "extensions": [],
        }
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("project.json", json.dumps(project))

    def test_project_edit_transaction_works_inside_strict_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                self.assertEqual(begun["status"], "open")
                transaction_id = begun["transaction_id"]
                work_dir = Path(LEGACY._EDIT_SESSIONS[transaction_id]["work_dir"])
                self.assertTrue(work_dir.is_relative_to(workspace.resolve()))
                self.assertTrue(work_dir.is_dir())
                rolled_back = LEGACY._impl_project_edit_impl(
                    "rollback", transaction_id=transaction_id
                )
                self.assertEqual(rolled_back["status"], "rolled_back")
                self.assertFalse(work_dir.exists())
                self.assertNotIn(transaction_id, LEGACY._EDIT_SESSIONS)

    def test_project_edit_initialization_failure_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            before = set(LEGACY._EDIT_SESSIONS)
            captured = {}

            def fail_index(staged_path: str):
                captured["staged_path"] = Path(staged_path)
                raise RuntimeError("injected index failure")

            with patch.dict(os.environ, env, clear=False):
                with patch.object(LEGACY, "_get_project_index", side_effect=fail_index):
                    with self.assertRaisesRegex(RuntimeError, "injected index failure"):
                        LEGACY._impl_project_edit_impl("begin", path=str(project_path))

            self.assertEqual(set(LEGACY._EDIT_SESSIONS), before)
            self.assertIn("staged_path", captured)
            self.assertFalse(captured["staged_path"].parent.exists())


    def test_concurrent_project_edit_commits_are_serialized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project_path = Path(td) / "concurrent.sb3"
            self._write_minimal_project(project_path)

            first = LEGACY._impl_project_edit("begin", path=str(project_path))
            second = LEGACY._impl_project_edit("begin", path=str(project_path))
            first_id = first["transaction_id"]
            second_id = second["transaction_id"]

            for transaction_id, sprite_name in (
                (first_id, "FirstCommit"),
                (second_id, "SecondCommit"),
            ):
                staged = LEGACY._impl_project_edit(
                    "apply",
                    transaction_id=transaction_id,
                    actions=[{
                        "op": "target_manage",
                        "params": {"action": "create", "name": sprite_name},
                    }],
                )
                self.assertEqual(staged["status"], "staged")

            original_fingerprint = LEGACY._project_fingerprint
            first_entered = threading.Event()
            release_first = threading.Event()
            second_entered = threading.Event()
            paused = set()
            paused_lock = threading.Lock()

            def controlled_fingerprint(target_path: str) -> str:
                thread_name = threading.current_thread().name
                if thread_name == "second-commit":
                    second_entered.set()
                elif thread_name == "first-commit":
                    with paused_lock:
                        should_pause = thread_name not in paused
                        paused.add(thread_name)
                    if should_pause:
                        first_entered.set()
                        if not release_first.wait(timeout=5):
                            raise TimeoutError("test did not release the first commit")
                return original_fingerprint(target_path)

            results: dict[str, object] = {}

            def commit(key: str, transaction_id: str) -> None:
                try:
                    results[key] = LEGACY._impl_project_edit(
                        "commit", transaction_id=transaction_id
                    )
                except Exception as exc:
                    results[key] = exc

            first_thread = threading.Thread(
                target=commit, args=("first", first_id), name="first-commit"
            )
            second_thread = threading.Thread(
                target=commit, args=("second", second_id), name="second-commit"
            )
            with patch.object(
                LEGACY, "_project_fingerprint", side_effect=controlled_fingerprint
            ):
                first_thread.start()
                self.assertTrue(first_entered.wait(timeout=2))
                second_thread.start()
                try:
                    self.assertFalse(
                        second_entered.wait(timeout=0.25),
                        "a second commit reached fingerprint verification while "
                        "the first commit held the project commit section",
                    )
                finally:
                    release_first.set()
                    first_thread.join(timeout=5)
                    second_thread.join(timeout=5)

            self.assertFalse(first_thread.is_alive(), "first commit thread did not finish")
            self.assertFalse(second_thread.is_alive(), "second commit thread did not finish")
            self.assertEqual(results.get("first", {}).get("status"), "committed")
            self.assertIsInstance(results.get("second"), RuntimeError)
            self.assertIn("changed after edit_begin", str(results.get("second")))

            saved_project, _ = LEGACY.ProjectStore.load(str(project_path))
            saved_names = {target["name"] for target in saved_project["targets"]}
            self.assertIn("FirstCommit", saved_names)
            self.assertNotIn("SecondCommit", saved_names)
            LEGACY._impl_project_edit("rollback", transaction_id=second_id)

    def test_project_backups_are_unique_and_preserve_verified_bytes(self) -> None:
        class FixedDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 24, 12, 34, 56, tzinfo=tz)

        with tempfile.TemporaryDirectory() as td:
            project_path = Path(td) / "backup.sb3"
            self._write_minimal_project(project_path)
            original_bytes = project_path.read_bytes()

            with patch.object(LEGACY.datetime, "datetime", FixedDateTime):
                data, assets = LEGACY.ProjectStore.load(str(project_path))
                first_save = LEGACY.ProjectStore.save_atomic(
                    str(project_path), data, assets, create_backup=True
                )
                first_saved_bytes = project_path.read_bytes()

                data, assets = LEGACY.ProjectStore.load(str(project_path))
                data["targets"][0]["name"] = "StageAfterFirstSave"
                second_save = LEGACY.ProjectStore.save_atomic(
                    str(project_path), data, assets, create_backup=True
                )

                first_backup = Path(first_save["backup_path"])
                second_backup = Path(second_save["backup_path"])
                self.assertNotEqual(first_backup, second_backup)
                self.assertEqual(first_backup.read_bytes(), original_bytes)
                self.assertEqual(second_backup.read_bytes(), first_saved_bytes)

                for backup in (first_backup, second_backup):
                    with zipfile.ZipFile(backup, "r") as archive:
                        self.assertIsNone(archive.testzip())

                current_bytes = project_path.read_bytes()
                manual_one = Path(
                    LEGACY._impl_checkpoint_manage(
                        str(project_path), "create", label="manual"
                    )["created"]
                )
                manual_two = Path(
                    LEGACY._impl_checkpoint_manage(
                        str(project_path), "create", label="manual"
                    )["created"]
                )
                self.assertNotEqual(manual_one, manual_two)
                self.assertEqual(manual_one.read_bytes(), current_bytes)
                self.assertEqual(manual_two.read_bytes(), current_bytes)



    def test_recursive_transaction_cleanup_is_parent_relative_and_does_not_follow_links(self) -> None:
        if not PATHS.descriptor_relative_io_available():
            self.skipTest("POSIX descriptor-relative filesystem operations are unavailable")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            parent = workspace / "transactions"
            parent.mkdir()
            work_dir = parent / "tx-one"
            nested = work_dir / "nested"
            nested.mkdir(parents=True)
            external_target = outside / "sentinel.txt"
            external_target.write_text("must survive", encoding="utf-8")
            link = nested / "external"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Directory symlinks are unavailable: {exc}")

            removed = PATHS.remove_tree_in_directory(parent, work_dir.name)
            self.assertTrue(removed)
            self.assertFalse(work_dir.exists())
            self.assertEqual(external_target.read_text(encoding="utf-8"), "must survive")

            # A replacement of the parent path with a symlink must not redirect
            # the cleanup to a same-named transaction tree outside the workspace.
            parent = workspace / "redirectable"
            parent.mkdir()
            original_tree = parent / "tx-two"
            original_tree.mkdir()
            original_sentinel = original_tree / "original.txt"
            original_sentinel.write_text("original", encoding="utf-8")
            external_parent = outside / "redirect-target"
            external_parent.mkdir()
            external_tree = external_parent / "tx-two"
            external_tree.mkdir()
            external_sentinel = external_tree / "external.txt"
            external_sentinel.write_text("external", encoding="utf-8")
            moved_parent = workspace / "redirectable-held"
            parent.rename(moved_parent)
            try:
                parent.symlink_to(external_parent, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Directory symlink creation is unavailable: {exc}")

            with self.assertRaises((PermissionError, OSError)):
                PATHS.remove_tree_in_directory(parent, "tx-two")
            self.assertEqual(
                (moved_parent / "tx-two" / original_sentinel.name).read_text(encoding="utf-8"),
                "original",
            )
            self.assertEqual(external_sentinel.read_text(encoding="utf-8"), "external")


    def test_project_edit_cleanup_uses_original_parent_anchor_after_path_replacement(self) -> None:
        if os.name != "posix" or not PATHS.descriptor_relative_io_available():
            self.skipTest("This race test requires POSIX descriptor-relative directory handles")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                original_work_dir = Path(LEGACY._EDIT_SESSIONS[transaction_id]["work_dir"])
                moved_workspace = base / "workspace-original"
                workspace.rename(moved_workspace)
                workspace.mkdir()
                replacement_tree = workspace / original_work_dir.name
                replacement_tree.mkdir()
                external_sentinel = replacement_tree / "must-not-delete.txt"
                external_sentinel.write_text("replacement", encoding="utf-8")

                try:
                    result = LEGACY._impl_project_edit_impl(
                        "rollback", transaction_id=transaction_id
                    )
                    self.assertEqual(result["status"], "rolled_back")
                    self.assertFalse((moved_workspace / original_work_dir.name).exists())
                    self.assertEqual(
                        external_sentinel.read_text(encoding="utf-8"), "replacement"
                    )
                finally:
                    LEGACY._EDIT_SESSIONS.pop(transaction_id, None)



    def test_project_edit_transactions_are_bound_to_owner_scope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl(
                    "begin", path=str(project_path), owner_scope="owner:alpha"
                )
                transaction_id = begun["transaction_id"]
                try:
                    with self.assertRaisesRegex(
                        ValueError, "Unknown or expired transaction_id"
                    ):
                        LEGACY._impl_project_edit(
                            "rollback",
                            transaction_id=transaction_id,
                            owner_scope="owner:beta",
                        )
                    self.assertIn(transaction_id, LEGACY._EDIT_SESSIONS)
                    self.assertEqual(
                        LEGACY._EDIT_SESSIONS[transaction_id]["owner_scope"],
                        "owner:alpha",
                    )
                    rolled_back = LEGACY._impl_project_edit(
                        "rollback",
                        transaction_id=transaction_id,
                        owner_scope="owner:alpha",
                    )
                    self.assertEqual(rolled_back["status"], "rolled_back")
                    self.assertNotIn(transaction_id, LEGACY._EDIT_SESSIONS)
                finally:
                    pending = LEGACY._EDIT_SESSIONS.pop(transaction_id, None)
                    if pending is not None:
                        LEGACY._edit_cleanup(pending)

    def test_request_owner_scope_ignores_client_supplied_identity_hints(self) -> None:
        from types import SimpleNamespace

        anonymous_http = SimpleNamespace(
            headers={"x-client-id": "spoofed-client"},
            request_context=SimpleNamespace(meta={"client_id": "spoofed-meta"}),
        )
        with patch.object(
            LEGACY,
            "_get_authenticated_mcp_access_token",
            return_value=None,
            create=True,
        ):
            with self.assertRaises(PermissionError):
                LEGACY._request_owner_scope(anonymous_http)

        token = SimpleNamespace(
            client_id="scratch-editor",
            subject="user-17",
            resource="https://scratch-mcp.example",
            claims={"iss": "https://identity.example", "sub": "user-17"},
        )
        authenticated = SimpleNamespace(
            headers={"x-client-id": "not-an-identity"},
            request_context=SimpleNamespace(meta={"client_id": "also-not-an-identity"}),
        )
        with patch.object(
            LEGACY,
            "_get_authenticated_mcp_access_token",
            return_value=token,
            create=True,
        ):
            owner = LEGACY._request_owner_scope(authenticated)
            self.assertEqual(owner, LEGACY._request_owner_scope(authenticated))

            other_user = SimpleNamespace(
                client_id="scratch-editor",
                subject="user-18",
                resource="https://scratch-mcp.example",
                claims={"iss": "https://identity.example", "sub": "user-18"},
            )
            with patch.object(
                LEGACY,
                "_get_authenticated_mcp_access_token",
                return_value=other_user,
            ):
                self.assertNotEqual(owner, LEGACY._request_owner_scope(authenticated))

    def test_stdio_owner_scope_is_process_local(self) -> None:
        from types import SimpleNamespace

        context = SimpleNamespace(headers=None)
        first = LEGACY._request_owner_scope(context)
        second = LEGACY._request_owner_scope(context)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("stdio:"))


    def test_project_edit_commit_keeps_transaction_open_when_regression_tests_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            original_bytes = project_path.read_bytes()
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }

            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                session = LEGACY._EDIT_SESSIONS[transaction_id]
                staged_path = Path(session["staged_path"])
                try:
                    applied = LEGACY._impl_project_edit_impl(
                        "apply",
                        transaction_id=transaction_id,
                        actions=[{
                            "op": "target_manage",
                            "params": {"action": "create", "name": "CommitCandidate"},
                        }],
                    )
                    self.assertEqual(applied["status"], "staged")
                    staged_before_failure = staged_path.read_bytes()
                    applied_before_failure = list(session["applied"])
                    supplied_tests = [{
                        "assert": "prop",
                        "target": "CommitCandidate",
                        "prop": "name",
                        "equals": "CommitCandidate",
                    }]
                    failed_result = {
                        "passed": False,
                        "errors": ["injected failure"],
                    }

                    with patch.object(
                        LEGACY, "_impl_vm_run_test", return_value=failed_result
                    ) as run_test:
                        with self.assertRaisesRegex(
                            ValueError,
                            "Commit refused: supplied regression tests failed",
                        ):
                            LEGACY._impl_project_edit_impl(
                                "commit",
                                transaction_id=transaction_id,
                                tests=supplied_tests,
                            )

                    run_test.assert_called_once_with(
                        str(staged_path), supplied_tests, engine="builtin"
                    )
                    self.assertIn(transaction_id, LEGACY._EDIT_SESSIONS)
                    self.assertIs(
                        LEGACY._EDIT_SESSIONS[transaction_id],
                        session,
                        "A refused commit must retain the same active transaction session.",
                    )
                    self.assertEqual(
                        staged_path.read_bytes(),
                        staged_before_failure,
                        "A failed regression gate must not mutate the staged archive.",
                    )
                    self.assertEqual(
                        session["applied"],
                        applied_before_failure,
                        "A failed regression gate must preserve the transaction's applied history.",
                    )
                    self.assertEqual(
                        project_path.read_bytes(),
                        original_bytes,
                        "A failed regression gate must not publish staged changes.",
                    )

                    successful_result = {
                        "passed": True,
                        "errors": [],
                    }
                    with patch.object(
                        LEGACY, "_impl_vm_run_test", return_value=successful_result
                    ) as successful_run_test:
                        committed = LEGACY._impl_project_edit_impl(
                            "commit",
                            transaction_id=transaction_id,
                            tests=supplied_tests,
                        )

                    successful_run_test.assert_called_once_with(
                        str(staged_path), supplied_tests, engine="builtin"
                    )
                    self.assertEqual(committed["status"], "committed")
                    self.assertEqual(committed["test_result"], successful_result)
                    saved_project, _ = LEGACY.ProjectStore.load(str(project_path))
                    saved_names = {
                        target["name"] for target in saved_project["targets"]
                    }
                    self.assertIn("CommitCandidate", saved_names)
                    self.assertNotIn(transaction_id, LEGACY._EDIT_SESSIONS)
                finally:
                    pending = LEGACY._EDIT_SESSIONS.pop(transaction_id, None)
                    if pending is not None:
                        LEGACY._edit_cleanup(pending)

    def test_project_edit_commit_reports_cleanup_pending_after_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                session = LEGACY._EDIT_SESSIONS[transaction_id]
                work_dir = Path(session["work_dir"])
                try:
                    with patch.object(
                        LEGACY, "_remove_tree_in_directory",
                        side_effect=PermissionError("injected post-commit cleanup denial"),
                    ):
                        committed = LEGACY._impl_project_edit_impl(
                            "commit", transaction_id=transaction_id, allow_invalid=True
                        )
                    self.assertEqual(committed["status"], "committed")
                    self.assertFalse(committed["cleanup"]["ok"])
                    self.assertIn("injected post-commit cleanup denial", committed["cleanup"]["error"])
                    self.assertTrue(project_path.is_file())
                    self.assertTrue(work_dir.is_dir())
                    self.assertIn(transaction_id, LEGACY._EDIT_SESSIONS)
                    self.assertEqual(session.get("finalized"), "committed")
                finally:
                    pending = LEGACY._EDIT_SESSIONS.pop(transaction_id, None)
                    if pending is not None:
                        LEGACY._edit_cleanup(pending)

    def test_expired_session_pruning_retains_session_when_cleanup_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                session = LEGACY._EDIT_SESSIONS[transaction_id]
                work_dir = Path(session["work_dir"])
                session["updated"] = 0
                try:
                    with patch.object(
                        LEGACY, "_remove_tree_in_directory",
                        side_effect=PermissionError("injected expired cleanup denial"),
                    ), patch.object(LEGACY.LOG, "warning") as warning:
                        LEGACY._edit_prune_expired()
                    self.assertIn(transaction_id, LEGACY._EDIT_SESSIONS)
                    self.assertEqual(
                        session.get("cleanup_error"), "injected expired cleanup denial"
                    )
                    self.assertTrue(work_dir.is_dir())
                    warning.assert_called_once()
                finally:
                    pending = LEGACY._EDIT_SESSIONS.pop(transaction_id, None)
                    if pending is not None:
                        LEGACY._edit_cleanup(pending)

    def test_edit_cleanup_propagates_recursive_deletion_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td) / ".scratch-mcp-edit-test"
            work_dir.mkdir()
            with patch.object(
                LEGACY, "_remove_tree_in_directory",
                side_effect=PermissionError("injected cleanup denial"),
            ):
                with self.assertRaisesRegex(PermissionError, "injected cleanup denial"):
                    LEGACY._edit_cleanup({"work_dir": str(work_dir)})
            self.assertTrue(work_dir.is_dir())

    def test_project_edit_rollback_keeps_session_when_cleanup_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                work_dir = Path(LEGACY._EDIT_SESSIONS[transaction_id]["work_dir"])
                try:
                    with patch.object(
                        LEGACY, "_remove_tree_in_directory",
                        side_effect=PermissionError("injected cleanup denial"),
                    ):
                        with self.assertRaisesRegex(PermissionError, "injected cleanup denial"):
                            LEGACY._impl_project_edit_impl(
                                "rollback", transaction_id=transaction_id
                            )
                    self.assertIn(transaction_id, LEGACY._EDIT_SESSIONS)
                    self.assertTrue(work_dir.is_dir())
                finally:
                    LEGACY._EDIT_SESSIONS.pop(transaction_id, None)

    def test_strict_workspace_rejects_project_notes_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            outside_notes = outside / "private-notes.json"
            outside_notes.write_text(
                json.dumps({
                    "schema": 1,
                    "project": "project.sb3",
                    "notes": {"secret": {"value": "outside-workspace"}},
                }),
                encoding="utf-8",
            )
            notes_link = project_path.with_name(
                project_path.name + ".scratch-mcp-notes.json"
            )
            try:
                notes_link.symlink_to(outside_notes)
            except (OSError, NotImplementedError):
                self.skipTest("File symlinks are unavailable in this environment")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertRaises(PermissionError):
                    LEGACY._impl_project_notes(str(project_path), "get", key="secret")

    def test_project_fingerprint_uses_authorized_handle_after_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            project_path.write_bytes(b"authorized project bytes")
            external = outside / "secret-project.sb3"
            external.write_bytes(b"external project bytes")

            original_open = LEGACY._open_authorized_file
            original_path_open = Path.open
            swapped = False

            def replace_project_with_external_symlink() -> None:
                nonlocal swapped
                if swapped:
                    return
                project_path.unlink()
                try:
                    project_path.symlink_to(external)
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"File symlinks are unavailable: {exc}")
                swapped = True

            def racing_authorized_open(candidate):
                if Path(candidate) == project_path:
                    replace_project_with_external_symlink()
                return original_open(candidate)

            def racing_path_open(candidate, *args, **kwargs):
                if candidate == project_path:
                    replace_project_with_external_symlink()
                return original_path_open(candidate, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "_open_authorized_file", side_effect=racing_authorized_open
            ), patch.object(Path, "open", new=racing_path_open):
                with self.assertRaises(PermissionError):
                    LEGACY._project_fingerprint(str(project_path))

            self.assertTrue(swapped)
            self.assertEqual(external.read_bytes(), b"external project bytes")

    def test_cached_project_reader_uses_authorized_handle_after_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            external = outside / "external-project.sb3"
            self._write_minimal_project(project_path)
            self._write_minimal_project(external)

            original_open = LEGACY._open_authorized_file
            original_zipfile = LEGACY.zipfile.ZipFile
            swapped = False

            def replace_project_with_external_symlink() -> None:
                nonlocal swapped
                if swapped:
                    return
                project_path.unlink()
                try:
                    project_path.symlink_to(external)
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"File symlinks are unavailable: {exc}")
                swapped = True

            def racing_authorized_open(candidate):
                if Path(candidate) == project_path:
                    replace_project_with_external_symlink()
                return original_open(candidate)

            def racing_zipfile(candidate, *args, **kwargs):
                if isinstance(candidate, (str, os.PathLike)) and Path(candidate) == project_path:
                    replace_project_with_external_symlink()
                return original_zipfile(candidate, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "_open_authorized_file", side_effect=racing_authorized_open
            ), patch.object(LEGACY.zipfile, "ZipFile", new=racing_zipfile):
                with self.assertRaises(PermissionError):
                    LEGACY._load_project_json_cached(str(project_path))

            self.assertTrue(swapped)
            self.assertTrue(external.is_file())

    def test_project_notes_read_uses_authorized_handle_after_symlink_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            notes_path = project_path.with_name(
                project_path.name + ".scratch-mcp-notes.json"
            )
            notes_path.write_text(
                json.dumps({"schema": 1, "project": project_path.name, "notes": {}}),
                encoding="utf-8",
            )
            external_notes = outside / "private-notes.json"
            external_notes.write_text(
                json.dumps({
                    "schema": 1,
                    "project": project_path.name,
                    "notes": {"secret": {"value": "must-not-be-read"}},
                }),
                encoding="utf-8",
            )

            original_open = LEGACY._open_authorized_file
            original_read_text = Path.read_text
            swapped = False

            def replace_notes_with_external_symlink() -> None:
                nonlocal swapped
                if swapped:
                    return
                notes_path.unlink()
                try:
                    notes_path.symlink_to(external_notes)
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"File symlinks are unavailable: {exc}")
                swapped = True

            def racing_authorized_open(candidate):
                if Path(candidate) == notes_path:
                    replace_notes_with_external_symlink()
                return original_open(candidate)

            def racing_read_text(candidate, *args, **kwargs):
                if candidate == notes_path:
                    replace_notes_with_external_symlink()
                return original_read_text(candidate, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "_open_authorized_file", side_effect=racing_authorized_open
            ), patch.object(Path, "read_text", new=racing_read_text):
                with self.assertRaises(PermissionError):
                    LEGACY._impl_project_notes(
                        str(project_path), "get", key="secret"
                    )

            self.assertTrue(swapped)
            self.assertIn("must-not-be-read", external_notes.read_text(encoding="utf-8"))

    def test_project_notes_write_uses_atomic_output_after_parent_directory_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            projects = workspace / "projects"
            outside = base / "outside"
            projects.mkdir(parents=True)
            outside.mkdir()
            project_path = projects / "project.sb3"
            self._write_minimal_project(project_path)

            original_atomic_output = LEGACY._atomic_output_file
            moved = False
            atomic_called = False

            def move_project_directory_outside_workspace() -> None:
                nonlocal moved
                if moved:
                    return
                projects.rename(workspace / "projects-authorized")
                try:
                    projects.symlink_to(outside, target_is_directory=True)
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"Directory symlinks are unavailable: {exc}")
                moved = True

            def racing_atomic_output(candidate, *args, **kwargs):
                nonlocal atomic_called
                atomic_called = True
                move_project_directory_outside_workspace()
                return original_atomic_output(candidate, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "_atomic_output_file", side_effect=racing_atomic_output
            ):
                with self.assertRaises(PermissionError):
                    LEGACY._impl_project_notes(
                        str(project_path), "set", key="race", value="must-not-escape"
                    )

            self.assertTrue(moved)
            self.assertTrue(atomic_called)
            self.assertFalse(
                (outside / (project_path.name + ".scratch-mcp-notes.json")).exists()
            )

    def test_project_edit_begin_copies_source_through_authorized_input_stream(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            external_project = outside / "external.sb3"
            self._write_minimal_project(project_path)
            self._write_minimal_project(external_project)
            original_bytes = project_path.read_bytes()

            external_data, external_assets = LEGACY.ProjectStore.load(str(external_project))
            external_data["targets"][0]["name"] = "ExternalSecret"
            LEGACY.ProjectStore.save_atomic(
                str(external_project), external_data, external_assets,
                create_backup=False,
            )

            original_copy2 = LEGACY.shutil.copy2
            external_copy_performed = False

            def racing_copy2(source, destination, *args, **kwargs):
                nonlocal external_copy_performed
                if Path(source) == project_path:
                    project_path.unlink()
                    try:
                        project_path.symlink_to(external_project)
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"File symlinks are unavailable: {exc}")
                    try:
                        result = original_copy2(
                            source, destination, *args, **kwargs
                        )
                        external_copy_performed = True
                        return result
                    finally:
                        project_path.unlink(missing_ok=True)
                        project_path.write_bytes(original_bytes)
                return original_copy2(source, destination, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            transaction_id = None
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY.shutil, "copy2", side_effect=racing_copy2
            ):
                try:
                    begun = LEGACY._impl_project_edit_impl(
                        "begin", path=str(project_path)
                    )
                    transaction_id = begun["transaction_id"]
                    session = LEGACY._edit_get(transaction_id)
                    staged_data, _ = LEGACY.ProjectStore.load(session["staged_path"])
                    staged_stage_name = staged_data["targets"][0]["name"]
                finally:
                    if transaction_id is not None:
                        LEGACY._impl_project_edit_impl(
                            "rollback", transaction_id=transaction_id
                        )

            self.assertFalse(external_copy_performed)
            self.assertEqual(staged_stage_name, "Stage")

    def test_project_edit_batch_snapshot_uses_authorized_staged_input(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            external_project = outside / "external.sb3"
            self._write_minimal_project(project_path)
            self._write_minimal_project(external_project)

            external_data, external_assets = LEGACY.ProjectStore.load(str(external_project))
            external_data["targets"][0]["name"] = "ExternalStage"
            LEGACY.ProjectStore.save_atomic(
                str(external_project), external_data, external_assets,
                create_backup=False,
            )

            begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
            transaction_id = begun["transaction_id"]
            session = LEGACY._edit_get(transaction_id)
            staged_path = Path(session["staged_path"])
            original_copy2 = LEGACY.shutil.copy2
            swapped = False

            def swap_before_snapshot_copy(source, destination, *args, **kwargs):
                nonlocal swapped
                if Path(source) == staged_path and not swapped:
                    staged_path.unlink()
                    try:
                        staged_path.symlink_to(external_project)
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"File symlink creation is unavailable: {exc}")
                    swapped = True
                return original_copy2(source, destination, *args, **kwargs)

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            try:
                with patch.dict(os.environ, env, clear=False), patch.object(
                    LEGACY.shutil, "copy2", side_effect=swap_before_snapshot_copy
                ), patch.object(
                    LEGACY, "_edit_apply_one",
                    side_effect=RuntimeError("injected batch failure"),
                ):
                    result = LEGACY._impl_project_edit_impl(
                        "apply",
                        transaction_id=transaction_id,
                        actions=[{"op": "injected_failure", "params": {}}],
                    )

                self.assertEqual(result["status"], "apply_failed")
                restored_data, _ = LEGACY.ProjectStore.load(str(staged_path))
                self.assertEqual(restored_data["targets"][0]["name"], "Stage")
                self.assertFalse(
                    swapped,
                    "Transaction snapshots must not copy from a pathname after authorization.",
                )
            finally:
                LEGACY._impl_project_edit_impl(
                    "rollback", transaction_id=transaction_id
                )

    def test_project_edit_batch_snapshot_cleanup_uses_directory_relative_unlink(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                session = LEGACY._edit_get(transaction_id)
                unlink = LEGACY._unlink_file_in_directory
                self.assertTrue(callable(unlink))
                try:
                    with patch.object(LEGACY, "_unlink_file_in_directory", wraps=unlink) as cleanup:
                        with patch.object(
                            LEGACY, "_edit_apply_one",
                            side_effect=RuntimeError("injected batch failure"),
                        ):
                            failed = LEGACY._impl_project_edit_impl(
                                "apply", transaction_id=transaction_id,
                                actions=[{"op": "injected", "params": {}}],
                            )
                        self.assertEqual(failed["status"], "apply_failed")
                        cleanup.assert_called_once()
                        self.assertEqual(cleanup.call_args.args[0], session["work_dir"])
                        self.assertTrue(cleanup.call_args.args[1].startswith("batch-"))
                        self.assertTrue(cleanup.call_args.args[1].endswith(".snapshot"))
                        self.assertEqual(cleanup.call_args.kwargs, {"missing_ok": True})

                    with patch.object(LEGACY, "_unlink_file_in_directory", wraps=unlink) as cleanup:
                        with patch.object(LEGACY, "_edit_apply_one", return_value={}):
                            staged = LEGACY._impl_project_edit_impl(
                                "apply", transaction_id=transaction_id,
                                actions=[{"op": "test_noop", "params": {}}],
                            )
                        self.assertEqual(staged["status"], "staged")
                        cleanup.assert_called_once()
                        self.assertEqual(cleanup.call_args.args[0], session["work_dir"])
                        self.assertTrue(cleanup.call_args.args[1].endswith(".snapshot"))
                finally:
                    LEGACY._impl_project_edit_impl(
                        "rollback", transaction_id=transaction_id
                    )



    def test_project_edit_failed_batch_restores_prior_staged_state_and_remains_usable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            original_bytes = project_path.read_bytes()
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }

            with patch.dict(os.environ, env, clear=False):
                begun = LEGACY._impl_project_edit_impl("begin", path=str(project_path))
                transaction_id = begun["transaction_id"]
                session = LEGACY._edit_get(transaction_id)
                staged_path = Path(session["staged_path"])
                work_dir = Path(session["work_dir"])
                try:
                    first_batch = LEGACY._impl_project_edit_impl(
                        "apply",
                        transaction_id=transaction_id,
                        actions=[{
                            "op": "target_manage",
                            "params": {"action": "create", "name": "PriorBatch"},
                        }],
                    )
                    self.assertEqual(first_batch["status"], "staged")
                    staged_before_failure = staged_path.read_bytes()
                    applied_before_failure = list(session["applied"])

                    failed_batch = LEGACY._impl_project_edit_impl(
                        "apply",
                        transaction_id=transaction_id,
                        actions=[
                            {
                                "op": "target_manage",
                                "params": {"action": "create", "name": "TransientSprite"},
                            },
                            {
                                "op": "unsupported_after_success",
                                "params": {},
                            },
                        ],
                    )

                    self.assertEqual(failed_batch["status"], "apply_failed")
                    self.assertTrue(failed_batch["rolled_back_batch"])
                    self.assertEqual(failed_batch["applied_count"], len(applied_before_failure))
                    self.assertEqual(
                        [result["ok"] for result in failed_batch["results"]],
                        [True, False],
                        "The test must fail after the first edit in this batch has actually succeeded.",
                    )
                    self.assertEqual(
                        failed_batch["results"][1]["index"],
                        1,
                    )
                    self.assertEqual(
                        session["applied"],
                        applied_before_failure,
                        "A failed batch must not append any of its operations to the transaction history.",
                    )
                    self.assertEqual(
                        staged_path.read_bytes(),
                        staged_before_failure,
                        "Rollback must restore the exact staged archive from before the failed batch.",
                    )
                    restored_data, _ = LEGACY.ProjectStore.load(str(staged_path))
                    restored_names = {
                        target["name"] for target in restored_data["targets"]
                    }
                    self.assertEqual(restored_names, {"Stage", "PriorBatch"})
                    self.assertNotIn("TransientSprite", restored_names)
                    self.assertTrue(
                        LEGACY._EDIT_SESSIONS.get(transaction_id) is session,
                        "A failed apply batch must leave the transaction open for repair or continuation.",
                    )
                    self.assertEqual(
                        list(work_dir.glob("batch-*.snapshot")),
                        [],
                        "A successfully restored failed batch must remove its private snapshot.",
                    )
                    self.assertEqual(
                        project_path.read_bytes(),
                        original_bytes,
                        "Applying or rolling back a staged batch must never publish the original project.",
                    )

                    next_batch = LEGACY._impl_project_edit_impl(
                        "apply",
                        transaction_id=transaction_id,
                        actions=[{
                            "op": "target_manage",
                            "params": {"action": "create", "name": "AfterFailure"},
                        }],
                    )
                    self.assertEqual(next_batch["status"], "staged")
                    self.assertEqual(next_batch["applied_count"], len(applied_before_failure) + 1)
                    continued_data, _ = LEGACY.ProjectStore.load(str(staged_path))
                    continued_names = {
                        target["name"] for target in continued_data["targets"]
                    }
                    self.assertEqual(
                        continued_names,
                        {"Stage", "PriorBatch", "AfterFailure"},
                    )
                finally:
                    LEGACY._impl_project_edit_impl(
                        "rollback", transaction_id=transaction_id
                    )
    def test_strict_workspace_rejects_backup_directory_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            external_backup = outside / "project.private.sb3"
            self._write_minimal_project(external_backup)
            backup_link = workspace / LEGACY.BACKUP_DIR_NAME
            try:
                backup_link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory symlinks are unavailable in this environment")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertRaises(PermissionError):
                    LEGACY._impl_checkpoint_manage(str(project_path), "list")

                data, assets = LEGACY.ProjectStore.load(str(project_path))
                with self.assertRaises(PermissionError):
                    LEGACY.ProjectStore.save_atomic(
                        str(project_path), data, assets, create_backup=True
                    )



    def test_custom_extension_requires_host_trust_not_model_approval(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project_path = Path(td) / "extension.sb3"
            self._write_minimal_project(project_path)
            url = "https://extensions.example.org/extension.js"

            with patch.dict(
                os.environ, {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": "[]"}
            ):
                with self.assertRaises(PermissionError):
                    LEGACY._impl_extension_manage(
                        str(project_path),
                        "add",
                        extension_id="custom",
                        extension_url=url,
                        allow_unsandboxed=True,
                    )

            with patch.dict(
                os.environ,
                {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": json.dumps([url])},
            ):
                result = LEGACY._impl_extension_manage(
                    str(project_path),
                    "add",
                    extension_id="custom",
                    extension_url=url,
                    allow_unsandboxed=True,
                )
                self.assertIn("custom", result["extensions"])
                self.assertEqual(result["extensionURLs"]["custom"], url)

    def test_model_supplied_approval_does_not_extend_runtime_allowlist(self) -> None:
        url = "https://extensions.example.org/extension.js"
        untrusted = "https://untrusted.example.net/extension.js"
        project = {"extensionURLs": {"custom": url}}

        with patch.dict(
            os.environ, {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": json.dumps([url])}
        ):
            allowed = LEGACY._trusted_extension_urls_for_project(
                project, enable_remote=True
            )
            self.assertEqual(allowed, [url])
            with self.assertRaises(PermissionError):
                LEGACY._trusted_extension_urls_for_project(
                    {"extensionURLs": {"custom": untrusted}},
                    requested_urls=[untrusted],
                    enable_remote=True,
                )


    def test_recursive_folder_scans_do_not_follow_external_symlink_directories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace_a = base / "workspace_a"
            workspace_b = base / "workspace_b"
            outside = base / "outside"
            workspace_a.mkdir()
            workspace_b.mkdir()
            outside.mkdir()
            self._write_minimal_project(outside / "external-secret.sb3")
            link = workspace_a / "linked"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory symlinks are unavailable in this environment")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": os.pathsep.join(
                    (str(workspace_a), str(workspace_b))
                ),
            }
            with patch.dict(os.environ, env, clear=False):
                batch = LEGACY._impl_project_diff_batch(
                    str(workspace_a), str(workspace_b), recursive=True
                )
                similarity = LEGACY._impl_project_similarity(
                    str(workspace_a), recursive=True
                )

            self.assertEqual(batch["total"], 0)
            self.assertNotIn("external-secret.sb3", json.dumps(similarity))
            self.assertNotIn(str(outside), json.dumps(batch))
            self.assertNotIn(str(outside), json.dumps(similarity))

    def test_folder_scan_patterns_cannot_escape_selected_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace_a = base / "workspace_a"
            workspace_b = base / "workspace_b"
            outside = base / "outside"
            workspace_a.mkdir()
            workspace_b.mkdir()
            outside.mkdir()
            self._write_minimal_project(outside / "external-secret.sb3")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": os.pathsep.join(
                    (str(workspace_a), str(workspace_b))
                ),
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertRaises(ValueError):
                    LEGACY._impl_project_diff_batch(
                        str(workspace_a), str(workspace_b),
                        pattern="../outside/*.sb3",
                    )
                with self.assertRaises(ValueError):
                    LEGACY._impl_project_similarity(
                        str(workspace_a), pattern="../outside/*.sb3"
                    )


    def test_checkpoint_listing_skips_symlinks_outside_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)
            outside_checkpoint = outside / "external-project.sb3"
            outside_checkpoint.write_bytes(b"external checkpoint sentinel")

            backup_dir = workspace / LEGACY.BACKUP_DIR_NAME
            backup_dir.mkdir()
            link = backup_dir / "project.external.sb3"
            try:
                link.symlink_to(outside_checkpoint)
            except (OSError, NotImplementedError):
                self.skipTest("File symlinks are unavailable in this environment")

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False):
                result = LEGACY._impl_checkpoint_manage(str(project_path), "list")

            listed_names = {row["name"] for row in result["checkpoints"]}
            self.assertNotIn(link.name, listed_names)
            self.assertEqual(outside_checkpoint.read_bytes(), b"external checkpoint sentinel")



    def test_decompiler_working_directory_is_authorized_project_parent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "input.sb3"
            project_path.write_bytes(b"placeholder project input")
            captured = {}

            def fake_run(command, **kwargs):
                captured["command"] = list(command)
                captured.update(kwargs)
                return LEGACY.subprocess.CompletedProcess(
                    command, 0, stdout="ok", stderr=""
                )

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY.shutil, "which",
                side_effect=lambda name: "/fake/sb2gs" if name == "sb2gs" else None,
            ), patch.object(LEGACY.subprocess, "run", side_effect=fake_run):
                result = LEGACY._impl_goboscript_bridge(
                    "decompile", path=str(project_path)
                )

            self.assertTrue(result["ok"])
            self.assertEqual(captured.get("cwd"), str(workspace.resolve()))



    def test_path_redirection_detector_rejects_windows_reparse_points_on_python311(self) -> None:
        entry = Path("synthetic-reparse-point")
        metadata = type(
            "FakeStatResult",
            (),
            {
                "st_mode": LEGACY.stat_lib.S_IFDIR,
                "st_file_attributes": 0x400,
            },
        )()
        with patch.object(type(entry), "lstat", return_value=metadata):
            self.assertTrue(LEGACY._path_is_link_or_junction(entry))



    def test_project_store_load_rechecks_file_after_authorization_race(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            outside_project = outside / "secret.sb3"
            self._write_minimal_project(project_path)
            self._write_minimal_project(outside_project)
            original_ensure = LEGACY.ensure_file_path
            swapped = False

            def authorize_then_swap(raw_path):
                nonlocal swapped
                resolved = original_ensure(raw_path)
                if Path(raw_path) == project_path and not swapped:
                    swapped = True
                    project_path.unlink()
                    try:
                        project_path.symlink_to(outside_project)
                    except (OSError, NotImplementedError):
                        self.skipTest("File symlinks are unavailable in this environment")
                return resolved

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "ensure_file_path", side_effect=authorize_then_swap
            ):
                with self.assertRaises(PermissionError):
                    LEGACY.ProjectStore.load(str(project_path))

            self.assertTrue(swapped)
            self.assertTrue(outside_project.is_file())

    def test_project_store_save_rejects_parent_symlink_swap_after_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            output_dir = workspace / "output"
            output_dir.mkdir(parents=True)
            outside.mkdir()
            project_path = output_dir / "project.sb3"
            outside_project = outside / "project.sb3"
            self._write_minimal_project(project_path)
            self._write_minimal_project(outside_project)
            outside_before = outside_project.read_bytes()
            project_data, assets = LEGACY.ProjectStore.load(str(project_path))
            original_ensure = LEGACY.ensure_file_path
            swapped = False

            def authorize_then_swap(raw_path):
                nonlocal swapped
                resolved = original_ensure(raw_path)
                if Path(raw_path) == project_path and not swapped:
                    swapped = True
                    output_dir.rename(workspace / "output-authorized")
                    try:
                        output_dir.symlink_to(outside, target_is_directory=True)
                    except (OSError, NotImplementedError):
                        self.skipTest("Directory symlinks are unavailable in this environment")
                return resolved

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "ensure_file_path", side_effect=authorize_then_swap
            ):
                with self.assertRaises(PermissionError):
                    LEGACY.ProjectStore.save_atomic(
                        str(project_path), project_data, assets,
                        create_backup=False,
                    )

            self.assertTrue(swapped)
            self.assertEqual(outside_project.read_bytes(), outside_before)

    def test_sprite3_export_failure_preserves_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "workspace"
            workspace.mkdir()
            project_path = workspace / "project.sb3"
            sprite = {
                "isStage": False,
                "name": "Cat",
                "variables": {},
                "lists": {},
                "blocks": {},
                "comments": {},
                "costumes": [],
                "sounds": [],
                "broadcasts": {},
            }
            project = {
                "targets": [
                    {
                        "isStage": True,
                        "name": "Stage",
                        "variables": {},
                        "lists": {},
                        "blocks": {},
                        "comments": {},
                        "costumes": [],
                        "sounds": [],
                        "broadcasts": {},
                    },
                    sprite,
                ],
                "monitors": [],
                "extensions": [],
            }
            with zipfile.ZipFile(project_path, "w") as archive:
                archive.writestr("project.json", json.dumps(project))

            destination = workspace / "cat.sprite3"
            previous_export = b"previous complete export"
            destination.write_bytes(previous_export)
            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY.zipfile.ZipFile,
                "writestr",
                side_effect=OSError("injected archive write failure"),
            ):
                with self.assertRaisesRegex(OSError, "injected archive write failure"):
                    LEGACY.ProjectStore.export_sprite3(
                        str(project_path), "Cat", str(destination)
                    )

            self.assertEqual(destination.read_bytes(), previous_export)

    def test_sprite3_import_rejects_final_symlink_swap_after_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            project_path = workspace / "project.sb3"
            self._write_minimal_project(project_path)

            source = workspace / "source.sprite3"
            external = outside / "external.sprite3"

            def write_sprite(path: Path, name: str) -> None:
                sprite = {
                    "isStage": False,
                    "name": name,
                    "variables": {},
                    "lists": {},
                    "blocks": {},
                    "comments": {},
                    "costumes": [],
                    "sounds": [],
                    "broadcasts": {},
                }
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("sprite.json", json.dumps(sprite))

            write_sprite(source, "WorkspaceSprite")
            write_sprite(external, "ExternalSprite")
            original_ensure = LEGACY.ensure_file_path
            swapped = False

            def authorize_then_swap(raw_path):
                nonlocal swapped
                resolved = original_ensure(raw_path)
                if Path(raw_path) == source and not swapped:
                    swapped = True
                    source.unlink()
                    try:
                        source.symlink_to(external)
                    except (OSError, NotImplementedError):
                        self.skipTest("File symlinks are unavailable in this environment")
                return resolved

            env = {
                "SCRATCH_MCP_PATH_MODE": "strict",
                "SCRATCH_MCP_WORKSPACE_ROOTS": str(workspace),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(
                LEGACY, "ensure_file_path", side_effect=authorize_then_swap
            ):
                with self.assertRaises(PermissionError):
                    LEGACY.ProjectStore.import_sprite3(
                        str(project_path), str(source)
                    )

            self.assertTrue(swapped)
            imported, _ = LEGACY.ProjectStore.load(str(project_path))
            self.assertEqual(
                [target["name"] for target in imported["targets"]],
                ["Stage"],
            )

if __name__ == "__main__":
    unittest.main()
