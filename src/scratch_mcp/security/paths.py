"""Workspace-rooted filesystem path authorization and compatibility modes."""
from __future__ import annotations

import contextlib
import os
import pathlib
import secrets
import shutil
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
        for function in (os.open, os.mkdir, os.rename, os.stat, os.unlink, os.rmdir)
    )
    and os.scandir in os.supports_fd
)


def descriptor_relative_io_available() -> bool:
    """Whether this platform supports no-follow, directory-descriptor file I/O."""
    return _DESCRIPTOR_RELATIVE_IO_AVAILABLE


def _open_directory_fd(
    path: pathlib.Path,
    *,
    create: bool = False,
    create_mode: int = 0o777,
) -> int:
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
                    os.mkdir(component, create_mode, dir_fd=descriptor)
                except FileExistsError:
                    pass
                child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


class DirectoryAnchor:
    """Retained parent-directory capability used for transaction staging cleanup."""

    def __init__(
        self,
        path: pathlib.Path,
        *,
        descriptor: int | None = None,
        handle=None,
        guard_handles: list[object] | None = None,
    ) -> None:
        self.path = path
        self.descriptor = descriptor
        self.handle = handle
        self.guard_handles = list(guard_handles or ())
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None
        if self.handle is not None:
            _windows_close_handle(self.handle)
            self.handle = None
        while self.guard_handles:
            _windows_close_handle(self.guard_handles.pop())
        self.closed = True


def _absolute_directory_path(directory: str | os.PathLike[str]) -> pathlib.Path:
    root = pathlib.Path(directory).expanduser()
    if not root.is_absolute():
        root = pathlib.Path(os.path.abspath(root))
    return root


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

        class FileDirectoryInformation(ctypes.Structure):
            # The variable-length UTF-16 filename follows this 64-byte header.
            _fields_ = [
                ("NextEntryOffset", wintypes.ULONG),
                ("FileIndex", wintypes.ULONG),
                ("CreationTime", ctypes.c_longlong),
                ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong),
                ("ChangeTime", ctypes.c_longlong),
                ("EndOfFile", ctypes.c_longlong),
                ("AllocationSize", ctypes.c_longlong),
                ("FileAttributes", wintypes.ULONG),
                ("FileNameLength", wintypes.ULONG),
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
        kernel32.SetFileInformationByHandle.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
        ntdll.NtCreateFile.argtypes = [
            ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG,
            ctypes.POINTER(ObjectAttributes), ctypes.POINTER(IoStatusBlock),
            ctypes.POINTER(ctypes.c_longlong), wintypes.ULONG, wintypes.ULONG,
            wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        ]
        ntdll.NtCreateFile.restype = ctypes.c_long
        ntdll.NtQueryDirectoryFile.argtypes = [
            wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(IoStatusBlock), ctypes.c_void_p, wintypes.ULONG,
            ctypes.c_int, wintypes.BOOLEAN, ctypes.POINTER(UnicodeString),
            wintypes.BOOLEAN,
        ]
        ntdll.NtQueryDirectoryFile.restype = ctypes.c_long
        ntdll.NtSetInformationFile.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(IoStatusBlock),
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.c_int,
        ]
        ntdll.NtSetInformationFile.restype = ctypes.c_long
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
            "FileDirectoryInformation": FileDirectoryInformation,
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


def _windows_verify_handle(
    handle, *, directory: bool, display_name: str, allow_reparse: bool = False
) -> None:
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
    is_reparse = bool(attributes & 0x00000400)  # FILE_ATTRIBUTE_REPARSE_POINT
    if is_reparse and not allow_reparse:
        raise PathPolicyError(f"Refusing a Windows reparse-point path component: {display_name}")
    if attributes & 0x00000040:  # FILE_ATTRIBUTE_DEVICE
        raise PathPolicyError(f"Refusing a Windows device path component: {display_name}")
    is_directory = bool(attributes & 0x00000010)  # FILE_ATTRIBUTE_DIRECTORY
    if is_directory != directory:
        expected = "directory" if directory else "regular file"
        raise PathPolicyError(f"Expected a {expected}: {display_name}")


def _windows_file_attributes(handle, display_name: str) -> int:
    """Return attributes from the opened Windows handle, never from its pathname."""
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    info = api["FileAttributeTagInfo"]()
    if not api["kernel32"].GetFileInformationByHandleEx(
        wintypes.HANDLE(handle), 9, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(info.FileAttributes)


def _windows_raise_ntstatus(status: int, display_name: str) -> None:
    if status >= 0:
        return
    api = _windows_api()
    if api is None:
        raise OSError(f"NtCreateFile failed for {display_name} (NTSTATUS 0x{status & 0xffffffff:08X}).")
    ctypes = api["ctypes"]
    signed_status = ctypes.c_long(status).value
    error_code = int(api["ntdll"].RtlNtStatusToDosError(signed_status))
    message = f"Cannot open Windows path component {display_name!r} (NTSTATUS 0x{status & 0xffffffff:08X})."
    win_error = ctypes.WinError(error_code)
    raise OSError(win_error.errno, message, display_name, error_code) from win_error


def _windows_validate_component(name: str) -> None:
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or any(char in name for char in (chr(0), "/", chr(92), ":"))
        or name.endswith((".", " "))
    ):
        raise PathPolicyError(f"Unsafe Windows path component: {name!r}")


