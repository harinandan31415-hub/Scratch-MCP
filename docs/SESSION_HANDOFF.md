# Session Handoff

Last updated: 2026-12-25

## Product objective

Enable AI to perform the full range of meaningful operations available in the Scratch, TurboWarp, and PenguinMod editors on their projects, while keeping AI context, tool round-trips, execution time, and risk of data loss low.

The modular Python package is canonical. The historic single-file implementation is a compatibility reference during migration; single-file generation is optional, not a product constraint.

## Branch and repository state

- Current working branch: v5-next. Latest code/test commit: 560ba7323e2f6ae95323f469df22c10ec454fd8624b2e452ce90658913ca6f36 (additional commit-cleanup and expired-session lifecycle regressions); latest implementation commit: 5e85f936f7e0b26713472b60db6cafa32e59a80fc5b65b055e4133191a79a4a (recursive transaction-directory cleanup anchored to retained parent-directory capabilities). Test-first commits c4f0b47 and b55c2b4 introduced filesystem cleanup coverage; implementation/follow-up commits 6329db3, 9ccedc8, 46b57c8, and 5e85f93 completed the POSIX and native Windows paths and preserved existing Windows output helpers.
- Base: v5-foundation at 37a2fa00439a73ce46ff3c9131d29f903c946d51.
- main remains the original v4.0.0 upload.
- v5-foundation contains the recovered v5 work and its commit history.
- Draft PR #2 remains open, unmerged, and targeted at v5-foundation. Keep it in draft; do not merge or mark it ready.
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
- `.sprite3` imports and costume/sound/font source-file imports now consume authorized open handles. POSIX uses descriptor-relative no-follow operations; Windows uses the native handle-relative backend. Other platforms without the required primitives retain a best-effort fallback.
- The v5 regression workflow builds and tests an optional portable bundle. This must not remain an architectural requirement.

## Completed reliability and security findings

- Strict-workspace transaction staging and initialization cleanup are covered by regression tests.
- Project-edit commits hold one canonical-path lock across optimistic fingerprint verification and final atomic persistence; direct ProjectStore saves share that lock.
- Automatic backups and manual checkpoints use exclusive creation, timestamp-plus-UUID names, and SHA-256 content verification.
- Derived project-notes files and backup directories are resolved and authorized, closing the in-workspace symlink escapes. Notes reads consume the authorized-input stream and notes writes publish through the atomic-output stream; post-authorization file and parent-directory swaps have regression coverage.
- Runtime sidecar children are containment-checked beneath the configured runtime root. Python-generated sidecar.js and package.json are now published with the host-directory-anchored atomic helper; npm-managed package-lock.json and node_modules remain process-managed paths under audit.
- Custom extension registration and VM/screenshot loading require exact host-owned URL trust in SCRATCH_MCP_TRUSTED_EXTENSION_URLS. Model-provided approved_by_user is ignored; allow_unsandboxed expresses intent only; allowed_extension_urls can narrow but never add trust.
- Test-first commits reproduced the transaction race, timestamp collision, notes/backup symlink escapes, sidecar child symlink escapes, model-only extension trust bypass, folder-scan traversal/symlink escapes, checkpoint-listing symlink metadata exposure, and an implicit decompiler working directory before their fixes.
- Checkpoint listings skip symbolic links and Windows reparse-point entries; each returned checkpoint is resolved, authorized, confined to the canonical backup directory, and required to be a regular file.
- The sb2gs decompiler now runs with cwd set to the canonical authorized source project's parent. Goboscript build already used its authorized project directory; npm/Node sidecar work is rooted in the host-configured runtime directory. The runtime-child helper anchors fixed-file publication to a no-follow directory handle, but the caller remains responsible for selecting the host-managed runtime root.
- On supported POSIX systems, project archive reads, atomic project saves, and backup creation use descriptor-relative, no-follow filesystem operations. `ProjectStore.load()` consumes the opened authorized handle; `save_atomic()` writes and verifies a temporary archive before same-directory descriptor-relative rename; backups use an authorized open source and exclusive destination creation with SHA-256 verification.
- On Windows, `open_authorized_file()`, `atomic_output_file()`, and `exclusive_output_file()` use native relative opens from retained directory handles. Every directory component is opened with reparse-point processing disabled and checked from its opened handle; retained directory handles deny delete-sharing so those directories cannot be moved or renamed while the operation is active. Atomic outputs are published with `NtSetInformationFile` using a relative parent handle; cleanup is handle-based. Strict workspace mode refuses the weaker fallback if the native API is unavailable.
- Fingerprinting and metadata-only cached project reads now consume authorized open streams. The cached reader derives size and modification time from fstat on the opened handle and does not resolve or reopen the pathname afterward.
- Transaction begin creates its private staging directory relative to a retained parent anchor and copies source bytes from an authorized input stream into an exclusive staged file. Batch snapshots copy from the authorized staged-project handle into an exclusive snapshot; failed batches restore through an authorized snapshot read and atomic publication anchored to the private transaction directory. Snapshot files are removed with `unlink_file_in_directory()`. Recursive transaction-directory cleanup now uses `remove_tree_in_directory()` with the same retained parent anchor: POSIX invokes shutil.rmtree(child, dir_fd=parent_fd) only when shutil.rmtree.avoids_symlink_attacks confirms CPython's descriptor-relative implementation is active; native Windows enumerates through NtQueryDirectoryFile, opens children relative to retained handles with FILE_OPEN_REPARSE_POINT, deletes reparse entries without traversing them, and recurses only into ordinary directories. Windows retained parent handles deny delete-sharing; POSIX descriptors remain bound to the original parent directory even if its pathname is renamed. Platforms without either safe backend fail closed. This protects the recursive cleanup operation, not every transaction pathname access or the application as a whole.
- The Python 3.11 Windows reparse-point fallback is covered by a mocked lstat result carrying FILE_ATTRIBUTE_REPARSE_POINT, so this branch is tested in the Linux CI environment too.
- Folder scans now reject path separators, absolute/drive-qualified patterns, and `.`/`..`; recursively walk only ordinary child directories; skip symlinked files/directories and junctions; and authorize matched files beneath the selected root. Both push and PR Actions runs passed after the fix.
- Previous combined validation: sidecar and batch data-movement hardening passed on commits c9b59c5 and 5cb84e7. For snapshot deletion, test-first commit 8d8001e reproduced two POSIX path-policy failures and one native Windows deletion failure (push run 51747223714; PR run 51747229238). Implementation commit 59a5f37 and follow-up 83e3a85 passed push run 51747524891 and PR run 51747531201: 117 Ubuntu tests; 14 native Windows filesystem tests; 26 shared path-policy tests on Windows (5 expected skips); frozen v4 CLI/source-contract checks, compile, legacy self-test, deterministic bundle build, and generated-bundle self-test all passed. Validation was performed by GitHub Actions; no local tests were run.
- Recursive transaction-directory cleanup: test-first commit c4f0b47 reproduced the missing safe-cleanup helper in Actions run 51749939694; follow-up test commit b55c2b4 added the retained-original-parent-path replacement regression. Implementation commits 6329db3, 9ccedc8, 46b57c8, and 5e85f93 add retained parent anchors, POSIX descriptor-relative recursive removal, native Windows handle-relative enumeration/deletion, cleanup-error reporting, and narrow Windows DELETE access to the specific removal/rename targets. Implementation push run 51750609831 and PR-synchronize run 51750615318 passed: Ubuntu 121 tests; Windows 18 native filesystem tests; Windows shared path-policy tests 26 (5 expected skips); frozen v4 CLI/source-contract checks, compilation, legacy self-test, deterministic portable bundle build, and generated-bundle self-test all passed. Supplementary lifecycle test commit 560ba73 added explicit post-save cleanup-pending and expired-session cleanup-failure tests; push run 51751123695 and PR-synchronize run 51751129210 passed 123 Ubuntu tests, 18 native Windows filesystem tests, and 26 shared Windows path-policy tests (5 expected skips), with the full v4 and bundle gates passing. No local tests were run.

