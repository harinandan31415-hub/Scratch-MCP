from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from scratch_mcp.contracts import annotation_to_schema, extract_contracts


ROOT = Path(__file__).resolve().parents[1]
LEGACY_SOURCE = ROOT / "Scratch MCP.py"
FROZEN_BASELINE = ROOT / "baseline" / "v4-tool-contracts.json"


class AnnotationSchemaTests(unittest.TestCase):
    def test_primitive_annotations(self) -> None:
        import ast

        self.assertEqual(annotation_to_schema(ast.parse("str", mode="eval").body), {"type": "string"})
        self.assertEqual(annotation_to_schema(ast.parse("int", mode="eval").body), {"type": "integer"})
        self.assertEqual(annotation_to_schema(ast.parse("float", mode="eval").body), {"type": "number"})
        self.assertEqual(annotation_to_schema(ast.parse("bool", mode="eval").body), {"type": "boolean"})

    def test_optional_list_and_dict_annotations(self) -> None:
        import ast

        optional = annotation_to_schema(ast.parse("Optional[list[str]]", mode="eval").body)
        self.assertEqual(optional["anyOf"][0], {"type": "array", "items": {"type": "string"}})
        self.assertEqual(optional["anyOf"][1], {"type": "null"})
        mapping = annotation_to_schema(ast.parse("dict[str, Any]", mode="eval").body)
        self.assertEqual(mapping, {"type": "object", "additionalProperties": {}})


class ContractExtractionTests(unittest.TestCase):
    def test_extracts_tool_schema_and_resource(self) -> None:
        source = '''
def build_server():
    @mcp.tool()
    def combine(name: str, count: int = 2, tags: Optional[list[str]] = None) -> dict[str, Any]:
        """Combine a name and items."""
        pass

    @mcp.resource("demo://guide")
    def guide() -> str:
        """A demonstration resource."""
        return ""
'''
        manifest = extract_contracts(source, "example.py")
        self.assertEqual(manifest["tool_count"], 1)
        self.assertEqual(manifest["resource_count"], 1)
        self.assertEqual(manifest["tool_names"], ["combine"])
        schema = manifest["tools"][0]["input_schema"]
        self.assertEqual(schema["required"], ["name"])
        self.assertEqual(schema["properties"]["name"], {"type": "string"})
        self.assertEqual(schema["properties"]["count"]["default"], 2)
        self.assertEqual(schema["properties"]["tags"]["default"], None)
        self.assertEqual(manifest["resources"][0]["uri"], "demo://guide")

    def test_v4_surface_has_expected_tool_count_and_key_tools(self) -> None:
        manifest = extract_contracts(LEGACY_SOURCE.read_text(encoding="utf-8"), LEGACY_SOURCE.name)
        self.assertEqual(manifest["server_version"], "4.0.0")
        self.assertEqual(manifest["tool_count"], 59)
        self.assertTrue({
            "server_status",
            "project_create",
            "project_validate",
            "block_patch_ast",
            "vm_load",
            "vm_debug",
            "project_edit",
        }.issubset(set(manifest["tool_names"])))


    def test_injected_mcp_context_is_not_exposed_in_tool_schema(self) -> None:
        source = '''
def build_server():
    @mcp.tool()
    def transaction(action: str, *, ctx: MCPContext) -> dict[str, Any]:
        """Edit a transaction."""
        pass
'''
        manifest = extract_contracts(source, "context_example.py")
        self.assertEqual(manifest["tool_count"], 1)
        self.assertEqual([p["name"] for p in manifest["tools"][0]["parameters"]], ["action"])
        self.assertEqual(manifest["tools"][0]["input_schema"]["required"], ["action"])

    def test_v4_source_contracts_match_frozen_baseline(self) -> None:
        self.assertTrue(FROZEN_BASELINE.is_file(), "Frozen v4 contract baseline is required.")
        current = extract_contracts(LEGACY_SOURCE.read_text(encoding="utf-8"), LEGACY_SOURCE.name)
        frozen = json.loads(FROZEN_BASELINE.read_text(encoding="utf-8"))
        def surface(manifest):
            return {
                key: manifest[key]
                for key in ("format", "server_name", "server_version", "tool_count",
                            "resource_count", "tool_names", "tools", "resources")
            }

        self.assertEqual(surface(current), surface(frozen))

    def test_v4_cli_discovery_matches_static_contracts(self) -> None:
        manifest = extract_contracts(LEGACY_SOURCE.read_text(encoding="utf-8"), LEGACY_SOURCE.name)
        result = subprocess.run(
            [sys.executable, str(LEGACY_SOURCE), "--list-tools"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        cli_names = sorted(line.strip() for line in result.stdout.splitlines() if line.strip())
        self.assertEqual(cli_names, manifest["tool_names"])

    def test_v4_version_cli(self) -> None:
        result = subprocess.run(
            [sys.executable, str(LEGACY_SOURCE), "--version"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("4.0.0", result.stdout)


if __name__ == "__main__":
    unittest.main()
