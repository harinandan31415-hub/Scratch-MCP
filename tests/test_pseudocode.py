from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

from scratch_mcp.pseudocode import BuiltinPseudocodeRenderer, MENU_OPCODES, OPCODE_TEMPLATES


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_pseudocode_legacy", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class PseudocodeRendererTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = {
            "targets": [
                {
                    "isStage": False,
                    "name": "Sprite1",
                    "variables": {"variable-score": ["score", 0]},
                    "lists": {},
                    "broadcasts": {},
                    "comments": {},
                    "blocks": {
                        "hat": {
                            "opcode": "event_whenflagclicked",
                            "topLevel": True,
                            "x": 0,
                            "y": 0,
                            "next": "say",
                        },
                        "say": {
                            "opcode": "looks_say",
                            "parent": "hat",
                            "inputs": {"MESSAGE": [1, [10, "literal (NUM2)"]]},
                            "next": None,
                        },
                        "math": {
                            "opcode": "operator_add",
                            "topLevel": True,
                            "x": 100,
                            "y": 0,
                            "inputs": {
                                "NUM1": [1, [10, "(NUM2)"]],
                                "NUM2": [1, [4, "7"]],
                            },
                        },
                        "extension": {
                            "opcode": "example_custom_reporter",
                            "topLevel": True,
                            "x": 200,
                            "y": 0,
                            "fields": {"CUSTOM": ["field value"]},
                            "inputs": {"TEXT": [1, [10, "input value"]]},
                        },
                    },
                    "costumes": [],
                    "sounds": [],
                }
            ]
        }

    def test_single_pass_replacement_does_not_rewrite_inserted_literals(self) -> None:
        renderer = BuiltinPseudocodeRenderer(self.project)
        target = self.project["targets"][0]
        lines = renderer.script_summaries(target)
        by_id = {row["top_id"]: row for row in lines}

        self.assertEqual(by_id["hat"]["code"].splitlines(), [
            "when green flag clicked",
            "say (literal (NUM2))",
        ])
        self.assertEqual(
            by_id["math"]["code"],
            "(( (NUM2)) + (7))",
        )

    def test_unknown_extension_fields_and_inputs_are_preserved(self) -> None:
        renderer = BuiltinPseudocodeRenderer(self.project)
        block = self.project["targets"][0]["blocks"]["extension"]
        rendered = renderer.format_block(
            self.project["targets"][0]["blocks"],
            block,
        )
        self.assertEqual(
            rendered,
            "[example_custom_reporter] CUSTOM=[field value] TEXT=(input value)",
        )

    def test_dropdown_catalog_and_opcode_templates_are_available(self) -> None:
        self.assertIn("motion_goto_menu", MENU_OPCODES)
        self.assertIn("event_whenflagclicked", OPCODE_TEMPLATES)
        self.assertIn("looks_say", OPCODE_TEMPLATES)

    def test_legacy_server_uses_the_extracted_renderer(self) -> None:
        self.assertIs(LEGACY.BuiltinPseudocodeRenderer, BuiltinPseudocodeRenderer)
        status = LEGACY._impl_server_status()
        self.assertTrue(status["pseudocode_renderer_available"])


if __name__ == "__main__":
    unittest.main()
