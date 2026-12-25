## 2026-12-24 — Strict-workspace transaction fix

- Changed project_edit transaction staging to create its temporary work directory beside the already-authorized source project, keeping intermediate project reads inside the configured workspace.
- Reordered initialization so copying, fingerprinting, and project indexing finish before the transaction is registered.
- Added exception cleanup so failures during transaction initialization remove the temporary work directory and do not leave an orphaned session.
- Added regression tests for strict-workspace begin/rollback and injected index failure cleanup.
- GitHub Actions run 51618678059 passed the full v5 regression workflow, including unittest discovery, legacy self-test, and generated bundle self-test.

## 2026-12-24 — Per-project commit synchronization and verified backups

- Added a deterministic concurrent-transaction regression test. It pauses one commit at fingerprint verification and verifies that a second transaction for the same project cannot reach that check until the first commit finishes.
- Added backup collision and integrity coverage for automatic save backups and manually created checkpoints, including fixed-clock collisions and archive CRC verification.
- Added a canonical-path lock registry using weak lock references and re-entrant per-project locks. The transaction's optimistic fingerprint check and atomic replacement now share one critical section; direct ProjectStore.save_atomic() writes acquire the same lock.
- Replaced timestamp-only backup names with exclusive creation, microsecond UTC timestamps, UUID tokens, and SHA-256 verification of source/copy stability. Automatic saves and checkpoint creation share the helper.
- Test-first commit 268b2fc triggered run 51619884065, which failed exactly the two new tests: the second transaction reached fingerprint verification concurrently, and timestamp-only backups reused the same filename. This confirmed both regressions before the fix.
- Implementation commit 8c97367 passed push run 51620352226 and PR-synchronize run 51620361234. Both completed the full v5 workflow successfully: 85 unit tests passed, the v4 CLI/contract checks passed, the legacy self-test passed, and the deterministic portable bundle built and passed its self-test.
- Validation was executed by GitHub Actions against the committed branch; no local checkout was available in this session.

## Next

Audit central path authorization across every tool and sidecar, then replace model-supplied extension approval flags and isolate runtime sessions by client/project.

## 2026-12-24 — Derived-path workspace audit

- Added test-first coverage for project-notes and backup-directory symlinks that resolve outside a strict workspace. The tests failed on test-only commit c24e932, reproducing both escapes.
- Authorize the derived notes file and backup directory through ensure_file_path() before reading/writing/listing/pruning. The backup helper also authorizes its own destination directory so automatic saves cannot bypass the policy.
- Extended coverage to automatic ProjectStore backups when the configured backup directory is an escaping symlink.
- Test-only commit c24e932 ran in GitHub Actions (51620946346) and failed exactly the two new symlink tests, reproducing both escapes.
- Fix commit 6973097 passed push run 51621116004 and PR-synchronize run 51621122851. The workflow completed 87 unit tests, the v4 CLI/contract checks, legacy self-test, deterministic bundle build, and generated bundle self-test.
- The broader path audit remains in progress; runtime-sidecar, import/export, temporary, and other derived-path boundaries still require review.

## 2026-12-25 — Runtime-sidecar path containment

- Added test-first cases for symlink escapes at sidecar.js, package.json, package-lock.json, and node_modules beneath a configured runtime directory.
- Added a sidecar child-path resolver that canonicalizes fixed runtime children and rejects resolved paths outside the runtime root.
- Apply the resolver before generating sidecar/package files, checking lockfile/dependency paths, determining readiness, or launching Node.
- Test-only commit dcbfc91 reproduced all four sidecar-child symlink escapes in GitHub Actions run 51730570243.
- Fix commit 28730e0 passed push run 51730670766 and PR-synchronize run 51730677780. Both full workflows passed with 88 unit tests, v4 CLI/contract checks, the legacy self-test, deterministic bundle build, and bundle self-test.
- The wider filesystem audit remains open, especially process working directories and TOCTOU boundaries.

## 2026-12-25 — Host-owned extension trust policy

- Added test-first coverage for exact host-level URL trust, malformed/unsafe trust configuration, model-supplied approval bypass, and runtime allowlist narrowing. The tests failed on test-only commit 9d317d3 as expected.
- Added SCRATCH_MCP_TRUSTED_EXTENSION_URLS as a host-owned JSON array of exact public HTTP(S) URLs. Unset/empty policy trusts nothing; malformed policy fails closed; data URLs cannot be trusted.
- Custom extension registration now requires both an explicit allow_unsandboxed request and exact host trust. The request boolean is intent only; approved_by_user is ignored as an authorization source.
- VM loading and screenshots only pass URLs that are both present in the project and exact matches in the host trust policy. The sidecar never receives allowRemoteExtensions=true. allowed_extension_urls can narrow trusted project URLs but cannot add trust.
- Fix commit f860313 passed push run 51731144782 and PR-synchronize run 51731150865: 92 tests, v4 CLI/contract checks, legacy self-test, deterministic bundle build, and generated bundle self-test all passed.
- Remaining network risks: DNS rebinding and redirects during real extension fetch still need connection-time enforcement.

## 2026-12-25 — Preserve frozen v4 tool descriptions

- A description-only edit to vm_load and vm_screenshot changed the frozen v4 tool-contract metadata and was caught by test_v4_source_contracts_match_frozen_baseline on commit 92914c6.
- Restored both original tool descriptions; security behavior remains enforced in the service implementation and documented in SECURITY_MODEL.md.
- Corrected commit 362645 passed push run 51731493572 and PR-synchronize run 51731501313. The v4 contract test, 92 unit tests, legacy self-test, deterministic bundle build, and generated bundle self-test all passed.


## 2026-12-25 — Folder-scan workspace containment