def _windows_open_relative_component(
    parent_handle,
    name: str,
    *,
    directory: bool,
    create: bool = False,
    writable: bool = False,
    allow_reparse: bool = False,
    deletable: bool = False,
):
    """Open or exclusively create one child relative to a retained directory handle."""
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
    if writable:
        desired_access |= 0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
        if directory:
            desired_access |= 0x00000004  # FILE_ADD_SUBDIRECTORY
    if deletable:
        desired_access |= 0x00010000  # DELETE: only deletion targets need this access
    create_options = 0x00200000 | 0x00000020  # FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
    file_attributes = 0x00000010 if directory else 0x00000080
    disposition = 0x00000001  # FILE_OPEN
    if create:
        disposition = 0x00000002  # FILE_CREATE; never opens an existing child
        if directory:
            create_options |= 0x00000001  # FILE_DIRECTORY_FILE
    status = api["ntdll"].NtCreateFile(
        ctypes.byref(output_handle),
        desired_access,
        ctypes.byref(attributes),
        ctypes.byref(io_status),
        None,
        file_attributes if create else 0,
        (
            0x00000001 | 0x00000002
            if directory
            else 0x00000001 | 0x00000002 | 0x00000004
        ),  # Directory handles deny delete-sharing while retained.
        disposition,
        create_options,
        None,
        0,
    )
    _windows_raise_ntstatus(int(status), name)
    handle = output_handle.value
    try:
        _windows_verify_handle(
            handle, directory=directory, display_name=name,
            allow_reparse=allow_reparse,
        )
        return handle
    except Exception:
        _windows_close_handle(handle)
        raise


def _windows_open_root_directory(anchor: str, *, writable: bool = False):
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    if not anchor:
        raise PathPolicyError("Expected a Windows volume or share root.")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    access = 0x00000001 | 0x00000020 | 0x00000080 | 0x00100000
    if writable:
        access |= 0x00000002 | 0x00000004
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


def _windows_open_directory_handle(
    path: pathlib.Path,
    *,
    create: bool = False,
    writable: bool = False,
    retain_ancestors: bool = False,
):
    """Walk a Windows absolute path one component at a time from retained handles.

    Ancestor handles are retained until traversal finishes. Write permissions are
    requested only from the final output directory or from a parent when a missing
    directory component must actually be created.
    """
    if not path.is_absolute() or not path.anchor:
        raise PathPolicyError(f"Expected an absolute Windows directory path: {path}")
    handles = [_windows_open_root_directory(path.anchor)]
    names: list[str] = []
    try:
        for component in path.parts[1:]:
            parent = handles[-1]
            try:
                child = _windows_open_relative_component(
                    parent, component, directory=True
                )
            except FileNotFoundError:
                if not create:
                    raise
                if names:
                    writable_parent = _windows_open_relative_component(
                        handles[-2], names[-1], directory=True, writable=True
                    )
                else:
                    writable_parent = _windows_open_root_directory(
                        path.anchor, writable=True
                    )
                try:
                    try:
                        child = _windows_open_relative_component(
                            writable_parent,
                            component,
                            directory=True,
                            create=True,
                        )
                    except FileExistsError:
                        child = _windows_open_relative_component(
                            parent, component, directory=True
                        )
                finally:
                    _windows_close_handle(writable_parent)
            handles.append(child)
            names.append(component)

        if writable:
            if names:
                result = _windows_open_relative_component(
                    handles[-2], names[-1], directory=True, writable=True
                )
            else:
                result = _windows_open_root_directory(path.anchor, writable=True)
            if retain_ancestors:
                guards = handles[:-1]
                if handles:
                    _windows_close_handle(handles[-1])
                handles.clear()
                return result, guards
            for handle in handles:
                _windows_close_handle(handle)
            handles.clear()
            return result

        result = handles[-1]
        if retain_ancestors:
            guards = handles[:-1]
            handles.clear()
            return result, guards
        for handle in handles[:-1]:
            _windows_close_handle(handle)
        handles.clear()
        return result
    except Exception:
        for handle in handles:
            _windows_close_handle(handle)
        raise


