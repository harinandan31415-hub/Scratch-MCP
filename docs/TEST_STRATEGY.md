# Test Strategy

## Test layers

1. **Unit tests:** path policy (including filename-pattern traversal, symlink/junction directory enumeration, checkpoint-entry containment, and descriptor-relative open/output race injection), archive member validation, block serialization, symbol lookup, asset processing, compatibility rules, and transaction state.
2. **Golden fixtures:** known-good SB3/PMP/sprite3 projects with expected project JSON, asset hashes, script summaries, and semantic diffs.
3. **Round-trip tests:** load and save without edits; compare normalized project data and all asset bytes; unknown fields/members must survive.
4. **Mutation tests:** one focused operation per test, plus multi-operation transactions and rollback.
5. **Malformed-input tests:** truncated ZIPs, duplicate entries, invalid JSON, malformed block graphs, invalid media, and adversarial sizes.
6. **Property/fuzz tests:** block graph traversal, archive metadata, JSON schema boundaries, SVG parsing, and audio decoding.
7. **Runtime conformance:** run supported fixtures against matching real Scratch/TurboWarp/PenguinMod engines. Treat the built-in VM as a separate implementation with an explicit supported-opcode matrix.
8. **Integration tests:** MCP tool schemas, resource guides, stdio transport, HTTP security settings, sidecar lifecycle, timeouts, and client isolation.
9. **Release tests:** deterministic bundle build, package installation, CLI smoke tests, and modular-versus-bundled equivalence.

## Required project fixtures

- Minimal valid Scratch project.
- Large project with many blocks and assets.
- Project with standard block families and custom procedures.
- Project containing extension blocks and unknown editor metadata.
- TurboWarp project with runtime configuration and custom extension references.
- PenguinMod project with mod-specific fields/opcodes.
- Sprite3 with costumes, sounds, broadcasts, and naming collisions.
- SVG costumes with normal content and hostile resource references.
- WAV and MP3 assets covering supported operations.
- Invalid and adversarial archives.

## Release gates

A change that modifies project serialization must pass round-trip tests. A change that edits blocks must pass graph validation and fixtures for affected opcode families. A change that touches extensions, network, paths, archives, or subprocesses must pass the security suite. Folder-scan tests must verify both that path-bearing patterns are rejected and that recursive enumeration never crosses symlink/junction boundaries. Checkpoint tests must verify symlink/reparse entries are not followed or exposed; the Python 3.11 reparse fallback must be exercised with synthetic lstat metadata; subprocess tests must assert an authorized working directory. ProjectStore tests must inject filename and parent-directory swaps and verify descriptor-relative no-follow operations reject them; tests for non-POSIX fallbacks must not overstate their guarantees. Windows CI on windows-latest must exercise native handle-relative opens, final and parent reparse-point swaps, directory-move races, atomic rename/replacement, export failure preservation, exclusive creation, and fail-closed behavior when native APIs are unavailable. Shared path-policy tests must also run on Windows and compare canonical paths. Import/export tests must inject source-file swaps after authorization and export failures after destination creation, verifying that authorized handles reject the swap and atomic publication preserves the previous destination. Exported archives must be reopened and CRC-checked before publication. Runtime claims require matching real-engine verification.

## Failure policy

Tests should preserve failing inputs as reproducible fixtures when safe. Never auto-repair a fixture just to make a test pass. Report coverage honestly; lack of a real editor/runtime in CI must be stated rather than replaced with a claim of parity.
