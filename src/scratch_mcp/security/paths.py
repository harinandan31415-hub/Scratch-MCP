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


_WINDOWS_API_CACHE = None
_WINDOWS_API_FAILED = False


def _windows_api():
    """Load the small Win32/NT API surface used for handle-relative I/O."""
    global _WINDOWS_API_CACHE, _WINDOWS_API_FAILED
    if os.name != "nt" or _WINDOWS_API_FAILED:
        return None
    if _WINDOWS_API_CACHE is not None:
        return _WINDOWS_API_CACHE
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll")

        class UnicodeString(ctypes.Structure):
            _fields_ = [
                ("Length", ctypes.c_ushort),
                ("MaximumLength", ctypes.c_ushort),
                ("Buffer", wintypes.LPWSTR),
            ]

        class ObjectAttributes(ctypes.Structure):
            _fields_ = [
                ("Length", wintypes.ULONG),
                ("RootDirectory", wintypes.HANDLE),
                ("ObjectName", ctypes.POINTER(UnicodeString)),
                ("Attributes", wintypes.ULONG),
                ("SecurityDescriptor", ctypes.c_void_p),
                ("SecurityQualityOfService", ctypes.c_void_p),
            ]

        class IoStatusBlock(ctypes.Structure):
            _fields_ = [
                ("Status", ctypes.c_void_p),
                ("Information", ctypes.c_size_t),
            ]

        class FileAttributeTagInfo(ctypes.Structure):
            _fields_ = [
                ("FileAttributes", wintypes.DWORD),
                ("ReparseTag", wintypes.DWORD),
            ]

        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
        ntdll.NtCreateFile.argtypes = [
            ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG,
            ctypes.POINTER(ObjectAttributes), ctypes.POINTER(IoStatusBlock),
            ctypes.POINTER(ctypes.c_longlong), wintypes.ULONG, wintypes.ULONG,
            wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        ]
        ntdll.NtCreateFile.restype = ctypes.c_long
        ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]
        ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG

        _WINDOWS_API_CACHE = {
            "ctypes": ctypes,
            "wintypes": wintypes,
            "kernel32": kernel32,
            "ntdll": ntdll,
            "UnicodeString": UnicodeString,
            "ObjectAttributes": ObjectAttributes,
            "IoStatusBlock": IoStatusBlock,
            "FileAttributeTagInfo": FileAttributeTagInfo,
        }
        return _WINDOWS_API_CACHE
    except (AttributeError, OSError, ImportError):
        _WINDOWS_API_FAILED = True
        return None


def native_windows_handle_io_available() -> bool:
    """Whether the native Windows handle-relative/no-follow backend is available."""
    return _windows_api() is not None


def _windows_close_handle(handle) -> None:
    if handle not in (None, 0, -1):
        api = _windows_api()
        if api is not None:
            api["kernel32"].CloseHandle(api["wintypes"].HANDLE(handle))


def _windows_verify_handle(handle, *, directory: bool, display_name: str) -> None:
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    info = api["FileAttributeTagInfo"]()
    ok = api["kernel32"].GetFileInformationByHandleEx(
        wintypes.HANDLE(handle), 9, ctypes.byref(info), ctypes.sizeof(info)
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    attributes = int(info.FileAttributes)
    if attributes & 0x00000400:  # FILE_ATTRIBUTE_REPARSE_POINT
        raise PathPolicyError(f"Refusing a Windows reparse-point path component: {display_name}")
    if attributes & 0x00000040:  # FILE_ATTRIBUTE_DEVICE
        raise PathPolicyError(f"Refusing a Windows device path component: {display_name}")
    is_directory = bool(attributes & 0x00000010)  # FILE_ATTRIBUTE_DIRECTORY
    if is_directory != directory:
        expected = "directory" if directory else "regular file"
        raise PathPolicyError(f"Expected a {expected}: {display_name}")


def _windows_raise_ntstatus(status: int, display_name: str) -> None:
    if status >= 0:
        return
    api = _windows_api()
    if api is None:
        raise OSError(f"NtCreateFile failed for {display_name} (NTSTATUS 0x{status & 0xffffffff:08X}).")
    signed_status = api["ctypes"].c_long(status).value
    error_code = int(api["ntdll"].RtlNtStatusToDosError(signed_status))
    message = f"Cannot open Windows path component {display_name!r} (NTSTATUS 0x{status & 0xffffffff:08X})."
    raise OSError(error_code, message)


def _windows_validate_component(name: str) -> None:
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or any(char in name for char in ("\\x00", "\\", "/", ":"))
        or name.endswith((".", " "))
    ):
        raise PathPolicyError(f"Unsafe Windows path component: {name!r}")


