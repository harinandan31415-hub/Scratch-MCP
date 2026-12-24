# Session Handoff

Last updated: 2026-12-24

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
- The v5 reliability sprint now adds same-project commit serialization across fingerprint verification and atomic persistence, plus collision-resistant, byte-verified automatic and manual backups. The regression workflow is the validation gate for this change.
- The existing v5 CI run at 37a2fa00439a73ce46ff3c9131d29f903c946d51 succeeded.

## Current implementation facts

- The legacy Scratch MCP.py file is still the main server and contains roughly 9,600 lines.
- The existing compatibility interface has 59 tools and 7 resources.
- Ten Python files exist under src/scratch_mcp/, but the whole application has not yet been migrated to the package.
- Existing extracted areas include archive/path/URL security, project indexing, pseudocode rendering, semantic diffing, and similarity.
- The v5 regression workflow builds and tests an optional portable bundle. This must not remain an architectural requirement.

## Confirmed engineering concerns to investigate and fix

1. project_edit creates temporary transaction directories with tempfile.mkdtemp() outside the configured workspace by default. Strict path mode can therefore reject the transaction's own staged project when it is indexed or loaded. Transaction initialization also registers the session before its first index operation, so a failure may leave a stale session and work directory.
2. Commit fingerprint validation and ProjectStore.save_atomic() are not covered by a single per-project lock. Two concurrent transactions based on the same file can both pass the fingerprint check and the later commit can overwrite the earlier commit.
3. Backup names use second-resolution timestamps and may collide when the same project is saved more than once in a second.
4. Model-supplied approval booleans are not a real authorization mechanism for unsandboxed extensions. The design must use an actual user/host confirmation and a persistent trust policy.
5. Runtime state is process-global (BUILTIN_VM, NODE_SIDECAR, ACTIVE_VM_ENGINE). Multi-client HTTP use needs client/project-scoped sessions.
6. Path authorization must be audited for every source, destination, notes, checkpoint, backup, temporary, import/export, and runtime-sidecar path.
7. Real Scratch/TurboWarp/PenguinMod runtime conformance is not established by the current built-in self-tests.

These are code-review findings to convert into failing tests before changing behavior.

## Next task order

1. Add failing tests for concurrent commits and backup-name collisions.
2. Introduce per-project synchronization so optimistic fingerprint verification and final replacement are one protected operation.
3. Make backup names collision-resistant and test backup contents.
4. Audit central path authorization across every MCP tool and sidecar.
5. Design real authorization for custom extension registration/loading; do not accept model-provided booleans as proof.
6. Design client/project-scoped runtime sessions and transaction ownership.
7. Continue extracting project storage and editing services into src/scratch_mcp/ with compatibility wrappers and parity tests.

## Working rules

- Keep changes small and reviewable.
- Add a regression test before fixing a discovered bug.
- Do not add tools merely to increase tool count.
- Do not remove or rewrite the legacy implementation until equivalent behavior is covered.
- Never claim runtime/editor parity without matching-version evidence.
- Update this handoff and DEVELOPMENT_LOG.md at the end of every substantial development session.