- Audited path-bearing code in the legacy server, including project archive load/save, sprite3 import/export, project report/clean/autofix outputs, costume/sound/font source-file imports, asset/WAV/SVG exports, notes/checkpoints, transaction staging, and subprocess working directories.
- Found a concrete enumeration boundary defect in batch diff and both similarity paths: recursive globbing could follow a symlinked directory outside the selected folder, while a model-controlled pattern such as `../outside/*.sb3` could escape the selected folder. Strict path policy blocked some later file loads, but did not prevent enumeration and disclosure of external filenames/paths.
- Test-first commit 4ddc273 added two strict-workspace regression tests. GitHub Actions push run 51732432126 ran 94 tests and failed exactly those two tests, reproducing the traversal-pattern and symlink-directory cases.
- Fix commit 19e8931 introduced a shared authorized folder scanner for batch diff and legacy/modular similarity. Patterns are filename-only; recursive traversal prunes symlinks and junctions; every matched file is canonicalized, checked to remain beneath the selected root, authorized, and verified as a regular file before it is returned to callers.
- Push run 51732535882 and PR-synchronize run 51732541743 passed the complete GitHub Actions regression workflow, including compile, frozen v4 CLI/source-contract checks, unit tests, legacy self-test, deterministic bundle build, and bundle self-test.
- The broader audit is not complete. Direct export helpers still include some in-place destination writes; canonicalize-then-open/replace TOCTOU races require a stronger descriptor-relative design. No local checkout was available, so validation was performed only by GitHub Actions.


## 2026-12-25 — Checkpoint enumeration and decompiler working directory

- A strict-workspace regression showed checkpoint listing followed a symlink entry inside the authorized backup directory and returned it as a normal checkpoint. Test-first commit a329334 failed on push run 51732895004 (95 tests, one failure).
- Fix commit 8c56cd7 skips symbolic links and Windows reparse-point entries, then independently resolves and authorizes each remaining regular checkpoint file and confirms it stays beneath the canonical backup directory. The reparse-point check uses lstat metadata so Python 3.11 does not depend on Path.is_junction(), which was added in Python 3.12.
- A second regression showed the sb2gs decompiler inherited the MCP server's current working directory. This made its implicit output location unrelated to the authorized project path. Test-first commit e584d13 failed on push run 51733049382 and PR-synchronize run 51733055127 (96 tests, one failure).
- Fix commit 3fc1e49 passes the canonical source path to sb2gs and sets cwd to its authorized parent. The optional output directory continues to be separately passed through ensure_file_path(). The goboscript build path already uses the authorized project directory as cwd.
- Final push run 51733137470 and PR-synchronize run 51733142646 passed with 96 tests and all compile, CLI, frozen v4 contract, legacy self-test, deterministic bundle, and generated-bundle self-test gates.
- Remaining filesystem work: some export helpers still write directly to authorized output paths rather than using one atomic-output helper, and path-based canonicalize-then-open/replace sequences still have TOCTOU races. The full audit remains open. Validation used GitHub Actions; no local checkout was available.


## 2026-12-25 — Python 3.11 reparse-point fallback coverage

- Added a platform-independent test that supplies synthetic lstat metadata with the Windows FILE_ATTRIBUTE_REPARSE_POINT bit set and verifies the directory-entry filter rejects it. This covers the junction/reparse-point fallback on the project's Python 3.11 CI baseline without requiring a Windows junction to be created on the runner.
- Coverage commit 638461d passed push run 51733395923 and PR-synchronize run 51733402397. Both completed the full regression workflow with 97 tests, frozen v4 contract/CLI checks, legacy self-test, deterministic bundle build, and generated-bundle self-test.


## 2026-12-25 — Descriptor-relative project archive I/O

- Test-first commit 0429a93 added two strict-workspace path-swap tests. GitHub Actions run 51733943051 reproduced both races (99 tests, two failures): ProjectStore.load() could follow a project filename changed to an external symlink after authorization, and ProjectStore.save_atomic() could publish through a parent directory changed to an external symlink.
- Added shared security helpers in src/scratch_mcp/security/paths.py: descriptor-relative directory walking with O_NOFOLLOW, authorized regular-file opening, same-directory temporary output plus descriptor-relative atomic rename, and exclusive file creation for unique backups.
- On supported POSIX systems the helpers open each directory component relative to the previously opened directory descriptor, reject symlinks at every component, and keep the opened parent descriptor for file creation and final rename. ProjectStore.load() now parses the archive through the authorized file handle rather than reopening a resolved pathname.
- ProjectStore.save_atomic() now writes and reads back the same temporary file handle, verifies ZIP CRCs and project.json structure before publication, then atomically renames the file into place through the already-open destination directory. Cache invalidation remains after successful publication.
- Automatic project backups now read through the authorized source handle and create the unique backup with exclusive descriptor-relative creation. Source-before, source-after, and backup SHA-256 hashes must agree; failures remove only the destination entry created through the same directory handle.
- Added direct security tests for a final-file symlink swap after the parent directory descriptor is open, a parent-directory symlink swap before temp creation, exclusive destination collision, and integration-level ProjectStore load/save swaps. The initial tests caught two project-store races and failed; the first lower-level tests needed a stable capability probe because monkeypatching os.open otherwise changed the helper's runtime platform decision.
- Commit 93131c4 caches the descriptor-relative capability result at module import. Push run 51734499513 and PR-synchronize run 51734506623 both passed the full workflow with 102 tests, frozen v4 contract/CLI checks, legacy self-test, deterministic bundle build, and generated-bundle self-test.
- Platform limit: POSIX systems with the required dir_fd/O_NOFOLLOW primitives receive descriptor-relative protection. The non-POSIX fallback reauthorizes and compares opened-file identity but does not fully eliminate ancestor-directory or Windows reparse-point races. Native Windows handle-relative protection remains future work; remaining direct import/export writers also need migration to the shared output helper. No local checkout was available; CI validation was through GitHub Actions.


