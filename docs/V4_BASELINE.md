# v4.0.0 Regression Baseline

The v4 single-file implementation is the compatibility reference while v5 is
built incrementally. Before extracting behavior, preserve the source-level
MCP interface and run its existing self-test.

## Baseline capture

Run from the repository root:

```bash
python "Scratch MCP.py" --version
python "Scratch MCP.py" --list-tools
python "Scratch MCP.py" --list-resources
python "Scratch MCP.py" --self-test
PYTHONPATH=src python tools/capture_v4_contracts.py
PYTHONPATH=src python -m unittest discover -s tests -v
```

The capture tool writes a JSON manifest containing every registered tool's
Python signature, annotation-derived input schema, default values or default
expressions, docstring, plus registered resource URIs. The manifest also
contains the source SHA-256 and the source version.

The manifest is intentionally described as a **source-contract snapshot**.
It is not a substitute for an MCP `tools/list` request against a running
server. Add a live SDK/transport schema snapshot after the supported MCP SDK
version is selected and pinned.

## Test boundaries

- The v4 `--self-test` is executed against the untouched implementation.
- Static contract tests check that tool names and argument signatures remain
  stable during the first modularization steps.
- Unit tests for extracted modules should use standard-library `unittest`
  unless a pinned development dependency is introduced.
- Built-in VM tests must be labeled separately from real Scratch,
  TurboWarp, and PenguinMod runtime conformance.
- Real runtime, screenshot, and packaging tests remain opt-in until their
  matching sidecars are installed and isolated.

## Initial migration rule

Do not move or rewrite v4 business logic until the baseline job passes and the
captured manifest has been reviewed and committed. The first implementation
change should be a small, independently testable component with no change to
existing tool behavior.


## Frozen baseline

A successful GitHub Actions baseline run stores the complete source-contract
manifest at `baseline/v4-tool-contracts.json`. It contains all 59 tool names,
Python parameters, annotation-derived schema fragments, defaults, docstrings,
and all 7 resource URIs, with the legacy source SHA-256.

Subsequent regression runs compare the freshly extracted manifest to this
committed file. Contract drift therefore fails the tests until it is reviewed
and the baseline is deliberately updated. The baseline is derived from source
signatures; it is not yet a live MCP SDK-generated tools/list snapshot.


## Runtime and security compatibility

The original v4 tool signatures remain the compatibility contract. The shared
path resolver is now active in the source-repository layout and preserves
legacy behavior unless path mode is explicitly configured. Archive validation
and sidecar process/dependency tests are part of the same Python regression job.
