# Architecture

## Source of truth

The maintained implementation will be a modular Python package under src/scratch_mcp/. A build step will generate the portable single-file distribution. The single-file artifact exists for constrained upload workflows; it is not the architecture and must not be hand-edited.

This retains the historic ChatGPT upload workflow while making the project maintainable and testable.

## Proposed layers

### 1. Public MCP interface
- Tool/resource registration and schemas.
- Consistent response envelopes and error translation.
- AI-facing workflow guides and capability discovery.
- No business logic or direct file manipulation.

### 2. Application services
- Project lifecycle, editing transactions, validation, asset operations, runtime sessions, diagnostics, and packaging.
- Coordinates authorization, previews, tests, and commits.
- Uses typed domain objects and explicit compatibility profiles.

### 3. Domain model
- Project, target, script, block, field, input, mutation, asset, symbol, monitor, extension, and runtime configuration models.
- Stable IDs and symbol resolution.
- Versioned schemas for Scratch/TurboWarp/PenguinMod differences.
- Unknown fields and raw archive members retained as opaque data unless intentionally changed.

### 4. Adapters
- SB3/PMP/.sprite3 ZIP readers and writers.
- Scratch VM, TurboWarp VM, and PenguinMod VM adapters.
- SVG, raster image, audio, font, and packaging adapters.
- Optional editor/browser adapter only for workflows that cannot be accomplished safely through project formats or runtime APIs.

### 5. Security and platform services
- Central path policy and capability authorization.
- Resource budgets and cancellation/timeouts.
- Process isolation and network policy.
- Atomic writes, locks, backups, checkpoints, cache invalidation, and structured audit logs.

## Suggested package layout

~~~text
src/scratch_mcp/
  __init__.py
  project_index.py
  pseudocode.py
  __main__.py
  cli.py
  config.py
  errors.py
  security/
    paths.py
    permissions.py
    budgets.py
    network.py
    process.py
  formats/
    zip_archive.py
    sb3.py
    pmp.py
    sprite3.py
    schemas/
  domain/
    project.py
    targets.py
    blocks.py
    symbols.py
    assets.py
    capabilities.py
  services/
    project_service.py
    editing_service.py
    validation_service.py
    refactor_service.py
    context_service.py
    asset_service.py
    test_service.py
  adapters/
    scratch_vm.py
    turbowarp_vm.py
    penguinmod_vm.py
    node_sidecar.py
    svg.py
    raster.py
    audio.py
    packager.py
  tools/
    project_tools.py
    block_tools.py
    asset_tools.py
    runtime_tools.py
    analysis_tools.py
    resource_tools.py
  testing/
    fixtures/
    conformance/
tests/
docs/
~~~

The layout is a direction, not a requirement to create empty modules. Extract cohesive, testable units incrementally.

## Critical architectural rules

- Tools call services; services call adapters. Lower layers never import the MCP SDK.
- One project repository/store owns serialization, locking, atomic persistence, and cache invalidation.
- No direct project write may bypass the transaction/persistence policy.
- The same validation and authorization rules apply to direct tools and batch/transaction tools.
- Runtime sessions are explicit objects scoped to a client and project; no shared implicit global VM.
- Every runtime adapter declares supported operations and semantics.
- Long-running tasks support cancellation, bounded output, and deadlines.
- The single-file build must contain no duplicate hand-maintained implementation.
- Modular and bundled distributions must run the same test suite.

## First production extraction

`src/scratch_mcp/project_index.py` now owns the semantic project-index
algorithm used by project context, trace, script explanation, and impact
analysis. It accepts a renderer factory as a dependency rather than importing
the compatibility server, so the module remains independent of MCP
registration and can be unit-tested directly.

The legacy server keeps its existing `_build_project_index()` entry point.
When the modular package is available, that entry point delegates to the
extracted implementation; its previous in-file implementation remains as a
compatibility fallback for users who run the legacy script without the
repository's `src/` tree. The portable single-file builder embeds the new
module as well. Regression tests compare the extracted and fallback outputs
against the same project data.

## Pseudocode renderer extraction

`src/scratch_mcp/pseudocode.py` now owns the built-in pseudocode renderer,
opcode display templates, dropdown-menu catalog, and single-pass slot
substitution logic. The module accepts Scratch project dictionaries and does
not depend on file persistence or MCP registration.

The compatibility server retains its previous renderer as a fallback, then
selects the modular renderer whenever the package is available. The semantic
project index continues to use the same renderer contract. Dedicated tests
cover representative standard opcodes, unknown extension blocks, dropdown
catalogs, and the single-pass rule that prevents inserted literal text from
being interpreted as another template placeholder.


## Semantic diff engine extraction

`src/scratch_mcp/semantic_diff.py` now owns the built-in semantic comparison
pipeline: project extraction, script/comment matching, collapsed line diffs,
project-to-project comparison, HTML rendering, and variable/list analysis and
cleanup helpers. Its core comparison API accepts decoded project dictionaries
and performs no archive I/O.

The compatibility server retains the original implementations as private
fallbacks and keeps the historical function names as adapters. The adapter
loads projects through `ProjectStore` and injects the existing pseudocode,
monitor-label, TurboWarp-configuration, and extension-name helpers. Tests
compare modular and fallback results using real temporary `.sb3` archives,
and the portable bundle embeds the new module.


## Similarity engine extraction

\`src/scratch_mcp/similarity.py\` now owns starter-template filtering, weighted
script fingerprints, costume/sound asset fingerprints, exact and fuzzy script
matching, Jaccard asset similarity, and deterministic pairwise scoring. It
operates only on already-extracted semantic project data; it does not scan
folders, open archives, format reports, or register MCP tools.

The compatibility server retains archive loading, folder discovery, load-error
reporting, and JSON/text/CSV/HTML output. Its existing similarity entry point
delegates the pure fingerprint and scoring work to the new module, while the
previous in-file implementation remains available as a fallback. Regression
tests compare modular and legacy reports across all supported formats, include
an unreadable archive, and verify the portable single-file bundle embeds the
same engine.