## 2026-12-25 — Import/export stream hardening

- Test-first commit 2e5f8fd added two regression cases for sprite3 import/export. GitHub Actions reproduced both defects: an interrupted export truncated an existing destination, and import followed a final-component symlink swapped after authorization.
- Implementation commit 8220d1e added shared atomic-output and authorized-input stream wrappers. ProjectStore saves now use the common wrapper; sprite3 export writes to a same-directory temporary file, verifies ZIP CRCs, and only then publishes the completed archive.
- Routed project-report, stage-SVG, extracted-asset, and generated-WAV outputs through the atomic-output helper. Costume, sound, and font source-file imports now read via the authorized-input helper. Sprite3 imports parse through an authorized open file handle.
- Push run 51736209395 and PR-synchronize run 51736215345 both passed the full workflow: 104 unit tests (including both new regressions), frozen v4 CLI/source-contract checks, legacy self-test, deterministic bundle build, and generated-bundle self-test.
- This closes the identified direct-write gaps in these user-facing import/export paths, not every direct filesystem write in the legacy server. Notes/runtime-managed writes still merit review. The non-POSIX path fallback remains best-effort; native Windows handle-relative/reparse-point protection is outstanding. No local test execution was performed.


## 2026-12-25 — Native Windows handle-relative filesystem backend

- Added a dedicated windows-latest GitHub Actions job (Python 3.11) and test-first Windows filesystem coverage. Initial Windows test runs confirmed the non-POSIX fallback had no native component opener; a real Windows runner was used throughout, rather than assuming Windows API behavior from Linux.
- Implemented a native Windows path walker using retained directory handles and relative NtCreateFile opens with FILE_OPEN_REPARSE_POINT. Each opened component is checked through handle metadata for reparse-point/device attributes and expected file/directory type before it is used.
- Added native handle-relative file reads, atomic output creation/publication, and exclusive output creation. Atomic rename uses NtSetInformationFile with FileRenameInformation and the retained destination-directory handle; failed temporary/backup files are marked for deletion through the open handle.
- Windows directory handles no longer allow delete-sharing while retained. A test-first regression reproduced that an opened workspace directory could otherwise be renamed outside the workspace; after the sharing change, both input and atomic-output tests confirm an in-use destination directory cannot be moved during the operation.
- Strict workspace mode now fails closed on Windows if the native handle-relative APIs are unavailable; it does not silently fall back to the weaker path-identity strategy. path_policy_status() reports the active backend (posix_descriptor_relative, windows_handle_relative, or best_effort_path_identity).
- Windows validation on the final code revision passed 12 native filesystem tests plus 21 shared path-policy tests (3 platform-specific skips). The Ubuntu compatibility job passed 104 tests. Push run 51738447848 and PR-synchronize run 51738453612 both passed the complete workflow, including frozen v4 CLI/source-contract checks, legacy self-test, deterministic bundle build, and generated bundle self-test.
- This backend hardens the shared authorized-input, atomic-output, and exclusive-output helpers; it does not mean every legacy filesystem call is already routed through those helpers. Project-notes and runtime-managed setup writes remain in the direct-write audit. Platforms without either POSIX descriptor-relative support or the native Windows backend retain a best-effort fallback. No local tests were run.


## 2026-12-25 — Project-notes authorized-stream migration

- Test-first commit d5d3775 added two adversarial strict-workspace regressions: replacing an existing notes file with an external symlink after authorization, and swapping the project parent directory to an external symlink before notes publication.
- Push run 51741675999 and PR run 51741683126 each failed exactly those two new tests (106 tests run), reproducing the path-reopen defects before the implementation change. The Windows native path job passed on the test-only revision.
- Implementation commit 86f376e changed project-notes reads to consume `_authorized_input_stream()` and writes to publish through `_atomic_output_stream()`. The old notes-specific `mkstemp`, path-based `os.replace`, and path-based cleanup sequence was removed. Authorization failures remain explicit rather than being converted into malformed-notes errors.
- Push run 51741785220 and PR-synchronize run 51741791446 both passed. Ubuntu ran 106 tests; compile, frozen v4 CLI/source-contract checks, legacy self-test, deterministic bundle generation, and generated-bundle self-test passed. Windows passed 12 native filesystem tests and 21 shared path-policy tests (3 platform-specific skips).
- Scope remains limited: the shared helpers provide platform-specific protections, but sidecar.js/package.json setup writes, npm-managed files, cached project reads/fingerprinting, and transaction staging/snapshot/cleanup still require direct-write/path-reopen audit. No local tests were run.


## 2026-12-25 — Remaining authorized-input and transaction-staging paths

- Project fingerprinting and the metadata-only cached project reader previously authorized project paths and then reopened them by pathname. Test-first commit 1f981c3 added final-component symlink-swap regressions; push run 51742109341 and PR run 51742115407 failed exactly those two tests.
- Implementation commit 9e90b96 changed project fingerprinting to hash the authorized-input stream and changed the cached reader to parse ZIP data from an authorized open stream. Cache identity metadata now comes from fstat on the opened handle.
- Transaction begin still used shutil.copy2(source, staged) after authorization. Test-first commit 3bf61fe injected an external symlink swap during that copy; push run 51742496274 failed exactly the new test (109 tests run).
- Implementation commit e25e86c copies from the authorized-input stream into an exclusive-output staging destination. shutil.copy2 remains only as the compatibility fallback when v5 path helpers are unavailable.
- Project-notes read/write stream hardening is present alongside these changes: reads use the authorized-input stream and writes use atomic-output publication. The combined branch contains five race regressions for notes read/write, fingerprint input, cached-reader input, and transaction-begin source staging.
- Push run 51742586402 and PR-synchronize run 51742590668 both passed. Ubuntu ran 109 tests; compile, frozen v4 CLI/source-contract checks, legacy self-test, deterministic bundle build, and generated-bundle self-test passed. Windows passed 12 native filesystem tests and 21 shared path-policy tests (3 platform-specific skips).
- Remaining direct-write audit: NodeSidecarClient.setup still writes sidecar.js and package.json by pathname after runtime-root child checks; npm creates package-lock.json and node_modules under the runtime working directory. Transaction batch snapshot copy/rollback and temporary-directory cleanup still use path-based operations in the server-managed work directory. The contracts.py writer and self-test fixture writes are developer/test-owned operations; legacy atomic-output/backup branches are compatibility fallbacks when shared helpers are unavailable.
- No local tests were run; validation was performed by GitHub Actions.

