# Product Vision

## Mission

Scratch MCP exists to let an AI operate on Scratch-family projects as a capable project editor and engineering assistant—not merely answer questions about project JSON.

The AI should be able to understand an existing project, make precise changes, create new content, verify behavior, diagnose failures, and deliver a working project file. It should do this through structured tools rather than brittle text substitutions or uncontrolled desktop automation.

## Product promise

For a project the user has authorized, the system should support the full lifecycle:

1. **Discover:** identify project format, editor/runtime assumptions, assets, scripts, symbols, extensions, and constraints.
2. **Understand:** explain scripts, trace data and broadcasts, map sprite interactions, inspect assets, and identify dependencies.
3. **Create:** build projects, sprites, scripts, custom blocks, variables, lists, broadcasts, costumes, sounds, and supporting assets.
4. **Edit:** perform targeted changes while preserving unrelated project data and editor-specific metadata.
5. **Validate:** detect structural errors, compatibility issues, missing assets, malformed block graphs, and unsupported features.
6. **Run:** execute against the appropriate Scratch/TurboWarp/PenguinMod runtime where available.
7. **Debug:** inspect state, reproduce bugs, pause/step where supported, trace execution, and compare expected with actual behavior.
8. **Optimize:** find real performance, complexity, size, and maintainability opportunities without silently changing semantics.
9. **Deliver:** create backups, produce diffs/reports, package projects, and explain exactly what changed.

## Design constraints

- The target artifact is the project, not a particular editor UI. Prefer well-defined project-format operations when they preserve editor semantics. Use editor/runtime adapters when file-level editing is insufficient.
- Source code should be modular and testable.
- A deterministic build should generate a single-file distribution for constrained upload workflows. The generated file must never become the source of truth.
- Preserve original files and unknown fields by default. Never silently discard editor-specific data.
- Separate static validation from runtime verification. A static pass is not proof that a project behaves correctly.
- Model editor differences explicitly. Scratch, TurboWarp, and PenguinMod are related but not interchangeable.
- Treat projects as untrusted input. They may contain malformed data, hostile extensions, resource-exhausting content, or misleading metadata.
- Keep user approval separate from a model-provided boolean. High-impact actions must use the host's actual approval mechanism or a clearly defined interactive confirmation.

## Definition of editor-level

Parity is measured by user-visible outcomes, not by the number of tools. If a user can perform an operation in a supported editor and the project format/runtime exposes a safe, reliable way to accomplish it, Scratch MCP should provide an equivalent capability or clearly document why it cannot.

Core editor domains:

- Project creation, loading, saving, metadata, conversion, and packaging.
- Stage and sprite creation, deletion, duplication, properties, ordering, and interactions.
- Complete block/script construction, editing, connection, movement, mutation, comments, and deletion.
- Variables, lists, broadcasts, monitors, custom procedures, and project state.
- Costume/backdrop design and editing, including vector and bitmap workflows.
- Sound import/export, waveform editing, effects, and metadata.
- Official and editor-specific extensions, with strict security boundaries.
- Runtime configuration, execution, input, snapshots, debugging, and testing.
- Asset and project interchange, reports, search, refactoring, and project repair.

## Non-goals unless explicitly added

- Taking over the user's Scratch account, handling passwords, bypassing platform controls, or silently publishing projects.
- Running arbitrary third-party extensions or scripts without an explicit trust decision.
- Claiming full behavioral parity from a partial emulator.
- Removing project content merely because the tool does not understand it.

## Success criteria

- Every advertised feature has an implementation, a support matrix, and automated tests.
- Every mutating workflow has a clear safety policy, preview/diff, recoverable failure behavior, and appropriate backup/transaction semantics.
- Project round-trips preserve content and unknown data.
- Cross-editor fixtures are opened and behavior-tested in matching real runtimes.
- The modular package and generated single-file bundle behave equivalently.
- Security controls are enforced centrally and cannot be bypassed by calling a lower-level tool directly.
