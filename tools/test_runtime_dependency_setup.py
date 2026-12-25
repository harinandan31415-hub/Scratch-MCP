#!/usr/bin/env python3
"""Install and smoke-test the pinned real Node.js runtime dependency set.

Playwright browser executables are deliberately not downloaded by the offline
lifecycle phase. This validates package installation/imports, not screenshot
launch or editor conformance.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
sys.path.insert(0, str(ROOT / "src"))

SPEC = importlib.util.spec_from_file_location(
    "scratch_mcp_runtime_dependency_integration", SOURCE
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load the Scratch MCP compatibility entry point.")
SERVER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = SERVER
SPEC.loader.exec_module(SERVER)

ENV_NAMES = {
    "scratch-vm": "SCRATCH_MCP_SCRATCH_VM_VERSION",
    "penguinmod-vm": "SCRATCH_MCP_PENGUINMOD_VM_GIT_REF",
    "linkedom": "SCRATCH_MCP_LINKEDOM_VERSION",
    "@turbowarp/packager": "SCRATCH_MCP_PACKAGER_VERSION",
    "@turbowarp/scaffolding": "SCRATCH_MCP_SCAFFOLDING_VERSION",
    "playwright": "SCRATCH_MCP_PLAYWRIGHT_VERSION",
}


def _package_path(root: Path, name: str) -> Path:
    return root / "node_modules" / Path(*name.split("/")) / "package.json"


def _package_json(root: Path, name: str) -> dict[str, object]:
    return json.loads(_package_path(root, name).read_text(encoding="utf-8"))


def main() -> int:
    missing = [key for key, value in ENV_NAMES.items() if not os.environ.get(value)]
    if missing:
        raise RuntimeError("Missing exact package pins: " + ", ".join(missing))

    penguinmod_commit = os.environ[ENV_NAMES["penguinmod-vm"]].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", penguinmod_commit):
        raise RuntimeError("PenguinMod VM must be pinned to a full 40-character commit SHA.")

    with tempfile.TemporaryDirectory(prefix="scratch-mcp-runtime-deps-") as temporary:
        runtime = Path(temporary) / "runtime"
        client = SERVER.NodeSidecarClient(str(runtime))
        result = client.setup(
            install=True,
            include_penguinmod=True,
            include_packager=True,
            include_scaffolding=True,
        )
        if not result.get("npm_installed"):
            raise RuntimeError("Node dependency setup did not complete.")
        if not result.get("npm_lifecycle_scripts_sandboxed"):
            raise RuntimeError("Lifecycle scripts were not sandboxed.")
        if result.get("npm_lifecycle_scripts_sandbox_policy") != "linux_bubblewrap_network_isolated":
            raise RuntimeError("Unexpected lifecycle sandbox policy.")

        expected_semver = {
            "scratch-vm": os.environ[ENV_NAMES["scratch-vm"]],
            "@turbowarp/packager": os.environ[ENV_NAMES["@turbowarp/packager"]],
            "@turbowarp/scaffolding": os.environ[ENV_NAMES["@turbowarp/scaffolding"]],
            "playwright": os.environ[ENV_NAMES["playwright"]],
            "linkedom": os.environ[ENV_NAMES["linkedom"]],
        }
        metadata = {
            name: _package_json(runtime, name)
            for name in (*expected_semver.keys(), "penguinmod-vm")
        }
        for name, expected in expected_semver.items():
            actual = str(metadata[name].get("version", ""))
            if actual != expected:
                raise RuntimeError(f"{name} version mismatch: expected {expected}, got {actual}")

        penguinmod_meta = metadata["penguinmod-vm"]
        if penguinmod_meta.get("name") != "scratch-vm" or not penguinmod_meta.get("private"):
            raise RuntimeError(
                "The official PenguinMod fork no longer matches the expected "
                "scratch-vm/private package metadata."
            )

        lockfile = json.loads(Path(result["lockfile"]).read_text(encoding="utf-8"))
        locked_pm = lockfile.get("packages", {}).get("node_modules/penguinmod-vm", {})
        resolved = str(locked_pm.get("resolved", ""))
        if penguinmod_commit not in resolved.lower():
            raise RuntimeError("Lockfile did not preserve the exact PenguinMod Git pin: " + resolved)

        node_probe = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { DOMParser, parseHTML } = require('linkedom');
const path = require('node:path');

function packageMetadata(packageSpecifier, expectedPackageName) {
  const resolvedEntry = fs.realpathSync(require.resolve(packageSpecifier));
  let directory = path.dirname(resolvedEntry);

  while (true) {
    const metadataPath = path.join(directory, 'package.json');
    try {
      const metadata = JSON.parse(fs.readFileSync(metadataPath, 'utf8'));
      if (metadata.name === expectedPackageName) {
        return metadata;
      }
    } catch (error) {
      if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) {
        throw error;
      }
    }

    const parentDirectory = path.dirname(directory);
    if (parentDirectory === directory) break;
    directory = parentDirectory;
  }

  throw new Error(
    `Could not locate package metadata for ${packageSpecifier} (expected ${expectedPackageName}).`
  );
}
assert.equal(typeof DOMParser, 'function', 'LinkeDOM must export DOMParser');
const xmlDocument = new DOMParser().parseFromString(
  '<xml><block type="test"><value name="ARG"><shadow type="math_number"/></value></block></xml>',
  'text/xml'
);
assert.equal(
  xmlDocument.querySelectorAll('[type="test"] > value').length,
  1,
  'the DOMParser XML document must support the selectors used by PenguinMod'
);
const parsedValue = xmlDocument.querySelector('[type="test"] > value');
assert.equal(parsedValue.getAttribute('name'), 'ARG');
assert.equal(parsedValue.getElementsByTagName('shadow').length, 1);
globalThis.DOMParser = DOMParser;
if (typeof globalThis.window === 'undefined') {
  globalThis.window = parseHTML('<!doctype html><html><head></head><body></body></html>');
}
if (typeof globalThis.document === 'undefined' && globalThis.window.document) {
  globalThis.document = globalThis.window.document;
}
if (typeof globalThis.location === 'undefined') {
  globalThis.location = new URL('https://scratch-mcp.invalid/');
}
assert.equal(typeof location.search, 'string', 'location.search must be available');
assert.equal(typeof window.location.href, 'string', 'window.location.href must be available');
const ScratchVM = require('scratch-vm');
const PenguinModVM = require('penguinmod-vm');
const scratchVmInstance = new ScratchVM();
const penguinmodVmInstance = new PenguinModVM();
assert.ok(scratchVmInstance.runtime, 'Scratch VM must instantiate');
assert.ok(penguinmodVmInstance.runtime, 'PenguinMod VM must instantiate');
const packager = require('@turbowarp/packager');
const playwright = require('playwright');
const scaffolding = require.resolve('@turbowarp/scaffolding/min');
assert.equal(typeof ScratchVM, 'function', 'scratch-vm must export a VM constructor');
assert.equal(typeof PenguinModVM, 'function', 'penguinmod-vm alias must export a VM constructor');
assert.ok(packager, 'TurboWarp Packager must load');
assert.equal(typeof playwright.chromium.launch, 'function', 'Playwright Chromium API must load');
assert.ok(fs.statSync(scaffolding).isFile(), 'TurboWarp scaffolding bundle must exist');
console.log(JSON.stringify({
  scratchVm: packageMetadata('scratch-vm', 'scratch-vm').version,
  penguinmodVmAlias: packageMetadata('penguinmod-vm', 'scratch-vm').version,
  packager: packageMetadata('@turbowarp/packager', '@turbowarp/packager').version,
  scaffolding: packageMetadata('@turbowarp/scaffolding/min', '@turbowarp/scaffolding').version,
  playwright: packageMetadata('playwright', 'playwright').version
}));
"""
        probe = subprocess.run(
            ["node", "-e", node_probe],
            cwd=runtime,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if probe.returncode != 0:
            raise RuntimeError(
                "Runtime package imports failed:\n"
                + probe.stdout[-4000:]
                + "\n"
                + probe.stderr[-4000:]
            )

        print(json.dumps({
            "npm_installed": True,
            "lifecycle_scripts_sandboxed": True,
            "lifecycle_sandbox_policy": result["npm_lifecycle_scripts_sandbox_policy"],
            "penguinmod_git_commit": penguinmod_commit,
            "penguinmod_lock_resolution": resolved,
            "package_versions": {name: item.get("version") for name, item in metadata.items()},
            "node_import_probe": json.loads(probe.stdout.strip().splitlines()[-1]),
            "playwright_browser_download_skipped": True,
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