## 2026-12-25 — Runtime sidecar file publication hardening

- Test-first commit 0a05adc injected an external symlink swap after `_runtime_child_path()` returned the canonical sidecar.js or package.json path. Push run 51744489402 and PR run 51744496114 failed exactly the two new cases: `NodeSidecarClient.setup()` overwrote the external targets through the swapped links (110 tests run).
- Added `atomic_output_file_in_directory(directory, filename)` to the shared path module. It accepts only one fixed child filename, opens the host-managed directory without following path components, creates a same-directory temporary file relative to that retained handle, and publishes with a relative rename. The POSIX implementation uses dir_fd/O_NOFOLLOW; the Windows implementation uses retained native directory handles and handle-relative rename. Strict mode fails closed when neither native backend is available; the fallback is explicitly best-effort.
- Routed Python-generated sidecar.js and package.json through the new helper via `_atomic_runtime_child_stream()`. If a final child symlink appears after the earlier child-path check, publication replaces the symlink directory entry; it does not write through to the external target.
- Added regression coverage for post-check sidecar.js/package.json symlink swaps, child filename validation (including NUL), a POSIX swap immediately before relative rename, and the corresponding native Windows final-reparse swap.
- Implementation commit ca27480 passed push run 51744645955 and PR run 51744651751. Follow-up filename-validation commit c9b59c5 passed push run 51744758666 and PR run 51744764063. Ubuntu ran 113 tests. Windows passed 13 native filesystem tests and 24 shared path-policy tests (4 platform-specific skips). Compile, frozen v4 checks, legacy self-test, deterministic bundle build, and generated-bundle self-test all passed.
- Scope: the helper assumes the caller has selected/authorized the host-managed runtime directory; it protects fixed child publication, not every operation beneath the root. `runtime_dir.mkdir()` remains path-based. npm still creates package-lock.json and node_modules through subprocesses using the runtime directory as cwd; those process-managed writes need a separate boundary design. Transaction batch snapshots/rollback/cleanup remain under audit.
- No local tests were run; validation was performed by GitHub Actions.

## 2026-12-25 — Transaction batch snapshot and rollback hardening

- Test-first commit 76a2735 added a regression that swaps the staged transaction project to an external symlink when the batch snapshot uses `shutil.copy2`, forces the batch to fail, and verifies rollback preserves the original staged project. Push run 51745104048 and PR run 51745108998 each failed exactly this test: the restored stage name came from the external project instead of the original staged project (114 tests run).
- Implementation commit 5cb84e7 now creates batch snapshots by copying from `_authorized_input_stream(staged_path)` into `_exclusive_output_file(snapshot)`. Failed batches restore through an authorized snapshot read and atomic publication anchored to the private transaction directory. The legacy `copy2` path remains only when v5 security helpers are unavailable.
- Push run 51745217401 and PR-synchronize run 51745223160 both passed. Ubuntu ran 114 tests; compile, frozen v4 CLI/source-contract checks, legacy self-test, deterministic bundle build, and generated-bundle self-test passed. Windows passed 13 native filesystem tests and 24 shared path-policy tests (4 platform-specific skips).
- Remaining transaction filesystem work: snapshot unlink and `shutil.rmtree` temporary-directory cleanup are still pathname-based. Runtime-root creation and npm-managed package-lock.json/node_modules writes remain separate direct-write/process-boundary items.
- No local tests were run; validation was performed by GitHub Actions.

## 2026-12-25 — Directory-relative transaction snapshot deletion

- Added test-first regressions for deleting a snapshot whose final entry is a symlink and for a transaction work-directory pathname being swapped after its directory handle is opened. Added a native Windows test that checks a file reparse entry is deleted without following its target while the retained parent handle blocks a directory move.
- Test-only commit 8d8001e ran as push 51747223714 and PR 51747229238. It failed exactly the intended missing-helper cases: two POSIX/shared path-policy tests and one native Windows test.
- Added `unlink_file_in_directory()`. POSIX opens the directory through no-follow descriptor-relative traversal and unlinks the filename relative to that descriptor. Windows retains the parent handle, opens the child with `FILE_OPEN_REPARSE_POINT`, validates the opened object, and marks that entry for deletion by handle. Strict mode fails closed if neither native backend is available; unsupported non-strict platforms retain an explicitly best-effort fallback.
- Routed both successful and failed batch-apply snapshot cleanup through the shared helper and exported it from `scratch_mcp.security`.
- Implementation commit 59a5f37 and follow-up 83e3a85 passed push run 51747524891 and PR run 51747531201. Ubuntu passed 117 tests; Windows passed 14 native filesystem tests and 26 shared path-policy tests (5 expected skips). Frozen v4 CLI/source-contract checks, compile, legacy self-test, deterministic bundle build, and generated-bundle self-test passed.
- Recursive transaction-directory cleanup remains implemented with pathname-based `shutil.rmtree`; it is a separate outstanding audit item. Validation was performed by GitHub Actions; no local tests were run.


## 2026-12-25 — Recursive transaction-directory cleanup hardening

