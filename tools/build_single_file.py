#!/usr/bin/env python3
"""Build the deterministic, portable Scratch MCP single-file distribution.

The modular package remains the source of truth. This script embeds the small
standard-library security package into an unchanged copy of the compatibility
server, so the generated file retains v5 security when moved by itself.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import pathlib
import re
import tempfile
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "Scratch MCP.py"
DEFAULT_OUTPUT = ROOT / "dist" / "Scratch MCP.py"

# Module names map to repository-relative source paths and package flags.
EMBEDDED_MODULE_PATHS: dict[str, tuple[str, bool]] = {
    "scratch_mcp": ("src/scratch_mcp/__init__.py", True),
    "scratch_mcp.security": ("src/scratch_mcp/security/__init__.py", True),
    "scratch_mcp.security.archives": ("src/scratch_mcp/security/archives.py", False),
    "scratch_mcp.security.paths": ("src/scratch_mcp/security/paths.py", False),
    "scratch_mcp.security.urls": ("src/scratch_mcp/security/urls.py", False),
    "scratch_mcp.security.process": ("src/scratch_mcp/security/process.py", False),
    "scratch_mcp.project_index": ("src/scratch_mcp/project_index.py", False),
    "scratch_mcp.pseudocode": ("src/scratch_mcp/pseudocode.py", False),
    "scratch_mcp.semantic_diff": ("src/scratch_mcp/semantic_diff.py", False),
    "scratch_mcp.similarity": ("src/scratch_mcp/similarity.py", False),
}

BOOTSTRAP_LINE = '_V5_SRC_DIR = pathlib.Path(__file__).resolve().parent / "src"'
BUNDLE_BEGIN = "# BEGIN GENERATED SCRATCH MCP SECURITY BUNDLE"
BUNDLE_END = "# END GENERATED SCRATCH MCP SECURITY BUNDLE"
TOOL_PATTERN = re.compile(r"(?m)^    @mcp\.tool\(\)\s*^    def ([A-Za-z_]\w*)\s*\(")
RESOURCE_PATTERN = re.compile(r'(?m)^    @mcp\.resource\("([^"]+)"\)')


def _load_modules(root: pathlib.Path) -> tuple[dict[str, tuple[str, bool]], dict[str, str]]:
    modules: dict[str, tuple[str, bool]] = {}
    hashes: dict[str, str] = {}
    for module_name, (relative_path, is_package) in EMBEDDED_MODULE_PATHS.items():
        path = root / relative_path
        if not path.is_file():
            raise FileNotFoundError(f"Required embedded module is missing: {path}")
        raw = path.read_bytes()
        source = raw.decode("utf-8")
        compile(source, str(path), "exec")
        modules[module_name] = (source, is_package)
        hashes[relative_path] = hashlib.sha256(raw).hexdigest()
    return modules, hashes


def _render_embedded_loader(modules: dict[str, tuple[str, bool]]) -> str:
    entries = []
    for module_name in sorted(modules):
        source, is_package = modules[module_name]
        entries.append(f"        {module_name!r}: ({source!r}, {is_package!r}),")
    mapping = "\n".join(entries)
    return f'''{BUNDLE_BEGIN}
# These exact source modules are embedded by tools/build_single_file.py.
# The normal modular source tree remains preferred whenever it is present.
if not _V5_SRC_DIR.is_dir():
    import importlib.abc as _scratch_mcp_import_abc
    import importlib.util as _scratch_mcp_import_util

    _SCRATCH_MCP_EMBEDDED_MODULES = {{
{mapping}
    }}

    class _ScratchMCPEmbeddedLoader(
        _scratch_mcp_import_abc.MetaPathFinder,
        _scratch_mcp_import_abc.Loader,
    ):
        def find_spec(self, fullname, path=None, target=None):
            embedded = _SCRATCH_MCP_EMBEDDED_MODULES.get(fullname)
            if embedded is None:
                return None
            return _scratch_mcp_import_util.spec_from_loader(
                fullname, self, is_package=embedded[1]
            )

        def create_module(self, spec):
            return None

        def exec_module(self, module):
            source, _is_package = _SCRATCH_MCP_EMBEDDED_MODULES[module.__name__]
            module.__file__ = (
                "<scratch-mcp-embedded>/"
                + module.__name__.replace(".", "/")
                + ".py"
            )
            exec(compile(source, module.__file__, "exec"), module.__dict__)

    _SCRATCH_MCP_EMBEDDED_FINDER = _ScratchMCPEmbeddedLoader()
    sys.meta_path.insert(0, _SCRATCH_MCP_EMBEDDED_FINDER)
{BUNDLE_END}
'''


def extract_server_contract(source: str) -> dict[str, Any]:
    match = re.search(r"(?m)^def build_server\s*\(", source)
    if match is None:
        raise ValueError("Could not locate build_server() in the compatibility server.")
    start = match.start()
    end = source.find("\n    return mcp", start)
    if end < 0:
        raise ValueError("Could not locate the end of the MCP registration block.")
    region = source[start:end]
    tools = sorted(set(TOOL_PATTERN.findall(region)))
    resources = sorted(set(RESOURCE_PATTERN.findall(region)))
    if len(tools) != 59:
        raise ValueError(f"Expected 59 compatibility tools; found {len(tools)}.")
    if len(resources) != 7:
        raise ValueError(f"Expected 7 compatibility resources; found {len(resources)}.")
    return {
        "tool_count": len(tools),
        "tool_names": tools,
        "resource_count": len(resources),
        "resource_uris": resources,
    }


def build_bundle(
    source_path: pathlib.Path,
    output_path: pathlib.Path,
    manifest_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    source_path = source_path.resolve()
    output_path = output_path.resolve()
    if source_path == output_path:
        raise ValueError("The generated bundle must not overwrite its source file.")
    manifest_path = (manifest_path or output_path.with_name(output_path.stem + ".manifest.json")).resolve()
    if manifest_path in (source_path, output_path):
        raise ValueError("The manifest path must be different from source and output paths.")

    raw_source = source_path.read_bytes()
    source_text = raw_source.decode("utf-8")
    if BUNDLE_BEGIN in source_text or BUNDLE_END in source_text:
        raise ValueError("The source already contains a generated bundle; use the modular source file.")
    if source_text.count(BOOTSTRAP_LINE) != 1:
        raise ValueError("Expected exactly one v5 security bootstrap insertion point.")

    modules, module_hashes = _load_modules(ROOT)
    contract = extract_server_contract(source_text)
    newline = "\r\n" if "\r\n" in source_text else "\n"
    loader = _render_embedded_loader(modules)
    insertion = source_text.index(BOOTSTRAP_LINE) + len(BOOTSTRAP_LINE)
    bundled_text = source_text[:insertion] + newline + loader.replace("\n", newline) + source_text[insertion:]

    # Compile the complete generated artifact before replacing any existing file.
    compile(bundled_text, str(output_path), "exec")
    output_bytes = bundled_text.encode("utf-8")
    manifest: dict[str, Any] = {
        "format": "scratch-mcp-single-file-manifest",
        "format_version": 1,
        "bundle_file": output_path.name,
        "source_file": source_path.name,
        "source_sha256": hashlib.sha256(raw_source).hexdigest(),
        "bundle_sha256": hashlib.sha256(output_bytes).hexdigest(),
        "embedded_modules": module_hashes,
        **contract,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(output_path, output_bytes)
    _atomic_write(manifest_path, manifest_bytes)
    return manifest


def _atomic_write(path: pathlib.Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the deterministic Scratch MCP portable single-file distribution.")
    parser.add_argument("--source", type=pathlib.Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--manifest", type=pathlib.Path, default=None)
    args = parser.parse_args(argv)
    manifest = build_bundle(args.source, args.output, args.manifest)
    print(json.dumps({
        "output": str(args.output.resolve()),
        "bundle_sha256": manifest["bundle_sha256"],
        "source_sha256": manifest["source_sha256"],
        "tool_count": manifest["tool_count"],
        "resource_count": manifest["resource_count"],
        "embedded_module_count": len(manifest["embedded_modules"]),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