def _windows_rename_handle(
    file_handle,
    parent_handle,
    destination_name: str,
    *,
    replace_if_exists: bool,
) -> None:
    """Rename relative to an open parent using NtSetInformationFile."""
    _windows_validate_component(destination_name)
    api = _windows_api()
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]

    class FileRenameInformation(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.ULONG),  # ReplaceIfExists for class 10
            ("RootDirectory", wintypes.HANDLE),
            ("FileNameLength", wintypes.ULONG),
            ("FileName", ctypes.c_wchar * 1),
        ]

    encoded_name = destination_name.encode("utf-16-le")
    name_offset = FileRenameInformation.FileName.offset
    buffer = ctypes.create_string_buffer(name_offset + len(encoded_name))
    info = ctypes.cast(buffer, ctypes.POINTER(FileRenameInformation)).contents
    info.Flags = 1 if replace_if_exists else 0
    info.RootDirectory = wintypes.HANDLE(parent_handle)
    info.FileNameLength = len(encoded_name)
    if encoded_name:
        ctypes.memmove(
            ctypes.addressof(buffer) + name_offset,
            encoded_name,
            len(encoded_name),
        )

    io_status = api["IoStatusBlock"]()
    status = api["ntdll"].NtSetInformationFile(
        wintypes.HANDLE(file_handle),
        ctypes.byref(io_status),
        buffer,
        len(buffer),
        10,  # FileRenameInformation
    )
    _windows_raise_ntstatus(int(status), destination_name)
    _windows_raise_ntstatus(int(io_status.Status or 0), destination_name)


