# Roadmap

## Product north star

Enable AI to achieve the full range of meaningful editor outcomes available in Scratch, TurboWarp, and PenguinMod, while minimizing context size, unnecessary tool calls, execution cost, and risk of project damage.

Measure progress by **capability coverage, correctness, compatibility evidence, safety, and AI efficiency**—not by the number of tools.

The modular Python package is the source of truth. A single-file build is optional and must not constrain development.

## Stage 0 — Preserve the recovered baseline

**Status: foundation present**

- Keep main as the original v4.0.0 upload.
- Preserve v5-foundation and its 82 commits of work beyond the original main head.
- Keep the frozen 59-tool / 7-resource v4 contract and existing regression workflow.
- Use v5-next for the clarified product direction and subsequent work.

**Exit:** original behavior remains inspectable and the recovered v5 foundation remains reproducible.

## Stage 1 — Correctness, data integrity, and security

**In progress — the parent checkpoint 37dae4b passed its full three-job CI (195 Ubuntu tests, Windows filesystem/AppContainer security, and pinned runtime dependency installation/import). A new connection-pinned Scratch VM worker bridge and real sidecar load probe are now added on top; fresh current-head CI is required before treating this checkpoint as validated.**

- [x] Fix project_edit staging under strict workspace mode; stage beside the authorized source and clean failed initialization.
- [x] Ensure transaction initialization failure cannot leave registered sessions or temporary files behind.
- [x] Serialize commits per project. Perform optimistic fingerprint verification and replacement within the same per-project critical section.
- [x] Make automatic/manual backup names collision-resistant and verify copied bytes.
- [x] Add focused strict-workspace, concurrent-commit, and backup-integrity regression tests.
- [x] Harden folder-based project enumeration: reject path-bearing filename patterns, skip symlink/junction traversal, and authorize matched files beneath the selected folder.
- [x] Authorize checkpoint-list entries beneath the backup directory; skip symbolic links and Windows reparse-point entries.
- [x] Run sb2gs decompilation from the authorized source project's parent; keep other external-process working directories explicitly authorized or host-owned.
- [x] Add no-follow archive reads, same-directory atomic ProjectStore publication, and exclusive SHA-256-verified backup creation using POSIX descriptor-relative and native Windows handle-relative helpers.
- [x] Add path-swap regressions for ProjectStore load/save, notes read/write, fingerprint/cached project reads, transaction-begin staging, batch snapshot/rollback, directory-relative snapshot-file deletion, and recursive transaction-directory cleanup.
- [x] Prove a failed supplied commit-test suite leaves the transaction and staged archive intact and allows a later successful commit. Test added in 014e498 and passed in both Ubuntu compatibility jobs (188 tests each; push run 52056209398 and PR run 52056212686).
- [x] Make recursive transaction cleanup parent-anchor-relative: POSIX uses shutil.rmtree(..., dir_fd=...) only with CPython's symlink-attack-resistant fd implementation; Windows enumerates and deletes children by retained native handles and never traverses reparse points. Cleanup errors remain observable and retryable where a session exists.
- [x] Create and authorize the host-managed runtime root using descriptor-relative POSIX or native Windows directory-handle traversal; publish sidecar.js/package.json through the same retained root anchor.
- [x] Anchor npm lockfile generation, npm ci, and Node sidecar startup to the retained runtime directory: POSIX passes `/proc/self/fd/<fd>` through exec; Windows retains the full ancestor handle chain until process creation returns. Strict mode fails closed without a safe cwd mechanism; non-strict modes preserve the pathname fallback.
- [x] Generate missing package-lock.json files in a random private staging directory; open the generated lockfile without following links and atomically publish it through the retained runtime-root anchor.
- [x] Run npm ci in the same anchored staging directory so it reads the staged lockfile and creates node_modules away from the live runtime root; publish the completed dependency tree by relative directory rename after safe removal of the previous tree. POSIX verifies source/destination directory identity; Windows renames an opened directory handle.
- [x] Disable npm package lifecycle scripts during `npm ci` by default with `--ignore-scripts`; allow them only through the host-only `SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1` startup setting and report the selected policy from `vm_setup_sidecar`.
- [x] Evaluate OS-level isolation options and implement the optional Linux bubblewrap backend for explicitly enabled npm lifecycle hooks. It uses a separate offline `npm rebuild` phase, an explicit filesystem view, network/PID/user namespaces, a cleared environment, and capability dropping; this is a bounded sandbox, not a VM or complete host-kernel boundary.
- [x] Add a required Linux CI smoke test that executes the production-built command through real bubblewrap. It verifies host-home/process masking, environment clearing, read-only system mounts, writable staging, and host-loopback network isolation. The backend now requires the user namespace explicitly and disables nested user namespaces.
- [x] Run a real `npm rebuild --offline` inside bubblewrap against a minimal local package and verify that its actual `install` hook executes and writes to the staged package.
- [x] Verify sandboxed setup against the pinned Scratch VM, TurboWarp Packager, PenguinMod, and optional Playwright dependency sets. Push run [51944456826](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51944456826) and PR-synchronize run [51944462482](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51944462482) passed the pinned dependency install and import smoke test under Linux bubblewrap.
- [x] Implement the opt-in Windows AppContainer backend for npm lifecycle hooks. It uses no declared capabilities, a cleared host environment, explicit file/directory grants, a private inherited-read-only npm runtime copy, a writable dependency staging tree, a bounded Job Object, and serialized ACL grant/restore lifetimes across threads and server processes. Native integration coverage exercises npm's install hook, child Node execution, denied host-file access, denied writes outside the package tree, and loopback-network denial. Push run [51944456826](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51944456826) and PR-synchronize run [51944462482](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51944462482) both passed the native Windows integration job.
- [x] Implement native Windows handle-relative/reparse-point protection for the shared path helpers. Strict Windows workspace mode fails closed if this backend is unavailable; platforms without either native backend retain a best-effort fallback.
- [x] Replace model-controlled approval booleans as authorization with a host-owned exact-URL trust policy; model fields express intent/filtering only.
- [x] Enforce screenshot extension HTTP(S) policy at the connection boundary: resolve and validate the complete DNS answer set, dial a pinned public IP, preserve the original TLS identity, allow exact trusted GET URLs only, and reject redirects.
- [x] Restrict screenshot browser egress: block service workers and WebSockets, disable WebRTC/WebTransport/EventSource, recursively guard dedicated workers, and block SharedWorker.
- [ ] Add an equivalent connection-pinned transport to the persistent Node VM before enabling remote extension loads there; it currently fails closed.
- [x] Bind project-edit transactions to authenticated owner scopes and isolate VM/Node runtime sessions by authenticated owner plus canonical project path. Pathless VM controls resolve only the owner's active project; process-default VMs remain only for CLI/self-test compatibility.
- [x] Bind stateful VM tools and project-edit test runs to SDK-injected request context; use ContextVar-backed VM/sidecar proxies and per-session engine selection.
- [x] Activate a project only after successful load; prune/evict idle sessions without closing one that is currently in use. Push/PR CI passed 165 Ubuntu tests and the Windows filesystem suites.
- [x] Add authenticated MCP multi-client Streamable HTTP integration coverage over the SDK's ASGI transport: two verified owners load the same project into independent VMs, interleave controls, switch one owner to a second project, reconnect the same principal, and dispose the other owner's session without cross-client leakage.
- [x] Add overlapping/concurrent-request stress coverage: two verified MCP clients execute VM steps simultaneously behind a thread barrier, and each worker asserts its ContextVar resolves to its own owner/project/VM. Push CI run 51769332421 passed the 166-test suite.
- [x] Compare the live authenticated MCP `tools/list` and `resources/list` surfaces—including tool descriptions and parameter/required-field schemas—with the frozen v4 baseline. The authenticated Streamable HTTP test normalizes only SDK docstring indentation and otherwise checks exact descriptions, tool property/required sets, and resource metadata; the 186-test Ubuntu suite passed on current code commit `6802f77`.
- [x] Verify through the real authenticated MCP transport that an invalid project load returns an error without replacing the caller's previous active project or affecting the other client's project; included in the 186-test Ubuntu suite on `6802f77`.
- [ ] Add the remaining adversarial, interruption, rollback, and cross-client integration tests.