- Test-first commit c4f0b47 added POSIX and Windows regression coverage for recursive transaction cleanup, nested symlink/reparse entries, parent-path redirection, cleanup failure propagation, and rollback session retention. Actions run 51749939694 reproduced the missing safe-cleanup helper on both platforms before the implementation.
- Follow-up test commit b55c2b4 added an end-to-end POSIX transaction case: the workspace parent is renamed and replaced with another ordinary directory containing a same-named transaction folder; cleanup must use the original retained parent descriptor and leave the replacement untouched.
- Implementation commit 6329db3 added DirectoryAnchor, create_temporary_directory_in_directory(), and remove_tree_in_directory(). Transaction staging directories are created relative to a retained parent anchor and the anchor is kept in the session for cleanup.
- On POSIX, recursive cleanup calls CPython's shutil.rmtree(child, dir_fd=parent_fd) only when shutil.rmtree.avoids_symlink_attacks reports that the fd-based symlink-attack-resistant implementation is active. On Windows, NtQueryDirectoryFile enumerates each retained directory handle; children are opened relative to that handle with FILE_OPEN_REPARSE_POINT; reparse entries are deleted as entries and are never traversed; only ordinary directories are recursively visited. Strict operation fails closed when no safe backend is available.
- Cleanup errors are not swallowed. Rollback leaves the session registered if deletion fails. Expired-session pruning logs the error and retains the session for another attempt. If saving has already committed, commit returns status=committed with cleanup.ok=false and retains a finalized session for pruning/retry. Initialization failure logs and annotates a secondary cleanup failure while preserving the original initialization exception.
- Test-driven CI fixes narrowed native Windows DELETE access to the actual removal/rename target handles. Ordinary retained directory handles remain non-delete-sharing; atomic and exclusive temporary output handles still retain the rights required to rename or clean themselves.
- Final validation on commit 5e85f93 passed push run 51750609831: Ubuntu ran 121 tests; Windows ran 18 native filesystem tests and 26 shared path-policy tests (5 expected skips). Compile, frozen v4 CLI/source-contract checks, legacy self-test, deterministic portable bundle build, and generated-bundle self-test passed. Earlier implementation iterations exposed and fixed Windows access-mask/share regressions and a POSIX test assertion using the old parent pathname.
- Validation was performed by GitHub Actions; no local tests were run. This is operation-specific hardening, not an application-wide TOCTOU guarantee. Other remaining work includes runtime-root creation, npm-managed files/process cwd, connection-time extension redirect/DNS-rebinding protections, and client/project-scoped runtime sessions and transaction ownership.


## 2026-12-25 — Transaction cleanup lifecycle coverage

- Added explicit regression tests for the two remaining transaction cleanup lifecycle outcomes: a successful project save whose staging cleanup fails must still report `status=committed` with `cleanup.ok=false` and keep the finalized session for pruning; expired-session pruning must log the cleanup error and retain the session for retry.
- Test-only commit 560ba73 added `test_project_edit_commit_reports_cleanup_pending_after_save` and `test_expired_session_pruning_retains_session_when_cleanup_fails`.
- Push run 51751123695 and PR-synchronize run 51751129210 both passed. Ubuntu ran 123 tests; Windows passed 18 native filesystem tests and 26 shared path-policy tests (5 expected skips). Frozen v4 CLI/source-contract checks, compilation, legacy self-test, deterministic portable bundle build, and generated-bundle self-test passed.
- Validation was performed by GitHub Actions; no local tests were run.


## 2026-12-25 — Runtime-root creation and subprocess cwd hardening

- Test-first commit a70244f added regressions for an explicit runtime-root symlink escape, a parent-directory symlink swap after authorization, and setup using `Path.mkdir`; it also added a native Windows test requiring the created runtime-root handle to block rename.
- Implementation commits 53bd58b, 7e10e9a, and 9e189dd added `open_directory_anchor(create=True)`, POSIX descriptor-relative component creation (new components use mode 0700), native Windows handle-relative creation, retained-root publication for sidecar.js/package.json, and explicit host path-policy authorization for non-default runtime paths. A follow-up isolated borrowed-anchor support to `atomic_output_file_in_directory()` so the existing generic `atomic_output_file()` contract and Windows close behavior remained unchanged.
- Test-first commits ddaf0c5 and 2e94475 added a real POSIX child-process cwd test that renames the runtime pathname and proves the subprocess writes under the original directory object, npm command assertions for both lockfile-only installation and `npm ci`, native Windows ancestor-handle retention, and a Node startup assertion that the sidecar entry is relative to the anchored cwd.
- Implementation c53d069 added `directory_anchor_subprocess_cwd()`. POSIX uses `/proc/self/fd/<descriptor>` with the descriptor included in `pass_fds`; Windows uses the absolute path while retaining every ancestor directory handle (which denies delete-sharing) until process creation returns. The npm lockfile-only and `npm ci` subprocesses use these cwd options. Node sidecar startup also uses the same anchored cwd and launches `sidecar.js` as a relative entry point.
- Test-first commit 9ab21a2 added coverage for the compatibility boundary: unsupported native cwd mechanisms must use the legacy pathname fallback outside strict mode, while strict mode fails closed. Implementation f159dc6 added that fallback and made Node startup avoid trying to open unavailable native anchors.
- Final validation on implementation/fallback commit f159dc6 passed push run 51753761482 and PR-synchronize run 51753768534. Ubuntu ran 131 tests; Windows passed 20 native filesystem tests and 26 shared path-policy tests (5 expected skips). Frozen v4 CLI/source-contract checks, compilation, CLI validation, legacy self-test, deterministic bundle build, and generated-bundle self-test all passed. No local tests were run.
- Scope limitation: the process cwd is anchored, so parent-path replacement cannot redirect npm or Node into a different runtime directory during startup on the supported backends. npm still creates and mutates package-lock.json/node_modules entries by pathname; a same-user actor able to mutate the private runtime root could race those individual child entries after preflight. This is not an application-wide TOCTOU guarantee.