def _windows_mark_handle_for_delete(file_handle) -> None:
    """Mark an already-opened file or directory entry for deletion by handle."""
    api = _windows_api()
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]

    class FileDispositionInfo(ctypes.Structure):
        _fields_ = [("DeleteFile", wintypes.BOOLEAN)]

    disposition = FileDispositionInfo(1)
    if not api["kernel32"].SetFileInformationByHandle(
        wintypes.HANDLE(file_handle),
        4,  # FileDispositionInfo
        ctypes.byref(disposition),
        ctypes.sizeof(disposition),
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _windows_query_directory_entries(directory_handle) -> list[tuple[str, int]]:
    """Enumerate one directory handle using NtQueryDirectoryFile (no path reopen)."""
    api = _windows_api()
    if api is None:
        raise NotImplementedError("Native Windows handle-relative I/O is unavailable.")
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    buffer_size = 64 * 1024
    entries: list[tuple[str, int]] = []
    restart_scan = True

    while True:
        buffer = ctypes.create_string_buffer(buffer_size)
        io_status = api["IoStatusBlock"]()
        status = int(api["ntdll"].NtQueryDirectoryFile(
            wintypes.HANDLE(directory_handle),
            None,
            None,
            None,
            ctypes.byref(io_status),
            buffer,
            buffer_size,
            1,       # FileDirectoryInformation
            False,   # ReturnSingleEntry
            None,
            restart_scan,
        ))
        restart_scan = False
        unsigned_status = status & 0xFFFFFFFF
        if unsigned_status == 0x80000006:  # STATUS_NO_MORE_FILES
            break
        _windows_raise_ntstatus(status, "transaction directory enumeration")

        returned = min(int(io_status.Information), buffer_size)
        if returned == 0:
            break
        offset = 0
        header_size = ctypes.sizeof(api["FileDirectoryInformation"])
        while offset + header_size <= returned:
            header = api["FileDirectoryInformation"].from_buffer(buffer, offset)
            next_offset = int(header.NextEntryOffset)
            filename_length = int(header.FileNameLength)
            filename_start = offset + header_size
            filename_end = filename_start + filename_length
            if (
                filename_length % 2
                or filename_end > returned
                or (next_offset and (next_offset < header_size or offset + next_offset > returned))
            ):
                raise OSError("Invalid FILE_DIRECTORY_INFORMATION returned by Windows.")
            filename = ctypes.string_at(
                ctypes.addressof(buffer) + filename_start, filename_length
            ).decode("utf-16-le", "strict")
            entries.append((filename, int(header.FileAttributes)))
            if next_offset == 0:
                break
            offset += next_offset

    return entries


def _windows_remove_tree_contents(directory_handle) -> None:
    """Remove one directory's entries relative to its retained native handle."""
    for name, enumerated_attributes in _windows_query_directory_entries(directory_handle):
        if name in (".", ".."):
            continue
        is_directory = bool(enumerated_attributes & 0x00000010)
        child_handle = _windows_open_relative_component(
            directory_handle,
            name,
            directory=is_directory,
            writable=True,
            allow_reparse=True,
            deletable=True,
        )
        try:
            attributes = _windows_file_attributes(child_handle, name)
            if attributes & 0x00000400:  # FILE_ATTRIBUTE_REPARSE_POINT
                # Delete the reparse entry itself. Never recurse through it.
                _windows_mark_handle_for_delete(child_handle)
            elif attributes & 0x00000010:  # FILE_ATTRIBUTE_DIRECTORY
                _windows_remove_tree_contents(child_handle)
                _windows_mark_handle_for_delete(child_handle)
            else:
                _windows_mark_handle_for_delete(child_handle)
        finally:
            _windows_close_handle(child_handle)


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


def _windows_stream_handle(stream):
    import msvcrt

    return msvcrt.get_osfhandle(stream.fileno())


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

    POSIX and native Windows paths use retained parent-directory handles for
    temporary creation and publication. Other platforms use the documented
    best-effort reauthorization fallback.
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

    if os.name == "nt":
        if native_windows_handle_io_available():
            parent_handle = _windows_open_directory_handle(
                resolved.parent, create=create_parents, writable=True
            )
            temporary_name = f".{resolved.name}.{secrets.token_hex(16)}.tmp"
            temporary_handle = None
            stream = None
            try:
                temporary_handle = _windows_open_relative_component(
                    parent_handle,
                    temporary_name,
                    directory=False,
                    create=True,
                    writable=True,
                    deletable=True,
                )
                stream = _windows_handle_to_stream(temporary_handle, "w+b")
                temporary_handle = None  # ownership transferred to the stream
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
                _windows_rename_handle(
                    _windows_stream_handle(stream),
                    parent_handle,
                    resolved.name,
                    replace_if_exists=True,
                )
            except Exception:
                if stream is not None:
                    try:
                        _windows_mark_handle_for_delete(_windows_stream_handle(stream))
                    except OSError:
                        pass
                elif temporary_handle is not None:
                    try:
                        _windows_mark_handle_for_delete(temporary_handle)
                    except OSError:
                        pass
                raise
            finally:
                if stream is not None:
                    stream.close()
                if temporary_handle is not None:
                    _windows_close_handle(temporary_handle)
                _windows_close_handle(parent_handle)
            return
        if _mode() == "strict":
            raise PathPolicyError(
                "Strict workspace mode on Windows requires native handle-relative no-follow I/O."
            )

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


def unlink_file_in_directory(
    directory: str | os.PathLike[str],
    filename: str | os.PathLike[str],
    *,
    missing_ok: bool = True,
) -> bool:
    """Unlink one child relative to a retained directory handle.

    The caller is responsible for selecting and authorizing the directory.
    POSIX uses unlinkat semantics through a directory descriptor. Native
    Windows opens the child with FILE_OPEN_REPARSE_POINT and marks that opened
    entry for deletion, so a raced file symlink is removed rather than followed.
    Platforms without either native backend use a documented best-effort
    pathname fallback; strict mode fails closed.
    """
    name = _validate_child_filename(filename)
    borrowed_anchor = directory if isinstance(directory, DirectoryAnchor) else None
    if borrowed_anchor is not None:
        if borrowed_anchor.closed:
            raise PathPolicyError("The supplied runtime directory anchor is closed.")
        root = borrowed_anchor.path
    else:
        root = pathlib.Path(directory).expanduser()
        if not root.is_absolute():
            root = pathlib.Path(os.path.abspath(root))

    if descriptor_relative_io_available():
        owns_parent = borrowed_anchor is None
        if borrowed_anchor is not None:
            if borrowed_anchor.descriptor is None:
                raise PathPolicyError("The supplied runtime directory anchor has no POSIX descriptor.")
            parent_fd = borrowed_anchor.descriptor
        else:
            parent_fd = _open_directory_fd(root)
        try:
            try:
                os.unlink(name, dir_fd=parent_fd)
            except FileNotFoundError:
                if not missing_ok:
                    raise
                return False
            os.fsync(parent_fd)
            return True
        finally:
            os.close(parent_fd)

    if os.name == "nt":
        if native_windows_handle_io_available():
            parent_handle = _windows_open_directory_handle(root, writable=True)
            child_handle = None
            try:
                child_handle = _windows_open_relative_component(
                    parent_handle,
                    name,
                    directory=False,
                    writable=True,
                    allow_reparse=True,
                    deletable=True,
                )
                _windows_mark_handle_for_delete(child_handle)
                return True
            except FileNotFoundError:
                if not missing_ok:
                    raise
                return False
            finally:
                if child_handle is not None:
                    _windows_close_handle(child_handle)
                _windows_close_handle(parent_handle)
        if _mode() == "strict":
            raise PathPolicyError(
                "Strict workspace mode on Windows requires native handle-relative deletion."
            )

    if _mode() == "strict":
        raise PathPolicyError(
            "Strict mode requires descriptor-relative or native Windows file deletion."
        )

    try:
        resolved_root = root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PathPolicyError(f"Cannot resolve deletion directory {root}: {exc}") from exc
    if not resolved_root.is_dir():
        raise PathPolicyError(f"Deletion root is not a directory: {resolved_root}")
    try:
        (resolved_root / name).unlink()
    except FileNotFoundError:
        if not missing_ok:
            raise
        return False
    return True


def _validate_child_filename(filename: str | os.PathLike[str]) -> str:
    try:
        name = os.fspath(filename)
    except TypeError as exc:
        raise PathPolicyError("Runtime child name must be a string.") from exc
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or any(char in name for char in (chr(0), "/", chr(92), ":"))
    ):
        raise PathPolicyError(f"Expected one safe runtime child filename, got {filename!r}.")
    if os.name == "nt":
        _windows_validate_component(name)
    return name


