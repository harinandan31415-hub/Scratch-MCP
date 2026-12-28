"""OS-level process sandboxing for untrusted npm lifecycle hooks.

Linux uses bubblewrap with a minimal read-only toolchain view. Windows uses a
networkless AppContainer with explicit file grants and coordinated ACL cleanup.
Neither backend is a VM or a complete host-kernel security boundary.
"""
from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import stat
import sys
import threading


_WINDOWS_APPCONTAINER_ACL_LOCAL_LOCK = threading.RLock()


class ProcessSandboxError(RuntimeError):
    """The requested process sandbox cannot be constructed safely."""


def _is_relative_to(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _require_visible_executable(value: str, name: str) -> pathlib.Path:
    candidate = pathlib.Path(value)
    if not candidate.is_absolute():
        raise ProcessSandboxError(f"The {name} executable path must be absolute.")
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ProcessSandboxError(f"Cannot resolve the {name} executable path.") from exc

    visible_roots = []
    for root_name in ("/usr", "/bin", "/sbin", "/lib", "/lib64"):
        root = pathlib.Path(root_name)
        if root.exists():
            try:
                visible_roots.append(root.resolve(strict=True))
            except (OSError, RuntimeError):
                continue
    if not any(_is_relative_to(resolved, root) for root in visible_roots):
        raise ProcessSandboxError(
            f"The {name} executable resolves outside the sandbox's read-only "
            "system paths (/usr, /bin, /sbin, /lib, /lib64). Install the Node "
            "runtime in a system path before requesting bubblewrap isolation."
        )
    return resolved


def _append_system_directory_mount(args: list[str], path_text: str) -> None:
    """Expose one FHS system directory read-only, preserving usr-merge links."""
    path = pathlib.Path(path_text)
    if not path.exists():
        return
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProcessSandboxError(f"Cannot resolve the system path {path_text}.") from exc
    usr_root = pathlib.Path("/usr").resolve(strict=True)
    if _is_relative_to(resolved, usr_root):
        target = resolved.relative_to(pathlib.Path("/")).as_posix()
        args.extend(["--symlink", target, path_text])
    else:
        if not resolved.is_dir():
            raise ProcessSandboxError(f"The system path {path_text} is not a directory.")
        args.extend(["--dir", path_text, "--ro-bind", str(resolved), path_text])


def build_linux_bubblewrap_command(
    *,
    bubblewrap_executable: str,
    npm_executable: str,
    node_executable: str,
    staging_descriptor: int,
    platform: str | None = None,
) -> tuple[list[str], tuple[int, ...]]:
    """Build a fail-closed, network-isolated npm rebuild command.

    The open staging-directory descriptor is passed to bubblewrap and mounted
    at /work. This avoids reopening the staging directory by its original path.
    The sandbox has a fresh root, read-only system/toolchain mounts, fresh
    temporary/home/runtime mounts, a new user/PID/IPC/network/UTS namespace,
    and a cleared child environment. Only /work is backed by host-writable
    storage.

    This is Linux-only. It does not create a distinct host account, apply a
    seccomp syscall filter, or isolate the shared kernel. It is not a VM.
    """
    selected_platform = sys.platform if platform is None else platform
    if selected_platform != "linux":
        raise ProcessSandboxError(
            "The bubblewrap lifecycle-script sandbox is supported only on Linux; "
            "Windows AppContainer isolation has not been implemented."
        )
    if not isinstance(bubblewrap_executable, str) or not pathlib.Path(
        bubblewrap_executable
    ).is_absolute():
        raise ProcessSandboxError("The bubblewrap executable path must be absolute.")
    if not isinstance(staging_descriptor, int) or staging_descriptor < 0:
        raise ProcessSandboxError("A live staging-directory descriptor is required.")
    try:
        metadata = os.fstat(staging_descriptor)
    except OSError as exc:
        raise ProcessSandboxError("The staging-directory descriptor is not open.") from exc
    if not stat.S_ISDIR(metadata.st_mode):
        raise ProcessSandboxError("The staging descriptor must refer to a directory.")
    if not pathlib.Path("/proc/self/fd").is_dir():
        raise ProcessSandboxError(
            "Linux bubblewrap mode requires a usable /proc/self/fd interface."
        )

    npm_path = _require_visible_executable(npm_executable, "npm")
    _require_visible_executable(node_executable, "Node.js")
    if not pathlib.Path("/usr").is_dir():
        raise ProcessSandboxError("The host /usr directory is required by bubblewrap mode.")

    args = [
        bubblewrap_executable,
        "--die-with-parent",
        "--new-session",
        # Do not use --unshare-all here: bubblewrap currently treats its
        # user namespace as best-effort. A real user namespace is required,
        # and the sandbox must not be able to create nested user namespaces.
        "--unshare-user",
        "--unshare-ipc",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-uts",
        "--unshare-cgroup-try",
        "--disable-userns",
        "--ro-bind", "/usr", "/usr",
    ]
    for system_path in ("/bin", "/sbin", "/lib", "/lib64"):
        _append_system_directory_mount(args, system_path)

    # Expose only non-secret configuration needed by common libc/toolchain
    # operations. In particular, the host home directory and /etc wholesale
    # are not mounted into the sandbox.
    args.extend(["--dir", "/etc"])
    for source in ("/etc/passwd", "/etc/group", "/etc/nsswitch.conf",
                   "/etc/os-release", "/etc/ld.so.cache"):
        if pathlib.Path(source).is_file():
            args.extend(["--ro-bind", source, source])
    for source, target in (
        ("/etc/alternatives", "/etc/alternatives"),
        ("/etc/ssl/certs", "/etc/ssl/certs"),
    ):
        if pathlib.Path(source).is_dir():
            parent = pathlib.PurePosixPath(target).parent
            if str(parent) not in {"/", "/etc"}:
                args.extend(["--dir", str(parent)])
            args.extend(["--ro-bind", source, target])

    args.extend(["--dev", "/dev", "--proc", "/proc"])
    for directory in ("/tmp", "/run", "/home", "/root", "/var",
                      "/mnt", "/media", "/opt", "/srv", "/sys"):
        args.extend(["--dir", directory, "--tmpfs", directory])
    args.extend([
        "--dir", "/work",
        "--bind", f"/proc/self/fd/{staging_descriptor}", "/work",
        "--chdir", "/work",
        "--clearenv",
        "--setenv", "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "--setenv", "HOME", "/tmp",
        "--setenv", "TMPDIR", "/tmp",
        "--setenv", "npm_config_cache", "/tmp/npm-cache",
        "--setenv", "npm_config_offline", "true",
        # Playwright browser binaries are managed separately; do not let its
        # install hook attempt a network download inside this offline sandbox.
        "--setenv", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD", "1",
        "--cap-drop", "ALL",
        "--",
        str(npm_path),
        "rebuild",
        "--offline",
        "--no-audit",
        "--no-fund",
    ])
    return args, (staging_descriptor,)


def _windows_appcontainer_error(ctypes, operation: str, error_code: int | None = None) -> ProcessSandboxError:
    code = ctypes.get_last_error() if error_code is None else int(error_code)
    try:
        detail = str(ctypes.WinError(code))
    except Exception:
        detail = "unknown Windows error"
    return ProcessSandboxError(f"{operation} failed with Windows error {code}: {detail}")


def _windows_appcontainer_hresult_error(operation: str, hresult: int) -> ProcessSandboxError:
    return ProcessSandboxError(
        f"{operation} failed with HRESULT 0x{int(hresult) & 0xFFFFFFFF:08X}."
    )


class _WindowsAppContainerPathGrant:
    """Temporarily grant an AppContainer SID access to one verified filesystem object.

    Security descriptors are read and changed through a retained handle. The
    handle denies delete sharing, preventing the target from being renamed or
    replaced while its temporary ACE and integrity label are live. Inheritance
    is opt-in because Windows propagates inherited ACEs to existing descendants.
    """

    def __init__(
        self,
        target: pathlib.Path,
        appcontainer_sid,
        permissions: int,
        *,
        is_directory: bool = True,
        low_integrity: bool = False,
        inherit: bool = False,
    ) -> None:
        import ctypes
        from ctypes import wintypes

        if os.name != "nt":
            raise ProcessSandboxError("Windows AppContainer ACL grants require Windows.")

        self._ctypes = ctypes
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._handle = None
        self._security_descriptor = ctypes.c_void_p()
        self._new_acl = ctypes.c_void_p()
        self._low_security_descriptor = ctypes.c_void_p()
        self._dacl_modified = False
        self._label_modified = False
        self._closed = False

        class FileAttributeTagInfo(ctypes.Structure):
            _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

        class Trustee(ctypes.Structure):
            _fields_ = [
                ("pMultipleTrustee", ctypes.c_void_p),
                ("MultipleTrusteeOperation", ctypes.c_int),
                ("TrusteeForm", ctypes.c_int),
                ("TrusteeType", ctypes.c_int),
                ("ptstrName", ctypes.c_void_p),
            ]

        class ExplicitAccess(ctypes.Structure):
            _fields_ = [
                ("grfAccessPermissions", wintypes.DWORD),
                ("grfAccessMode", ctypes.c_int),
                ("grfInheritance", wintypes.DWORD),
                ("Trustee", Trustee),
            ]

        self._FileAttributeTagInfo = FileAttributeTagInfo
        self._Trustee = Trustee
        self._ExplicitAccess = ExplicitAccess
        self._original_dacl = ctypes.c_void_p()
        self._original_sacl = ctypes.c_void_p()
        self._sacl_present = False

        try:
            try:
                canonical = pathlib.Path(target).resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise ProcessSandboxError(
                    f"Cannot resolve AppContainer access target {target!s}."
                ) from exc
            if not canonical.is_absolute():
                raise ProcessSandboxError(f"AppContainer access target is not absolute: {canonical}")
            if is_directory != canonical.is_dir():
                raise ProcessSandboxError(
                    f"AppContainer access target has the wrong object type: {canonical}"
                )
            if low_integrity and not is_directory:
                raise ProcessSandboxError("Low-integrity labels can only be set on directories.")
            if inherit and not is_directory:
                raise ProcessSandboxError("ACL inheritance can only be enabled on directories.")

            desired_access = 0x00020000 | 0x00040000 | 0x00000080 | 0x00100000
            if low_integrity:
                # LABEL_SECURITY_INFORMATION requires WRITE_OWNER on the handle.
                desired_access |= 0x00080000
            share_mode = 0x00000001 | 0x00000002  # FILE_SHARE_READ | FILE_SHARE_WRITE
            flags = 0x00200000  # OPEN_REPARSE_POINT
            if is_directory:
                flags |= 0x02000000  # BACKUP_SEMANTICS
            self._kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            ]
            self._kernel32.CreateFileW.restype = wintypes.HANDLE
            handle = self._kernel32.CreateFileW(
                str(canonical), desired_access, share_mode, None, 3, flags, None
            )
            invalid = ctypes.c_void_p(-1).value
            if handle in (None, invalid):
                raise _windows_appcontainer_error(
                    ctypes, f"Open AppContainer ACL target {canonical}"
                )
            self._handle = handle

            self._kernel32.GetFileInformationByHandleEx.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ]
            self._kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
            info = FileAttributeTagInfo()
            if not self._kernel32.GetFileInformationByHandleEx(
                handle, 9, ctypes.byref(info), ctypes.sizeof(info)
            ):
                raise _windows_appcontainer_error(ctypes, "Verify AppContainer ACL target")
            is_reparse_point = bool(info.FileAttributes & 0x400)
            is_target_directory = bool(info.FileAttributes & 0x10)
            if is_reparse_point or is_target_directory != is_directory:
                raise ProcessSandboxError(
                    f"Refusing a reparse-point or wrong-type AppContainer ACL target: {canonical}"
                )

            self._advapi32.GetSecurityInfo.argtypes = [
                wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            self._advapi32.GetSecurityInfo.restype = wintypes.DWORD
            security_information = 0x00000004  # DACL_SECURITY_INFORMATION
            if low_integrity:
                security_information |= 0x00000010  # LABEL_SECURITY_INFORMATION
            owner = ctypes.c_void_p()
            group = ctypes.c_void_p()
            dacl = ctypes.c_void_p()
            sacl = ctypes.c_void_p()
            error = self._advapi32.GetSecurityInfo(
                handle, 1, security_information,
                ctypes.byref(owner), ctypes.byref(group),
                ctypes.byref(dacl), ctypes.byref(sacl),
                ctypes.byref(self._security_descriptor),
            )
            if error != 0:
                raise _windows_appcontainer_error(
                    ctypes, "Read AppContainer ACL target security descriptor", error
                )

            self._advapi32.GetSecurityDescriptorDacl.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
            ]
            self._advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
            dacl_present = wintypes.BOOL()
            dacl_defaulted = wintypes.BOOL()
            if not self._advapi32.GetSecurityDescriptorDacl(
                self._security_descriptor, ctypes.byref(dacl_present),
                ctypes.byref(self._original_dacl), ctypes.byref(dacl_defaulted),
            ):
                raise _windows_appcontainer_error(ctypes, "Read original AppContainer DACL")
            if not dacl_present.value or not self._original_dacl.value:
                raise ProcessSandboxError(
                    f"Refusing an absent or null DACL on AppContainer directory {canonical}"
                )

            self._advapi32.SetEntriesInAclW.argtypes = [
                wintypes.ULONG, ctypes.POINTER(ExplicitAccess), ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            self._advapi32.SetEntriesInAclW.restype = wintypes.DWORD
            trustee = Trustee(
                None,
                0,  # NO_MULTIPLE_TRUSTEE
                0,  # TRUSTEE_IS_SID
                0,  # TRUSTEE_IS_UNKNOWN
                ctypes.cast(appcontainer_sid, ctypes.c_void_p),
            )
            inheritance_flags = (
                0x00000001 | 0x00000002 if inherit else 0
            )  # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
            entry = ExplicitAccess(
                int(permissions),
                1,  # GRANT_ACCESS
                inheritance_flags,
                trustee,
            )
            error = self._advapi32.SetEntriesInAclW(
                1, ctypes.byref(entry), self._original_dacl,
                ctypes.byref(self._new_acl),
            )
            if error != 0:
                raise _windows_appcontainer_error(ctypes, "Build AppContainer DACL", error)

            self._advapi32.SetSecurityInfo.argtypes = [
                wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ]
            self._advapi32.SetSecurityInfo.restype = wintypes.DWORD
            error = self._advapi32.SetSecurityInfo(
                handle, 1, 0x00000004, None, None, self._new_acl, None
            )
            if error != 0:
                raise _windows_appcontainer_error(ctypes, "Grant AppContainer directory access", error)
            self._dacl_modified = True

            if low_integrity:
                self._advapi32.GetSecurityDescriptorSacl.argtypes = [
                    ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
                ]
                self._advapi32.GetSecurityDescriptorSacl.restype = wintypes.BOOL
                sacl_present = wintypes.BOOL()
                sacl_defaulted = wintypes.BOOL()
                if not self._advapi32.GetSecurityDescriptorSacl(
                    self._security_descriptor, ctypes.byref(sacl_present),
                    ctypes.byref(self._original_sacl), ctypes.byref(sacl_defaulted),
                ):
                    raise _windows_appcontainer_error(ctypes, "Read original integrity label")
                self._sacl_present = bool(sacl_present.value)

                self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
                    wintypes.LPCWSTR, wintypes.DWORD,
                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
                ]
                self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
                if not self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                    "S:(ML;OICI;NW;;;LW)", 1,
                    ctypes.byref(self._low_security_descriptor), None,
                ):
                    raise _windows_appcontainer_error(ctypes, "Build low-integrity label")
                low_sacl_present = wintypes.BOOL()
                low_sacl_defaulted = wintypes.BOOL()
                low_sacl = ctypes.c_void_p()
                if not self._advapi32.GetSecurityDescriptorSacl(
                    self._low_security_descriptor, ctypes.byref(low_sacl_present),
                    ctypes.byref(low_sacl), ctypes.byref(low_sacl_defaulted),
                ) or not low_sacl_present.value or not low_sacl.value:
                    raise ProcessSandboxError("Could not construct the AppContainer low-integrity label.")
                error = self._advapi32.SetSecurityInfo(
                    handle, 1, 0x00000010, None, None, None, low_sacl
                )
                if error != 0:
                    raise _windows_appcontainer_error(ctypes, "Set AppContainer low-integrity label", error)
                self._label_modified = True
        except BaseException:
            try:
                self.restore()
            finally:
                self.close()
            raise

    def restore(self) -> None:
        if self._closed or self._handle is None:
            return
        flags = 0
        if self._dacl_modified:
            flags |= 0x00000004  # DACL_SECURITY_INFORMATION
        if self._label_modified:
            flags |= 0x00000010  # LABEL_SECURITY_INFORMATION
        if not flags:
            return
        error = self._advapi32.SetSecurityInfo(
            self._handle, 1, flags, None, None,
            self._original_dacl if self._dacl_modified else None,
            self._original_sacl if self._label_modified and self._sacl_present else None,
        )
        if error != 0:
            raise _windows_appcontainer_error(
                self._ctypes, "Restore AppContainer directory security", error
            )
        self._dacl_modified = False
        self._label_modified = False

    def close(self) -> None:
        if self._closed:
            return
        ctypes = self._ctypes
        try:
            if self._new_acl:
                self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]
                self._kernel32.LocalFree.restype = ctypes.c_void_p
                self._kernel32.LocalFree(self._new_acl)
                self._new_acl = ctypes.c_void_p()
            if self._low_security_descriptor:
                self._kernel32.LocalFree(self._low_security_descriptor)
                self._low_security_descriptor = ctypes.c_void_p()
            if self._security_descriptor:
                self._kernel32.LocalFree(self._security_descriptor)
                self._security_descriptor = ctypes.c_void_p()
        finally:
            if self._handle is not None:
                self._kernel32.CloseHandle(self._handle)
                self._handle = None
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.restore()
        finally:
            self.close()
        return False


