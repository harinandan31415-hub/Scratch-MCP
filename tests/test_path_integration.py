from __future__ import annotations

import importlib.util
import json
import os
import tempfile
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

if __name__ == "__main__":
    unittest.main()
