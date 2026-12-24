"""Workspace-rooted filesystem path authorization and compatibility modes."""
from __future__ import annotations

import os
import pathlib
import stat
import warnings
from collections.abc import Iterable
from functools import lru_cache


class PathPolicyError(PermissionError):
    """A filesystem path violates the configured workspace policy."""


class PathPolicy:
    """Authorize canonical paths beneath one or more existing workspace roots."""

    def __init__(self, allowed_roots: Iterable[str | os.PathLike[str]]) -> None:
        roots: list[pathlib.Path] = []
        seen: set[pathlib.Path] = set()
        for raw in allowed_roots:
            try:
                root = pathlib.Path(raw).expanduser().resolve(strict=True)
            except (OSError, RuntimeError, TypeError) as exc:
                raise PathPolicyError(f"Cannot resolve workspace root {raw!r}: {exc}") from exc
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
        return self._roots

    @staticmethod
    def _within(path: pathlib.Path, root: pathlib.Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def authorize(self, candidate: str | os.PathLike[str], *, kind: str | None = None,
                  must_exist: bool = False) -> pathlib.Path:
        if kind not in (None, "file", "directory"):
            raise ValueError("kind must be None, 'file', or 'directory'.")
        try:
            raw = os.fspath(candidate)
        except TypeError as exc:
            raise PathPolicyError("Path must be string or path-like.") from exc
        if not isinstance(raw, str) or not raw or not raw.strip() or "\x00" in raw:
            raise PathPolicyError("Path must be a non-empty Unicode path without NUL bytes.")
        path = pathlib.Path(raw).expanduser()
        if not path.is_absolute():
            path = self._roots[0] / path
        try:
            resolved = path.resolve(strict=must_exist)
        except FileNotFoundError:
            raise
        except (OSError, RuntimeError) as exc:
            raise PathPolicyError(f"Cannot safely resolve {raw!r}: {exc}") from exc
        if not any(self._within(resolved, root) for root in self._roots):
            raise PathPolicyError(f"Path is outside configured workspaces: {resolved}")
        exists = resolved.exists()
        if must_exist and not exists:
            raise FileNotFoundError(resolved)
        if exists:
            try:
                mode = resolved.stat().st_mode
            except OSError as exc:
                raise PathPolicyError(f"Cannot inspect {resolved}: {exc}") from exc
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise PathPolicyError(f"Unsupported filesystem object: {resolved}")
            if kind == "file" and not stat.S_ISREG(mode):
                raise PathPolicyError(f"Expected a regular file: {resolved}")
            if kind == "directory" and not stat.S_ISDIR(mode):
                raise PathPolicyError(f"Expected a directory: {resolved}")
        return resolved


def _mode() -> str:
    value = os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower()
    if value not in {"legacy", "warn", "strict"}:
        raise PathPolicyError("SCRATCH_MCP_PATH_MODE must be legacy, warn, or strict.")
    return value


def _roots() -> tuple[str, ...]:
    value = os.environ.get("SCRATCH_MCP_WORKSPACE_ROOTS", "").strip()
    return tuple(x.strip() for x in value.split(os.pathsep) if x.strip())


@lru_cache(maxsize=8)
def _policy(roots: tuple[str, ...]) -> PathPolicy:
    return PathPolicy(roots)


def resolve_configured_path(candidate: str | os.PathLike[str]) -> pathlib.Path:
    """Resolve under legacy, warn, or strict path mode.

    legacy preserves v4 behavior; warn logs violations but allows them; strict
    requires SCRATCH_MCP_WORKSPACE_ROOTS and rejects every workspace escape.
    """
    mode = _mode()
    if mode == "legacy":
        return pathlib.Path(candidate).expanduser().resolve()
    roots = _roots()
    if not roots:
        message = "SCRATCH_MCP_WORKSPACE_ROOTS is not configured."
        if mode == "strict":
            raise PathPolicyError(message)
        warnings.warn(message + " Falling back to legacy path behavior.", RuntimeWarning, stacklevel=2)
        return pathlib.Path(candidate).expanduser().resolve()
    try:
        return _policy(roots).authorize(candidate)
    except PathPolicyError as exc:
        if mode == "strict":
            raise
        warnings.warn(f"Workspace path warning: {exc}", RuntimeWarning, stacklevel=2)
        return pathlib.Path(candidate).expanduser().resolve()


def path_policy_status() -> dict[str, object]:
    """Describe the effective policy for AI/tool diagnostics."""
    try:
        mode = _mode()
    except PathPolicyError as exc:
        return {"mode": "invalid", "enforced": False, "configuration_error": str(exc)}
    roots = _roots()
    result: dict[str, object] = {
        "mode": mode, "enforced": mode == "strict", "configured_roots": list(roots),
        "roots_valid": None,
    }
    if mode == "legacy":
        result["note"] = "Compatibility mode: paths are not workspace-restricted."
    elif not roots:
        result["roots_valid"] = False
        result["note"] = "No workspace roots configured."
    else:
        try:
            result["canonical_roots"] = [str(x) for x in _policy(roots).roots]
            result["roots_valid"] = True
        except PathPolicyError as exc:
            result["roots_valid"] = False
            result["configuration_error"] = str(exc)
    return result