@contextlib.contextmanager
def _windows_appcontainer_acl_lock():
    """Serialize temporary ACL mutations across threads and server processes.

    Path grants snapshot and later restore complete security descriptors.
    Overlapping runs touching shared npm/toolchain directories can therefore
    revoke another run's SID or leave an obsolete SID behind. The local lock
    covers threads; the named mutex coordinates separate server processes.
    """
    with _WINDOWS_APPCONTAINER_ACL_LOCAL_LOCK:
        if os.name != "nt":
            yield
            return

        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR,
        ]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        mutex = kernel32.CreateMutexW(
            None, False, r"Global\ScratchMCP.AppContainerAclGrant.v1"
        )
        if mutex in (None, 0):
            raise _windows_appcontainer_error(
                ctypes, "Create the AppContainer ACL coordination mutex"
            )

        wait_result = kernel32.WaitForSingleObject(mutex, 0xFFFFFFFF)
        if wait_result == 0x00000080:  # WAIT_ABANDONED: this thread owns the mutex.
            released = kernel32.ReleaseMutex(mutex)
            kernel32.CloseHandle(mutex)
            if not released:
                raise _windows_appcontainer_error(
                    ctypes, "Release an abandoned AppContainer ACL mutex"
                )
            raise ProcessSandboxError(
                "The Windows AppContainer ACL mutex was abandoned. A previous "
                "server may have stopped while temporary grants were active; "
                "refusing to continue because stale directory permissions may remain."
            )
        if wait_result != 0:  # WAIT_OBJECT_0
            error = _windows_appcontainer_error(
                ctypes, "Wait for the AppContainer ACL coordination mutex"
            )
            kernel32.CloseHandle(mutex)
            raise error

        try:
            yield
        finally:
            release_error = None
            if not kernel32.ReleaseMutex(mutex):
                release_error = _windows_appcontainer_error(
                    ctypes, "Release the AppContainer ACL coordination mutex"
                )
            kernel32.CloseHandle(mutex)
            if release_error is not None and sys.exc_info()[0] is None:
                raise release_error


