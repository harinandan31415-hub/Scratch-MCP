"""Workspace-rooted filesystem path authorization and compatibility modes."""
from __future__ import annotations

import contextlib
import os
import pathlib
import secrets
import stat
import tempfile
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



_DESCRIPTOR_RELATIVE_IO_AVAILABLE = (
    os.name == "posix"
    and hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "O_DIRECTORY")
    and all(
        function in os.supports_dir_fd
        for function in (os.open, os.mkdir, os.rename, os.unlink)
    )
)


def descriptor_relative_io_available() -> bool:
    """Whether this platform supports no-follow, directory-descriptor file I/O."""
    return _DESCRIPTOR_RELATIVE_IO_AVAILABLE


def _open_directory_fd(path: pathlib.Path, *, create: bool = False) -> int:
    """Open an absolute directory by walking each component without following links."""
    if not descriptor_relative_io_available():
        raise NotImplementedError("Descriptor-relative filesystem operations are unavailable.")
    if not path.is_absolute():
        raise PathPolicyError(f"Expected an absolute directory path: {path}")
    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | getattr(os, "O_CLOEXEC", 0)
    )
    descriptor = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            if component in ("", ".", ".."):
                raise PathPolicyError(f"Unsafe directory component in {path}")
            try:
                child = os.open(component, flags, dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(component, 0o777, dir_fd=descriptor)
                except FileExistsError:
                    pass
                child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _same_file_identity(opened: os.stat_result, current: os.stat_result) -> bool:
    """Compare identities rather than trusting a second pathname lookup."""
    if opened.st_ino and current.st_ino:
        return opened.st_dev == current.st_dev and opened.st_ino == current.st_ino
    return (
        opened.st_dev == current.st_dev
        and opened.st_size == current.st_size
        and getattr(opened, "st_mtime_ns", None) == getattr(current, "st_mtime_ns", None)
    )


@contextlib.contextmanager
def open_authorized_file(candidate: str | os.PathLike[str]):
    """Open a regular file after authorization, resisting path-component swaps.

    POSIX uses descriptor-relative traversal with O_NOFOLLOW on every directory
    component and the final file. Other platforms re-authorize and compare the
    opened handle's identity after opening; that fallback is best-effort and is
    not a substitute for native handle-relative no-follow operations.
    """
    resolved = resolve_configured_path(candidate)
    if descriptor_relative_io_available():
        parent_fd = _open_directory_fd(resolved.parent)
        file_fd = -1
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            file_fd = os.open(resolved.name, flags, dir_fd=parent_fd)
            metadata = os.fstat(file_fd)
            if not stat.S_ISREG(metadata.st_mode):
                raise PathPolicyError(f"Expected a regular file: {resolved}")
            stream = os.fdopen(file_fd, "rb")
            file_fd = -1
            with stream:
                yield stream
        finally:
            if file_fd >= 0:
                os.close(file_fd)
            os.close(parent_fd)
        return

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    file_fd = os.open(str(resolved), flags)
    try:
        opened = os.fstat(file_fd)
        if not stat.S_ISREG(opened.st_mode):
            raise PathPolicyError(f"Expected a regular file: {resolved}")
        current_path = resolve_configured_path(candidate)
        current = current_path.stat()
        if not _same_file_identity(opened, current):
            raise PathPolicyError(f"File changed during authorization: {resolved}")
        stream = os.fdopen(file_fd, "rb")
        file_fd = -1
        with stream:
            yield stream
    finally:
        if file_fd >= 0:
            os.close(file_fd)


@contextlib.contextmanager
def atomic_output_file(
    candidate: str | os.PathLike[str],
    *,
    create_parents: bool = True,
    mode: int = 0o600,
):
    """Write a same-directory temporary file and atomically publish it.

    On POSIX, both temporary creation and rename are relative to an already
    opened, no-follow parent-directory descriptor. The fallback re-authorizes
    the destination and parent immediately before replacement.
    """
    resolved = resolve_configured_path(candidate)
    if descriptor_relative_io_available():
        parent_fd = _open_directory_fd(resolved.parent, create=create_parents)
        temporary_name = f".{resolved.name}.{secrets.token_hex(16)}.tmp"
        flags = (
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0)
        )
        file_fd = -1
        stream = None
        try:
            file_fd = os.open(temporary_name, flags, mode, dir_fd=parent_fd)
            stream = os.fdopen(file_fd, "w+b")
            file_fd = -1
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            stream = None
            os.rename(
                temporary_name,
                resolved.name,
                src_dir_fd=parent_fd,
                dst_dir_fd=parent_fd,
            )
            os.fsync(parent_fd)
        except Exception:
            if stream is not None:
                stream.close()
            if file_fd >= 0:
                os.close(file_fd)
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
            raise
        finally:
            os.close(parent_fd)
        return

    if create_parents:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    elif not resolved.parent.is_dir():
        raise FileNotFoundError(resolved.parent)
    fd, temporary_path = tempfile.mkstemp(
        prefix=f".{resolved.name}.",
        suffix=".tmp",
        dir=str(resolved.parent),
    )
    temporary = pathlib.Path(temporary_path)
    try:
        with os.fdopen(fd, "w+b") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        current = resolve_configured_path(candidate)
        current_parent = resolve_configured_path(resolved.parent)
        if current != resolved or current_parent != resolved.parent:
            raise PathPolicyError(f"Output path changed during write: {resolved}")
        os.replace(temporary, resolved)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise



@contextlib.contextmanager
def exclusive_output_file(
    candidate: str | os.PathLike[str],
    *,
    create_parents: bool = True,
    mode: int = 0o600,
):
    """Create a new file exclusively beneath an authorized directory.

    Unlike atomic_output_file(), this publishes the destination name immediately;
    it is intended for uniquely named backups where O_EXCL collision handling is
    part of the contract. A failed write removes only the entry created through
    the same directory descriptor.
    """
    resolved = resolve_configured_path(candidate)
    if descriptor_relative_io_available():
        parent_fd = _open_directory_fd(resolved.parent, create=create_parents)
        flags = (
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0)
        )
        file_fd = -1
        stream = None
        created = False
        try:
            file_fd = os.open(resolved.name, flags, mode, dir_fd=parent_fd)
            created = True
            stream = os.fdopen(file_fd, "w+b")
            file_fd = -1
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            stream = None
        except Exception:
            if stream is not None:
                stream.close()
            if file_fd >= 0:
                os.close(file_fd)
            if created:
                try:
                    os.unlink(resolved.name, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            raise
        finally:
            os.close(parent_fd)
        return

    if create_parents:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    file_fd = os.open(str(resolved), flags, mode)
    created = True
    try:
        opened = os.fstat(file_fd)
        current_path = resolve_configured_path(candidate)
        current = current_path.stat()
        if current_path != resolved or not _same_file_identity(opened, current):
            raise PathPolicyError(f"Output path changed during creation: {resolved}")
        with os.fdopen(file_fd, "w+b") as stream:
            file_fd = -1
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        if file_fd >= 0:
            os.close(file_fd)
        if created:
            try:
                current_path = resolve_configured_path(candidate)
                current = current_path.stat()
                opened_now = os.stat(resolved, follow_symlinks=False)
                if _same_file_identity(current, opened_now):
                    resolved.unlink(missing_ok=True)
            except (OSError, RuntimeError, PathPolicyError):
                pass
        raise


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
