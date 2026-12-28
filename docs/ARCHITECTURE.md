# Architecture

## Source of truth

The maintained implementation is a modular Python package under src/scratch_mcp/. MCP registration is an adapter layer, not the home of business logic.

The repository is currently in a migration state: the historic Scratch MCP.py file still contains most application and editor logic, while selected v5 components have been extracted into independent modules. New work should be modular. Existing behavior should be migrated incrementally with regression tests; do not attempt a risky one-shot rewrite.

A generated single-file distribution is optional. It may be retained for a concrete compatibility or deployment need, but the application architecture, test strategy, and release process must work without it.

## Target layers

### 1. Public MCP interface
- Tool/resource registration and input schemas.
- Consistent response envelopes and error translation.
- AI-facing workflow guides and capability discovery.
- Thin calls into application services; no project-format business logic.

### 2. Application services
- Project lifecycle, editing transactions, validation, asset operations, runtime sessions, diagnostics, testing, and packaging.
- Coordinates authorization, previews, tests, commits, and recovery.
- Uses typed domain objects and explicit compatibility profiles.
- Exposes use-case operations designed around AI tasks, not one tool per internal helper.

### 3. Domain model
- Project, target, script, block, field, input, mutation, asset, symbol, monitor, extension, and runtime configuration models.
- Stable object references and symbol resolution.
- Versioned schemas for Scratch/TurboWarp/PenguinMod differences.
- Unknown fields and raw archive members retained as opaque data unless intentionally changed.

### 4. Format adapters
- SB3, PMP, and sprite3 readers/writers.
- Version-aware JSON and archive handling.
- Lossless preservation of unknown editor metadata and assets.
- Atomic persistence, locking, backups, checkpoints, and cache invalidation owned by one project repository/store.

### 5. Runtime/editor adapters
- Scratch VM, TurboWarp VM, and PenguinMod VM adapters.
- Runtime session lifecycle, input, execution, snapshots, breakpoints, watches, profiling, and screenshots.
- Explicit capability declarations for every adapter.
- Optional editor/browser adapter only for an operation that cannot be accomplished safely through project formats or runtime APIs.

### 6. Asset adapters
- SVG/vector, raster/bitmap, audio, fonts, and other supported asset formats.
- Deterministic transforms, bounded decoding, metadata preservation, and export.
- Separate parsing/validation from editing and serialization.

### 7. Security and platform services
- Central path policy and capability authorization.
- Archive validation and resource budgets.
- Network policy, extension trust, process isolation, and cancellation/timeouts. The screenshot adapter uses host-resolved public IP pins, original-host TLS verification, exact URL/GET routing, redirect rejection, service-worker/WebSocket blocking, and dedicated-worker bootstrap guards. SharedWorker is blocked and persistent Node VM remote extensions fail closed. These controls are screenshot-scoped, not application-wide egress isolation.
- The optional `security/process.py` backend builds a Linux bubblewrap boundary for explicitly opted-in npm rebuild hooks. It separates networked script-free dependency acquisition from offline lifecycle execution and limits the latter to a descriptor-backed writable staging tree plus read-only system paths. The user namespace is mandatory, nested user namespaces are disabled, and the other required namespace flags are explicit rather than relying on bubblewrap's best-effort `--unshare-all` user-namespace behavior. CI runs live bubblewrap tests covering host-home/process masking, cleared environment, read-only system paths, writable staging, and host-loopback network isolation; it also runs a real offline npm rebuild against a minimal local package and verifies its install hook. This proves basic npm lifecycle dispatch but not compatibility with the pinned editor/runtime dependency sets. It is not a VM or a separate host identity; no seccomp policy is installed, the kernel is shared, and Windows AppContainer support remains future work.
- Per-project locks, atomic writes, backups, transaction ownership, audit logs, and recovery.

## Suggested package layout

~~~text
src/scratch_mcp/
  __init__.py
  __main__.py
  cli.py
  config.py
  errors.py
  contracts.py
  capabilities/
    registry.py
    scratch.py
    turbowarp.py
    penguinmod.py
  domain/
    project.py
    targets.py
    blocks.py
    symbols.py
    assets.py
    runtime.py
  formats/
    archives.py
    sb3.py
    pmp.py
    sprite3.py
    schemas/
  services/
    project_service.py
    editing_service.py
    validation_service.py
    refactor_service.py
    context_service.py
    asset_service.py
    runtime_service.py
    test_service.py
    packaging_service.py
  adapters/
    scratch_vm.py
    turbowarp_vm.py
    penguinmod_vm.py
    node_sidecar.py
    svg.py
    raster.py
    audio.py
    packager.py
  security/
    paths.py
    permissions.py
    budgets.py
    network.py
    process.py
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

This is a target, not a mandate to create empty modules. Extract cohesive units only when their boundaries and tests are clear.

## AI-facing tool design

Tool APIs should be designed around useful editor tasks and AI context constraints:

- Prefer a focused semantic operation over requiring the model to read and rewrite raw project JSON.
- Return stable references that can be reused without repeating full objects.
- Support bounded queries, pagination, field selection, and targeted expansion.
- Batch related edits in an all-or-nothing transaction with a semantic preview.
- Separate inspect/plan/authorize/commit for risky operations.
- Return concise structured results with optional detail expansion.
- Make capability and compatibility gaps machine-readable.
- Provide enough diagnostics for recovery without returning huge stack traces or binary payloads.

Do not create redundant tools merely to increase the tool count. A small number of well-designed task operations can expose many deterministic internal capabilities.

## Critical architectural rules