@contextlib.contextmanager
def _windows_appcontainer_path_grants(appcontainer_sid, grants):
    """Keep ACL grants serialized for the complete sandbox process lifetime."""
    with _windows_appcontainer_acl_lock():
        with contextlib.ExitStack() as stack:
            for path, permissions, low_integrity, inherit, is_directory in grants:
                stack.enter_context(
                    _WindowsAppContainerPathGrant(
                        path,
                        appcontainer_sid,
                        permissions,
                        is_directory=is_directory,
                        low_integrity=low_integrity,
                        inherit=inherit,
                    )
                )
            yield


def _windows_create_appcontainer_profile(profile_name: str):
    import ctypes
    from ctypes import wintypes

    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    sid = ctypes.c_void_p()
    hresult = userenv.CreateAppContainerProfile(
        profile_name, profile_name,
        "Temporary networkless Scratch MCP npm lifecycle sandbox",
        None, 0, ctypes.byref(sid),
    )
    if hresult != 0 or not sid.value:
        raise _windows_appcontainer_hresult_error(
            "CreateAppContainerProfile", hresult
        )

    try:
        advapi32.ConvertSidToStringSidW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR),
        ]
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        sid_text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
            raise _windows_appcontainer_error(ctypes, "Convert AppContainer SID to text")

        try:
            userenv.GetAppContainerFolderPath.argtypes = [
                wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPWSTR),
            ]
            userenv.GetAppContainerFolderPath.restype = ctypes.c_long
            folder = wintypes.LPWSTR()
            hresult = userenv.GetAppContainerFolderPath(sid_text, ctypes.byref(folder))
            if hresult != 0 or not folder.value:
                raise _windows_appcontainer_hresult_error(
                    "GetAppContainerFolderPath", hresult
                )
            try:
                folder_path = pathlib.Path(folder.value)
            finally:
                ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
                ole32.CoTaskMemFree.restype = None
                ole32.CoTaskMemFree(ctypes.cast(folder, ctypes.c_void_p))
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(ctypes.cast(sid_text, ctypes.c_void_p))

        return sid, folder_path, advapi32, userenv, kernel32
    except BaseException:
        advapi32.FreeSid.argtypes = [ctypes.c_void_p]
        advapi32.FreeSid.restype = ctypes.c_void_p
        advapi32.FreeSid(sid)
        userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        userenv.DeleteAppContainerProfile.restype = ctypes.c_long
        userenv.DeleteAppContainerProfile(profile_name)
        raise


