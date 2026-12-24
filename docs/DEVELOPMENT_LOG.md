[object Object]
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
- CI validation is pending for the reliability commit; see the workflow run linked from the branch/PR before treating this change as validated.

## Next

Audit central path authorization across every tool and sidecar, then replace model-supplied extension approval flags and isolate runtime sessions by client/project.