**Exit:** no known transaction data-loss race; workspace enforcement works for every file path; risky extension actions require real authorization; session isolation has tests.

## Stage 2 — Complete modular application architecture

- Keep the old single-file implementation as a frozen compatibility reference during migration.
- Move MCP registration into thin interface modules.
- Extract project persistence, transactions, block editing, target/state management, asset operations, runtime sessions, diagnostics, and packaging into cohesive services.
- Define typed domain objects and versioned editor capability profiles.
- Route legacy tool names through compatibility adapters to the new services.
- Add parity tests that run the same fixtures against legacy and modular implementations.
- Remove duplicate fallback implementations only after equivalent behavior is demonstrated.

**Exit:** the modular package can run the full server and implement migrated capabilities without importing or executing the monolithic script.

## Stage 3 — Capability registry and editor parity inventory

- Enumerate meaningful operations exposed by Scratch, TurboWarp, and PenguinMod editors.
- Build a versioned machine-readable capability registry by editor, version, format, opcode, field, input, mutation, asset type, and runtime feature.
- Audit every block opcode and its serialization semantics, including extension-specific blocks.
- Record support level, known limitations, tests, and runtime evidence for every capability.
- Map missing or partial areas to specific implementation tasks.

**Exit:** every target editor domain has a traceable capability inventory; no feature is called complete without evidence.

## Stage 4 — Complete project editing capabilities