def _windows_delete_appcontainer_profile(profile_name: str, sid, advapi32, userenv) -> None:
    import ctypes
    from ctypes import wintypes

    userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    userenv.DeleteAppContainerProfile.restype = ctypes.c_long
    hresult = userenv.DeleteAppContainerProfile(profile_name)
    advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    advapi32.FreeSid.restype = ctypes.c_void_p
    advapi32.FreeSid(sid)
    if hresult != 0:
        raise _windows_appcontainer_hresult_error(
            "DeleteAppContainerProfile", hresult
        )


def _copy_appcontainer_read_only_directory(
    source: pathlib.Path,
    destination: pathlib.Path,
) -> None:
    """Copy a runtime tree using one checked traversal and bounded parallel I/O.

    Child directories are created under the already ACL-protected destination,
    so new descendants inherit its read-only AppContainer ACE. Every source
    entry is checked without following links; regular files are copied by a
    small bounded worker pool and rechecked after creation.
    """
    from concurrent.futures import ThreadPoolExecutor

    files_to_copy: list[tuple[pathlib.Path, pathlib.Path]] = []
    pending_directories = [(source, destination)]

    def copy_regular_file(source_file: pathlib.Path, destination_file: pathlib.Path) -> None:
        try:
            shutil.copyfile(
                source_file,
                destination_file,
                follow_symlinks=False,
            )
            copied_info = destination_file.lstat()
        except OSError as exc:
            raise ProcessSandboxError(
                f"Cannot copy an AppContainer runtime file: {source_file}"
            ) from exc
        if (
            not stat.S_ISREG(copied_info.st_mode)
            or stat.S_ISLNK(copied_info.st_mode)
            or getattr(copied_info, "st_file_attributes", 0) & 0x400
        ):
            try:
                destination_file.unlink()
            except OSError:
                pass
            raise ProcessSandboxError(
                f"Refusing a link, reparse point, or special copied runtime entry: {destination_file}"
            )

    while pending_directories:
        source_directory, destination_directory = pending_directories.pop()
        try:
            with os.scandir(source_directory) as entries:
                for entry in entries:
                    source_entry = pathlib.Path(entry.path)
                    destination_entry = destination_directory / entry.name
                    try:
                        metadata = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        raise ProcessSandboxError(
                            f"Cannot inspect an AppContainer copy source entry: {source_entry}"
                        ) from exc
                    if (
                        stat.S_ISLNK(metadata.st_mode)
                        or getattr(metadata, "st_file_attributes", 0) & 0x400
                    ):
                        raise ProcessSandboxError(
                            f"Refusing a link or reparse point in the AppContainer copy source: {source_entry}"
                        )
                    if stat.S_ISDIR(metadata.st_mode):
                        try:
                            destination_entry.mkdir(exist_ok=False)
                            destination_info = destination_entry.lstat()
                        except OSError as exc:
                            raise ProcessSandboxError(
                                f"Cannot create an AppContainer runtime directory: {destination_entry}"
                            ) from exc
                        if (
                            not stat.S_ISDIR(destination_info.st_mode)
                            or stat.S_ISLNK(destination_info.st_mode)
                            or getattr(destination_info, "st_file_attributes", 0) & 0x400
                        ):
                            raise ProcessSandboxError(
                                f"Refusing an unsafe AppContainer runtime directory: {destination_entry}"
                            )
                        pending_directories.append(
                            (source_entry, destination_entry)
                        )
                    elif stat.S_ISREG(metadata.st_mode):
                        files_to_copy.append((source_entry, destination_entry))
                    else:
                        raise ProcessSandboxError(
                            f"Refusing a special file in the AppContainer copy source: {source_entry}"
                        )
        except OSError as exc:
            raise ProcessSandboxError(
                f"Cannot enumerate an AppContainer copy source directory: {source_directory}"
            ) from exc

    # A bounded pool improves throughput for npm's many small package files
    # without spawning one task/process per entry or overwhelming the host.
    if files_to_copy:
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="scratch-mcp-runtime-copy") as pool:
            futures = [
                pool.submit(copy_regular_file, source_file, destination_file)
                for source_file, destination_file in files_to_copy
            ]
            for future in futures:
                future.result()




