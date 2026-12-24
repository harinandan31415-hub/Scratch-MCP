"""Shared validation for untrusted Scratch ZIP archives."""
from __future__ import annotations

import re
import stat
import zipfile
from collections.abc import Iterable
from typing import Any

MAX_ARCHIVE_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 10_000
MAX_ARCHIVE_MEMBER_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_COMPRESSION_RATIO = 1_000
MAX_ARCHIVE_NAME_BYTES = 1_024
MAX_ARCHIVE_PATH_DEPTH = 32
_SUPPORTED_COMPRESSION = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}


class ArchiveSecurityError(ValueError):
    """A ZIP archive contains unsafe or ambiguous structure."""


def validate_member_name(name: str) -> str:
    """Validate a ZIP member path without extracting or rewriting it."""
    if not isinstance(name, str) or not name or "\x00" in name or "\\" in name:
        raise ArchiveSecurityError(f"Invalid ZIP member name: {name!r}")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise ArchiveSecurityError(f"Absolute ZIP member path: {name!r}")
    if len(name.encode("utf-8", errors="surrogatepass")) > MAX_ARCHIVE_NAME_BYTES:
        raise ArchiveSecurityError("ZIP member name exceeds the length limit.")
    normalized = name[:-1] if name.endswith("/") else name
    parts = normalized.split("/")
    if not normalized or len(parts) > MAX_ARCHIVE_PATH_DEPTH:
        raise ArchiveSecurityError(f"Invalid ZIP member depth: {name!r}")
    if any(part in {"", ".", ".."} for part in parts):
        raise ArchiveSecurityError(f"Unsafe ZIP member component: {name!r}")
    if any(len(part.encode("utf-8", errors="surrogatepass")) > 255 for part in parts):
        raise ArchiveSecurityError(f"Overlong ZIP path component: {name!r}")
    return normalized


def validate_zip_infos(infos: Iterable[zipfile.ZipInfo], *,
                        total_limit: int = MAX_ARCHIVE_UNCOMPRESSED_BYTES,
                        member_limit: int = MAX_ARCHIVE_MEMBER_BYTES,
                        entry_limit: int = MAX_ARCHIVE_ENTRIES,
                        compression_ratio_limit: int = MAX_ARCHIVE_COMPRESSION_RATIO) -> dict[str, Any]:
    """Validate ZIP central-directory metadata before decompressing any entry."""
    rows = list(infos)
    if not rows:
        raise ArchiveSecurityError("ZIP archive contains no entries.")
    if len(rows) > entry_limit:
        raise ArchiveSecurityError(f"ZIP has {len(rows)} entries (limit {entry_limit}).")
    total = 0
    file_count = 0
    seen: set[str] = set()
    for info in rows:
        name = validate_member_name(info.filename)
        key = name.casefold()
        if key in seen:
            raise ArchiveSecurityError(f"Duplicate or case-colliding ZIP member: {name!r}")
        seen.add(key)
        if info.file_size < 0 or info.compress_size < 0 or info.file_size > member_limit:
            raise ArchiveSecurityError(f"Invalid or oversized ZIP member: {name!r}")
        total += info.file_size
        if total > total_limit:
            raise ArchiveSecurityError(f"ZIP expands to {total:,} bytes (limit {total_limit:,}).")
        if info.flag_bits & 0x1:
            raise ArchiveSecurityError(f"Encrypted ZIP member is unsupported: {name!r}")
        if info.compress_type not in _SUPPORTED_COMPRESSION:
            raise ArchiveSecurityError(f"Unsupported ZIP compression method: {name!r}")
        file_type = stat.S_IFMT((info.external_attr >> 16) & 0xFFFF)
        if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ArchiveSecurityError(f"ZIP member is not a regular file or directory: {name!r}")
        if info.is_dir() and file_type == stat.S_IFREG:
            raise ArchiveSecurityError(f"Directory has regular-file attributes: {name!r}")
        if not info.is_dir() and file_type == stat.S_IFDIR:
            raise ArchiveSecurityError(f"File has directory attributes: {name!r}")
        if not info.is_dir():
            file_count += 1
            if info.file_size and not info.compress_size:
                raise ArchiveSecurityError(f"Impossible compressed size: {name!r}")
            if info.file_size >= 1024 * 1024 and info.compress_size:
                ratio = info.file_size / info.compress_size
                if ratio > compression_ratio_limit:
                    raise ArchiveSecurityError(f"Extreme compression ratio ({ratio:.1f}): {name!r}")
    return {"entry_count": len(rows), "file_count": file_count, "uncompressed_bytes": total}


def require_unique_member(infos: Iterable[zipfile.ZipInfo], name: str) -> zipfile.ZipInfo:
    """Return exactly one named entry."""
    matches = [info for info in infos if info.filename == name]
    if len(matches) != 1:
        raise ArchiveSecurityError(f"ZIP must contain exactly one {name!r}; found {len(matches)}.")
    return matches[0]


def validate_output_member_names(names: Iterable[str]) -> None:
    """Validate paths and case-insensitive uniqueness before ZIP creation."""
    seen: set[str] = set()
    for name in names:
        normalized = validate_member_name(name)
        key = normalized.casefold()
        if key in seen:
            raise ArchiveSecurityError(f"Duplicate output ZIP member: {name!r}")
        seen.add(key)
