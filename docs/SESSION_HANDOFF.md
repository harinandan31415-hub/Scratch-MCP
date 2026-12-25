# Session Handoff

Last updated: 2026-12-25

## Product objective

Enable AI to perform the full range of meaningful operations available in the Scratch, TurboWarp, and PenguinMod editors on their projects, while keeping AI context, tool round-trips, execution time, and risk of data loss low.

The modular Python package is canonical. The historic single-file implementation is a compatibility reference during migration; single-file generation is optional, not a product constraint.

## Branch and repository state

- Current working branch: v5-next. Latest filesystem implementation commit: 8220d1e1c66032c4457f7cf899ec1a524af560d77e62ec11d94dd02429540be0 (subsequent documentation commits update this branch).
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
- Test-first commit a329334 added a strict-workspace test for a checkpoint symlink pointing outside the workspace; run 51732895004 reproduced the listing leak (95 tests, one failure). Fix commit 8c56cd7 skips symlink/reparse entries and authorizes each regular checkpoint file beneath the backup directory. Reparse detection uses lstat metadata, including the Windows reparse-point attribute for Python 3.11 compatibility.
- Test-first commit e584d13 added a strict-workspace test requiring the sb2gs decompiler to use the authorized project parent as its working directory; runs 51733049382 (push) and 51733055127 (PR) reproduced the missing cwd (96 tests, one failure). Fix commit 3fc1e49 sets cwd to the canonical source project's parent.
- Final implementation validation: push run 51733137470 and PR-synchronize run 51733142646 both passed the complete workflow with 96 tests, the frozen v4 CLI/source contract, legacy self-test, deterministic bundle build, and generated bundle self-test.
- Coverage commit 638461d adds a platform-independent synthetic-lstat test for the Windows reparse-point fallback used on Python 3.11. Push run 51733395923 and PR-synchronize run 51733402397 both passed with 97 tests and all v4/bundle gates.
- The v5 reliability sprint added same-project commit serialization across fingerprint verification and atomic persistence, plus collision-resistant, byte-verified automatic and manual backups. GitHub Actions runs 51620352226 (push) and 51620361234 (PR synchronize) passed on implementation commit 8c97367.
- The existing v5 CI run at 37a2fa00439a73ce46ff3c9131d29f903c946d51 succeeded.
- Test-first commit 0429a93 added project-store path-swap regressions; Actions run 51733943051 reproduced both gaps (99 tests, two failures): load could follow a file changed to an external symlink after authorization, and save could publish through a parent changed to an external symlink.
- The new `src/scratch_mcp/security/paths.py` helpers provide descriptor-relative, no-follow opens, atomic same-directory output, and exclusive file creation on POSIX systems that expose `dir_fd`, `O_NOFOLLOW`, and `O_DIRECTORY`. `ProjectStore.load()` reads from an authorized open file handle; `save_atomic()` verifies a temporary archive and publishes it with a directory-relative rename; automatic backups use an authorized source handle and an exclusive destination handle with SHA-256 checks.
- Coverage commit b3943db added direct race-injection tests for the open and atomic-output primitives. The capability check is cached at module import (commit 93131c4), so monkeypatching `os.open` in a test cannot silently change the selected security strategy.
- Push run 51734499513 and PR-synchronize run 51734506623 both passed the complete workflow with 102 tests each, frozen v4 CLI/source-contract checks, the legacy self-test, deterministic bundle generation, and generated-bundle self-test.

## Current implementation facts

- The legacy Scratch MCP.py file is still the main server and contains roughly 9,600 lines.
- The existing compatibility interface has 59 tools and 7 resources.
- Ten Python files exist under src/scratch_mcp/, but the whole application has not yet been migrated to the package.
- Existing extracted areas include archive/path/URL security, project indexing, pseudocode rendering, semantic diffing, and similarity.
- The import/export follow-up routes `.sprite3`, project-report, stage-SVG, extracted-asset, and generated-WAV exports through the shared atomic-output stream. `.sprite3` output is CRC-checked before publication.
- `.sprite3` imports and costume/sound/font source-file imports now consume authorized open handles. This closes the tested final-component symlink swap on supported POSIX systems; the non-POSIX fallback remains best-effort.
- The v5 regression workflow builds and tests an optional portable bundle. This must not remain an architectural requirement.

