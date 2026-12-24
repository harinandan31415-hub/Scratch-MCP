# Scratch MCP

**Scratch MCP** is an AI-first engineering environment for Scratch 3, TurboWarp, and PenguinMod projects.

## Goal

Enable AI to perform the full range of meaningful operations available through the Scratch, TurboWarp, and PenguinMod editors on project files: understand projects, create and edit scripts and assets, manage project state, configure extensions and runtimes, run and debug projects, validate changes, and deliver working projects.

The product must also be efficient for AI:
- Compact, task-focused context instead of dumping entire projects.
- Structured, stable references to targets, scripts, blocks, symbols, and assets.
- Batch operations and semantic previews that minimize unnecessary tool round-trips.
- Deterministic code for mechanical work; AI reasoning reserved for decisions that need it.
- Bounded outputs, explicit compatibility information, actionable errors, and verifiable results.

The target is **editor-equivalent outcomes**, not a large tool count or a brittle imitation of editor UI automation. Scratch, TurboWarp, and PenguinMod differences must be represented explicitly.

## Architecture direction

The maintained implementation is a modular Python package. The historical Scratch MCP.py single-file implementation is a compatibility reference while functionality is migrated and tested. A single-file bundle may remain as an optional convenience distribution, but it is not a source-of-truth requirement and must not constrain the architecture.

The repository is currently transitional: a substantial legacy implementation remains, while selected v5 components have been extracted into src/scratch_mcp/. New functionality should be developed in modular, independently testable components and integrated through thin MCP-facing adapters.

## Core principles

- **Capability completeness:** measure features by editor-visible outcomes and evidence, not the number of MCP tools.
- **Format fidelity:** preserve unknown and editor-specific project data unless the user explicitly requests its removal.
- **Safe by default:** central path and archive authorization, bounded resources, controlled network access, isolated execution, and recoverable edits.
- **Honest compatibility:** distinguish Scratch, TurboWarp, PenguinMod, and built-in VM support; never imply parity without tests.
- **AI ergonomics:** semantic operations, compact context, stable references, batch edits, preview-before-commit, and concise machine-readable results.
- **Runtime correctness:** static validation is not proof of runtime behavior; use matching real runtimes for runtime claims.
- **Reproducible engineering:** tests, dependency pins, documented decisions, and reviewable Git history.

## Current repository

- main preserves the original v4.0.0 single-file upload.
- v5-foundation contains the recovered v5 foundation and its development history.
- v5-next is the current working branch for the clarified product direction and next engineering steps.

The v5 foundation preserves the original 59-tool / 7-resource interface while adding modular components, security foundations, regression checks, and a portable bundle builder. Those counts describe the compatibility surface, not the final product limit.

## Development workflow

1. Work on feature branches from the active development line.
2. Read docs/SESSION_HANDOFF.md before starting and update it before ending a substantial session.
3. Add focused tests with every behavior change.
4. Keep the original v4 implementation as a reference until its behavior has been migrated and verified.
5. Do not merge major changes until compatibility, safety, and relevant runtime checks pass.

## Documentation

- Product vision: docs/PRODUCT_VISION.md
- Architecture: docs/ARCHITECTURE.md
- Editor parity: docs/EDITOR_PARITY.md
- Security model: docs/SECURITY_MODEL.md
- Roadmap: docs/ROADMAP.md
- Test strategy: docs/TEST_STRATEGY.md
- Session handoff: docs/SESSION_HANDOFF.md
- Development log: docs/DEVELOPMENT_LOG.md
