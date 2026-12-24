from __future__ import annotations

import copy
import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scratch_mcp import semantic_diff


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scratch_mcp_semantic_diff_legacy", ROOT / "Scratch MCP.py")
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


def sample_projects() -> tuple[dict, dict]:
    stage = {
        "isStage": True, "name": "Stage", "tempo": 60,
        "variables": {"global-score": ["global score", 1]},
        "lists": {}, "broadcasts": {"broadcast-ready": "ready"}, "blocks": {},
        "comments": {"twconfig": {"blockId": None, "x": 10, "y": 10, "text": '{"turboMode":false} // _twconfig_'}},
        "costumes": [], "sounds": [],
    }
    sprite = {
        "isStage": False, "name": "Sprite", "visible": True,
        "x": 0, "y": 0, "size": 100, "direction": 90, "draggable": False,
        "rotationStyle": "all around", "volume": 100, "layerOrder": 1, "currentCostume": 0,
        "variables": {"score-id": ["score", 10]},
        "lists": {"items-id": ["items", ["one", "two"]]},
        "broadcasts": {"broadcast-ready": "ready"},
        "comments": {"note": {"blockId": None, "x": 40, "y": 50, "text": "before"}},
        "blocks": {
            "hat": {"opcode": "event_whenflagclicked", "topLevel": True, "x": 0, "y": 0, "next": "say", "fields": {}, "inputs": {}},
            "say": {"opcode": "looks_say", "topLevel": False, "parent": "hat", "next": None, "fields": {}, "inputs": {"MESSAGE": [1, [10, "Hello"]]}},
            "hat2": {"opcode": "event_whenkeypressed", "topLevel": True, "x": 100, "y": 100, "next": None, "fields": {"KEY_OPTION": ["space"]}, "inputs": {}},
        },
        "costumes": [{"name": "look", "md5ext": "costume-a.svg", "assetId": "costume-a", "rotationCenterX": 0, "rotationCenterY": 0, "bitmapResolution": 1}],
        "sounds": [{"name": "pop", "md5ext": "pop-a.wav", "assetId": "pop-a"}],
    }
    old_sprite = {
        "isStage": False, "name": "OldName", "visible": True, "x": 0, "y": 0,
        "size": 100, "direction": 90, "draggable": False, "rotationStyle": "all around",
        "volume": 100, "layerOrder": 2, "currentCostume": 0,
        "variables": {}, "lists": {}, "broadcasts": {}, "comments": {},
        "blocks": {"rename-hat": {"opcode": "event_whenflagclicked", "topLevel": True, "x": 20, "y": 20, "next": None, "fields": {}, "inputs": {}}},
        "costumes": [{"name": "rename-look", "md5ext": "rename-asset.svg", "assetId": "rename-asset", "rotationCenterX": 0, "rotationCenterY": 0, "bitmapResolution": 1}],
        "sounds": [],
    }
    removed = {"isStage": False, "name": "Removed", "blocks": {}, "costumes": [], "sounds": [], "variables": {}, "lists": {}, "broadcasts": {}, "comments": {}}
    first = {
        "targets": [stage, sprite, old_sprite, removed], "extensions": ["pen"], "extensionURLs": {},
        "monitors": [{"opcode": "data_variable", "params": {"VARIABLE": "score"}, "spriteName": "Sprite", "visible": True, "mode": "default", "x": 0, "y": 0, "sliderMin": None, "sliderMax": None}],
    }
    second = copy.deepcopy(first)
    second["extensions"] = ["microbit"]
    second["targets"][0]["comments"]["twconfig"]["text"] = '{"turboMode":true} // _twconfig_'
    sprite2 = next(t for t in second["targets"] if t["name"] == "Sprite")
    sprite2["x"] = 8
    sprite2["variables"]["score-id"][1] = 11
    sprite2["lists"]["items-id"][1].append("three")
    sprite2["blocks"]["say"]["inputs"]["MESSAGE"] = [1, [10, "Goodbye"]]
    sprite2["blocks"]["hat2"]["x"] = 140
    sprite2["comments"]["note"]["text"] = "after"
    sprite2["costumes"][0]["md5ext"] = "costume-b.svg"
    sprite2["costumes"][0]["assetId"] = "costume-b"
    sprite2["sounds"][0]["md5ext"] = "pop-b.wav"
    sprite2["sounds"][0]["assetId"] = "pop-b"
    sprite2["broadcasts"]["broadcast-finish"] = "finish"
    next(t for t in second["targets"] if t["name"] == "OldName")["name"] = "NewName"
    second["targets"] = [t for t in second["targets"] if t["name"] != "Removed"]
    second["targets"].append({"isStage": False, "name": "Added", "blocks": {}, "costumes": [], "sounds": [], "variables": {}, "lists": {}, "broadcasts": {}, "comments": {}})
    second["monitors"][0]["visible"] = False
    second["monitors"][0]["x"] = 20
    return first, second


def write_sb3(path: Path, project: dict) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.json", json.dumps(project, ensure_ascii=False))


