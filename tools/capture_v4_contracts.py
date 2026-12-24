#!/usr/bin/env python3
"""Capture the v4 MCP tool/resource source contracts as a JSON manifest."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scratch_mcp.contracts import write_contracts  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(ROOT / "Scratch MCP.py"))
    parser.add_argument("--output", default=str(ROOT / "artifacts" / "v4-tool-contracts.json"))
    parser.add_argument("--expect-tools", type=int, default=59)
    args = parser.parse_args()

    manifest = write_contracts(args.source, args.output)
    print(
        f"Captured {manifest['tool_count']} tools and "
        f"{manifest['resource_count']} resources from "
        f"v{manifest['server_version']}."
    )
    if args.expect_tools is not None and manifest["tool_count"] != args.expect_tools:
        print(
            f"ERROR: expected {args.expect_tools} tools, found {manifest['tool_count']}.",
            file=sys.stderr,
        )
        return 1
    print(f"Manifest: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
