# Scratch MCP

**Scratch MCP** is an AI-oriented project engineering environment for Scratch 3, TurboWarp, and PenguinMod. Its goal is to let an AI inspect, understand, create, edit, test, debug, validate, and package projects with the same practical reach as the editors—while preserving project data and keeping the user's computer safe.

## Project direction

The maintained source will be a modular Python package. A deterministic build step will generate a portable single-file bundle for constrained upload workflows, including ChatGPT file-upload workflows. The generated bundle is a release format, not the architecture.

The existing single-file implementation is the v4.0.0 compatibility baseline. Its behavior and capabilities must be catalogued and protected by regression tests before extraction or replacement.

## Core principles

- **Editor-level capability:** project structure, blocks, sprites, variables, lists, broadcasts, costumes, sounds, comments, extensions, runtime settings, execution, debugging, and packaging.
- **Format fidelity:** preserve unknown and editor-specific data unless the user explicitly requests its removal.
- **Safe by default:** confined filesystem access, bounded resource use, disabled external code/network by default, isolated execution, and recoverable edits.
- **Honest compatibility:** distinguish Scratch, TurboWarp, and PenguinMod capabilities; never imply a runtime feature is supported until tested.
- **AI ergonomics:** semantic tools, compact context, traceable changes, preview-before-commit, and machine-readable results.
- **Reproducible releases:** pinned dependencies, lockfiles, automated tests, and a deterministic single-file build.

## Documentation

- Product vision: docs/PRODUCT_VISION.md
- Editor parity matrix: docs/EDITOR_PARITY.md
- Architecture: docs/ARCHITECTURE.md
- Security model: docs/SECURITY_MODEL.md
- Roadmap: docs/ROADMAP.md
- Test strategy: docs/TEST_STRATEGY.md

## Current baseline

The initial repository contains the v4.0.0 single-file implementation and registers 59 MCP tools. This is the behavior baseline—not a claim that all editor features are already covered. See the parity matrix for current, partial, and planned areas.

## Development policy

Changes should be made on feature branches, accompanied by tests, and merged only after compatibility and security checks pass. The generated single-file bundle must be reproducible from the modular source.


## Workspace security (v5 source)

Path restriction is opt-in for migration compatibility. Set
`SCRATCH_MCP_PATH_MODE=strict` and configure `SCRATCH_MCP_WORKSPACE_ROOTS`
before starting the server to enforce workspace containment. Use `warn` to
audit existing path usage first. The active mode is visible in
`server_status.path_security`.

Node sidecar installation now requires exact version pins when
`vm_setup_sidecar(install=true)` is used. Set the relevant
`SCRATCH_MCP_*_VERSION` values and retain the generated
`~/.scratch_mcp/sidecar/package-lock.json` for reproducible reinstallations.


Custom extension URLs default to HTTPS. To deliberately permit plain HTTP
extensions, set `SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP=true`. This is
separate from `allow_unsandboxed=true`, which is still required to register
custom URL extensions.

## Portable single-file build

Run the standard-library build script from the repository root:

```powershell
python tools/build_single_file.py
```

The command generates `dist/Scratch MCP.py` and a matching
`dist/Scratch MCP.manifest.json`. The generated Python file embeds the v5
security package, so it can be copied and run without the repository's
`src/` directory. The manifest records source/module hashes, the generated
file hash, and the preserved 59-tool/7-resource contract.

The build is deterministic: identical source files produce byte-for-byte
identical output. The generated file still uses the separately installed MCP
Python SDK for MCP transport, and optional Node.js runtimes remain external.
