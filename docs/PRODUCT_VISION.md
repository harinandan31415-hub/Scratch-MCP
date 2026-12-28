# Product Vision

## Mission

Scratch MCP exists to let an AI operate on Scratch-family projects as a capable project editor and engineering assistant—not merely answer questions about project JSON.

The goal is to let AI perform **everything a user can meaningfully do through the Scratch, TurboWarp, and PenguinMod editors** on supported projects. This includes project structure, code, assets, editor metadata, extensions, runtime configuration, execution, debugging, testing, and packaging.

The system should achieve those outcomes through reliable project-format operations and matching runtime/editor adapters, rather than depending on brittle desktop UI automation.

## Product promise

For a project the user has authorized, Scratch MCP should support the complete lifecycle:

1. **Discover:** identify format, editor/runtime assumptions, assets, scripts, symbols, extensions, capabilities, and constraints.
2. **Understand:** explain scripts, trace data and broadcasts, map sprite interactions, inspect assets, and identify dependencies.
3. **Create:** build projects, sprites, scripts, custom blocks, variables, lists, broadcasts, costumes, sounds, and supporting assets.
4. **Edit:** perform precise and broad changes while preserving unrelated project data and editor-specific metadata.
5. **Validate:** detect structural errors, compatibility issues, missing assets, malformed block graphs, invalid media, and unsupported features.
6. **Run:** execute against the appropriate Scratch/TurboWarp/PenguinMod runtime where available.
7. **Debug:** inspect state, reproduce bugs, pause/step where supported, trace execution, and compare expected with actual behavior.
8. **Optimize:** identify real performance, complexity, size, and maintainability opportunities without silently changing semantics.
9. **Deliver:** create backups, produce diffs and reports, package projects, and explain exactly what changed.

## What everything means

The target is editor-equivalent outcomes across all three editor families, including:

- Project creation, loading, saving, metadata, conversion, and packaging.
- Stage and sprite creation, deletion, duplication, properties, ordering, and interactions.
- Complete block/script construction, editing, connection, movement, mutation, comments, and deletion.
- Variables, lists, broadcasts, monitors, custom procedures, and project state.
- Costume/backdrop creation and editing, including vector and bitmap workflows.
- Sound import/export, waveform editing, effects, and metadata.
- Font and other supported asset management.
- Official and editor-specific extensions, with explicit trust boundaries.
- Runtime settings, execution, input simulation, snapshots, debugging, and testing.
- Asset/project interchange, reports, search, refactoring, repair, and recovery.

A feature is not complete merely because one operation works on one sample. Its supported formats, editor versions, edge cases, and limitations must be explicit and tested.

## AI efficiency is a first-class requirement

Token efficiency and execution efficiency are product requirements, not later optimizations.

- **Retrieve only what is relevant.** Provide bounded overview, script, state, dependency, asset, and diagnostic views instead of defaulting to full-project dumps.
- **Use stable references.** Return compact IDs and paths for targets, scripts, blocks, variables, lists, broadcasts, procedures, and assets so later calls do not repeat large payloads.
- **Batch mechanical work.** Support multi-operation plans and transactions so related edits do not require one tool call per low-level mutation.
- **Return semantic results.** Prefer concise diffs, changed-object summaries, test evidence, and actionable errors over repeated raw JSON.
- **Make workflows discoverable.** Tool descriptions, guides, capability queries, and examples should teach the AI the safest efficient sequence.
- **Avoid unnecessary reasoning.** Use deterministic algorithms for parsing, lookup, serialization, graph operations, validation, and repetitive transformations.
- **Control resource use.** Bound file reads, graph traversal, response size, runtime work, and analysis cost; support pagination and focused expansion.
- **Keep results verifiable.** Report what was changed, what was tested, which engine was used, and what remains uncertain.

The goal is not to minimize tool calls at any cost. It is to minimize total work and context while preserving correctness, inspectability, and user control.

## Design constraints

- The project file and its runtime behavior are the target artifacts—not the editor UI.
- The modular Python package is the source of truth.
- The historical single-file implementation is a migration/compatibility reference. A generated single-file build is optional and must not dictate architecture.
- Preserve original files and unknown fields by default.
- Separate static validation from runtime verification.
- Represent Scratch, TurboWarp, and PenguinMod differences explicitly through versioned capability profiles.
- Treat all project files, media, extensions, and external runtimes as untrusted inputs.
- Keep user approval separate from model-provided arguments or booleans. High-impact operations require an actual authorization path.

## Definition of editor-level

Parity is measured by user-visible outcomes, not by tool count. If a supported editor exposes an operation and the project format or runtime provides a safe, reliable way to accomplish it, Scratch MCP should provide an equivalent capability or clearly explain the remaining limitation.

Every capability should identify:
- Target editor and supported version/range.
- Project-format operation, runtime operation, or external adapter used.
- Required data, fields, mutations, and asset formats.
- Side effects and compatibility constraints.
- Whether the operation is read-only or mutating.
- Preview, rollback, and authorization requirements.
- Automated tests and real-runtime evidence.

## Non-goals unless explicitly added

- Taking over the user's Scratch account, handling passwords, bypassing platform controls, or silently publishing projects.
- Running arbitrary third-party extensions or scripts without an explicit trust decision.
- Claiming full behavioral parity from a partial emulator.
- Removing project content merely because the tool does not understand it.
- Keeping the application in a single source file for upload convenience.

## Success criteria

- The capability registry and parity matrix cover the meaningful editor operations of Scratch, TurboWarp, and PenguinMod.
- Every advertised feature has an implementation, a support declaration, and automated tests.
- Every mutating workflow preserves unrelated data and has appropriate preview, authorization, backup, and recovery semantics.
- Project round-trips preserve content and unknown data.
- Cross-editor fixtures are opened and behavior-tested in matching real runtimes where behavior depends on an engine.
- AI workflows are measurable for context size, calls, latency, and success rate—not just raw feature count.
- The modular implementation is independently installable and testable. Optional bundles are generated from it, never maintained separately.
