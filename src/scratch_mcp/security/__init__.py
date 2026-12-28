"""Centralized security primitives for Scratch MCP v5."""
from .archives import ArchiveSecurityError, require_unique_member, validate_member_name, validate_output_member_names, validate_zip_infos
from .paths import (PathPolicy, PathPolicyError, atomic_output_file, atomic_output_file_in_directory, descriptor_relative_io_available, exclusive_output_file, open_authorized_file, open_directory_anchor, path_policy_status, resolve_configured_path, unlink_file_in_directory, native_windows_handle_io_available, directory_anchor_subprocess_cwd, create_temporary_directory_anchor, open_file_in_directory, rename_directory_in_directory)
from .urls import ExtensionNetworkError, ExtensionTrustError, ExtensionURLError, configured_trusted_extension_urls, require_trusted_extension_url, resolve_extension_host_addresses, validate_extension_url
from .process import ProcessSandboxError, build_linux_bubblewrap_command, run_windows_appcontainer_process

__all__ = [
    "ArchiveSecurityError", "ProcessSandboxError", "build_linux_bubblewrap_command", "run_windows_appcontainer_process", "ExtensionNetworkError", "ExtensionTrustError", "ExtensionURLError", "PathPolicy", "PathPolicyError", "path_policy_status",
    "configured_trusted_extension_urls", "require_trusted_extension_url", "resolve_extension_host_addresses", "require_unique_member", "resolve_configured_path", "validate_member_name",
    "validate_output_member_names", "validate_zip_infos", "atomic_output_file", "atomic_output_file_in_directory",
    "descriptor_relative_io_available", "exclusive_output_file", "open_authorized_file",
    "unlink_file_in_directory", "open_directory_anchor", "native_windows_handle_io_available", "directory_anchor_subprocess_cwd", "create_temporary_directory_anchor", "open_file_in_directory", "rename_directory_in_directory",
]
