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
- CI validation is pending for this change; the wider filesystem audit remains open.
