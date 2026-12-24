"""Pure fingerprinting and pairwise similarity for Scratch projects.

This module consumes already-extracted semantic project data. It does not read
archives, scan directories, format reports, or depend on the MCP server.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Any, Sequence

from .semantic_diff import md5_hex


SIMILARITY_QUICK_RATIO_FLOOR = 0.35
SIMILARITY_DEFAULT_THRESHOLD = 0.60
TEMPLATE_MATCH_THRESHOLD = 0.90
CODE_SIMILARITY_WEIGHT = 0.70
ASSET_SIMILARITY_WEIGHT = 0.30


@dataclass(frozen=True)
class TemplateExclusions:
    """Content fingerprints inherited from a starter/template project."""

    script_hashes: frozenset[str]
    script_texts: tuple[str, ...]
    assets: frozenset[str]


@dataclass(frozen=True)
class ProjectFingerprint:
    """Stable, archive-independent representation used for pairwise matching."""

    name: str
    scripts: tuple[tuple[str, int], ...]
    assets: frozenset[str]


EMPTY_TEMPLATE_EXCLUSIONS = TemplateExclusions(
    script_hashes=frozenset(),
    script_texts=(),
    assets=frozenset(),
)


def _script_body(script: Any) -> str:
    return "\n".join(script.lines[1:]).strip()


def build_template_exclusions(extracted_project: dict[str, Any]) -> TemplateExclusions:
    """Extract exact script and asset exclusions from a decoded template project."""
    script_hashes: set[str] = set()
    script_texts: list[str] = []
    assets: set[str] = set()

    for target in extracted_project["targets"].values():
        assets.update(costume["key"] for costume in target.costumes.values())
        assets.update(sound["key"] for sound in target.sounds.values())
        for script in target.scripts:
            body = _script_body(script)
            if body:
                script_hashes.add(md5_hex(body.encode("utf-8")))
                script_texts.append(body)

    return TemplateExclusions(
        script_hashes=frozenset(script_hashes),
        script_texts=tuple(script_texts),
        assets=frozenset(assets),
    )


def fingerprint_project(
    name: str,
    extracted_project: dict[str, Any],
    exclusions: TemplateExclusions = EMPTY_TEMPLATE_EXCLUSIONS,
    *,
    template_match_threshold: float = TEMPLATE_MATCH_THRESHOLD,
) -> ProjectFingerprint:
    """Create weighted script and asset fingerprints for one extracted project."""
    scripts: list[tuple[str, int]] = []
    assets: set[str] = set()

    for target in extracted_project["targets"].values():
        assets.update(costume["key"] for costume in target.costumes.values())
        assets.update(sound["key"] for sound in target.sounds.values())

        for script in target.scripts:
            body = _script_body(script)
            if not body:
                continue
            if md5_hex(body.encode("utf-8")) in exclusions.script_hashes:
                continue

            matches_template = False
            for template_text in exclusions.script_texts:
                matcher = difflib.SequenceMatcher(
                    None, body, template_text, autojunk=False
                )
                if (
                    matcher.quick_ratio() >= template_match_threshold
                    and matcher.ratio() >= template_match_threshold
                ):
                    matches_template = True
                    break
            if matches_template:
                continue

            scripts.append((body, max(script.block_count, 1)))

    assets.difference_update(exclusions.assets)
    return ProjectFingerprint(
        name=name,
        scripts=tuple(scripts),
        assets=frozenset(assets),
    )


def code_similarity(
    scripts_a: Sequence[tuple[str, int]],
    scripts_b: Sequence[tuple[str, int]],
    *,
    quick_ratio_floor: float = SIMILARITY_QUICK_RATIO_FLOOR,
) -> float:
    """Return block-weighted script similarity using exact then fuzzy matching."""
    weight_a = sum(weight for _, weight in scripts_a)
    weight_b = sum(weight for _, weight in scripts_b)
    if not scripts_a or not scripts_b or (weight_a + weight_b) == 0:
        return 0.0

    by_a: dict[str, list[int]] = {}
    by_b: dict[str, list[int]] = {}
    for index, (body, _weight) in enumerate(scripts_a):
        by_a.setdefault(md5_hex(body.encode("utf-8")), []).append(index)
    for index, (body, _weight) in enumerate(scripts_b):
        by_b.setdefault(md5_hex(body.encode("utf-8")), []).append(index)

    used_a: set[int] = set()
    used_b: set[int] = set()
    shared = 0.0

    # Preserve the original LIFO pairing for repeated identical scripts.
    for fingerprint, indices_a in by_a.items():
        indices_b = by_b.get(fingerprint)
        while indices_a and indices_b:
            index_a, index_b = indices_a.pop(), indices_b.pop()
            used_a.add(index_a)
            used_b.add(index_b)
            shared += (scripts_a[index_a][1] + scripts_b[index_b][1]) / 2.0

    remaining_a = [i for i in range(len(scripts_a)) if i not in used_a]
    remaining_b = [j for j in range(len(scripts_b)) if j not in used_b]
    if remaining_a and remaining_b:
        candidates: list[tuple[float, int, int]] = []
        matcher = difflib.SequenceMatcher(None, "", "", autojunk=False)
        for index_b in remaining_b:
            matcher.set_seq2(scripts_b[index_b][0])
            for index_a in remaining_a:
                matcher.set_seq1(scripts_a[index_a][0])
                if matcher.quick_ratio() >= quick_ratio_floor:
                    ratio = matcher.ratio()
                    if ratio >= quick_ratio_floor:
                        candidates.append((ratio, index_a, index_b))

        # Stable sorting intentionally retains the original candidate order on ties.
        candidates.sort(key=lambda candidate: -candidate[0])
        for ratio, index_a, index_b in candidates:
            if index_a in used_a or index_b in used_b:
                continue
            used_a.add(index_a)
            used_b.add(index_b)
            shared += ratio * (
                scripts_a[index_a][1] + scripts_b[index_b][1]
            ) / 2.0

    return min(1.0, (2.0 * shared) / (weight_a + weight_b))


def asset_similarity(assets_a: frozenset[str] | set[str], assets_b: frozenset[str] | set[str]) -> float:
    """Return Jaccard similarity for costume and sound content fingerprints."""
    union_size = len(assets_a | assets_b)
    return len(assets_a & assets_b) / union_size if union_size else 0.0


def compare_fingerprints(
    fingerprints: Sequence[ProjectFingerprint],
    threshold: float = SIMILARITY_DEFAULT_THRESHOLD,
    *,
    code_weight: float = CODE_SIMILARITY_WEIGHT,
    asset_weight: float = ASSET_SIMILARITY_WEIGHT,
    quick_ratio_floor: float = SIMILARITY_QUICK_RATIO_FLOOR,
) -> list[dict[str, Any]]:
    """Compute deterministic pairwise code, asset, and blended similarity scores."""
    scores: list[dict[str, Any]] = []
    for index_a in range(len(fingerprints)):
        for index_b in range(index_a + 1, len(fingerprints)):
            project_a = fingerprints[index_a]
            project_b = fingerprints[index_b]
            code_score = code_similarity(
                project_a.scripts, project_b.scripts,
                quick_ratio_floor=quick_ratio_floor,
            )
            asset_union_size = len(project_a.assets | project_b.assets)
            assets_score = asset_similarity(project_a.assets, project_b.assets)
            overall = (
                code_weight * code_score + asset_weight * assets_score
                if asset_union_size else code_score
            )
            scores.append({
                "file_a": project_a.name,
                "file_b": project_b.name,
                "code_similarity": round(code_score, 4),
                "asset_similarity": round(assets_score, 4),
                "overall": round(overall, 4),
                "flagged": overall >= threshold,
            })

    # Python's stable sort preserves sorted-file pair order for equal scores.
    scores.sort(key=lambda score: -score["overall"])
    return scores