## Remaining engineering concerns

1. Continue the direct-write/path-reopen audit. Notes, fingerprints, cached project reads, transaction-begin staging, sidecar.js/package.json publication, batch snapshot/rollback data movement, snapshot-file deletion, and recursive transaction-directory cleanup now use shared security primitives. Remaining candidates are runtime-root creation and npm-managed package-lock.json/node_modules writes and process cwd handling. Cleanup errors are no longer silently ignored: rollback retains the session on failure; expired sessions remain registered for retry; a committed save is still reported as committed with an explicit cleanup error and a retained finalized session. Initialization cleanup failures are attached to the original error and logged, but no retry session can be published when initialization itself failed. Native backend guarantees apply only to operations routed through shared helpers.
2. Enforce extension redirect and DNS-rebinding protections at the actual connection boundary. Exact starting-URL trust does not prevent redirects or DNS changes during a fetch.
3. Replace process-global runtime state (BUILTIN_VM, NODE_SIDECAR, ACTIVE_VM_ENGINE) with client/project-scoped sessions and explicit transaction ownership.
4. Real Scratch/TurboWarp/PenguinMod runtime conformance is not established by the current built-in self-tests.

## Next task order

1. Audit runtime-root creation and npm-managed package-lock.json/node_modules writes and process cwd handling. Recursive transaction-directory cleanup is now parent-anchor-relative on supported POSIX and native Windows backends; the other listed notes, fingerprint, staging, sidecar publication, and batch data-movement paths use shared primitives.
2. Enforce connection-time redirect and DNS-rebinding protections for extension fetches.
3. Design client/project-scoped runtime sessions and transaction ownership.
4. Continue modular extraction of project persistence/editing behind compatibility adapters and parity tests.
5. Build the versioned Scratch/TurboWarp/PenguinMod capability registry and obtain real-runtime conformance evidence.

## Working rules

- Keep changes small and reviewable.
- Add a regression test before fixing a discovered bug.
- Do not add tools merely to increase tool count.
- Do not remove or rewrite the legacy implementation until equivalent behavior is covered.
- Never claim runtime/editor parity without matching-version evidence.
- Update this handoff and DEVELOPMENT_LOG.md at the end of every substantial development session.