## Completed reliability and security findings

- Strict-workspace transaction staging and initialization cleanup are covered by regression tests.
- Project-edit commits hold one canonical-path lock across optimistic fingerprint verification and final atomic persistence; direct ProjectStore saves share that lock.
- Automatic backups and manual checkpoints use exclusive creation, timestamp-plus-UUID names, and SHA-256 content verification.
- Derived project-notes files and backup directories are resolved and authorized, closing the in-workspace symlink escapes.
- Runtime sidecar children (sidecar.js, package.json, package-lock.json, node_modules) are containment-checked beneath the configured runtime root before setup, readiness checks, or process launch.
- Custom extension registration and VM/screenshot loading require exact host-owned URL trust in SCRATCH_MCP_TRUSTED_EXTENSION_URLS. Model-provided approved_by_user is ignored; allow_unsandboxed expresses intent only; allowed_extension_urls can narrow but never add trust.
- Test-first commits reproduced the transaction race, timestamp collision, notes/backup symlink escapes, sidecar child symlink escapes, model-only extension trust bypass, folder-scan traversal/symlink escapes, checkpoint-listing symlink metadata exposure, and an implicit decompiler working directory before their fixes.
- Checkpoint listings skip symbolic links and Windows reparse-point entries; each returned checkpoint is resolved, authorized, confined to the canonical backup directory, and required to be a regular file.
- The sb2gs decompiler now runs with cwd set to the canonical authorized source project's parent. Goboscript build already used its authorized project directory; npm/Node sidecar work is rooted in the host-configured runtime directory.
- On supported POSIX systems, project archive reads, atomic project saves, and backup creation now use descriptor-relative, no-follow filesystem operations. `ProjectStore.load()` consumes the opened authorized handle; `save_atomic()` writes and verifies a temporary archive before same-directory descriptor-relative rename; backups use an authorized open source and exclusive destination creation with SHA-256 verification.
- On non-POSIX systems the helpers reauthorize and compare the opened file identity, but this is a best-effort fallback and does not fully eliminate ancestor-directory/reparse-point races. Native Windows handle-relative/reparse-point protection remains open.
- The Python 3.11 Windows reparse-point fallback is covered by a mocked lstat result carrying FILE_ATTRIBUTE_REPARSE_POINT, so this branch is tested in the Linux CI environment too.
- Folder scans now reject path separators, absolute/drive-qualified patterns, and `.`/`..`; recursively walk only ordinary child directories; skip symlinked files/directories and junctions; and authorize matched files beneath the selected root. Both push and PR Actions runs passed after the fix.
- Latest confirmed filesystem validation after the import/export stream audit: push run 51736209395 and PR-synchronize run 51736215345 both passed 104 unit tests, frozen v4 CLI/source-contract checks, the legacy self-test, deterministic bundle generation, and generated-bundle self-test. Validation was performed by GitHub Actions; no local test execution was performed.

## Remaining engineering concerns

1. Implement native Windows handle-relative and reparse-point protections. The non-POSIX identity-check fallback does not fully eliminate ancestor-directory or reparse-point races; do not claim cross-platform TOCTOU coverage until native Windows behavior is implemented and tested.
2. Continue auditing remaining direct writes outside user-facing exporters, especially notes and runtime-managed setup files, and add platform-specific race tests.
2. Implement native Windows handle-relative/no-follow operations. The current non-POSIX identity-check fallback is not a complete defense against parent-directory/reparse-point races.
3. Enforce extension redirect and DNS/network policy at connection time. Current host trust approves exact starting URLs but does not fully prevent redirects or DNS rebinding during real extension fetches.
4. Runtime state is process-global (BUILTIN_VM, NODE_SIDECAR, ACTIVE_VM_ENGINE). Multi-client HTTP use needs client/project-scoped sessions and transaction ownership.
5. Real Scratch/TurboWarp/PenguinMod runtime conformance is not established by the current built-in self-tests.

## Next task order

1. Implement native Windows handle-relative/no-follow filesystem operations and reparse-point protections, with native Windows CI coverage.
2. Continue the remaining direct-write audit outside user-facing exports, then enforce redirect and DNS-rebinding protections at the actual extension connection boundary.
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