def open_directory_anchor(
    directory: str | os.PathLike[str],
    *,
    writable: bool = True,
    create: bool = False,
    create_mode: int = 0o700,
) -> DirectoryAnchor:
    """Open or securely create a directory and retain a no-follow anchor.

    POSIX walks from the filesystem root using O_NOFOLLOW and creates missing
    components relative to the already-open parent descriptor. Newly created
    components use create_mode (0700 by default). Windows performs the same
    component-by-component operation with native relative handles; retained
    handles deny delete-sharing while the anchor is active.
    """
    root = _absolute_directory_path(directory)
    if descriptor_relative_io_available():
        return DirectoryAnchor(
            root,
            descriptor=_open_directory_fd(root, create=create, create_mode=create_mode),
        )
    if os.name == "nt" and native_windows_handle_io_available():
        handle, guards = _windows_open_directory_handle(
            root, create=create, writable=writable, retain_ancestors=True
        )
        return DirectoryAnchor(root, handle=handle, guard_handles=guards)
    raise PathPolicyError(
        "Safe directory anchoring requires POSIX descriptor-relative or native Windows handle-relative I/O."
    )




def create_temporary_directory_anchor(
    parent_anchor: DirectoryAnchor,
    *,
    prefix: str = ".scratch-mcp-stage-",
) -> tuple[str, DirectoryAnchor]:
    """Create a private child relative to a live directory anchor and return its own anchor."""
    if not isinstance(parent_anchor, DirectoryAnchor) or parent_anchor.closed:
        raise PathPolicyError("A live parent directory anchor is required.")
    if not isinstance(prefix, str) or not prefix or any(
        char in prefix for char in (chr(0), "/", chr(92), ":")
    ):
        raise PathPolicyError("Temporary directory prefix must be a filename prefix.")
    if parent_anchor.descriptor is not None:
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0)
        )
        for _ in range(16):
            name = _validate_child_filename(f"{prefix}{secrets.token_hex(16)}")
            try:
                os.mkdir(name, 0o700, dir_fd=parent_anchor.descriptor)
            except FileExistsError:
                continue
            child_fd = -1
            try:
                child_fd = os.open(name, flags, dir_fd=parent_anchor.descriptor)
                metadata = os.fstat(child_fd)
                if not stat.S_ISDIR(metadata.st_mode):
                    raise PathPolicyError("The newly created staging entry is not a directory.")
                return name, DirectoryAnchor(
                    parent_anchor.path / name,
                    descriptor=child_fd,
                )
            except Exception:
                if child_fd >= 0:
                    os.close(child_fd)
                try:
                    os.rmdir(name, dir_fd=parent_anchor.descriptor)
                except OSError:
                    pass
                raise
        raise FileExistsError("Could not allocate a unique anchored staging directory.")

    if os.name == "nt" and parent_anchor.handle is not None:
        for _ in range(16):
            name = _validate_child_filename(f"{prefix}{secrets.token_hex(16)}")
            try:
                child_handle = _windows_open_relative_component(
                    parent_anchor.handle,
                    name,
                    directory=True,
                    create=True,
                    writable=True,
                )
            except FileExistsError:
                continue
            return name, DirectoryAnchor(parent_anchor.path / name, handle=child_handle)
        raise FileExistsError("Could not allocate a unique anchored staging directory.")

    raise PathPolicyError(
        "Anchored staging creation requires POSIX descriptor-relative or native Windows handle-relative I/O."
    )


@contextlib.contextmanager
def open_file_in_directory(
    directory_anchor: DirectoryAnchor,
    filename: str | os.PathLike[str],
):
    """Open one regular file relative to a live directory anchor without following links."""
    name = _validate_child_filename(filename)
    if not isinstance(directory_anchor, DirectoryAnchor) or directory_anchor.closed:
        raise PathPolicyError("A live directory anchor is required for relative file input.")

    if directory_anchor.descriptor is not None:
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        file_fd = os.open(name, flags, dir_fd=directory_anchor.descriptor)
        try:
            metadata = os.fstat(file_fd)
            if not stat.S_ISREG(metadata.st_mode):
                raise PathPolicyError(f"Expected a regular file: {directory_anchor.path / name}")
            stream = os.fdopen(file_fd, "rb")
            file_fd = -1
            with stream:
                yield stream
        finally:
            if file_fd >= 0:
                os.close(file_fd)
        return

    if os.name == "nt" and directory_anchor.handle is not None:
        file_handle = _windows_open_relative_component(
            directory_anchor.handle,
            name,
            directory=False,
            writable=False,
            allow_reparse=False,
        )
        stream = None
        try:
            stream = _windows_handle_to_stream(file_handle, "rb")
            file_handle = None
            with stream:
                yield stream
        finally:
            if stream is not None:
                stream.close()
            if file_handle is not None:
                _windows_close_handle(file_handle)
        return

    if _mode() == "strict":
        raise PathPolicyError(
            "Strict mode requires descriptor-relative or native Windows relative file input."
        )
    # Compatibility-only fallback for platforms without a native anchored backend.
    path = directory_anchor.path / name
    file_fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise PathPolicyError(f"Expected a regular file: {path}")
        with os.fdopen(file_fd, "rb") as stream:
            file_fd = -1
            yield stream
    finally:
        if file_fd >= 0:
            os.close(file_fd)


