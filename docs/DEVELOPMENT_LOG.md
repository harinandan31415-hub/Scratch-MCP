[object Object]
## 2026-12-24 — Strict-workspace transaction fix

- Changed project_edit transaction staging to create its temporary work directory beside the already-authorized source project, keeping intermediate project reads inside the configured workspace.
- Reordered initialization so copying, fingerprinting, and project indexing finish before the transaction is registered.
- Added exception cleanup so failures during transaction initialization remove the temporary work directory and do not leave an orphaned session.
- Added regression tests for strict-workspace begin/rollback and injected index failure cleanup.
- GitHub Actions run 51618678059 passed the full v5 regression workflow, including unittest discovery, legacy self-test, and generated bundle self-test.

## Next

Confirm the CI run, then address project-level commit synchronization and unique backups.