- Tools call services; services call domain logic and adapters. Lower layers never import the MCP SDK.
- One project repository/store owns serialization, locking, atomic persistence, backups, and cache invalidation. On supported POSIX platforms, ProjectStore reads archives from authorized open handles and publishes verified temporary archives using descriptor-relative, no-follow rename; backups use an authorized source handle and exclusive destination creation. On Windows, shared path helpers use native relative NT opens, retained directory handles that deny delete-sharing, handle-relative atomic rename, and handle-based cleanup. Legacy import/export adapters should reuse these input/output primitives rather than reopening authorized paths by name. The audited `.sprite3`, report, SVG, extracted-asset, and WAV outputs use atomic publication; `.sprite3` exports verify ZIP integrity before publishing.
- No direct project write may bypass central authorization and persistence policy. Platform-specific path operations must expose their guarantees explicitly: POSIX descriptor-relative no-follow operations and the native Windows handle-relative backend are distinct implementations. Do not treat the best-effort identity-check fallback on platforms without either backend as equivalent. Project-notes reads/writes use shared authorized-input/atomic-output streams; fingerprint and cached archive reads consume authorized handles; transaction-begin staging copies through an authorized input stream into an exclusive output. Transaction staging directories and runtime roots are created relative to retained parent/root capabilities. On POSIX, remove_tree_in_directory() uses CPython's fd-relative shutil.rmtree only when shutil.rmtree.avoids_symlink_attacks is true; runtime subprocesses use `/proc/self/fd/<fd>` plus an inherited descriptor for cwd. On Windows, recursive cleanup enumerates/removes ordinary child directories through retained native handles opened with FILE_OPEN_REPARSE_POINT; runtime cwd launch retains the complete ancestor handle chain through process creation. Batch snapshots and rollback restore data through authorized input and atomic output streams; unlink_file_in_directory() provides directory-relative deletion for individual batch snapshot files; Python-generated sidecar.js/package.json are published through the retained runtime-root anchor. npm lockfile generation and `npm ci` run in one anchored private staging directory; existing locks are opened no-follow and copied there, while missing locks are generated there and atomically published. After `npm ci`, the full staged node_modules directory is published through `rename_directory_in_directory()` using POSIX descriptor-relative identity-verified rename or Windows handle-relative rename. Node sidecar startup uses the anchored cwd and relative sidecar.js. Cleanup failures are reported and retried when a session remains available. npm lifecycle scripts still run under the server's OS identity; private staging is not an OS sandbox, so same-identity processes/scripts may affect staging or other writable paths. Unsupported non-strict fallback is weaker. No application-wide TOCTOU or process-isolation guarantee is claimed.
- All path-bearing operations, including sidecars, backups, notes, temporary files, imports, exports, and checkpoints, must use the same policy. The migration is incomplete: notes, fingerprints, cached project reads, transaction-begin staging, sidecar/package publication, batch snapshot/rollback data movement, snapshot-file deletion, recursive transaction-directory cleanup, runtime-root creation, and npm/Node cwd selection use shared helpers. npm lockfile generation and npm ci run in an anchored staging tree and the completed node_modules directory is published via relative directory rename. npm scripts remain same-identity code rather than sandboxed processes; runtime-root fallback on unsupported non-strict platforms is weaker by design.
- Directory enumerators constrain glob patterns to one filename component, do not follow symlinked directories or junctions, and authorize each matched regular file beneath the selected root.
- Checkpoint enumeration must authorize each regular child beneath the backup directory and skip symlink/reparse-point entries. External processes must run only from an explicitly authorized project directory or a host-managed runtime root.
- Screenshot network controls are separate from the persistent VM loader. vm_screenshot uses DNS-pinned numeric destinations and browser request controls; vm_load rejects remote HTTP(S) custom extensions until it has an equivalent pinned transport. Dedicated Worker bootstrap preserves classic relative importScripts bases, but worker self.location.href remains the Blob URL; SharedWorker remains disabled pending runtime compatibility evidence.
- The same validation and authorization rules apply to direct tools and transactional tools.
- Runtime sessions and transactions are scoped to an authenticated owner and canonical project. The registry owns separate BuiltinScratchVM and NodeSidecarClient instances, engine selection, synchronization, inactivity expiry, and sidecar disposal for each pair. MCP tools use an SDK-injected Context and ContextVar compatibility proxies so live legacy calls resolve to the bound session. Process-wide default VM objects remain only for CLI/self-test compatibility.
- Owner scope is derived from verified OAuth identity for stateful HTTP calls; arbitrary headers and _meta are ignored. Stdio is process-local. Anonymous/stateless HTTP without verified identity fails closed. The active project is selected per owner and changes only after successful load. Because the frozen v4 surface has no explicit runtime-session selector, an owner has one active VM project at a time; live multi-transport integration tests remain outstanding.
- User authorization is an actual host/user decision, never a model-supplied boolean.
- Every runtime adapter declares supported operations and semantics.
- Long-running tasks support cancellation, deadlines, and bounded output.
- Unknown project fields and archive members survive round-trips unless intentionally changed.
- Static validation, built-in VM simulation, and real-runtime verification are distinct evidence levels.
- Optional bundles are generated from the modular package and run the same tests; the bundle must never be a second hand-maintained implementation.

## Migration strategy

1. Freeze the v4 tool/resource contract and capture representative behavior.
2. Fix high-risk correctness and security defects in the compatibility layer while tests are added.
3. Extract shared primitives and services behind compatibility wrappers.
4. Move MCP registration to thin modules and route each tool to a service.
5. Migrate one editor domain at a time: project/archive, targets/state, blocks, assets, runtime, analysis, packaging.
6. Run the same behavior tests against legacy and modular paths until each domain is equivalent.
7. Retire legacy code only after its behavior is migrated, documented, and covered by tests.