def directory_anchor_subprocess_cwd(
    anchor: DirectoryAnchor,
) -> tuple[str, tuple[int, ...]]:
    """Return a subprocess cwd tied to a retained directory anchor.

    Linux uses /proc/self/fd and passes the descriptor through exec so the child
    chdirs into the directory object rather than resolving its original path.
    Windows uses the absolute path while the anchor retains handles for the
    entire ancestor chain; those handles deny delete-sharing until process
    creation completes. Other platforms fail closed because they lack a safe
    handle-backed cwd mechanism in this implementation.
    """
    if not isinstance(anchor, DirectoryAnchor) or anchor.closed:
        raise PathPolicyError("A live runtime directory anchor is required for subprocess cwd.")
    if descriptor_relative_io_available():
        if anchor.descriptor is None:
            raise PathPolicyError("The runtime directory anchor has no POSIX descriptor.")
        proc_fd_root = pathlib.Path("/proc/self/fd")
        try:
            proc_fd_is_available = proc_fd_root.is_dir()
            metadata = os.fstat(anchor.descriptor)
        except OSError as exc:
            raise PathPolicyError(f"Cannot inspect the retained runtime directory descriptor: {exc}") from exc
        if not proc_fd_is_available or not stat.S_ISDIR(metadata.st_mode):
            raise PathPolicyError(
                "A retained POSIX subprocess cwd requires a usable /proc/self/fd interface."
            )
        return f"/proc/self/fd/{anchor.descriptor}", (anchor.descriptor,)
    if os.name == "nt" and native_windows_handle_io_available():
        if anchor.handle is None:
            raise PathPolicyError("The runtime directory anchor has no native Windows handle.")
        return str(anchor.path), ()
    raise PathPolicyError(
        "Safe subprocess working directories require POSIX /proc/self/fd or native Windows directory handles."
    )

def create_temporary_directory_in_directory(
    directory: str | os.PathLike[str],
    *,
    prefix: str = ".scratch-mcp-edit-",
) -> tuple[str, DirectoryAnchor]:
    """Exclusively create a temporary child and retain its original parent anchor."""
    anchor = open_directory_anchor(directory, writable=True)
    try:
        for _ in range(16):
            name = _validate_child_filename(f"{prefix}{secrets.token_hex(16)}")
            if anchor.descriptor is not None:
                try:
                    os.mkdir(name, 0o700, dir_fd=anchor.descriptor)
                except FileExistsError:
                    continue
            elif anchor.handle is not None:
                try:
                    child_handle = _windows_open_relative_component(
                        anchor.handle, name, directory=True, create=True, writable=True
                    )
                except FileExistsError:
                    continue
                else:
                    _windows_close_handle(child_handle)
            else:
                raise PathPolicyError("Directory anchor is closed or unsupported.")
            return str(anchor.path / name), anchor
        raise FileExistsError("Could not allocate a unique transaction directory name.")
    except Exception:
        anchor.close()
        raise



def rename_directory_in_directory(
    source_parent: DirectoryAnchor,
    source_name: str | os.PathLike[str],
    destination_parent: DirectoryAnchor,
    destination_name: str | os.PathLike[str],
) -> None:
    """Publish a staged directory entry relative to retained source/destination anchors.

    POSIX uses descriptor-relative rename and verifies that the destination is
    the same ordinary directory opened before the move. Windows renames the
    opened source directory handle relative to the retained destination handle.
    The operation never follows a final source or destination symlink.
    """
    source = _validate_child_filename(source_name)
    destination = _validate_child_filename(destination_name)
    if (
        not isinstance(source_parent, DirectoryAnchor)
        or source_parent.closed
        or not isinstance(destination_parent, DirectoryAnchor)
        or destination_parent.closed
    ):
        raise PathPolicyError("Live source and destination directory anchors are required.")

    if source_parent.descriptor is not None and destination_parent.descriptor is not None:
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0)
        )
        source_fd = os.open(source, flags, dir_fd=source_parent.descriptor)
        try:
            opened = os.fstat(source_fd)
            if not stat.S_ISDIR(opened.st_mode):
                raise PathPolicyError("The staged dependency entry is not an ordinary directory.")
            os.rename(
                source,
                destination,
                src_dir_fd=source_parent.descriptor,
                dst_dir_fd=destination_parent.descriptor,
            )
            destination_fd = -1
            try:
                destination_fd = os.open(
                    destination, flags, dir_fd=destination_parent.descriptor
                )
            except OSError as exc:
                # If a raced symlink was moved into place, remove the entry
                # itself (unlinkat semantics), never its target.
                try:
                    current = os.stat(
                        destination,
                        dir_fd=destination_parent.descriptor,
                        follow_symlinks=False,
                    )
                    if stat.S_ISLNK(current.st_mode):
                        os.unlink(destination, dir_fd=destination_parent.descriptor)
                except OSError:
                    pass
                raise PathPolicyError(
                    "The published dependency directory changed during relative rename."
                ) from exc
            try:
                current = os.fstat(destination_fd)
                if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                    raise PathPolicyError(
                        "The published dependency directory does not match the opened staging directory."
                    )
            finally:
                os.close(destination_fd)
            os.fsync(destination_parent.descriptor)
            if source_parent.descriptor != destination_parent.descriptor:
                os.fsync(source_parent.descriptor)
            return
        finally:
            os.close(source_fd)

    if (
        os.name == "nt"
        and source_parent.handle is not None
        and destination_parent.handle is not None
    ):
        source_handle = _windows_open_relative_component(
            source_parent.handle,
            source,
            directory=True,
            writable=True,
            allow_reparse=False,
            deletable=True,
        )
        try:
            attributes = _windows_file_attributes(source_handle, source)
            if attributes & 0x00000400 or not attributes & 0x00000010:
                raise PathPolicyError("The staged dependency entry is not an ordinary directory.")
            _windows_rename_handle(
                source_handle,
                destination_parent.handle,
                destination,
                replace_if_exists=True,
            )
            attributes = _windows_file_attributes(source_handle, destination)
            if attributes & 0x00000400 or not attributes & 0x00000010:
                raise PathPolicyError("The published dependency directory is not an ordinary directory.")
            return
        finally:
            _windows_close_handle(source_handle)

    raise PathPolicyError(
        "Relative directory publication requires POSIX descriptor-relative or native Windows handle-relative I/O."
    )