def _windows_open_relative_component(parent_handle, name: str, *, directory: bool):
    """Open one child relative to a retained directory handle, without following reparse points."""
    _windows_validate_component(name)
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]

    name_buffer = ctypes.create_unicode_buffer(name)
    name_bytes = len(name.encode("utf-16-le"))
    unicode_name = api["UnicodeString"](
        name_bytes,
        name_bytes + 2,
        ctypes.cast(name_buffer, wintypes.LPWSTR),
    )
    attributes = api["ObjectAttributes"](
        ctypes.sizeof(api["ObjectAttributes"]),
        wintypes.HANDLE(parent_handle),
        ctypes.pointer(unicode_name),
        0x00000040,  # OBJ_CASE_INSENSITIVE
        None,
        None,
    )
    io_status = api["IoStatusBlock"]()
    output_handle = wintypes.HANDLE()

    desired_access = 0x00000080 | 0x00100000  # FILE_READ_ATTRIBUTES | SYNCHRONIZE
    desired_access |= 0x00000001  # FILE_LIST_DIRECTORY / FILE_READ_DATA
    if directory:
        desired_access |= 0x00000020  # FILE_TRAVERSE
    create_options = 0x00200000 | 0x00000020  # FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
    status = api["ntdll"].NtCreateFile(
        ctypes.byref(output_handle),
        desired_access,
        ctypes.byref(attributes),
        ctypes.byref(io_status),
        None,
        0,
        0x00000001 | 0x00000002 | 0x00000004,  # SHARE_READ | SHARE_WRITE | SHARE_DELETE
        0x00000001,  # FILE_OPEN
        create_options,
        None,
        0,
    )
    _windows_raise_ntstatus(int(status), name)
    handle = output_handle.value
    try:
        _windows_verify_handle(handle, directory=directory, display_name=name)
        return handle
    except Exception:
        _windows_close_handle(handle)
        raise


def _windows_open_root_directory(anchor: str):
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    if not anchor or not anchor.endswith("\\\\") and not anchor.endswith("/"):
        raise PathPolicyError(f"Expected a Windows volume or share root: {anchor!r}")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    access = 0x00000001 | 0x00000020 | 0x00000080 | 0x00100000
    share = 0x00000001 | 0x00000002 | 0x00000004
    flags = 0x02000000 | 0x00200000  # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
    handle = api["kernel32"].CreateFileW(anchor, access, share, None, 3, flags, None)
    invalid = ctypes.c_void_p(-1).value
    if handle in (None, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _windows_verify_handle(handle, directory=True, display_name=anchor)
        return handle
    except Exception:
        _windows_close_handle(handle)
        raise


def _windows_open_directory_handle(path: pathlib.Path):
    """Walk a Windows absolute path one component at a time from a retained root handle."""
    if not path.is_absolute() or not path.anchor:
        raise PathPolicyError(f"Expected an absolute Windows directory path: {path}")
    current = _windows_open_root_directory(path.anchor)
    try:
        for component in path.parts[1:]:
            child = _windows_open_relative_component(current, component, directory=True)
            _windows_close_handle(current)
            current = child
        return current
    except Exception:
        _windows_close_handle(current)
        raise


def _windows_handle_to_stream(handle, mode: str):
    import msvcrt

    if mode == "rb":
        flags = os.O_RDONLY | os.O_BINARY
    elif mode == "w+b":
        flags = os.O_RDWR | os.O_BINARY
    else:
        raise ValueError(f"Unsupported Windows handle stream mode: {mode}")
    descriptor = msvcrt.open_osfhandle(int(handle), flags)
    return os.fdopen(descriptor, mode)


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

    if os.name == "nt":
        if native_windows_handle_io_available():
            parent_handle = _windows_open_directory_handle(resolved.parent)
            file_handle = None
            try:
                file_handle = _windows_open_relative_component(
                    parent_handle, resolved.name, directory=False
                )
                stream = _windows_handle_to_stream(file_handle, "rb")
                file_handle = None  # ownership transferred to the file descriptor
                with stream:
                    yield stream
            finally:
                if file_handle is not None:
                    _windows_close_handle(file_handle)
                _windows_close_handle(parent_handle)
            return
        if _mode() == "strict":
            raise PathPolicyError(
                "Strict workspace mode on Windows requires native handle-relative no-follow I/O."
            )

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
