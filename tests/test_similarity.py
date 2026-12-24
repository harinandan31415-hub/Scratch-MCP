from __future__ import annotations

import copy
import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scratch_mcp import similarity


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scratch_mcp_similarity_legacy", ROOT / "Scratch MCP.py")
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


def extracted_project(
    scripts: list[tuple[str, int]] = (),
    costume_keys: tuple[str, ...] = (),
    sound_keys: tuple[str, ...] = (),
) -> dict:
    script_items = [
        SimpleNamespace(lines=["hat", *body.splitlines()], block_count=weight)
        for body, weight in scripts
    ]
    target = SimpleNamespace(
        scripts=script_items,
        costumes={str(i): {"key": key} for i, key in enumerate(costume_keys)},
        sounds={str(i): {"key": key} for i, key in enumerate(sound_keys)},
    )
    return {"targets": {"Sprite": target}}


def write_sb3(path: Path, project: dict) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.json", json.dumps(project, ensure_ascii=False))


def sample_project(message: str, costume_key: str, sound_key: str) -> dict:
    stage = {
        "isStage": True, "name": "Stage", "blocks": {}, "variables": {},
        "lists": {}, "broadcasts": {}, "comments": {}, "costumes": [], "sounds": [],
    }
    sprite = {
        "isStage": False, "name": "Sprite", "visible": True,
        "x": 0, "y": 0, "size": 100, "direction": 90, "draggable": False,
        "rotationStyle": "all around", "volume": 100, "layerOrder": 1,
        "currentCostume": 0, "variables": {}, "lists": {}, "broadcasts": {},
        "comments": {},
        "blocks": {
            "hat": {
                "opcode": "event_whenflagclicked", "topLevel": True,
                "x": 0, "y": 0, "next": "say", "fields": {}, "inputs": {},
            },
            "say": {
                "opcode": "looks_say", "topLevel": False, "parent": "hat",
                "next": None, "fields": {},
                "inputs": {"MESSAGE": [1, [10, message]]},
            },
        },
        "costumes": [{
            "name": "look", "md5ext": costume_key, "assetId": costume_key.split(".")[0],
            "rotationCenterX": 0, "rotationCenterY": 0, "bitmapResolution": 1,
        }],
        "sounds": [{
            "name": "sound", "md5ext": sound_key, "assetId": sound_key.split(".")[0],
        }],
    }
    return {"targets": [stage, sprite], "extensions": [], "extensionURLs": {}, "monitors": []}


