from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from scratch_mcp.project_index import (
    _field_parts,
    _iter_input_primitive_slots,
    build_project_index,
)


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_project_index_legacy", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


def sample_project() -> dict:
    return {
        "targets": [
            {
                "isStage": True,
                "name": "Stage",
                "variables": {"global-score": ["score", 0]},
                "lists": {"global-items": ["items", ["key"]]},
                "broadcasts": {"broadcast-ready": "ready"},
                "blocks": {},
                "costumes": [],
                "sounds": [],
            },
            {
                "isStage": False,
                "name": "Sprite1",
                "variables": {"local-health": ["health", 10]},
                "lists": {},
                "blocks": {
                    "hat-start": {
                        "opcode": "event_whenflagclicked",
                        "topLevel": True,
                        "x": 0,
                        "y": 0,
                        "next": "set-score",
                    },
                    "set-score": {
                        "opcode": "data_setvariableto",
                        "parent": "hat-start",
                        "fields": {"VARIABLE": ["score", "global-score"]},
                        "inputs": {"VALUE": [1, [4, "5"]]},
                        "next": "send-ready",
                    },
                    "send-ready": {
                        "opcode": "event_broadcast",
                        "parent": "set-score",
                        "inputs": {"BROADCAST_INPUT": [1, [11, "ready", "broadcast-ready"]]},
                        "next": None,
                    },
                    "read-score": {
                        "opcode": "operator_add",
                        "topLevel": True,
                        "x": 100,
                        "y": 0,
                        "inputs": {
                            "NUM1": [1, [12, "score", "global-score"]],
                            "NUM2": [1, [4, "1"]],
                        },
                    },
                    "read-items": {
                        "opcode": "data_itemoflist",
                        "topLevel": True,
                        "x": 200,
                        "y": 0,
                        "fields": {"LIST": ["items", "global-items"]},
                        "inputs": {"INDEX": [1, [4, "1"]]},
                    },
                    "call-procedure": {
                        "opcode": "procedures_call",
                        "topLevel": True,
                        "x": 300,
                        "y": 0,
                        "mutation": {"proccode": "announce %s"},
                        "inputs": {"input0": [1, [10, "ready"]]},
                    },
                },
                "costumes": [{"name": "costume1"}],
                "sounds": [],
            },
            {
                "isStage": False,
                "name": "Sprite2",
                "variables": {},
                "lists": {},
                "blocks": {
                    "receive-ready": {
                        "opcode": "event_whenbroadcastreceived",
                        "topLevel": True,
                        "x": 0,
                        "y": 0,
                        "fields": {"BROADCAST_OPTION": ["ready", "broadcast-ready"]},
                    }
                },
                "costumes": [],
                "sounds": [{"name": "beep"}],
            },
        ]
    }


class ProjectIndexHelperTests(unittest.TestCase):
    def test_field_parts_preserves_optional_reference_id(self) -> None:
        self.assertEqual(_field_parts(["score", "variable-id"]), ("score", "variable-id"))
        self.assertEqual(_field_parts(["score", None]), ("score", None))
        self.assertEqual(_field_parts("score"), ("score", None))
        self.assertEqual(_field_parts([]), ("[]", None))

    def test_primitive_slot_iterator_ignores_non_primitive_shapes(self) -> None:
        inputs = {
            "valid": [1, [12, "score", "variable-id"], [13, "items", "list-id"]],
            "string": [1, "block-id"],
            "malformed": [1, [12]],
            "not_a_list": "ignored",
        }
        found = list(_iter_input_primitive_slots(inputs))
        self.assertEqual(
            found,
            [
                ("valid", [12, "score", "variable-id"]),
                ("valid", [13, "items", "list-id"]),
            ],
        )


class ProjectIndexBehaviorTests(unittest.TestCase):
    def test_index_collects_targets_symbols_scripts_and_broadcast_flows(self) -> None:
        index = build_project_index(sample_project(), LEGACY.BuiltinPseudocodeRenderer)

        self.assertEqual(index["counts"], {
            "targets": 3,
            "scripts": 5,
            "blocks": 7,
            "costumes": 1,
            "sounds": 1,
            "variables": 2,
            "lists": 1,
            "broadcasts": 1,
        })
        self.assertEqual(
            {(row["name"], row["scope"]) for row in index["variables"]},
            {("score", "global"), ("health", "Sprite1")},
        )
        self.assertEqual(index["lists"][0]["name"], "items")
        self.assertEqual(index["broadcasts"]["ready"], {
            "senders": ["Sprite1"],
            "receivers": ["Sprite2"],
        })

        uses = index["symbol_uses"]
        score_uses = uses["variable::score"]
        self.assertIn("write", {row["mode"] for row in score_uses})
        self.assertIn("read", {row["mode"] for row in score_uses})
        self.assertIn("list::items", uses)
        self.assertIn("procedure::announce %s", uses)
        self.assertTrue(any(row["mode"] == "send" for row in uses["broadcast::ready"]))
        self.assertTrue(any(row["mode"] == "receive" for row in uses["broadcast::ready"]))

    def test_legacy_adapter_and_inline_fallback_are_identical(self) -> None:
        project = sample_project()
        modular_result = LEGACY._build_project_index(project)
        with patch.object(LEGACY, "_v5_build_project_index", None):
            legacy_result = LEGACY._build_project_index(project)
        self.assertEqual(modular_result, legacy_result)

    def test_server_status_reports_modular_index_availability(self) -> None:
        self.assertTrue(LEGACY._impl_server_status()["project_index_available"])


if __name__ == "__main__":
    unittest.main()
