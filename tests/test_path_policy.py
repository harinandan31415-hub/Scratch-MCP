from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from scratch_mcp.security import PathPolicy, PathPolicyError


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


if __name__ == "__main__":
    unittest.main()