class SimilarityPrimitiveTests(unittest.TestCase):
    def test_template_exclusions_collect_script_hashes_and_asset_keys(self) -> None:
        template = extracted_project(
            [("move 10 steps", 2), ("say hello", 1)],
            ("costume.svg",), ("sound.wav",),
        )
        exclusions = similarity.build_template_exclusions(template)
        self.assertEqual(len(exclusions.script_hashes), 2)
        self.assertEqual(exclusions.script_texts, ("move 10 steps", "say hello"))
        self.assertEqual(exclusions.assets, frozenset({"costume.svg", "sound.wav"}))

    def test_fingerprint_removes_exact_and_fuzzy_template_content(self) -> None:
        template = similarity.build_template_exclusions(
            extracted_project([("say hello world", 1)], ("shared.svg",))
        )
        candidate = extracted_project(
            [("say hello world", 5), ("say hello wor1d", 4), ("move 10 steps", 0)],
            ("shared.svg", "unique.svg"),
        )
        fingerprint = similarity.fingerprint_project(
            "candidate.sb3", candidate, template, template_match_threshold=0.90,
        )
        self.assertEqual(fingerprint.scripts, (("move 10 steps", 1),))
        self.assertEqual(fingerprint.assets, frozenset({"unique.svg"}))

    def test_fingerprint_uses_block_count_as_weight_with_minimum_one(self) -> None:
        project = extracted_project([("one", 0), ("two", 7)])
        result = similarity.fingerprint_project("p.sb3", project)
        self.assertEqual(result.scripts, (("one", 1), ("two", 7)))

    def test_exact_and_unmatched_code_similarity(self) -> None:
        self.assertEqual(similarity.code_similarity([("same", 3)], [("same", 3)]), 1.0)
        self.assertEqual(similarity.code_similarity([("alpha", 1)], [("omega", 1)]), 0.0)
        self.assertEqual(similarity.code_similarity([], [("same", 1)]), 0.0)

    def test_weighted_similarity_accounts_for_unmatched_script_weight(self) -> None:
        score = similarity.code_similarity(
            [("shared", 3)],
            [("shared", 1), ("unmatched", 1)],
        )
        self.assertEqual(score, 0.8)

    def test_fuzzy_matching_is_bounded_by_the_configured_floor(self) -> None:
        score = similarity.code_similarity(
            [("say hello world", 1)],
            [("say hello wor1d", 1)],
            quick_ratio_floor=0.90,
        )
        self.assertGreater(score, 0.90)
        self.assertLessEqual(score, 1.0)

    def test_asset_similarity_is_jaccard_similarity(self) -> None:
        self.assertEqual(
            similarity.asset_similarity({"a", "b"}, {"b", "c"}),
            1 / 3,
        )
        self.assertEqual(similarity.asset_similarity(set(), set()), 0.0)

    def test_asset_only_projects_use_weighted_asset_score(self) -> None:
        projects = [
            similarity.ProjectFingerprint("a.sb3", (), frozenset({"a", "b"})),
            similarity.ProjectFingerprint("b.sb3", (), frozenset({"b", "c"})),
        ]
        result = similarity.compare_fingerprints(projects)[0]
        self.assertEqual(result["code_similarity"], 0.0)
        self.assertEqual(result["asset_similarity"], 0.3333)
        self.assertEqual(result["overall"], 0.1)
        self.assertFalse(result["flagged"])

    def test_projects_without_assets_use_code_score_without_weight_dilution(self) -> None:
        projects = [
            similarity.ProjectFingerprint("a.sb3", (("same", 1),), frozenset()),
            similarity.ProjectFingerprint("b.sb3", (("same", 1),), frozenset()),
        ]
        result = similarity.compare_fingerprints(projects)[0]
        self.assertEqual(result["code_similarity"], 1.0)
        self.assertEqual(result["asset_similarity"], 0.0)
        self.assertEqual(result["overall"], 1.0)
        self.assertTrue(result["flagged"])

    def test_pair_order_and_equal_score_sorting_are_deterministic(self) -> None:
        projects = [
            similarity.ProjectFingerprint("a.sb3", (("same", 1),), frozenset()),
            similarity.ProjectFingerprint("b.sb3", (("same", 1),), frozenset()),
            similarity.ProjectFingerprint("c.sb3", (("same", 1),), frozenset()),
        ]
        expected = [
            ("a.sb3", "b.sb3"),
            ("a.sb3", "c.sb3"),
            ("b.sb3", "c.sb3"),
        ]
        for _ in range(3):
            results = similarity.compare_fingerprints(projects)
            self.assertEqual([(r["file_a"], r["file_b"]) for r in results], expected)


class SimilarityIntegrationTests(unittest.TestCase):
    def test_modular_and_legacy_reports_match_for_all_formats_and_load_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "projects"
            root.mkdir()
            first = sample_project("Hello world", "shared.svg", "shared.wav")
            second = sample_project("Hello wor1d", "shared.svg", "other.wav")
            third = sample_project("Goodbye", "other.svg", "other.wav")
            write_sb3(root / "a.sb3", first)
            write_sb3(root / "b.sb3", second)
            write_sb3(root / "c.sb3", third)
            (root / "broken.sb3").write_bytes(b"not a zip archive")

            template_path = Path(directory) / "template.sb3"
            write_sb3(template_path, copy.deepcopy(first))

            for output_format in ("json", "text", "csv", "html"):
                with self.subTest(output_format=output_format):
                    modular = LEGACY._impl_project_similarity(
                        str(root), threshold=0.5, exclude_template=str(template_path),
                        output_format=output_format,
                    )
                    legacy_report = LEGACY._legacy_impl_project_similarity(
                        str(root), threshold=0.5, exclude_template=str(template_path),
                        output_format=output_format,
                    )
                    self.assertEqual(modular, legacy_report)

            report = json.loads(LEGACY._impl_project_similarity(str(root)))
            self.assertEqual(report["pair_count"], 3)
            self.assertIn("broken.sb3", report["load_errors"])

    def test_similarity_adapter_falls_back_when_module_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_sb3(root / "a.sb3", sample_project("Hello", "a.svg", "a.wav"))
            write_sb3(root / "b.sb3", sample_project("Hello", "a.svg", "a.wav"))
            with patch.object(LEGACY, "_v5_similarity", None):
                fallback = LEGACY._impl_project_similarity(str(root))
            self.assertEqual(fallback, LEGACY._legacy_impl_project_similarity(str(root)))

    def test_status_reports_similarity_module_availability(self) -> None:
        self.assertTrue(LEGACY._impl_server_status()["similarity_engine_available"])


if __name__ == "__main__":
    unittest.main()
