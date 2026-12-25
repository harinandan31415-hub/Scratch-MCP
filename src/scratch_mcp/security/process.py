"""Linux process-sandbox command construction for untrusted npm lifecycle hooks.

The bubblewrap backend deliberately exposes only the system runtime/toolchain,
a small read-only set of system configuration files, and one writable staging
directory. It does not provide a separate host UID or a VM, and it does not
install a seccomp policy; callers must describe those limitations honestly.
"""
from __future__ import annotations

import os
import pathlib
import stat
import sys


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
