# AI Context — Scratch MCP

Last verified: 2026-12-28 (GitHub)

## Product objective
Build an AI-first engineering environment that can achieve the meaningful outcomes available in Scratch 3, TurboWarp, and PenguinMod editors while minimizing context size, tool round-trips, execution time, and risk of data loss.

## Strict repository and PR rules
- Repository: [harinandan31415-hub/Scratch-MCP](https://github.com/harinandan31415-hub/Scratch-MCP)
- **Work exclusively on `v5-next`. Never modify `main`.**
- PR [#2](https://github.com/harinandan31415-hub/Scratch-MCP/pull/2) must remain **OPEN + DRAFT**, with base `v5-foundation`. Never merge it or mark it ready.
- Last verified project-code checkpoint before context-only documentation: `18194267d38f7969f02cfda739ae29289fa1a3bd46f86d80103b8a1d1868484e`.
- Latest code commit at that checkpoint: `security: retire partial Scratch extension loads on failure`.
- `main` remains the original v4.0.0 baseline.

## Read order
1. `docs/SESSION_HANDOFF.md` — read the **Live status override** at the top before older historical checkpoints.
2. `README.md` — product objective, architecture direction, core principles, and documentation index.
3. `docs/PRODUCT_VISION.md`, `docs/ARCHITECTURE.md`, `docs/EDITOR_PARITY.md`, and `docs/SECURITY_MODEL.md` as relevant.
4. `docs/ROADMAP.md`, `docs/TEST_STRATEGY.md`, and `docs/DEVELOPMENT_LOG.md`.
5. Relevant implementation, tests, workflow definitions, and generated bundle tooling.

## Architecture and frozen compatibility
- The modular Python package under `src/scratch_mcp/` is the canonical direction.
- The legacy `Scratch MCP.py` is the current large implementation and a v4 compatibility reference during migration.
- Single-file bundling is optional and must not constrain architecture.
- Frozen v4 interface: exactly **59 tools and 7 resources**. Do not change its contract casually; its source-contract tests and CI gates are mandatory.
- Target editor-equivalent outcomes, not tool-count growth.

## Critical security and behavior invariants
- Preserve unknown/editor-specific project data unless explicitly asked to remove it.
- Central path authorization, safe archive/file I/O, atomic edits, recoverable transactions, and fail-closed behavior are core requirements.
- Host-owned extension trust is mandatory. Model-provided approval claims are not authorization.
- The pinned Scratch VM extension-worker bridge remains fail-closed in the public path until the complete current-head integration gate passes and the host administrator explicitly enables it with `SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER=1`.
- PenguinMod remote custom extensions remain disabled; do not route them through Scratch's adapter or enable an unsandboxed path.
- `node:vm` is not an OS process sandbox. Never claim it provides OS-level isolation.
- Keep Scratch, TurboWarp, PenguinMod, browser screenshot, and Node sidecar compatibility distinctions explicit.

## Current code and validation checkpoint
- Live `v5-next` code checkpoint: `18194267d38f7969f02cfda739ae29289fa1a3bd46f86d80103b8a1d1868484e`.
- The latest code change retires partial Scratch VM loads and terminates tracked extension workers if loading fails.
- Push run [52062995830](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/52062995830) and PR run [52062999965](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/52062999965) ended as failures within seconds. The GitHub job records had no runner name and no steps; logs were unavailable. Treat these attempts as **inconclusive runner/queue failures**, not as passing validation and not as evidence that tests failed in code. The latest bridge/cleanup changes still require a complete successful current-head CI run.
- Do not enable the public worker bridge just because code is present; require the full pinned-worker integration gate first.
- The context-only documentation commits follow the recorded code checkpoint and do not alter implementation.

## Next action
Before any code change, verify live `v5-next` HEAD and PR #2 state. Retry/inspect current-head CI when runners are available. If CI reaches actual test steps, diagnose real failures; if it again fails before runner assignment, record that precisely and do not change code based on an unexecuted test suite.

## Key documentation
- Product vision: `docs/PRODUCT_VISION.md`
- Architecture: `docs/ARCHITECTURE.md`
- Editor parity: `docs/EDITOR_PARITY.md`
- Security: `docs/SECURITY_MODEL.md`
- Roadmap: `docs/ROADMAP.md`
- Test strategy: `docs/TEST_STRATEGY.md`
- Development log: `docs/DEVELOPMENT_LOG.md`
- Session handoff: `docs/SESSION_HANDOFF.md`
