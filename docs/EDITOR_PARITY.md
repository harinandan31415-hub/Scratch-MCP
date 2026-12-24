# Editor Parity Matrix

This matrix defines the coverage target. “Present” means a corresponding v4.0.0 tool or implementation exists; it does not imply exhaustive or bug-free parity. “Partial” means only some workflows are covered. “Planned” means no complete implementation is established in the inspected baseline. Each row must eventually have fixture-based tests.

| Editor domain | v4.0.0 baseline | Target capability |
|---|---|---|
| Project create/read/save | Present | Round-trip fidelity, format detection, project metadata, safe save/recovery |
| Scratch 3 / SB3 archive | Present | Strict ZIP validation, preservation of unknown members/metadata |
| PenguinMod / PMP | Partial | Version-aware format handling and real PenguinMod fixture coverage |
| Sprite / Stage CRUD | Present | Full property coverage, duplication/import/export, ordering, layer semantics |
| Block construction | Present | Complete opcode/schema coverage, typed inputs, mutation support |
| Block editing | Present | Full operation set with stable IDs, exact diffs, conflict detection |
| Scripts and layout | Present | Editor-equivalent positioning and comment workflows where format permits |
| Variables / lists / broadcasts | Present | Full scope/visibility/monitor semantics and edge-case correctness |
| Custom procedures | Present | Complete argument/mutation editing, prototypes, warp semantics, safe rename/delete |
| Costumes / backdrops | Partial | Full SVG plus raster/bitmap editing, import/export, transforms and layers |
| Sound assets | Partial | Import/export plus waveform operations, effects, trim, fade, normalize, metadata |
| Text/font assets | Partial | Font embedding and runtime/editor compatibility |
| Extensions | Partial | Catalog/metadata management, compatibility detection, secure custom-extension policies |
| Runtime settings | Partial | Versioned TurboWarp/PenguinMod settings with validation and preservation |
| Execution | Partial | Matching real runtime per editor, deterministically controlled sessions |
| Debugging | Partial | Runtime-specific state inspection, trace, breakpoints/stepping where supported |
| Tests | Partial | Reusable test fixtures, assertions, event simulation, cross-runtime regression |
| Screenshots/rendering | Partial | Deterministic render capture, safe network policy, visual regression |
| Packaging | Partial | Runtime-specific package targets and reproducible builds |
| Project search/analysis | Present | Semantic search, dependency graph, impact analysis, explainability |
| Refactoring/cleanup | Present | Safe previews, exact change reports, reversible transactions |
| Recovery/checkpoints | Present | Durable snapshots, retention, integrity checks, restore verification |
| AI context | Present | Structured context, stable references, change-aware cache, token-efficient explanations |

## Required feature acceptance checklist

A feature is not complete merely because a tool exists. It must satisfy:

1. Correct behavior for Scratch, TurboWarp, PenguinMod, or a documented subset.
2. Clear input schema, validation, bounds, and useful errors.
3. Preservation of unrelated project data.
4. Preview/diff for destructive or broad changes.
5. Transactional or atomic write behavior.
6. Unit tests plus at least one realistic project fixture.
7. Runtime verification where behavior depends on an editor/runtime.
8. Security review if it reads paths, writes files, loads media, uses network, or executes code.
9. Documentation describing compatibility, limitations, and examples.
10. An AI workflow that makes the operation discoverable and difficult to misuse.

## Parity policy

Use capabilities, not a single global “supported” boolean. An opcode may be valid in PenguinMod but not Scratch; a VM feature may work in TurboWarp but not in the built-in Python VM. Responses must report the selected target and any capability gaps.
