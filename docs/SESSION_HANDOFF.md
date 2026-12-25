# Session Handoff

Last updated: 2026-12-25

## Product objective

Enable AI to perform the full range of meaningful operations available in the Scratch, TurboWarp, and PenguinMod editors on their projects, while keeping AI context, tool round-trips, execution time, and risk of data loss low.

The modular Python package is canonical. The historic single-file implementation is a compatibility reference during migration; single-file generation is optional, not a product constraint.

## Branch and repository state

- Current working branch: v5-next.
- Base: v5-foundation at 37a2fa00439a73ce46ff3c9131d29f903c946d51.
- main remains the original v4.0.0 upload.
- v5-foundation contains the recovered v5 work and its commit history.
- v5-next currently updates README.md, PRODUCT_VISION.md, ARCHITECTURE.md, and ROADMAP.md to reflect the clarified objective.
- Strict-workspace transaction staging and initialization cleanup are covered by regression tests and passed on commit ce2433c.
- Runtime sidecar child paths are containment-checked beneath the runtime root; commit 28730e0 passed Actions runs 51730670766 (push) and 51730677780 (PR synchronize), with 88 tests and the full v4/bundle gates passing.
- Custom extension registration and runtime loading require exact host-owned URL trust configured outside model/tool arguments; commit f860313 passed Actions runs 51731144782 (push) and 51731150865 (PR synchronize), with 92 tests and the full v4/bundle gates passing.
- The v5 reliability sprint added same-project commit serialization across fingerprint verification and atomic persistence, plus collision-resistant, byte-verified automatic and manual backups. GitHub Actions runs 51620352226 (push) and 51620361234 (PR synchronize) passed on implementation commit 8c97367.
- The existing v5 CI run at 37a2fa00439a73ce46ff3c9131d29f903c946d51 succeeded.

## Current implementation facts

- The legacy Scratch MCP.py file is still the main server and contains roughly 9,600 lines.
- The existing compatibility interface has 59 tools and 7 resources.
- Ten Python files exist under src/scratch_mcp/, but the whole application has not yet been migrated to the package.
- Existing extracted areas include archive/path/URL security, project indexing, pseudocode rendering, semantic diffing, and similarity.
- The v5 regression workflow builds and tests an optional portable bundle. This must not remain an architectural requirement.

## Completed reliability findings

- Strict-workspace transaction staging is created beside the authorized source project. Transaction sessions are published only after successful initialization, and initialization failures clean up their temporary directory.
- Project-edit commits use a shared per-canonical-project re-entrant lock around the optimistic fingerprint check and final atomic persistence. Direct ProjectStore.save_atomic() writes use the same lock.
- Automatic save backups and manual checkpoints use exclusive file creation, microsecond UTC timestamps plus UUID tokens, and SHA-256 verification of the copied bytes.
- Regression coverage proves the pre-fix race and timestamp collision, then passes after the implementation. CI ran 85 unit tests, the legacy self-test, the generated bundle build, and the generated bundle self-test.

## Remaining engineering concerns

1. Model-supplied approval booleans are not a real authorization mechanism for unsandboxed extensions. Use actual user/host confirmation and a persistent trust policy.
2. Runtime state is process-global (BUILTIN_VM, NODE_SIDECAR, ACTIVE_VM_ENGINE). Multi-client HTTP use needs client/project-scoped sessions.
3. Path authorization must be audited for every source, destination, notes, checkpoint, backup, temporary, import/export, and runtime-sidecar path, including symlink and TOCTOU boundaries.
4. Real Scratch/TurboWarp/PenguinMod runtime conformance is not established by the current built-in self-tests.

## Next task order

1. Audit central path authorization across every MCP tool and sidecar, including symlink/TOCTOU boundaries.
2. Design real authorization for custom extension registration/loading; do not accept model-provided booleans as proof.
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
