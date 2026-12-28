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
1. `docs/ACTIVE_GOAL.md` — current objective, definition of done, constraints, progress, blockers, and next action.
2. `docs/SESSION_HANDOFF.md` — read the **Live status override** at the top before older historical checkpoints.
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
- Latest project-code checkpoint: `18194267d38f7969f02cfda739ae29289fa1a3bd46f86d80103b8a1d1868484e`; latest code change retires partially loaded Scratch VMs and terminates tracked extension workers on load failure.
- The branch's last documentation-only checkpoint before this Goal Mode change was `2f083070a903c765250a0041d2015a7817017f82370723e837cd5f855f828179`.
- Latest observed push workflow on that checkpoint: [run 52322118385](https://github.com/harinandan31415-hub/Scratch-MCP/actions/runs/52322118385), completed with failures. The Windows filesystem security job passed. The Ubuntu compatibility job ran 202 tests and had one source-contract failure: `test_persistent_scratch_extension_bridge_remains_host_gated_until_ci_validation` expected a phrase to appear contiguously in extracted source, but the runtime message is split across adjacent string literals. The pinned dependency job failed in `_run_scratch_extension_worker_bridge_probe`: Node sidecar output was empty/non-JSON, causing `JSONDecodeError` / “Node sidecar returned invalid JSON-RPC output”; stderr was empty in the captured traceback. This is an actual test-run failure, not a runner-allocation failure.
- The public remote Scratch extension worker bridge remains host-gated by `SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER=1`; do not remove this gate until the full current-head integration workflow passes.
- PenguinMod remote custom extensions remain independently disabled. Frozen v4 compatibility remains exactly 59 tools and 7 resources.
- No current-head code fix has been applied for these failures. The context-maintenance change must not be mistaken for a code validation or repair.

## Goal workflow
- The active objective is stored in `docs/ACTIVE_GOAL.md`; one active goal per project unless the user explicitly requests otherwise.
- “Let's continue with Scratch MCP” resumes this repository and loads its active goal. Once the project is established in a conversation, “Let's continue our work” continues the same goal; adding “fast” prioritizes the next valuable action and keeps explanations concise without skipping safeguards or validation.
- Support natural-language operations: set a new goal, report status, pause, resume, change, and complete only after verifying the definition of done.
- Update the active goal and session handoff during substantial work. Archive materially replaced goals under `docs/goals/archive/` when useful.

## Next action
Verify live `v5-next` HEAD and PR #2 state, then investigate the two failures in push run 52322118385: the source-contract assertion and the Node sidecar worker-bridge smoke test. Do not remove the host gate or claim validation until the complete current-head integration workflow passes.

## Key documentation
- Product vision: `docs/PRODUCT_VISION.md`
- Architecture: `docs/ARCHITECTURE.md`
- Editor parity: `docs/EDITOR_PARITY.md`
- Security: `docs/SECURITY_MODEL.md`
- Roadmap: `docs/ROADMAP.md`
- Test strategy: `docs/TEST_STRATEGY.md`
- Development log: `docs/DEVELOPMENT_LOG.md`
- Active goal: `docs/ACTIVE_GOAL.md`
- Session handoff: `docs/SESSION_HANDOFF.md`