def run_windows_appcontainer_process(
    *,
    executable: str,
    arguments: list[str] | tuple[str, ...],
    working_directory: str,
    readable_directories: list[str] | tuple[str, ...],
    writable_directories: list[str] | tuple[str, ...],
    readable_files: list[str] | tuple[str, ...] = (),
    recursive_readable_directories: list[str] | tuple[str, ...] = (),
    read_only_directory_copies: list[tuple[str, str]] | tuple[tuple[str, str], ...] = (),
    timeout: float = 900,
) -> "subprocess.CompletedProcess[str]":
    """Run a trusted host-selected command in a temporary networkless AppContainer.

    The AppContainer receives no capabilities. Direct read-only roots and files
    receive non-inheritable grants; recursive read grants and writable trees are
    opt-in because Windows propagates inherited ACEs to existing descendants.
    Read-only directory copies are populated only after their inheritable ACE is
    applied to an empty destination, so new files inherit it without retroactive
    ACL propagation across an existing host installation. Writable trees receive
    a temporary package-SID DACL ACE and low-integrity label. Original security
    descriptors are restored before profile deletion.
    A Job Object bounds the process tree and
    kills descendants when the command exits or times out.

    This is an AppContainer boundary, not a VM or a separate user account.
    """
    import contextlib
    import shutil
    import subprocess
    import threading
    import uuid
    from ctypes import wintypes

    if os.name != "nt" or sys.platform != "win32":
        raise ProcessSandboxError("The AppContainer process sandbox is supported only on Windows.")
    if not isinstance(executable, str) or not executable or "\x00" in executable:
        raise ProcessSandboxError("The AppContainer executable must be a non-empty path.")
    if not isinstance(arguments, (list, tuple)) or any(
        not isinstance(value, str) or "\x00" in value for value in arguments
    ):
        raise ProcessSandboxError("AppContainer arguments must be a sequence of text values.")
    if not isinstance(timeout, (int, float)) or timeout <= 0 or timeout > 3600:
        raise ProcessSandboxError("AppContainer timeout must be between 0 and 3600 seconds.")

    try:
        executable_path = pathlib.Path(executable).resolve(strict=True)
        working_path = pathlib.Path(working_directory).resolve(strict=True)
        read_paths = [pathlib.Path(item).resolve(strict=True) for item in readable_directories]
        write_paths = [pathlib.Path(item).resolve(strict=True) for item in writable_directories]
        file_paths = [pathlib.Path(item).resolve(strict=True) for item in readable_files]
        recursive_read_paths = [
            pathlib.Path(item).resolve(strict=True) for item in recursive_readable_directories
        ]
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ProcessSandboxError("An AppContainer executable or access path is unavailable.") from exc

    if not isinstance(read_only_directory_copies, (list, tuple)):
        raise ProcessSandboxError("AppContainer read-only directory copies must be a sequence.")
    read_only_copy_specs: list[tuple[pathlib.Path, pathlib.Path]] = []
    seen_copy_destinations: set[str] = set()
    for item in read_only_directory_copies:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or any(not isinstance(value, str) or not value or "\x00" in value for value in item)
        ):
            raise ProcessSandboxError(
                "Each AppContainer read-only directory copy must contain source and destination paths."
            )
        source_input = pathlib.Path(item[0])
        destination_input = pathlib.Path(item[1])
        try:
            source_info = source_input.lstat()
            source = source_input.resolve(strict=True)
            destination_parent = destination_input.parent.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ProcessSandboxError("An AppContainer read-only copy path is unavailable.") from exc
        if (
            stat.S_ISLNK(source_info.st_mode)
            or getattr(source_info, "st_file_attributes", 0) & 0x400
            or not source.is_dir()
        ):
            raise ProcessSandboxError(
                f"Refusing a non-directory or reparse-point AppContainer copy source: {source_input}"
            )
        if destination_input.name in ("", ".", ".."):
            raise ProcessSandboxError("An AppContainer copy destination must be a child directory.")
        destination = destination_parent / destination_input.name
        try:
            destination.lstat()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise ProcessSandboxError("Cannot inspect an AppContainer copy destination.") from exc
        else:
            raise ProcessSandboxError(
                f"AppContainer copy destination already exists: {destination}"
            )
        if not any(
            destination_parent == root or _is_relative_to(destination_parent, root)
            for root in read_paths
        ):
            raise ProcessSandboxError(
                "An AppContainer read-only copy destination must be beneath a read-granted directory."
            )
        if any(
            _is_relative_to(destination, root) or _is_relative_to(root, destination)
            for root in write_paths
        ):
            raise ProcessSandboxError(
                "An AppContainer read-only copy destination cannot overlap a writable directory."
            )
        if _is_relative_to(source, destination) or _is_relative_to(destination, source):
            raise ProcessSandboxError("An AppContainer read-only copy cannot overlap its source.")
        destination_key = str(destination).casefold()
        if destination_key in seen_copy_destinations:
            raise ProcessSandboxError("AppContainer read-only copy destinations must be unique.")
        seen_copy_destinations.add(destination_key)

        # Validate entries as they are copied below. This keeps the trusted
        # runtime tree to one traversal instead of a full pre-scan followed by
        # a second traversal to copy it.
        read_only_copy_specs.append((source, destination))

    if not executable_path.is_file():
        raise ProcessSandboxError("The AppContainer executable is not a regular file.")
    for path in [working_path, *read_paths, *write_paths, *recursive_read_paths]:
        if not path.is_dir():
            raise ProcessSandboxError(f"AppContainer access target is not a directory: {path}")
    for path in file_paths:
        if not path.is_file():
            raise ProcessSandboxError(f"AppContainer readable file is not a regular file: {path}")
    directory_roots = [*read_paths, *recursive_read_paths]
    if not any(working_path == root or working_path.is_relative_to(root) for root in directory_roots):
        raise ProcessSandboxError("The AppContainer working directory is not covered by a read grant.")
    executable_is_readable = (
        executable_path in file_paths
        or any(executable_path == root or executable_path.is_relative_to(root) for root in recursive_read_paths)
    )
    if not executable_is_readable:
        raise ProcessSandboxError("The AppContainer executable is not covered by a file or recursive read grant.")
    if not any(executable_path.parent == root or executable_path.parent.is_relative_to(root) for root in directory_roots):
        raise ProcessSandboxError("The AppContainer executable parent is not covered by a directory read grant.")
    for path in write_paths:
        if not any(path == root or path.is_relative_to(root) for root in directory_roots):
            raise ProcessSandboxError("Every AppContainer write directory must be beneath a read-granted directory.")

    system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
    if not system_root:
        raise ProcessSandboxError("SystemRoot is unavailable; AppContainer launch cannot build a safe environment.")
    system_root_path = pathlib.Path(system_root).resolve(strict=True)
    system32 = system_root_path / "System32"
    if not (system32 / "cmd.exe").is_file():
        raise ProcessSandboxError("The Windows command interpreter is unavailable to AppContainer lifecycle hooks.")
    # System32 is already readable by AppContainer through Windows' built-in
    # system ACLs. Do not rewrite protected OS-directory security descriptors.

    # A fresh moniker prevents another concurrent or previous invocation from
    # sharing this profile's package SID, private data, or temporary directory.
    profile_name = "ScratchMCP-NPM-" + uuid.uuid4().hex
    sid = None
    advapi32 = userenv = kernel32 = None
    primary_error = None
    completed = None
    try:
        sid, profile_folder, advapi32, userenv, kernel32 = _windows_create_appcontainer_profile(profile_name)
        if not profile_folder.is_absolute() or not profile_folder.is_dir():
            raise ProcessSandboxError("The newly created AppContainer profile folder is unavailable.")
        temp_dir = profile_folder / "Temp"
        roaming_dir = profile_folder / "Roaming"
        cache_dir = temp_dir / "npm-cache"
        temp_dir.mkdir(parents=True, exist_ok=True)
        roaming_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        for profile_file in (profile_folder / "npmrc", profile_folder / "npm-global.npmrc"):
            profile_file.write_text("", encoding="utf-8")

        # Create empty copy roots now. Their recursive read-only ACE is applied
        # before contents are copied, so every new descendant inherits it
        # directly and Windows does not need to rewrite existing npm ACLs.
        for _source, destination in read_only_copy_specs:
            try:
                destination.mkdir(parents=False, exist_ok=False)
                destination_info = destination.lstat()
            except OSError as exc:
                raise ProcessSandboxError(
                    f"Cannot create a private AppContainer copy destination: {destination}"
                ) from exc
            if (
                not stat.S_ISDIR(destination_info.st_mode)
                or stat.S_ISLNK(destination_info.st_mode)
                or getattr(destination_info, "st_file_attributes", 0) & 0x400
            ):
                raise ProcessSandboxError(
                    f"Refusing an unsafe AppContainer copy destination: {destination}"
                )
            recursive_read_paths.append(destination)

        environment = {
            "SystemRoot": str(system_root_path),
            "WINDIR": str(system_root_path),
            "PATH": str(executable_path.parent) + ";" + str(system32),
            "COMSPEC": str(system32 / "cmd.exe"),
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "LOCALAPPDATA": str(profile_folder),
            "APPDATA": str(roaming_dir),
            "USERPROFILE": str(profile_folder),
            "HOME": str(profile_folder),
            "TEMP": str(temp_dir),
            "TMP": str(temp_dir),
            "npm_config_cache": str(cache_dir),
            "npm_config_userconfig": str(profile_folder / "npmrc"),
            "npm_config_globalconfig": str(profile_folder / "npm-global.npmrc"),
            "npm_config_offline": "true",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "npm_config_update_notifier": "false",
            "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
            "CI": "true",
        }
        # The host environment is never inherited; it may contain registry
        # tokens, cloud credentials, or other values irrelevant to npm.

        # Avoid inheritable ACLs on large read-only installations: Windows
        # propagates them through all existing descendants when SetSecurityInfo
        # updates a parent DACL. Read roots and runtime files are granted
        # directly; inherited ACEs are used only for the explicit writable
        # package tree or deliberately requested recursive read roots.
        grants: dict[str, tuple[pathlib.Path, int, bool, bool, bool]] = {}
        read_execute = 0x00120089 | 0x001200A0  # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE
        for path in read_paths:
            key = str(path).casefold()
            current = grants.get(key)
            grants[key] = (
                path, read_execute | (current[1] if current else 0),
                bool(current and current[2]), False, True,
            )
        for path in recursive_read_paths:
            key = str(path).casefold()
            current = grants.get(key)
            grants[key] = (
                path, read_execute | (current[1] if current else 0),
                bool(current and current[2]), True, True,
            )
        for path in file_paths:
            key = str(path).casefold()
            current = grants.get(key)
            if current and not current[4]:
                raise ProcessSandboxError(f"Conflicting AppContainer file/directory grant: {path}")
            grants[key] = (
                path, read_execute | (current[1] if current else 0),
                bool(current and current[2]), False, False,
            )
        # Keep read permissions on each writable tree, then add only the file
        # and subdirectory operations npm rebuild needs. Do not grant WRITE_DAC
        # or WRITE_OWNER to package lifecycle code.
        write_access = (
            read_execute
            | 0x00120116  # FILE_GENERIC_WRITE
            | 0x00010000  # DELETE
            | 0x00000004  # FILE_ADD_SUBDIRECTORY
            | 0x00000040  # FILE_DELETE_CHILD
        )
        for path in write_paths:
            key = str(path).casefold()
            current = grants.get(key)
            grants[key] = (
                path, write_access | (current[1] if current else 0),
                True, True, True,
            )

        traversal_access = 0x00000020 | 0x00000080 | 0x00100000  # TRAVERSE | READ_ATTRIBUTES | SYNCHRONIZE
        for path in (*read_paths, *recursive_read_paths, *write_paths):
            for parent_path in path.parents:
                key = str(parent_path).casefold()
                current = grants.get(key)
                if current:
                    grants[key] = (
                        current[0], current[1] | traversal_access,
                        current[2], current[3], current[4],
                    )
                else:
                    grants[key] = (parent_path, traversal_access, False, False, True)
        for path in file_paths:
            for parent_path in path.parents:
                key = str(parent_path).casefold()
                current = grants.get(key)
                if current:
                    grants[key] = (
                        current[0], current[1] | traversal_access,
                        current[2], current[3], current[4],
                    )
                else:
                    grants[key] = (parent_path, traversal_access, False, False, True)

        with _windows_appcontainer_path_grants(sid, grants.values()):
            try:
                for source, destination in read_only_copy_specs:
                    _copy_appcontainer_read_only_directory(source, destination)
                completed = _windows_launch_appcontainer_process(
                    executable_path=executable_path,
                    arguments=list(arguments),
                    working_directory=working_path,
                    environment=environment,
                    appcontainer_sid=sid,
                    timeout=float(timeout),
                )
            finally:
                # Remove copied descendants while the root ACE is still active.
                # Restoring its DACL after it is empty avoids propagating removal
                # of inherited ACEs through the populated runtime tree.
                for _source, destination in reversed(read_only_copy_specs):
                    if not destination.exists():
                        continue
                    for child in list(destination.iterdir()):
                        child_info = child.lstat()
                        if (
                            stat.S_ISLNK(child_info.st_mode)
                            or getattr(child_info, "st_file_attributes", 0) & 0x400
                        ):
                            raise ProcessSandboxError(
                                f"Unexpected reparse point in the private AppContainer copy: {child}"
                            )
                        if stat.S_ISDIR(child_info.st_mode):
                            shutil.rmtree(child)
                        elif stat.S_ISREG(child_info.st_mode):
                            try:
                                os.chmod(child, stat.S_IWRITE)
                            except OSError:
                                pass
                            child.unlink()
                        else:
                            raise ProcessSandboxError(
                                f"Unexpected special file in the private AppContainer copy: {child}"
                            )
    except BaseException as exc:
        primary_error = exc
    finally:
        for _source, destination in reversed(read_only_copy_specs):
            if destination.exists():
                try:
                    shutil.rmtree(destination)
                except BaseException as cleanup_exc:
                    if primary_error is None:
                        primary_error = cleanup_exc
        if sid is not None and advapi32 is not None and userenv is not None:
            try:
                _windows_delete_appcontainer_profile(profile_name, sid, advapi32, userenv)
            except BaseException as cleanup_exc:
                if primary_error is None:
                    primary_error = cleanup_exc

    if primary_error is not None:
        raise primary_error
    assert completed is not None
    return completed


