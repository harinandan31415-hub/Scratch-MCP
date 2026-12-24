"""Workspace-rooted filesystem path authorization.

This additive v5 primitive does not change the legacy v4 path helper until
workspace configuration and compatibility behavior are wired through the
application boundary.
"""

from __future__ import annotations

import os
import pathlib
import stat
from collections.abc import Iterable


class PathPolicyError(PermissionError):
    """Raised when a filesystem path violates the configured workspace policy."""


class PathPolicy:
    """Resolve paths and enforce containment within explicitly allowed roots.

    Relative paths are anchored to the first configured root. Absolute paths
    may target any configured root. Existing symlinks, including symlinked
    parent directories, are resolved before containment is checked.

    Authorization checks do not eliminate filesystem time-of-check/time-of-use
    races. Callers must authorize immediately before use and should use
    atomic or descriptor-based operations where appropriate.
    """

    def __init__(self, allowed_roots: Iterable[str | os.PathLike[str]]) -> None:
        roots: list[pathlib.Path] = []
        seen: set[pathlib.Path] = set()

        for raw_root in allowed_roots:
            try:
                root = pathlib.Path(raw_root).expanduser().resolve(strict=True)
            except (OSError, RuntimeError, TypeError) as exc:
                raise PathPolicyError(f"Cannot resolve workspace root {raw_root!r}: {exc}") from exc

            if not root.is_dir():
                raise PathPolicyError(f"Workspace root is not a directory: {root}")
            if root not in seen:
                roots.append(root)
                seen.add(root)

        if not roots:
            raise PathPolicyError("At least one existing workspace root must be configured.")
        self._roots = tuple(roots)

    @property
    def roots(self) -> tuple[pathlib.Path, ...]:
        """Return the canonical, immutable workspace root list."""
        return self._roots

    @staticmethod
    def _is_within(path: pathlib.Path, root: pathlib.Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def authorize(
        self,
        candidate: str | os.PathLike[str],
        *,
        kind: str | None = None,
        must_exist: bool = False,
    ) -> pathlib.Path:
        """Return a canonical path if it is authorized.

        Args:
            candidate: Absolute path or path relative to the primary workspace.
            kind: Optional expected kind: file or directory.
            must_exist: Require the resolved destination to exist.
        """
        if kind not in (None, "file", "directory"):
            raise ValueError("kind must be None, file, or directory.")
        try:
            raw = os.fspath(candidate)
        except TypeError as exc:
            raise PathPolicyError("Path must be a string or path-like value.") from exc
        if not isinstance(raw, str):
            raise PathPolicyError("Byte paths are not accepted; provide a Unicode path.")
        if not raw or not raw.strip():
            raise PathPolicyError("Path must not be empty.")
        if "\x00" in raw:
            raise PathPolicyError("NUL bytes are not allowed in filesystem paths.")

        path = pathlib.Path(raw).expanduser()
        if not path.is_absolute():
            path = self._roots[0] / path
        try:
            resolved = path.resolve(strict=must_exist)
        except FileNotFoundError:
            raise
        except (OSError, RuntimeError) as exc:
            raise PathPolicyError(f"Cannot safely resolve path {raw!r}: {exc}") from exc

        if not any(self._is_within(resolved, root) for root in self._roots):
            roots_text = ", ".join(str(root) for root in self._roots)
            raise PathPolicyError(
                f"Path is outside the configured workspaces: {resolved} (allowed: {roots_text})"
            )
        exists = resolved.exists()
        if must_exist and not exists:
            raise FileNotFoundError(resolved)
        if exists:
            try:
                mode = resolved.stat().st_mode
            except OSError as exc:
                raise PathPolicyError(f"Cannot inspect filesystem object {resolved}: {exc}") from exc
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise PathPolicyError(f"Unsupported filesystem object type: {resolved}")
            if kind == "file" and not stat.S_ISREG(mode):
                raise PathPolicyError(f"Expected a regular file: {resolved}")
            if kind == "directory" and not stat.S_ISDIR(mode):
                raise PathPolicyError(f"Expected a directory: {resolved}")
        return resolved