## 2026-12-25 — Connection-pinned screenshot extension network boundary

- Test-first commit d28e819 added fake-resolver regressions for one-time host resolution, mixed public/private answer rejection, literal private IP rejection, DNS failures, and screenshot URL/GET/redirect/TLS-pin requirements. The new test file was added to the explicit GitHub Actions download and compile lists.
- resolve_extension_host_addresses() in src/scratch_mcp/security/urls.py resolves each unique trusted HTTP(S) hostname once per screenshot, rejects the entire DNS answer set if any address is not globally routable, and returns a pinned numeric IP. The Node screenshot fetch dials that numeric IP directly while preserving the original Host header, TLS server name, and certificate hostname verification. Redirect responses are rejected; only exact host-trusted GET URLs are fulfilled through the pinned transport.
- The Playwright BrowserContext blocks service workers, closes WebSockets, and routes all HTTP requests. WebRTC, WebTransport, EventSource, and WebSocket APIs are disabled in page and dedicated-worker contexts; both global bindings and prototype constructor references are sealed. SharedWorker is blocked rather than adapted.
- Test-first commit 3b41906 extended coverage to dedicated Worker and SharedWorker egress. Dedicated Worker uses a Blob bootstrap that recursively applies the same network guard before loading the original script. The bootstrap Blob is revoked from inside the worker after import, with parent cleanup on error/termination; no synthetic postMessage is injected into the extension protocol.
- Test-first commit b0fc74f exposed native constructor access through prototype.constructor; implementation 60e63bd locks both the global constructor and the native prototype constructor. Test-first commit 5b72494 removed a synthetic bootstrap-ready message; implementation 0be285e revokes the bootstrap Blob URL inside the worker.
- Test-first commit e6bf6b0 added a classic-worker relative-import regression. Implementation 604b372 wraps classic importScripts() so relative paths are rebased against the original worker script URL; module workers import the original absolute script URL. The worker self.location.href still identifies the Blob bootstrap, so code that inspects its own location may observe a different URL. This was not tested against a live Scratch/TurboWarp/PenguinMod runtime.
- The generated-source assertion for the URL-base expression was corrected in test commit 71c56a8. Push run 51759065516 and PR-synchronize run 51759070914 passed 147 Ubuntu tests, 20 native Windows filesystem tests, and 26 shared Windows path-policy tests (5 expected skips), plus all frozen v4 CLI/source-contract, compile, legacy self-test, deterministic portable bundle, and generated-bundle gates. No local tests were run.
- Scope limitation: these controls are for vm_screenshot, not a process-wide firewall or application-wide egress-isolation proof. The persistent Node VM cannot load remote extensions. SharedWorker is disabled. DNS and Node routing tests use mocked resolver results and source-contract assertions; no live remote fetch or matching-editor runtime conformance tests have been run.


## 2026-12-25 — Isolated npm lockfile generation and publication

- Audited `NodeSidecarClient._setup_with_anchor()`: npm lockfile-only generation previously ran in the live runtime root. The host preflighted `package-lock.json`, but npm then reopened that child by pathname, leaving a same-user symlink-swap race.
- Test-first commit 7f329bb added `test_npm_lockfile_generation_cannot_follow_runtime_child_symlink_swap`. Push run 51759942392 reproduced the issue: the fake npm process replaced the lockfile child with a symlink after preflight and its pathname write changed the external sentinel. The native Windows filesystem tests passed on the test-only commit.
- Implementation commit ece42ac adds `create_temporary_directory_anchor()` and `open_file_in_directory()` to the shared path layer and exports them. POSIX creates a mode-0700 child with `mkdirat`, opens it with `O_DIRECTORY|O_NOFOLLOW`, and performs regular-file input relative to the retained descriptor. Windows creates and opens the staging child relative to the retained native directory handle and reads files through native relative opens that reject reparse points.
- When no package lock exists, npm's `install --package-lock-only --ignore-scripts` now runs in a random private staging directory under the retained runtime-root anchor. The generated lockfile is opened without following links and copied into the live runtime root through `atomic_output_file_in_directory()`, replacing a raced final symlink entry rather than following it. The staging tree is removed through the existing parent-anchor-relative recursive cleanup helper.
- Existing package locks are checked through an anchored no-follow file open when supported. Non-strict platforms without native handle-relative support retain a documented temporary-directory/pathname compatibility fallback; strict mode already requires a safe root and subprocess cwd backend.
- Push run 51760218815 and PR-synchronize run 51760221550 both passed: Ubuntu 148 tests; Windows 21 native filesystem tests; Windows 26 shared path-policy tests (5 expected skips); frozen v4 CLI/source-contract checks, compilation, CLI validation, legacy self-test, deterministic portable bundle build, and generated-bundle self-test.
- Scope limitation: this does not make `npm ci` safe against every same-user child-entry race. `npm ci` still reads the published `package-lock.json` by pathname and creates/changes `node_modules` entries by pathname while running in the correctly anchored runtime cwd. A robust solution needs to isolate installation in its own private staging tree and publish the completed dependency tree under a separate, reviewed directory-handle design. No application-wide TOCTOU guarantee is claimed. No local tests were run.


## 2026-12-25 — npm ci staging and handle-relative dependency-tree publication