def _windows_launch_appcontainer_process(
    *,
    executable_path: pathlib.Path,
    arguments: list[str],
    working_directory: pathlib.Path,
    environment: dict[str, str],
    appcontainer_sid,
    timeout: float,
) -> "subprocess.CompletedProcess[str]":
    import subprocess
    import threading
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class SecurityCapabilities(ctypes.Structure):
        _fields_ = [
            ("AppContainerSid", ctypes.c_void_p),
            ("Capabilities", ctypes.c_void_p),
            ("CapabilityCount", wintypes.DWORD),
            ("Reserved", wintypes.DWORD),
        ]

    class StartupInfoW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class StartupInfoExW(ctypes.Structure):
        _fields_ = [
            ("StartupInfo", StartupInfoW),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class ProcessInformation(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    class JobObjectBasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class JobObjectExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JobObjectBasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(SecurityAttributes), wintypes.DWORD,
    ]
    kernel32.CreatePipe.restype = wintypes.BOOL
    kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    kernel32.SetHandleInformation.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SecurityAttributes),
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.DeleteProcThreadAttributeList.restype = None
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.POINTER(StartupInfoW), ctypes.POINTER(ProcessInformation),
    ]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    inheritable = SecurityAttributes(ctypes.sizeof(SecurityAttributes), None, True)
    stdin_handle = stdout_read = stdout_write = stderr_read = stderr_write = None
    job_handle = process_handle = thread_handle = None
    attribute_buffer = None
    attributes_initialized = False
    process_created = False
    process_assigned = False
    stdout_data = bytearray()
    stderr_data = bytearray()
    read_errors: list[int] = []
    output_limit = 1024 * 1024
    reader_threads = []
    command = [str(executable_path), *arguments]

    def close_handle(handle):
        if handle not in (None, 0, ctypes.c_void_p(-1).value):
            kernel32.CloseHandle(handle)

    def read_pipe(handle, destination: bytearray) -> None:
        while True:
            buffer = ctypes.create_string_buffer(64 * 1024)
            bytes_read = wintypes.DWORD()
            success = kernel32.ReadFile(
                handle, buffer, len(buffer), ctypes.byref(bytes_read), None
            )
            if not success:
                error = ctypes.get_last_error()
                if error not in (109, 232):  # BROKEN_PIPE / NO_DATA after the last writer exits
                    read_errors.append(error)
                return
            if bytes_read.value == 0:
                return
            remaining = output_limit - len(destination)
            if remaining > 0:
                destination.extend(buffer.raw[:min(remaining, bytes_read.value)])

    try:
        stdout_read = wintypes.HANDLE()
        stdout_write = wintypes.HANDLE()
        if not kernel32.CreatePipe(
            ctypes.byref(stdout_read), ctypes.byref(stdout_write), ctypes.byref(inheritable), 0
        ):
            raise _windows_appcontainer_error(ctypes, "Create AppContainer stdout pipe")
        stderr_read = wintypes.HANDLE()
        stderr_write = wintypes.HANDLE()
        if not kernel32.CreatePipe(
            ctypes.byref(stderr_read), ctypes.byref(stderr_write), ctypes.byref(inheritable), 0
        ):
            raise _windows_appcontainer_error(ctypes, "Create AppContainer stderr pipe")
        stdout_read, stdout_write = stdout_read.value, stdout_write.value
        stderr_read, stderr_write = stderr_read.value, stderr_write.value
        if not kernel32.SetHandleInformation(stdout_read, 0x00000001, 0):
            raise _windows_appcontainer_error(ctypes, "Protect AppContainer stdout read handle")
        if not kernel32.SetHandleInformation(stderr_read, 0x00000001, 0):
            raise _windows_appcontainer_error(ctypes, "Protect AppContainer stderr read handle")

        stdin_handle = kernel32.CreateFileW(
            "NUL", 0x80000000, 0x00000001 | 0x00000002,
            ctypes.byref(inheritable), 3, 0x00000080, None,
        )
        invalid = ctypes.c_void_p(-1).value
        if stdin_handle in (None, invalid):
            raise _windows_appcontainer_error(ctypes, "Open AppContainer null input")
        if not kernel32.SetHandleInformation(stdin_handle, 0x00000001, 0x00000001):
            raise _windows_appcontainer_error(ctypes, "Mark AppContainer stdin inheritable")

        job_handle = kernel32.CreateJobObjectW(None, None)
        if not job_handle:
            raise _windows_appcontainer_error(ctypes, "Create AppContainer Job Object")
        job_info = JobObjectExtendedLimitInformation()
        job_info.BasicLimitInformation.LimitFlags = 0x00002000 | 0x00000008
        job_info.BasicLimitInformation.ActiveProcessLimit = 128
        if not kernel32.SetInformationJobObject(
            job_handle, 9, ctypes.byref(job_info), ctypes.sizeof(job_info)
        ):
            raise _windows_appcontainer_error(ctypes, "Configure AppContainer Job Object")

        attribute_size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(attribute_size))
        if not attribute_size.value:
            raise _windows_appcontainer_error(ctypes, "Size AppContainer process attributes")
        attribute_buffer = ctypes.create_string_buffer(attribute_size.value)
        attribute_pointer = ctypes.cast(attribute_buffer, ctypes.c_void_p)
        if not kernel32.InitializeProcThreadAttributeList(
            attribute_pointer, 2, 0, ctypes.byref(attribute_size)
        ):
            raise _windows_appcontainer_error(ctypes, "Initialize AppContainer process attributes")
        attributes_initialized = True

        security_capabilities = SecurityCapabilities(
            appcontainer_sid, None, 0, 0
        )
        if not kernel32.UpdateProcThreadAttribute(
            attribute_pointer, 0, 0x00020009,  # PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES
            ctypes.byref(security_capabilities), ctypes.sizeof(security_capabilities),
            None, None,
        ):
            raise _windows_appcontainer_error(ctypes, "Set AppContainer security capabilities")

        inherited_handles = (wintypes.HANDLE * 3)(
            stdin_handle, stdout_write, stderr_write
        )
        if not kernel32.UpdateProcThreadAttribute(
            attribute_pointer, 0, 0x00020002,  # PROC_THREAD_ATTRIBUTE_HANDLE_LIST
            ctypes.cast(inherited_handles, ctypes.c_void_p), ctypes.sizeof(inherited_handles),
            None, None,
        ):
            raise _windows_appcontainer_error(ctypes, "Restrict AppContainer inherited handles")

        startup = StartupInfoExW()
        startup.StartupInfo.cb = ctypes.sizeof(StartupInfoExW)
        startup.StartupInfo.dwFlags = 0x00000100 | 0x00000001  # USESTDHANDLES | USESHOWWINDOW
        startup.StartupInfo.wShowWindow = 0
        startup.StartupInfo.hStdInput = stdin_handle
        startup.StartupInfo.hStdOutput = stdout_write
        startup.StartupInfo.hStdError = stderr_write
        startup.lpAttributeList = attribute_pointer

        env_items = sorted(environment.items(), key=lambda item: item[0].casefold())
        environment_block = "\0".join(f"{key}={value}" for key, value in env_items) + "\0\0"
        environment_buffer = ctypes.create_unicode_buffer(environment_block)
        command_line = subprocess.list2cmdline(command)
        command_buffer = ctypes.create_unicode_buffer(command_line)
        process_info = ProcessInformation()
        creation_flags = 0x00080000 | 0x00000004 | 0x08000000 | 0x00000400
        if not kernel32.CreateProcessW(
            str(executable_path), command_buffer, None, None, True,
            creation_flags, ctypes.cast(environment_buffer, ctypes.c_void_p),
            str(working_directory), ctypes.byref(startup.StartupInfo),
            ctypes.byref(process_info),
        ):
            raise _windows_appcontainer_error(ctypes, "Create networkless AppContainer process")
        process_created = True
        process_handle = process_info.hProcess
        thread_handle = process_info.hThread

        # Verify the suspended process token before it can execute. The process
        # must be in this exact AppContainer and have no declared capabilities.
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        advapi32.EqualSid.restype = wintypes.BOOL
        token_handle = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(process_handle, 0x0008, ctypes.byref(token_handle)):
            raise _windows_appcontainer_error(ctypes, "Open AppContainer process token")
        try:
            returned = wintypes.DWORD()
            is_appcontainer = wintypes.DWORD()
            if not advapi32.GetTokenInformation(
                token_handle, 29, ctypes.byref(is_appcontainer),
                ctypes.sizeof(is_appcontainer), ctypes.byref(returned),
            ):
                raise _windows_appcontainer_error(ctypes, "Verify AppContainer token state")
            if is_appcontainer.value != 1:
                raise ProcessSandboxError("Windows did not create the requested AppContainer token.")

            sid_length = wintypes.DWORD()
            advapi32.GetTokenInformation(
                token_handle, 31, None, 0, ctypes.byref(sid_length)
            )
            if sid_length.value < ctypes.sizeof(ctypes.c_void_p):
                raise ProcessSandboxError("Windows returned an invalid AppContainer package SID.")
            sid_buffer = ctypes.create_string_buffer(sid_length.value)
            if not advapi32.GetTokenInformation(
                token_handle, 31, sid_buffer, sid_length.value, ctypes.byref(sid_length)
            ):
                raise _windows_appcontainer_error(ctypes, "Read AppContainer package SID")
            class TokenAppContainerInformation(ctypes.Structure):
                _fields_ = [("TokenAppContainer", ctypes.c_void_p)]
            token_sid = ctypes.cast(
                sid_buffer, ctypes.POINTER(TokenAppContainerInformation)
            ).contents.TokenAppContainer
            if not token_sid or not advapi32.EqualSid(token_sid, appcontainer_sid):
                raise ProcessSandboxError(
                    "The process token does not contain the newly created AppContainer SID."
                )

            capability_length = wintypes.DWORD()
            capability_query_ok = advapi32.GetTokenInformation(
                token_handle, 30, None, 0, ctypes.byref(capability_length)
            )
            query_error = ctypes.get_last_error()
            if not capability_query_ok and query_error != 122:  # ERROR_INSUFFICIENT_BUFFER
                raise _windows_appcontainer_error(
                    ctypes, "Query AppContainer capability count", query_error
                )
            if capability_length.value < ctypes.sizeof(wintypes.DWORD):
                raise ProcessSandboxError("Windows returned an invalid AppContainer capabilities buffer.")
            capability_buffer = ctypes.create_string_buffer(capability_length.value)
            if not advapi32.GetTokenInformation(
                token_handle, 30, capability_buffer, capability_length.value,
                ctypes.byref(capability_length),
            ):
                raise _windows_appcontainer_error(ctypes, "Read AppContainer capabilities")
            capability_count = ctypes.cast(
                capability_buffer, ctypes.POINTER(wintypes.DWORD)
            ).contents.value
            if capability_count != 0:
                raise ProcessSandboxError(
                    f"Expected zero AppContainer capabilities; found {capability_count}."
                )
        finally:
            kernel32.CloseHandle(token_handle)

        # The explicit handle list limits the first process to NUL and the two
        # output pipes. The parent's copies are closed after CreateProcess.
        close_handle(stdin_handle)
        stdin_handle = None
        close_handle(stdout_write)
        stdout_write = None
        close_handle(stderr_write)
        stderr_write = None

        if not kernel32.AssignProcessToJobObject(job_handle, process_handle):
            raise _windows_appcontainer_error(ctypes, "Assign AppContainer process to Job Object")
        process_assigned = True
        resumed = kernel32.ResumeThread(thread_handle)
        if resumed == 0xFFFFFFFF:
            raise _windows_appcontainer_error(ctypes, "Resume AppContainer process")
        close_handle(thread_handle)
        thread_handle = None

        stdout_thread = threading.Thread(
            target=read_pipe, args=(stdout_read, stdout_data), daemon=True
        )
        stderr_thread = threading.Thread(
            target=read_pipe, args=(stderr_read, stderr_data), daemon=True
        )
        reader_threads = [stdout_thread, stderr_thread]
        stdout_thread.start()
        stderr_thread.start()

        wait_ms = max(1, min(int(timeout * 1000), 0xFFFFFFFE))
        wait_result = kernel32.WaitForSingleObject(process_handle, wait_ms)
        timed_out = wait_result == 0x00000102  # WAIT_TIMEOUT
        if wait_result not in (0, 0x00000102):
            raise _windows_appcontainer_error(ctypes, "Wait for AppContainer process")
        if timed_out:
            kernel32.TerminateJobObject(job_handle, 1)
        else:
            # npm hooks should not leave detached workers behind. Terminate any
            # remaining descendants before releasing ACLs or deleting the profile.
            kernel32.TerminateJobObject(job_handle, 0)
        job_wait = kernel32.WaitForSingleObject(job_handle, 10000)
        if job_wait != 0:
            raise ProcessSandboxError(
                "The AppContainer process tree did not terminate within the cleanup deadline."
            )

        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(process_handle, ctypes.byref(exit_code)):
            raise _windows_appcontainer_error(ctypes, "Read AppContainer exit code")
        for thread in reader_threads:
            thread.join(timeout=5)
            if thread.is_alive():
                raise ProcessSandboxError("AppContainer output pipes did not close after process cleanup.")
        if read_errors:
            raise _windows_appcontainer_error(ctypes, "Read AppContainer output", read_errors[0])

        stdout_text = bytes(stdout_data).decode("utf-8", errors="replace")
        stderr_text = bytes(stderr_data).decode("utf-8", errors="replace")
        if timed_out:
            raise subprocess.TimeoutExpired(command, timeout, output=stdout_text, stderr=stderr_text)
        return subprocess.CompletedProcess(command, int(exit_code.value), stdout_text, stderr_text)
    finally:
        if process_created and process_handle:
            if process_assigned and job_handle:
                # Closing a kill-on-close Job Object is the final cleanup boundary.
                kernel32.TerminateJobObject(job_handle, 1)
                kernel32.WaitForSingleObject(job_handle, 10000)
            else:
                # If assignment failed, the suspended process is not a job
                # member; terminate it directly before releasing its handles.
                kernel32.TerminateProcess(process_handle, 1)
                kernel32.WaitForSingleObject(process_handle, 10000)
        if attributes_initialized and attribute_buffer is not None:
            kernel32.DeleteProcThreadAttributeList(attribute_pointer)
        for handle in (
            thread_handle, process_handle, stdin_handle,
            stdout_write, stderr_write, stdout_read, stderr_read, job_handle,
        ):
            close_handle(handle)
