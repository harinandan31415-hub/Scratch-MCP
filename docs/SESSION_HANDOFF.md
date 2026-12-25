# Session Handoff

Last updated: 2026-12-25

## Product objective

Enable AI to perform the full range of meaningful operations available in the Scratch, TurboWarp, and PenguinMod editors on their projects, while keeping AI context, tool round-trips, execution time, and risk of data loss low.

The modular Python package is canonical. The historic single-file implementation is a compatibility reference during migration; single-file generation is optional, not a product constraint.

## Branch and repository state

- Current working branch: v5-next at 19e893139ecb7c975b1c9a0ab2e10cd83460c5b75d9036b870828933970cf2aa.
- Base: v5-foundation at 37a2fa00439a73ce46ff3c9131d29f903c946d51.
- main remains the original v4.0.0 upload.
- v5-foundation contains the recovered v5 work and its commit history.
- v5-next currently updates README.md, PRODUCT_VISION.md, ARCHITECTURE.md, and ROADMAP.md to reflect the clarified objective.
- Strict-workspace transaction staging and initialization cleanup are covered by regression tests and passed on commit ce2433c.
- Runtime sidecar child paths are containment-checked beneath the runtime root; commit 28730e0 passed Actions runs 51730670766 (push) and 51730677780 (PR synchronize), with 88 tests and the full v4/bundle gates passing.
- Custom extension registration and runtime loading require exact host-owned URL trust configured outside model/tool arguments; commit f860313 passed Actions runs 51731144782 (push) and 51731150865 (PR synchronize), with 92 tests and the full v4/bundle gates passing.
- Commit 362645 restored the original vm_load and vm_screenshot descriptions after the frozen v4 source-contract test detected metadata drift; Actions runs 51731493572 (push) and 51731501313 (PR synchronize) passed with 92 tests and all v4/bundle gates.
- Test-first commit 4ddc273 added strict-workspace regressions for recursive scans following an external directory symlink and filename patterns escaping the selected folder; Actions run 51732432126 reproduced exactly those two failures (94 tests run).
- Fix commit 19e8931 adds a shared folder scanner used by batch diffs and both similarity implementations. It accepts filename-only glob patterns, avoids symlink/junction traversal, and authorizes matching files before inspection or loading. Push run 51732535882 and PR-synchronize run 51732541743 both passed the complete regression workflow.
- The v5 reliability sprint added same-project commit serialization across fingerprint verification and atomic persistence, plus collision-resistant, byte-verified automatic and manual backups. GitHub Actions runs 51620352226 (push) and 51620361234 (PR synchronize) passed on implementation commit 8c97367.
- The existing v5 CI run at 37a2fa00439a73ce46ff3c9131d29f903c946d51 succeeded.

## Current implementation facts

- The legacy Scratch MCP.py file is still the main server and contains roughly 9,600 lines.
- The existing compatibility interface has 59 tools and 7 resources.
- Ten Python files exist under src/scratch_mcp/, but the whole application has not yet been migrated to the package.
- Existing extracted areas include archive/path/URL security, project indexing, pseudocode rendering, semantic diffing, and similarity.
- The v5 regression workflow builds and tests an optional portable bundle. This must not remain an architectural requirement.

## Completed reliability and security findings

- Strict-workspace transaction staging and initialization cleanup are covered by regression tests.
- Project-edit commits hold one canonical-path lock across optimistic fingerprint verification and final atomic persistence; direct ProjectStore saves share that lock.
- Automatic backups and manual checkpoints use exclusive creation, timestamp-plus-UUID names, and SHA-256 content verification.
- Derived project-notes files and backup directories are resolved and authorized, closing the in-workspace symlink escapes.
- Runtime sidecar children (sidecar.js, package.json, package-lock.json, node_modules) are containment-checked beneath the configured runtime root before setup, readiness checks, or process launch.
- Custom extension registration and VM/screenshot loading require exact host-owned URL trust in SCRATCH_MCP_TRUSTED_EXTENSION_URLS. Model-provided approved_by_user is ignored; allow_unsandboxed expresses intent only; allowed_extension_urls can narrow but never add trust.
- Test-first commits reproduced the transaction race, timestamp collision, notes/backup symlink escapes, sidecar child symlink escapes, model-only extension trust bypass, and two folder-scan boundary failures before their fixes.
- Folder scans now reject path separators, absolute/drive-qualified patterns, and `.`/`..`; recursively walk only ordinary child directories; skip symlinked files/directories and junctions; and authorize matched files beneath the selected root. Both push and PR Actions runs passed after the fix.
- Latest validated change set: 92 unit tests; v4 CLI and contract checks; legacy self-test; portable bundle build and bundle self-test all passed. The sidecar and extension-trust implementation commits have passing push and PR-synchronize workflows.

## Remaining engineering concerns

1. Complete the filesystem audit across remaining input/output and import/export paths. Several export helpers authorize their destination but still write directly rather than through a shared atomic-output helper.
2. Close filesystem TOCTOU gaps: canonical path resolution followed by a later path-based open/replace is not descriptor-relative race protection.
3. Enforce extension redirect and DNS/network policy at connection time. Current host trust approves exact starting URLs but does not fully prevent redirects or DNS rebinding during real extension fetches.
4. Runtime state is process-global (BUILTIN_VM, NODE_SIDECAR, ACTIVE_VM_ENGINE). Multi-client HTTP use needs client/project-scoped sessions and transaction ownership.
5. Real Scratch/TurboWarp/PenguinMod runtime conformance is not established by the current built-in self-tests.

## Next task order

1. Finish the remaining path audit, including import/export, external-process working directories, and TOCTOU boundaries.
2. Add connection-time redirect and DNS-rebinding protection for real extension fetches.
3. Design client/project-scoped runtime sessions and transaction ownership.
4. Extract project persistence and editing services into src/scratch_mcp/ with compatibility wrappers and parity tests.
5. Build the versioned Scratch/TurboWarp/PenguinMod capability registry and continue complete editor-parity coverage.

## Working rules

- Keep changes small and reviewable.
- Add a regression test before fixing a discovered bug.
- Do not add tools merely to increase tool count.
- Do not remove or rewrite the legacy implementation until equivalent behavior is covered.
- Never claim runtime/editor parity without matching-version evidence.
- Update this handoff and DEVELOPMENT_LOG.md at the end of every substantial development session.
