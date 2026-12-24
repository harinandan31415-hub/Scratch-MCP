# Roadmap

Work should proceed in small verified releases, not a single risky rewrite.

## Stage 0 — Establish the baseline
- Preserve v4.0.0 as a tagged/reference baseline.
- Capture the 59 registered MCP tools, schemas, resources, and CLI behavior.
- Run the existing self-test and record its result.
- Create representative SB3, TurboWarp, PenguinMod, sprite3, SVG, audio, and malformed fixtures.
- Add a capability inventory and known limitations.

**Exit:** reproducible baseline and regression tests exist.

## Stage 1 — Security core
- Central path authorization and workspace roots.
- Resource budgets for archives, JSON, assets, block graphs, images, audio, and outputs.
- Strict archive validation and duplicate-name handling.
- Central network/extension policy.
- Subprocess lifecycle, deadlines, bounded output, and process-isolation hooks.
- HTTP localhost/authentication/client-isolation policy.
- Unique backups and project-level locking.

**Exit:** security regression suite passes; unsafe operations fail closed.

## Stage 2 — Modular extraction without behavior loss
- Create the package layout.
- Extract cohesive modules while maintaining stable internal interfaces.
- Move MCP registration to the public interface layer.
- Add deterministic bundle generation.
- Compare modular and generated distributions with the same tests.

**Exit:** no intentional feature regressions; bundle rebuild is deterministic.

## Stage 3 — Format and editor parity
- Build a versioned capability registry for Scratch/TurboWarp/PenguinMod.
- Audit block/opcode/field/input/mutation coverage.
- Improve bitmap and vector costume workflows.
- Expand sound editor capabilities.
- Complete sprite/stage property and monitor semantics.
- Improve extension and runtime settings compatibility.
- Preserve editor-specific and unknown archive data.

**Exit:** parity matrix has evidence and fixtures for each advertised capability.

## Stage 4 — Runtime and testing parity
- Harden real VM adapters.
- Isolate runtime sessions per client/project.
- Improve deterministic input, stepping, snapshots, debugging, and assertions.
- Add cross-runtime golden tests and visual regression.
- Clearly separate built-in VM approximations from real runtime behavior.

**Exit:** supported fixtures pass matching runtime smoke tests.

## Stage 5 — AI-native workflow
- Consistent context references and stable object identifiers.
- Plans with explicit read/write scope and risk summaries.
- Change previews showing semantic and asset diffs.
- Tests generated from project structure and user intent, without inventing expected outputs.
- One-call workflows that remain inspectable and reversible.
- Better error recovery and concise explanations.

**Exit:** AI can complete multi-step project tasks with bounded context and transparent changes.

## Stage 6 — Release engineering
- Locked Python and Node dependencies.
- CI lint/type/test/security scans.
- Reproducible modular package and generated single-file bundle.
- Versioned migration notes and capability matrix.
- Release artifacts and rollback instructions.