def remove_tree_in_directory(
    directory: str | os.PathLike[str],
    dirname: str | os.PathLike[str],
    *,
    anchor: DirectoryAnchor | None = None,
    missing_ok: bool = True,
    close_anchor: bool = True,
) -> bool:
    """Recursively remove one child using a retained parent directory capability.

    POSIX delegates to CPython's fd-relative rmtree implementation, but only
    when shutil.rmtree.avoids_symlink_attacks is true. Windows enumerates and
    deletes each entry through retained native handles opened with
    FILE_OPEN_REPARSE_POINT; directory reparse points are deleted as entries,
    never traversed. Platforms without either safe backend fail closed.

    When an anchor is supplied by a transaction, it remains open after an
    error so cleanup can be retried. Successful/missing cleanup closes the
    anchor by default; callers performing multiple operations in one retained
    directory may set close_anchor=False.
    """
    name = _validate_child_filename(dirname)
    root = _absolute_directory_path(directory)
    owns_anchor = anchor is None
    active_anchor = anchor if anchor is not None else open_directory_anchor(root, writable=True)

    expected = os.path.normcase(os.path.abspath(os.fspath(root)))
    anchored = os.path.normcase(os.path.abspath(os.fspath(active_anchor.path)))
    if active_anchor.closed or expected != anchored:
        if owns_anchor:
            active_anchor.close()
        raise PathPolicyError("The retained cleanup anchor does not match the transaction parent.")

    try:
        if active_anchor.descriptor is not None:
            if not getattr(shutil.rmtree, "avoids_symlink_attacks", False):
                raise PathPolicyError(
                    "POSIX recursive cleanup requires shutil.rmtree's fd-based symlink-attack protection."
                )
            try:
                shutil.rmtree(name, dir_fd=active_anchor.descriptor)
            except FileNotFoundError:
                if not missing_ok:
                    raise
                if close_anchor:
                    active_anchor.close()
                return False
            if close_anchor:
                active_anchor.close()
            return True

        if active_anchor.handle is not None and os.name == "nt":
            root_handle = None
            try:
                root_handle = _windows_open_relative_component(
                    active_anchor.handle,
                    name,
                    directory=True,
                    writable=True,
                    allow_reparse=False,
                    deletable=True,
                )
            except FileNotFoundError:
                if not missing_ok:
                    raise
                if close_anchor:
                    active_anchor.close()
                return False
            try:
                _windows_remove_tree_contents(root_handle)
                _windows_mark_handle_for_delete(root_handle)
            finally:
                _windows_close_handle(root_handle)
            if close_anchor:
                active_anchor.close()
            return True

        raise PathPolicyError("No safe recursive cleanup backend is available.")
    except Exception:
        if owns_anchor:
            active_anchor.close()
        raise