class SemanticDiffPrimitiveTests(unittest.TestCase):
    def test_item_matching_covers_all_states(self) -> None:
        before = [semantic_diff.DiffItem("same", (0, 0)), semantic_diff.DiffItem("move", (0, 0)), semantic_diff.DiffItem("alpha beta", (0, 0)), semantic_diff.DiffItem("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", (0, 0))]
        after = [semantic_diff.DiffItem("same", (0, 0)), semantic_diff.DiffItem("move", (30, 0)), semantic_diff.DiffItem("alpha gamma", (0, 0)), semantic_diff.DiffItem("ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ", (0, 0))]
        self.assertEqual({s for s, _, _ in semantic_diff.match_diff_items(before, after)}, {"same", "moved", "modified", "removed", "added"})

    def test_collapsed_line_diff_preserves_context(self) -> None:
        before = ["start", "old", *[f"keep-{i}" for i in range(8)], "end"]
        after = ["start", "new", *[f"keep-{i}" for i in range(8)], "end"]
        rows = semantic_diff.collapsed_diff_lines(before, after, context=1)
        self.assertIn({"change": "-", "text": "old"}, rows)
        self.assertIn({"change": "+", "text": "new"}, rows)
        self.assertTrue(any(row["change"] == "." for row in rows))


class SemanticDiffIntegrationTests(unittest.TestCase):
    def test_modular_and_legacy_match_with_real_sb3_reads(self) -> None:
        first, second = sample_projects()
        with tempfile.TemporaryDirectory() as directory:
            path_a, path_b = Path(directory) / "before.sb3", Path(directory) / "after.sb3"
            write_sb3(path_a, first)
            write_sb3(path_b, second)
            loaded_a, _ = LEGACY.ProjectStore.load(str(path_a))
            loaded_b, _ = LEGACY.ProjectStore.load(str(path_b))
            direct = semantic_diff.diff_project_data(loaded_a, loaded_b, LEGACY.BuiltinPseudocodeRenderer, monitor_label=LEGACY._monitor_label, read_twconfig=LEGACY._read_twconfig, friendly_ext_name=LEGACY._friendly_ext_name)
            modular = LEGACY._builtin_diff_projects(str(path_a), str(path_b))
            self.assertEqual(modular, direct)
            with patch.object(LEGACY, "_v5_semantic_diff", None):
                fallback = LEGACY._builtin_diff_projects(str(path_a), str(path_b))
            self.assertEqual(modular, fallback)
        differences, summary = direct
        self.assertFalse(summary["identical"])
        self.assertGreater(summary["total"], 0)
        titles = [item["title"] for item in differences]
        for expected in ("Sprite renamed", "Variable 'score' changed", "Script edited", "Monitor updated", "TurboWarp _twconfig_ changed"):
            self.assertTrue(any(expected in title for title in titles), expected)

    def test_adapters_delegate_and_retain_fallbacks(self) -> None:
        first, _ = sample_projects()
        direct = semantic_diff.extract_diff_project(first, LEGACY.BuiltinPseudocodeRenderer, monitor_label=LEGACY._monitor_label, read_twconfig=LEGACY._read_twconfig)
        self.assertEqual(LEGACY._extract_diff_project(first), direct)
        self.assertTrue(LEGACY._impl_server_status()["semantic_diff_available"])
        items = [semantic_diff.DiffItem("one", (0, 0)), semantic_diff.DiffItem("two", (0, 0))]
        self.assertEqual(LEGACY._match_diff_items(items, items), semantic_diff.match_diff_items(items, items))
        self.assertEqual(LEGACY._collapsed_diff_lines(["a", "b"], ["a", "c"]), semantic_diff.collapsed_diff_lines(["a", "b"], ["a", "c"]))
        diff_rows = [{"kind": "added", "target": "Sprite", "title": "<safe>", "detail": "", "diff_lines": []}]
        counts = {"added": 1, "removed": 0, "modified": 0, "moved": 0, "info": 0}
        self.assertEqual(LEGACY._render_diff_html("title", "subtitle", counts, diff_rows), semantic_diff.render_diff_html("title", "subtitle", counts, diff_rows))
        data = copy.deepcopy(first)
        data["targets"][1]["variables"]["score-id"][1] = "12345"
        self.assertEqual(LEGACY._builtin_analyse_project(data, 3, 100), semantic_diff.analyse_project(data, 3, 100))
        cleaned, log = semantic_diff.clean_project(data, 3, 100)
        self.assertEqual(LEGACY._builtin_clean_project(data, 3, 100), (cleaned, log))
        self.assertEqual(data["targets"][1]["variables"]["score-id"][1], "12345")
        self.assertEqual(cleaned["targets"][1]["variables"]["score-id"][1], "")
        with patch.object(LEGACY, "_v5_semantic_diff", None):
            self.assertEqual(LEGACY._extract_diff_project(first), LEGACY._legacy_extract_diff_project(first))
            self.assertEqual(LEGACY._match_diff_items(items, items), LEGACY._legacy_match_diff_items(items, items))
            self.assertEqual(LEGACY._collapsed_diff_lines(["a", "b"], ["a", "c"]), LEGACY._legacy_collapsed_diff_lines(["a", "b"], ["a", "c"]))
            self.assertEqual(LEGACY._builtin_analyse_project(data, 3, 100), LEGACY._legacy_builtin_analyse_project(data, 3, 100))
            self.assertEqual(LEGACY._builtin_clean_project(data, 3, 100), LEGACY._legacy_builtin_clean_project(data, 3, 100))


if __name__ == "__main__":
    unittest.main()