- Complete project, Stage, sprite, layer, variable, list, broadcast, monitor, comment, and custom-procedure operations.
- Complete block construction, mutation, connection, movement, deletion, cloning, and refactoring semantics.
- Complete SVG/vector and raster/bitmap costume workflows.
- Expand sound workflows, waveform operations, metadata, and supported formats.
- Complete font and asset interchange workflows.
- Preserve unknown project and editor metadata during every supported operation.

**Exit:** all inventoried project-format/editor operations are implemented or have an explicit documented limitation.

## Stage 5 — Runtime, debugging, and behavioral verification

- Make Scratch, TurboWarp, and PenguinMod runtime adapters explicit and independently testable.

- Add a persistent Node VM extension-worker adapter for the pinned Scratch VM 5.0.300 build, including deterministic worker-thread cleanup before replacing a loaded VM. Keep public vm_load fail-closed until the end-to-end pinned-worker CI probe passes; then require the host-only SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER=1 opt-in.  The adapter verifies the installed adjacent dist/node/extension-worker.js bundle and its dispatch markers, accepts only ./extension-worker.js, and implements its worker handshake through worker_threads.
- Fetch only exact, host-approved HTTP(S) extension script URLs through connection-time numeric IP pins. Preserve the URL Host header and TLS hostname verification; reject redirects, non-200 responses, unsupported content encodings/types, unlisted URLs, invalid pins, and oversized scripts. The extension-script transport is separate from the screenshot browser transport.
- Run extension JavaScript in a restricted node:vm context exposing only the Scratch extension registration enums/API and timers. Do not expose Node process, require, fetch, or other ambient network APIs. This is not an OS process sandbox; the bridge does not claim protection against V8/Node sandbox escapes. Relative importScripts and extension-owned API/network requests remain unsupported unless separately designed and tested.
- Keep PenguinMod custom remote extensions disabled. Its URL rewriting, content hashing, worker/iframe/unsandboxed selection, and dispatch lifecycle require an independent engine-specific bridge.
- Replace process-global runtime state with client/project-scoped sessions. **Implemented on v5-next:** owner/project registry, per-session built-in VM and Node sidecar, context-local compatibility proxies, active-project routing, bounded lifecycle, and cleanup. Authenticated Streamable HTTP/ASGI integration covers owner/project switching, reconnect, disposal, and overlapping VM calls across two verified clients. Real-network deployment and matching real-runtime conformance remain.
- Expand deterministic input simulation, stepping, state snapshots, breakpoints, watches, profiling, and screenshots where each engine supports them.
- Build a real-runtime conformance suite for representative projects.
- Define the built-in Python VM's supported opcode/semantics matrix; never present it as a complete replacement for real runtimes.
- Test runtime configuration, extensions, packaging, and rendering against matching versions.

**Exit:** runtime claims are backed by real-engine evidence and clear compatibility declarations.

## Stage 6 — AI-native efficiency and reliability

- Standardize compact response envelopes, error codes, stable references, and detail expansion.
- Improve focused context retrieval, pagination, caching, dependency tracing, and change-aware indexing.
- Add high-level plans that declare read/write scope, impact, risk, and verification requirements.
- Make batch edits atomic, inspectable, resumable where safe, and reversible.
- Generate test plans from project structure while never inventing expected results.
- Measure tokens, tool calls, latency, memory, and success rate for representative AI tasks.
- Optimize only against benchmarks so context reduction does not hide essential information.

**Exit:** common multi-step tasks use fewer redundant calls and less context without reducing correctness.

## Stage 7 — Distribution and release engineering

- Provide a normal installable Python package with declared dependencies and supported-version policy.
- Pin optional Node dependencies and retain lockfiles.
- Add Windows and Linux CI, package-install tests, security scans, and release checks.
- Publish versioned releases, migration notes, capability matrices, changelog, and recovery instructions.
- Keep single-file generation only as an optional convenience target if it continues to provide value.

**Exit:** reproducible installation and upgrades work without relying on a single-file upload workflow.

## Immediate task order

1. Validate the new connection-pinned Scratch VM worker bridge on the current v5-next head while public vm_load remains disabled. Required evidence: Ubuntu regression/source-contract tests, Windows security jobs, installed-package verification of the real Node worker bundle, and the end-to-end sidecar .sb3 load/redirect/failure-cleanup probe. Do not count the parent head's green CI as validation of this new code.
2. Expand adversarial transport coverage for redirects, invalid pins, malformed/oversized responses, unsupported worker paths, and HTTP/TLS hostname behavior. Keep host trust and explicit URL selection as separate requirements.
3. Check compatibility against representative trusted Scratch extensions. Document the current intentional limits: no extension-owned network APIs, no relative importScripts, and no claim of OS-level isolation for the Node VM context.
4. Implement a separate, independently reviewed PenguinMod worker bridge before considering any remote PenguinMod custom extension support. Keep that path fail-closed.
5. Continue screenshot worker conformance and adversarial/interruption/rollback coverage, then proceed with modular persistence/editing extraction and the capability registry.

Every task should be a small reviewed change with tests. Do not begin a broad rewrite or add low-value tools while these foundational guarantees are missing.