@contextlib.contextmanager
def atomic_output_file_in_directory(
    directory: str | os.PathLike[str] | DirectoryAnchor,
    filename: str | os.PathLike[str],
    *,
    mode: int = 0o600,
):
    """Atomically replace one fixed child of a host-managed directory.

    The caller is responsible for selecting and authorizing the directory.
    The child name must be a single filename component. POSIX and native
    Windows implementations anchor temporary creation and replacement to an
    opened directory handle, so a raced final symlink is replaced as a
    directory entry rather than followed. Platforms without either native
    backend use a best-effort pathname fallback; strict mode fails closed.
    """
    name = _validate_child_filename(filename)
    borrowed_anchor = directory if isinstance(directory, DirectoryAnchor) else None
    if borrowed_anchor is not None:
        if borrowed_anchor.closed:
            raise PathPolicyError("The supplied runtime directory anchor is closed.")
        root = borrowed_anchor.path
    else:
        root = pathlib.Path(directory).expanduser()
        if not root.is_absolute():
            root = pathlib.Path(os.path.abspath(root))

    if descriptor_relative_io_available():
        owns_parent = borrowed_anchor is None
        if borrowed_anchor is not None:
            if borrowed_anchor.descriptor is None:
                raise PathPolicyError("The supplied runtime directory anchor has no POSIX descriptor.")
            parent_fd = borrowed_anchor.descriptor
        else:
            parent_fd = _open_directory_fd(root)
        temporary_name = f".{name}.{secrets.token_hex(16)}.tmp"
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
                name,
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
            if owns_parent:
                os.close(parent_fd)
        return

    if os.name == "nt":
        if native_windows_handle_io_available():
            owns_parent = borrowed_anchor is None
            if borrowed_anchor is not None:
                if borrowed_anchor.handle is None:
                    raise PathPolicyError("The supplied runtime directory anchor has no Windows handle.")
                parent_handle = borrowed_anchor.handle
            else:
                parent_handle = _windows_open_directory_handle(
                    root, writable=True
                )
            temporary_name = f".{name}.{secrets.token_hex(16)}.tmp"
            temporary_handle = None
            stream = None
            try:
                temporary_handle = _windows_open_relative_component(
                    parent_handle,
                    temporary_name,
                    directory=False,
                    create=True,
                    writable=True,
                    deletable=True,
                )
                stream = _windows_handle_to_stream(temporary_handle, "w+b")
                temporary_handle = None
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
                _windows_rename_handle(
                    _windows_stream_handle(stream),
                    parent_handle,
                    name,
                    replace_if_exists=True,
                )
            except Exception:
                if stream is not None:
                    try:
                        _windows_mark_handle_for_delete(_windows_stream_handle(stream))
                    except OSError:
                        pass
                elif temporary_handle is not None:
                    try:
                        _windows_mark_handle_for_delete(temporary_handle)
                    except OSError:
                        pass
                raise
            finally:
                if stream is not None:
                    stream.close()
                if temporary_handle is not None:
                    _windows_close_handle(temporary_handle)
                if owns_parent:
                    _windows_close_handle(parent_handle)
            return
        if borrowed_anchor is not None:
            raise PathPolicyError("A retained Windows runtime directory anchor requires native handle-relative I/O.")
        if _mode() == "strict":
            raise PathPolicyError(
                "Strict mode on Windows requires native handle-relative runtime output."
            )

    if _mode() == "strict":
        raise PathPolicyError(
            "Strict mode requires descriptor-relative or native Windows runtime output."
        )

    # Best-effort fallback for platforms without either native backend.
    try:
        resolved_root = root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PathPolicyError(f"Cannot resolve runtime directory {root}: {exc}") from exc
    if not resolved_root.is_dir():
        raise PathPolicyError(f"Runtime output root is not a directory: {resolved_root}")
    destination = resolved_root / name
    fd, temporary_path = tempfile.mkstemp(
        prefix=f".{name}.", suffix=".tmp", dir=str(resolved_root)
    )
    temporary = pathlib.Path(temporary_path)
    try:
        with os.fdopen(fd, "w+b") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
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

    POSIX and native Windows paths use a retained parent-directory handle and
    exclusive creation. Other platforms use the documented best-effort fallback.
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

    if os.name == "nt":
        if native_windows_handle_io_available():
            parent_handle = _windows_open_directory_handle(
                resolved.parent, create=create_parents, writable=True
            )
            output_handle = None
            stream = None
            try:
                output_handle = _windows_open_relative_component(
                    parent_handle,
                    resolved.name,
                    directory=False,
                    create=True,
                    writable=True,
                    deletable=True,
                )
                stream = _windows_handle_to_stream(output_handle, "w+b")
                output_handle = None  # ownership transferred to the stream
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
            except Exception:
                if stream is not None:
                    try:
                        _windows_mark_handle_for_delete(_windows_stream_handle(stream))
                    except OSError:
                        pass
                elif output_handle is not None:
                    try:
                        _windows_mark_handle_for_delete(output_handle)
                    except OSError:
                        pass
                raise
            finally:
                if stream is not None:
                    stream.close()
                if output_handle is not None:
                    _windows_close_handle(output_handle)
                _windows_close_handle(parent_handle)
            return
        if _mode() == "strict":
            raise PathPolicyError(
                "Strict workspace mode on Windows requires native handle-relative no-follow I/O."
            )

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
    """Describe path authorization and native filesystem I/O capabilities."""
    if descriptor_relative_io_available():
        io_backend = "posix_descriptor_relative"
    elif os.name == "nt" and native_windows_handle_io_available():
        io_backend = "windows_handle_relative"
    else:
        io_backend = "best_effort_path_identity"

    try:
        mode = _mode()
    except PathPolicyError as exc:
        return {
            "mode": "invalid",
            "enforced": False,
            "filesystem_io_backend": io_backend,
            "handle_relative_io_available": io_backend != "best_effort_path_identity",
            "configuration_error": str(exc),
        }
    roots = _roots()
    result: dict[str, object] = {
        "mode": mode,
        "enforced": mode == "strict",
        "configured_roots": list(roots),
        "roots_valid": None,
        "filesystem_io_backend": io_backend,
        "handle_relative_io_available": io_backend != "best_effort_path_identity",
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
