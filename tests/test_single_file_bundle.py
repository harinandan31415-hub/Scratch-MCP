from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "tools" / "build_single_file.py"
LEGACY = ROOT / "Scratch MCP.py"


def _run_builder(output: Path, manifest: Path) -> None:
    subprocess.run(
        [
            sys.executable,
            str(BUILDER),
            "--source",
            str(LEGACY),
            "--output",
            str(output),
            "--manifest",
            str(manifest),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


class SingleFileBundleTests(unittest.TestCase):
    def test_build_is_byte_for_byte_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            first = root / "first" / "Scratch MCP.py"
            first_manifest = root / "first" / "manifest.json"
            second = root / "second" / "Scratch MCP.py"
            second_manifest = root / "second" / "manifest.json"

            _run_builder(first, first_manifest)
            _run_builder(second, second_manifest)

            first_bytes = first.read_bytes()
            self.assertEqual(first_bytes, second.read_bytes())
            self.assertEqual(first_manifest.read_bytes(), second_manifest.read_bytes())

            manifest = json.loads(first_manifest.read_text(encoding="utf-8"))
            self.assertEqual(manifest["tool_count"], 59)
            self.assertEqual(manifest["resource_count"], 7)
            self.assertEqual(len(manifest["embedded_modules"]), 10)
            self.assertEqual(
                manifest["bundle_sha256"],
                hashlib.sha256(first_bytes).hexdigest(),
            )
            compile(first_bytes.decode("utf-8"), str(first), "exec")

    def test_bundle_is_portable_and_keeps_v5_security_without_src_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            isolated = Path(td) / "isolated"
            isolated.mkdir()
            bundle = isolated / "Scratch MCP.py"
            manifest = isolated / "Scratch MCP.manifest.json"
            _run_builder(bundle, manifest)

            self.assertFalse((isolated / "src").exists())
            clean_env = os.environ.copy()
            clean_env.pop("PYTHONPATH", None)
            clean_env.pop("PYTHONHOME", None)

            source_tools = subprocess.run(
                [sys.executable, str(LEGACY), "--list-tools"],
                cwd=ROOT,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.splitlines()
            bundled_tools = subprocess.run(
                [sys.executable, str(bundle), "--list-tools"],
                cwd=isolated,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.splitlines()
            self.assertEqual(bundled_tools, source_tools)
            self.assertEqual(len(bundled_tools), 59)

            source_resources = subprocess.run(
                [sys.executable, str(LEGACY), "--list-resources"],
                cwd=ROOT,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.splitlines()
            bundled_resources = subprocess.run(
                [sys.executable, str(bundle), "--list-resources"],
                cwd=isolated,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.splitlines()
            self.assertEqual(bundled_resources, source_resources)
            self.assertEqual(len(bundled_resources), 7)

            probe = r'''
import os
import pathlib
import runpy
import sys
import tempfile
import zipfile

bundle = pathlib.Path(sys.argv[1]).resolve()
assert not (bundle.parent / "src").exists()
with tempfile.TemporaryDirectory() as temporary:
    base = pathlib.Path(temporary)
    workspace = base / "workspace"
    outside = base / "outside"
    workspace.mkdir()
    outside.mkdir()
    os.environ["SCRATCH_MCP_PATH_MODE"] = "strict"
    os.environ["SCRATCH_MCP_WORKSPACE_ROOTS"] = str(workspace)

    namespace = runpy.run_path(str(bundle))
    assert namespace["_V5_SECURITY_AVAILABLE"] is True
    status = namespace["_impl_server_status"]()
    assert status["security_modules_available"] is True
    assert status["archive_validation_available"] is True
    assert status["extension_url_validation_available"] is True
    assert status["project_index_available"] is True
    assert status["pseudocode_renderer_available"] is True
    assert status["semantic_diff_available"] is True
    assert status["similarity_engine_available"] is True
    assert status["path_security"]["mode"] == "strict"
    assert status["path_security"]["enforced"] is True

    assert sys.modules["scratch_mcp.security.paths"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )
    assert sys.modules["scratch_mcp.security.process"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )
    assert sys.modules["scratch_mcp.project_index"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )
    assert sys.modules["scratch_mcp.pseudocode"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )
    assert sys.modules["scratch_mcp.semantic_diff"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )
    assert sys.modules["scratch_mcp.similarity"].__file__.startswith(
        "<scratch-mcp-embedded>/"
    )

    allowed = namespace["ensure_file_path"](str(workspace / "allowed.sb3"))
    assert allowed == (workspace / "allowed.sb3").resolve()
    try:
        namespace["ensure_file_path"](str(outside / "blocked.sb3"))
    except PermissionError:
        pass
    else:
        raise AssertionError("Strict workspace policy accepted an outside path.")

    try:
        namespace["_validate_archive_infos"]([zipfile.ZipInfo("../escape.txt")])
    except namespace["_ArchiveSecurityError"]:
        pass
    else:
        raise AssertionError("Archive path traversal was not rejected.")

    assert namespace["_validate_extension_url"](
        "https://example.com/extension.js"
    )
    try:
        namespace["_validate_extension_url"]("https://127.0.0.1/extension.js")
    except ValueError:
        pass
    else:
        raise AssertionError("A loopback extension URL was accepted.")
'''
            subprocess.run(
                [sys.executable, "-c", probe, str(bundle)],
                cwd=isolated,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            )

            version = subprocess.run(
                [sys.executable, str(bundle), "--version"],
                cwd=isolated,
                env=clean_env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("4.0.0", version.stdout)


if __name__ == "__main__":
    unittest.main()