- Test-first commit 6a29d0b added `test_npm_ci_fails_closed_on_runtime_node_modules_symlink_swap` to reproduce a same-user swap of the live runtime `node_modules` child during `npm ci`. Push run 51760980251 reproduced the regression: the fake npm process wrote into the external target because installation still used the live runtime cwd. The initial test iteration also exposed a cwd assertion that needed to reflect the pre-fix behavior; that test was corrected after implementation.
- Implementation commit 2d198b8 moves both lockfile generation and `npm ci` into one random staging directory created relative to the retained runtime-root anchor. Existing lockfiles are opened no-follow relative to the root anchor and copied into staging; missing lockfiles are generated there, opened no-follow, and atomically published into the runtime root. npm ci reads the staged lockfile and creates the complete staged `node_modules` tree without writing into the live runtime root.
- Added `rename_directory_in_directory()`: POSIX opens and validates the staged source directory, performs a descriptor-relative rename between retained parent descriptors, then verifies that the published destination has the same device/inode identity. Windows opens the source directory with native relative NT operations and renames the opened directory handle relative to the retained destination handle. `remove_tree_in_directory()` gained `close_anchor=False` so the runtime-root anchor can be held across safe removal and publication.
- After npm ci succeeds, setup safely removes the prior live `node_modules` entry relative to the retained root and publishes the complete staged directory. A live symlink/reparse swap is rejected by the safe recursive remover; npm has not written through that link because its cwd is the private staging directory. The staged directory and its contents are cleaned with the existing recursive helper on success/failure.
- Added POSIX and native Windows regression coverage for staged directory publication, plus the end-to-end live-root symlink-swap test. Test correction commit 62d1cd8 changes the expected POSIX failure to OSError (CPython's fd-relative rmtree raises this for a symlink root) and imports the path helper module in the POSIX publication test.
- Push run 51761482852 and PR-synchronize run 51761489622 both passed: Ubuntu 150 tests; Windows 22 native filesystem tests; Windows 26 shared path-policy tests (5 expected skips); frozen v4 CLI/source-contract checks, compilation, CLI validation, legacy self-test, deterministic portable bundle build, and generated-bundle self-test.
- Scope limitation: this is install-tree staging and safe publication, not an OS sandbox. npm lifecycle scripts still execute during npm ci under the server's identity. A malicious or compromised lifecycle script, or another process running as the same user with access to the private staging tree, may modify that tree or other writable paths. Stronger isolation would require a restricted process identity or OS-level sandbox. Unsupported non-strict platforms retain a pathname compatibility fallback. No application-wide TOCTOU guarantee is claimed. No local tests were run.


## 2026-12-25 — Owner/project-scoped VM runtime sessions

- Added a runtime-session registry keyed by the authenticated owner scope and canonical project path. Repeated access to the same owner/project reuses one VM and Node sidecar; a different owner or project receives independent runtime instances.
- Added ContextVar-backed compatibility proxies for BUILTIN_VM, NODE_SIDECAR, and ACTIVE_VM_ENGINE. MCP handlers bind the correct session before accessing the legacy implementation names; process-level defaults remain for CLI/self-test compatibility only.
- Added per-owner active-project selection. Pathless VM controls resolve only the current owner's active project; vm_load and vm_run_test activate the appropriate project. Sidecar setup uses a separate owner-scoped setup session and cannot become an active project session.
- Added bounded session lifecycle management: inactivity expiry, a maximum session count, non-blocking lock checks before eviction, per-session synchronization, cleanup after project removal, and shutdown disposal. Eviction/disposal avoids closing a sidecar during an active operation.
- Project-edit transactions retain their authenticated owner scope. A transaction's runtime context is resolved from its authorized original project path, and transaction ID ownership is checked before use. Streamable HTTP identity is derived from the MCP SDK-verified OAuth access token; caller-controlled headers and _meta are not identity. Stdio remains process-scoped. The standalone server does not configure an OAuth verifier itself, so HTTP transaction use requires a host-provided verified auth context and otherwise fails closed.
- Added regression coverage for owner/project session separation, VM and Node sidecar proxy context isolation, session-scoped engine selection, transaction ownership, and OAuth identity handling. Validation on d47477d: push run 51764873240 and PR-synchronize run 51764877965 both passed. Ubuntu ran 163 tests; frozen v4 compatibility checks, legacy self-tests, deterministic portable bundle build, and generated-bundle self-test passed; native Windows filesystem-security tests also passed. No local tests were run.
- Scope of evidence: these regressions prove session registry/proxy separation and preserve the compatibility surface. They do not yet prove owner isolation across two live MCP transport connections or runtime parity with matching Scratch/TurboWarp/PenguinMod versions. The next task is transport-level multi-client integration coverage for session activation, project switching, pathless VM operations, and teardown.


## 2026-12-25 — Owner/project runtime isolation and activation lifecycle

- Added a bounded runtime-session registry keyed by verified owner scope and canonical project path. Every owner/project receives its own BuiltinScratchVM, NodeSidecarClient, active engine selection, and session lock. Pathless VM controls resolve only that owner's active project; vm_load and test runs activate their session only after the tool body completes successfully.
- Replaced process-wide live VM/sidecar globals with ContextVar-backed compatibility proxies. VM setup, VM load/control/input/run/watch/debug/profile/inspect, screenshot/SVG/package operations, project-edit test runs, and server status bind to SDK-injected request context. Process-default VM instances remain for CLI and self-test compatibility.
- Runtime sessions have an inactivity expiry and a maximum registry size. Pruning and explicit disposal acquire the session lock non-blockingly before closing sidecars, so an in-flight operation is not torn down. Server shutdown closes all remaining session sidecars.
- vm_setup_sidecar has a separate owner-scoped setup session; an explicit runtime root is stored for that owner and inherited by its later project sessions. Project edit resolves the original authorized path from the owner-checked transaction when path is omitted and binds any VM test run to that owner/project runtime.
- The SDK-injected Context is not model-visible. Stdio uses a process-local owner scope. HTTP derives owner scope only from the verified OAuth access token; custom headers and _meta are not identity. Anonymous/stateless HTTP without a verified identity fails closed. The standalone server does not itself configure an OAuth verifier; hosting must supply the SDK's verified auth context.
- Follow-up test-first commit ca5aab1 added pathless active-project routing and failed-load activation regressions. It reproduced the fact that the previous context manager marked a project active before the VM load completed. Fix commit b679281 now activates only after a successful body exit while still holding the per-session lock; a failure leaves the prior active project unchanged.
- Push run 51765444181 and PR-synchronize run 51765450774 both passed: Ubuntu 165 tests; Windows 22 native filesystem tests; Windows 26 shared path-policy tests (5 expected skips); frozen v4 CLI/source-contract checks, compilation, legacy self-test, deterministic portable bundle build, and generated-bundle self-test. No local tests were run.
- Scope limitation: this is unit/regression coverage of owner resolution, registry separation, ContextVar routing, pathless owner selection, and activation lifecycle. It does not yet prove isolation across two simultaneous live MCP transport connections, real process-level sandboxing, or editor/runtime semantic parity. The current frozen v4 VM tools expose one active project per client rather than an explicit project-session ID; a future versioned API can add explicit selection without changing the frozen contract.


## 2026-12-25 — Authenticated multi-client Streamable HTTP runtime integration

- Added `tests/test_mcp_runtime_integration.py`, which starts the actual MCP server's Streamable HTTP ASGI application and connects two independent official SDK clients through separate `httpx2` transports. Each client sends a distinct bearer token; an SDK `TokenVerifier` returns `AccessToken` objects and the real MCP authentication middleware supplies the verified request context consumed by `_request_owner_scope`.
- The test loads the same Scratch project under both principals and asserts distinct runtime registry entries and distinct built-in VMs. It interleaves VM frame steps and checks each client's frame count independently, switches client A to a second project while client B remains on the shared project, reconnects A with the same verified token and checks its active project is retained, then disposes B's runtime session and verifies A remains usable while B's pathless inspect fails closed.
- The ASGI app uses an explicit `localhost:8000` host because the MCP SDK's default DNS-rebinding protection allows `localhost:<port>` rather than a port-less host header. CI pins and installs `mcp==2.4.1` for this integration module; the module skips when the optional SDK dependency is absent in a local environment.
- Validation on `899f25d`: push run [51768866414](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51768866414) and PR-synchronize run [51768871302](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51768871302) both passed. Ubuntu ran 166 tests; native Windows filesystem-security tests and shared Windows path-policy tests passed; frozen v4 CLI/source contract, compilation, deterministic bundle build, legacy self-test, and generated-bundle self-test passed.
- Evidence boundary: this is an end-to-end SDK client/server and authentication-middleware integration over an in-process ASGI HTTP transport. It does not open a real network socket, validate a production OAuth provider, prove remote host deployment, or establish Scratch/TurboWarp/PenguinMod runtime parity. The two clients are interleaved while both are connected, but requests are sequential; overlapping concurrent VM requests still need stress coverage.
- Next test task: run simultaneous requests from two verified owners with deliberate scheduling overlap and verify that ContextVar-bound component access, session locks, and active-project routing remain isolated.


## 2026-12-25 — Concurrent authenticated VM request isolation

- Extended the authenticated multi-client Streamable HTTP integration test to overlap two `vm_control(action='step')` calls from separate verified principals using `asyncio.gather`.
- Patched `BuiltinScratchVM.step` within the test with a `threading.Barrier(2)`. Both tool handlers must enter the barrier concurrently; each worker then inspects the request-local runtime ContextVar and asserts that the bound session's built-in VM is exactly the instance receiving the call. The test also asserts distinct owners, the same canonical project path, two distinct VM object identities, and independent final frame counts.
- The first CI iteration exposed only a stale post-switch frame-count assertion (`7` instead of `11`) after adding the extra concurrent steps. The assertion was corrected; the barrier/context assertions themselves passed.
- Validation on `6821462`: push run [51769332421](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51769332421) passed. Ubuntu ran 166 tests; the frozen v4 CLI/source contract, compilation, deterministic bundle build, legacy self-test, and generated-bundle self-test passed; native Windows filesystem-security and shared path-policy tests passed (22 and 26 tests respectively, 5 expected skips in the shared suite). The matching PR-synchronize run was queued behind an older PR run at the time of this update; the prior authenticated multi-client-only PR run passed on commit `899f25d`.
- Scope: concurrency is exercised through two real MCP SDK clients and the authenticated Streamable HTTP handler over an in-process ASGI transport. This does not open a real TCP socket or validate production OAuth provider configuration. No local tests were run.


## 2026-12-25 — Default-deny npm lifecycle scripts

- `NodeSidecarClient.setup(install=True)` now invokes `npm ci --ignore-scripts` by default. The earlier lockfile-only generation step remains `--ignore-scripts` unconditionally.
- A server host may explicitly opt in to package lifecycle hooks by setting `SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1` in the server process environment before launch. This is deliberately not an MCP tool parameter or project-controlled value. Any other value leaves hooks disabled.
- `vm_setup_sidecar` reports `npm_lifecycle_scripts_enabled` and `npm_lifecycle_scripts_policy` so callers can see whether the host opted in. With scripts disabled, packages that require an install-time build or download hook may remain incomplete; the setup response exposes that policy rather than implying a fully prepared runtime.
- This is defense-in-depth, not an OS sandbox. If the host explicitly enables scripts, package-provided code still runs with the server's OS identity and may access other resources writable by that identity. Private staging and handle-relative publication protect the install tree but do not contain script execution.
- Added regression tests that assert `--ignore-scripts` appears in the default `npm ci` command and is absent only when the explicit host environment opt-in is set.
- Validation on `2a6ab7b`: push run [51770012099](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51770012099) and PR-synchronize run [51770017655](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/51770017655) both passed. Ubuntu ran 167 tests; Windows native filesystem-security tests and shared path-policy tests passed (22 and 26 tests respectively, 5 expected skips in the shared suite); frozen v4 contracts, CLI verification, deterministic bundle generation, legacy self-tests, and generated-bundle self-tests passed.
