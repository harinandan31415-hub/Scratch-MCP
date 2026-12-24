from __future__ import annotations

import os
import tempfile
import unittest
import warnings
from unittest.mock import patch
from pathlib import Path

from scratch_mcp.security import PathPolicy, PathPolicyError
from scratch_mcp.security.paths import path_policy_status, resolve_configured_path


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
        self.assertEqual(self.policy.authorize("project.sb3", kind="file", must_exist=True), target)

    def test_accepts_new_output_path_inside_workspace(self) -> None:
        target = self.policy.authorize("exports/new-project.sb3", kind="file")
        self.assertEqual(target, self.workspace / "exports" / "new-project.sb3")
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
        self.assertEqual(self.policy.authorize(link, kind="file", must_exist=True), actual)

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
        self.assertEqual(policy.authorize(outside_file, must_exist=True), outside_file)


    def test_environment_legacy_mode_preserves_v4_resolution(self) -> None:
        outside_file = self.outside / "legacy.txt"
        outside_file.write_text("ok", encoding="utf-8")
        with patch.dict(os.environ, {"SCRATCH_MCP_PATH_MODE": "legacy"}, clear=False):
            os.environ.pop("SCRATCH_MCP_WORKSPACE_ROOTS", None)
            self.assertEqual(resolve_configured_path(outside_file), outside_file)

    def test_environment_strict_mode_authorizes_only_workspace(self) -> None:
        inside = self.workspace / "inside.sb3"
        inside.write_bytes(b"x")
        env = {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)}
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(resolve_configured_path("inside.sb3"), inside)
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
        self.assertEqual(result, self.outside / "legacy.sb3")
        self.assertTrue(caught)

    def test_status_reports_effective_policy(self) -> None:
        env = {"SCRATCH_MCP_PATH_MODE": "strict", "SCRATCH_MCP_WORKSPACE_ROOTS": str(self.workspace)}
        with patch.dict(os.environ, env, clear=False):
            status = path_policy_status()
        self.assertEqual(status["mode"], "strict")
        self.assertTrue(status["enforced"])
        self.assertTrue(status["roots_valid"])


if __name__ == "__main__":
    unittest.main()
