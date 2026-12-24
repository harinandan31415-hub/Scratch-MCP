"""Pure semantic comparison, rendering, and data-cleanup logic for Scratch projects.

The module operates on decoded project dictionaries. Archive loading and legacy
server compatibility remain in the application adapter.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import html as html_lib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Optional

from .pseudocode import BuiltinPseudocodeRenderer


DIFF_MOVE_TOLERANCE_PX = 8
DIFF_FUZZY_THRESHOLD = 0.35
DIFF_RENAME_THRESHOLD = 0.45
TWCONFIG_MARKER = "// _twconfig_"


def md5_hex(data: bytes) -> str:
    """Return the Scratch-compatible content fingerprint (not for security use)."""
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()
    except TypeError:
        return hashlib.md5(data).hexdigest()


def _shorten(text: str, limit: int = 72) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: max(1, limit - 1)] + "\u2026"


def _fallback_friendly_ext_name(ext_id: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", ext_id).replace("_", " ").strip()
    return spaced.title() if spaced else ext_id


def _fallback_monitor_label(opcode: str, params: dict[str, Any]) -> str:
    name = re.sub(r"^[a-zA-Z0-9]+_", "", opcode)
    name = re.sub(r"(?<!^)(?=[A-Z])", " ", name).replace("_", " ").strip().lower() or opcode
    if params:
        name += " (" + ", ".join(str(v) for v in params.values()) + ")"
    return name


def _fallback_read_twconfig(project_data: dict[str, Any]) -> Optional[dict[str, Any]]:
    stage = next((t for t in project_data.get("targets", []) if t.get("isStage")), None)
    if stage is None:
        return None
    for comment in (stage.get("comments") or {}).values():
        if isinstance(comment, dict) and TWCONFIG_MARKER in comment.get("text", ""):
            raw = comment["text"].split(TWCONFIG_MARKER, 1)[0].strip()
            safe = re.sub(r":\s*Infinity\b", ': "Infinity"', raw)
            try:
                return json.loads(safe)
            except json.JSONDecodeError:
                return {"raw": raw}
    return None


@dataclass
class DiffItem:
    text: str
    pos: tuple[int, int]
    hat: str = ""
    lines: list[str] = dc_field(default_factory=list)
    block_count: int = 0


@dataclass
class DiffTarget:
    name: str
    kind: str
    scripts: list[DiffItem]
    comments: list[DiffItem]
    variables: dict[str, Any]
    lists: dict[str, list[Any]]
    broadcast_names: set[str]
    costumes: dict[str, dict[str, Any]]
    sounds: dict[str, dict[str, Any]]
    properties: dict[str, Any]
    current_costume_name: Optional[str]


def extract_diff_project(
    data: dict[str, Any],
    renderer_factory: Callable[[dict[str, Any]], Any] = BuiltinPseudocodeRenderer,
    *,
    monitor_label: Optional[Callable[[str, dict[str, Any]], str]] = None,
    read_twconfig: Optional[Callable[[dict[str, Any]], Optional[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    renderer = renderer_factory(data)
    targets: dict[str, DiffTarget] = {}
    for t in data.get("targets", []):
        raw_name = t.get("name", "Unnamed")
        name = raw_name
        dupe = 2
        while name in targets:
            name = f"{raw_name} (duplicate #{dupe})"
            dupe += 1
        is_stage = bool(t.get("isStage"))
        block_comments, standalone = renderer._block_comment_map(t)
        blocks = t.get("blocks") or {}
        scripts: list[DiffItem] = []
        for bid, b in blocks.items():
            if isinstance(b, dict) and b.get("topLevel"):
                lines: list[str] = []
                visited: set[str] = set()
                renderer._traverse(blocks, block_comments, bid, 0, lines, visited)
                scripts.append(DiffItem(
                    text="\n".join(lines),
                    pos=(round(float(b.get("x", 0) or 0)), round(float(b.get("y", 0) or 0))),
                    hat=lines[0] if lines else "(empty script)",
                    lines=lines,
                    block_count=len(visited),
                ))
        comments = [
            DiffItem(text=txt, pos=(round(float(x or 0)), round(float(y or 0))))
            for y, x, txt in standalone
        ]
        variables = {v[0]: v[1] for v in (t.get("variables") or {}).values() if isinstance(v, list) and len(v) >= 2}
        lists = {l[0]: l[1] for l in (t.get("lists") or {}).values() if isinstance(l, list) and len(l) >= 2}
        costumes_list = t.get("costumes") or []
        costumes = {
            c.get("name", ""): {
                "name": c.get("name", ""),
                "key": c.get("md5ext") or c.get("assetId", ""),
                "center": (c.get("rotationCenterX"), c.get("rotationCenterY")),
                "res": c.get("bitmapResolution", 1),
            }
            for c in costumes_list
        }
        sounds = {
            s.get("name", ""): {
                "name": s.get("name", ""),
                "key": s.get("md5ext") or s.get("assetId", ""),
            }
            for s in (t.get("sounds") or [])
        }
        props: dict[str, Any] = {}
        if is_stage:
            props["tempo (BPM)"] = t.get("tempo")
            props["video on stage"] = t.get("videoState")
            props["video transparency"] = t.get("videoTransparency")
            props["text-to-speech language"] = t.get("textToSpeechLanguage")
        else:
            props["shown on stage"] = t.get("visible")
            props["x position"] = t.get("x")
            props["y position"] = t.get("y")
            props["size %"] = t.get("size")
            props["direction"] = t.get("direction")
            props["draggable"] = t.get("draggable")
            props["rotation style"] = t.get("rotationStyle")
        props["volume"] = t.get("volume")
        props["front/back order"] = t.get("layerOrder")
        cidx = t.get("currentCostume")
        cur_cos = costumes_list[cidx].get("name") if isinstance(cidx, int) and 0 <= cidx < len(costumes_list) else None

        targets[name] = DiffTarget(
            name=name,
            kind="Stage" if is_stage else "Sprite",
            scripts=scripts,
            comments=comments,
            variables=variables,
            lists=lists,
            broadcast_names=set((t.get("broadcasts") or {}).values()),
            costumes=costumes,
            sounds=sounds,
            properties=props,
            current_costume_name=cur_cos,
        )

    monitors = []
    for m in data.get("monitors") or []:
        params = m.get("params") or {}
        sprite = m.get("spriteName") or "Stage"
        label = (monitor_label or _fallback_monitor_label)(m.get("opcode", ""), params)
        if m.get("spriteName"):
            label = f"{m['spriteName']}: {label}"
        monitors.append({
            "key": (m.get("opcode", ""), sprite, tuple(sorted(params.items()))),
            "label": label,
            "visible": bool(m.get("visible", True)),
            "mode": m.get("mode", "default"),
            "pos": (round(float(m.get("x", 0) or 0)), round(float(m.get("y", 0) or 0))),
            "slider": (m.get("sliderMin"), m.get("sliderMax")),
        })

    return {
        "extensions": set(data.get("extensions") or []),
        "extensionURLs": dict(data.get("extensionURLs") or {}),
        "targets": targets,
        "monitors": monitors,
        "twconfig": (read_twconfig or _fallback_read_twconfig)(data),
    }


def match_diff_items(items_a: list[DiffItem], items_b: list[DiffItem]) -> list[tuple[str, Optional[DiffItem], Optional[DiffItem]]]:
    by_a: dict[str, list[DiffItem]] = defaultdict(list)
    by_b: dict[str, list[DiffItem]] = defaultdict(list)
    for it in items_a:
        by_a[md5_hex(it.text.encode("utf-8"))].append(it)
    for it in items_b:
        by_b[md5_hex(it.text.encode("utf-8"))].append(it)
    results: list[tuple[str, Optional[DiffItem], Optional[DiffItem]]] = []
    for h in list(by_a.keys()):
        while by_a[h] and by_b.get(h):
            ia, ib = by_a[h].pop(), by_b[h].pop()
            moved = abs(ia.pos[0] - ib.pos[0]) > DIFF_MOVE_TOLERANCE_PX or abs(ia.pos[1] - ib.pos[1]) > DIFF_MOVE_TOLERANCE_PX
            results.append(("moved" if moved else "same", ia, ib))
    rem_a = [it for lst in by_a.values() for it in lst]
    rem_b = [it for lst in by_b.values() for it in lst]
    cands = []
    for ia in rem_a:
        for ib in rem_b:
            r = difflib.SequenceMatcher(None, ia.text, ib.text).ratio()
            if r >= DIFF_FUZZY_THRESHOLD:
                cands.append((r, ia, ib))
    cands.sort(key=lambda t: -t[0])
    used_a: set[int] = set()
    used_b: set[int] = set()
    for _, ia, ib in cands:
        if id(ia) in used_a or id(ib) in used_b:
            continue
        used_a.add(id(ia))
        used_b.add(id(ib))
        results.append(("modified", ia, ib))
    for ia in rem_a:
        if id(ia) not in used_a:
            results.append(("removed", ia, None))
    for ib in rem_b:
        if id(ib) not in used_b:
            results.append(("added", None, ib))
    return results


def collapsed_diff_lines(lines_a: list[str], lines_b: list[str], context: int = 2) -> list[dict[str, str]]:
    raw: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, lines_a, lines_b).get_opcodes():
        if tag == "equal":
            raw.extend((" ", l) for l in lines_a[i1:i2])
        else:
            raw.extend(("-", l) for l in lines_a[i1:i2])
            raw.extend(("+", l) for l in lines_b[j1:j2])
    out: list[dict[str, str]] = []
    i = 0
    while i < len(raw):
        tag, text = raw[i]
        if tag != " ":
            out.append({"change": tag, "text": text})
            i += 1
            continue
        j = i
        while j < len(raw) and raw[j][0] == " ":
            j += 1
        run = raw[i:j]
        if len(run) <= context * 2:
            out.extend({"change": t, "text": l} for t, l in run)
        else:
            out.extend({"change": t, "text": l} for t, l in run[:context])
            out.append({"change": ".", "text": f"\u2026 {len(run) - context * 2} unchanged line(s) \u2026"})
            out.extend({"change": t, "text": l} for t, l in run[-context:])
        i = j
    return out


def diff_project_data(
    project_a: dict[str, Any],
    project_b: dict[str, Any],
    renderer_factory: Callable[[dict[str, Any]], Any] = BuiltinPseudocodeRenderer,
    *,
    monitor_label: Optional[Callable[[str, dict[str, Any]], str]] = None,
    read_twconfig: Optional[Callable[[dict[str, Any]], Optional[dict[str, Any]]]] = None,
    friendly_ext_name: Optional[Callable[[str], str]] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Full semantic diff comparing editor-visible changes (renames, monitors, comments, scripts)."""
    pa = extract_diff_project(
        project_a, renderer_factory, monitor_label=monitor_label, read_twconfig=read_twconfig
    )
    pb = extract_diff_project(
        project_b, renderer_factory, monitor_label=monitor_label, read_twconfig=read_twconfig
    )
    diffs: list[dict[str, Any]] = []

    def add(kind: str, target: str, title: str, detail: str = "", diff_lines: Optional[list[dict[str, str]]] = None) -> None:
        diffs.append({"kind": kind, "target": target, "title": title, "detail": detail, "diff_lines": diff_lines or []})

    for e in sorted(pa["extensions"] - pb["extensions"]):
        add("removed", "Project", f"Extension removed: {(friendly_ext_name or _fallback_friendly_ext_name)(e)}")
    for e in sorted(pb["extensions"] - pa["extensions"]):
        add("added", "Project", f"Extension added: {(friendly_ext_name or _fallback_friendly_ext_name)(e)}")
    if pa["twconfig"] != pb["twconfig"]:
        add("modified", "Project", "TurboWarp _twconfig_ changed", f"{pa['twconfig']} -> {pb['twconfig']}")

    ta_map: dict[str, DiffTarget] = pa["targets"]
    tb_map: dict[str, DiffTarget] = pb["targets"]
    common = set(ta_map) & set(tb_map)
    only_a = set(ta_map) - common
    only_b = set(tb_map) - common
    pairs = [(n, n) for n in sorted(common)]
    renamed: list[tuple[str, str]] = []

    if only_a and only_b:
        def _fp(t: DiffTarget) -> set[tuple[str, str]]:
            s = {("script", md5_hex(sc.text.encode("utf-8"))) for sc in t.scripts}
            s |= {("costume_key", c["key"]) for c in t.costumes.values() if c.get("key")}
            s |= {("sound_key", snd["key"]) for snd in t.sounds.values() if snd.get("key")}
            return s

        def _asset_keys(t: DiffTarget) -> set[str]:
            return (
                {c["key"] for c in t.costumes.values() if c.get("key")}
                | {snd["key"] for snd in t.sounds.values() if snd.get("key")}
            )

        cands = []
        for na in only_a:
            fa = _fp(ta_map[na])
            if not fa:
                continue
            aka = _asset_keys(ta_map[na])
            for nb in only_b:
                fb = _fp(tb_map[nb])
                if not fb:
                    continue
                akb = _asset_keys(tb_map[nb])
                fp_ratio = len(fa & fb) / (len(fa | fb) or 1)
                shared_assets = len(aka & akb)
                asset_ratio = shared_assets / (len(aka | akb) or 1) if shared_assets >= 2 else 0.0
                ratio = max(fp_ratio, asset_ratio * 0.85)
                if ratio >= DIFF_RENAME_THRESHOLD:
                    cands.append((ratio, na, nb))
        cands.sort(key=lambda c: -c[0])
        ua: set[str] = set()
        ub: set[str] = set()
        for _, na, nb in cands:
            if na in ua or nb in ub:
                continue
            ua.add(na)
            ub.add(nb)
            renamed.append((na, nb))
        only_a -= ua
        only_b -= ub

    for na, nb in renamed:
        add("info", nb, f"Sprite renamed: '{na}' \u2192 '{nb}'")
    for name in sorted(only_a):
        t = ta_map[name]
        add("removed", name, f"{t.kind} '{name}' removed ({len(t.scripts)} script(s), {len(t.costumes)} costume(s))")
    for name in sorted(only_b):
        t = tb_map[name]
        add("added", name, f"{t.kind} '{name}' added ({len(t.scripts)} script(s), {len(t.costumes)} costume(s))")

    for na, nb in pairs + renamed:
        ta, tb = ta_map[na], tb_map[nb]
        tname = tb.name
        for key, va in ta.properties.items():
            vb = tb.properties.get(key)
            if va != vb:
                add("modified", tname, f"{key.capitalize()} changed", f"{va!r} \u2192 {vb!r}")

        for vn in sorted(set(ta.variables) - set(tb.variables)):
            add("removed", tname, f"Variable removed: {vn}")
        for vn in sorted(set(tb.variables) - set(ta.variables)):
            add("added", tname, f"Variable added: {vn}", f"starting value: {tb.variables[vn]!r}")
        for vn in sorted(set(ta.variables) & set(tb.variables)):
            if ta.variables[vn] != tb.variables[vn]:
                add("modified", tname, f"Variable '{vn}' changed", f"{ta.variables[vn]!r} \u2192 {tb.variables[vn]!r}")

        for ln in sorted(set(ta.lists) - set(tb.lists)):
            add("removed", tname, f"List removed: {ln}")
        for ln in sorted(set(tb.lists) - set(ta.lists)):
            add("added", tname, f"List added: {ln}", f"{len(tb.lists[ln])} item(s)")
        for ln in sorted(set(ta.lists) & set(tb.lists)):
            if ta.lists[ln] != tb.lists[ln]:
                add("modified", tname, f"List '{ln}' changed", f"{len(ta.lists[ln])} \u2192 {len(tb.lists[ln])} item(s)")

        for msg in sorted(ta.broadcast_names - tb.broadcast_names):
            add("removed", tname, f"Message removed: '{msg}'")
        for msg in sorted(tb.broadcast_names - ta.broadcast_names):
            add("added", tname, f"Message added: '{msg}'")

        # Costumes with byte-hash rename detection + independent metadata checks
        ca_only = set(ta.costumes) - set(tb.costumes)
        cb_only = set(tb.costumes) - set(ta.costumes)
        for cn in sorted(set(ta.costumes) & set(tb.costumes)):
            ca, cb = ta.costumes[cn], tb.costumes[cn]
            if ca["key"] != cb["key"]:
                add("modified", tname, f"Costume '{cn}' artwork changed")
            if ca["center"] != cb["center"]:
                add("info", tname, f"Costume '{cn}' rotation center moved", f"{ca['center']} \u2192 {cb['center']}")
            if ca["res"] != cb["res"]:
                add("info", tname, f"Costume '{cn}' resolution changed", f"{ca['res']} \u2192 {cb['res']}")
        ca_by_key = {ta.costumes[n]["key"]: n for n in ca_only}
        cb_by_key = {tb.costumes[n]["key"]: n for n in cb_only}
        for key in set(ca_by_key) & set(cb_by_key):
            old_n, new_n = ca_by_key[key], cb_by_key[key]
            add("info", tname, f"Costume renamed: '{old_n}' \u2192 '{new_n}'")
            ca_only.discard(old_n)
            cb_only.discard(new_n)
        for cn in sorted(ca_only):
            add("removed", tname, f"Costume removed: '{cn}'")
        for cn in sorted(cb_only):
            add("added", tname, f"Costume added: '{cn}'")

        # Sounds with byte-hash rename detection
        sa_only = set(ta.sounds) - set(tb.sounds)
        sb_only = set(tb.sounds) - set(ta.sounds)
        for sn in sorted(set(ta.sounds) & set(tb.sounds)):
            if ta.sounds[sn]["key"] != tb.sounds[sn]["key"]:
                add("modified", tname, f"Sound '{sn}' audio changed")
        sa_by_key = {ta.sounds[n]["key"]: n for n in sa_only}
        sb_by_key = {tb.sounds[n]["key"]: n for n in sb_only}
        for key in set(sa_by_key) & set(sb_by_key):
            old_n, new_n = sa_by_key[key], sb_by_key[key]
            add("info", tname, f"Sound renamed: '{old_n}' \u2192 '{new_n}'")
            sa_only.discard(old_n)
            sb_only.discard(new_n)
        for sn in sorted(sa_only):
            add("removed", tname, f"Sound removed: '{sn}'")
        for sn in sorted(sb_only):
            add("added", tname, f"Sound added: '{sn}'")

        if ta.current_costume_name != tb.current_costume_name:
            add("info", tname, f"Starting costume changed: '{ta.current_costume_name}' \u2192 '{tb.current_costume_name}'")

        for status, sa, sb in match_diff_items(ta.scripts, tb.scripts):
            if status == "same":
                continue
            if status == "moved" and sa and sb:
                add("moved", tname, f"Script moved: {_shorten(sa.hat)}", f"position {sa.pos} \u2192 {sb.pos}")
            elif status == "modified" and sa and sb:
                add("modified", tname, f"Script edited: {_shorten(sb.hat)}", diff_lines=collapsed_diff_lines(sa.lines, sb.lines))
            elif status == "removed" and sa:
                add("removed", tname, f"Script removed: {_shorten(sa.hat)}", diff_lines=[{"change": "-", "text": l} for l in sa.lines])
            elif status == "added" and sb:
                add("added", tname, f"Script added: {_shorten(sb.hat)}", diff_lines=[{"change": "+", "text": l} for l in sb.lines])

        for status, ca, cb in match_diff_items(ta.comments, tb.comments):
            if status == "same":
                continue
            if status == "moved" and ca:
                add("moved", tname, f"Comment moved: \u201c{_shorten(ca.text)}\u201d")
            elif status == "modified" and ca and cb:
                add("modified", tname, "Comment edited", f"\u201c{_shorten(ca.text)}\u201d \u2192 \u201c{_shorten(cb.text)}\u201d")
            elif status == "removed" and ca:
                add("removed", tname, f"Comment removed: \u201c{_shorten(ca.text)}\u201d")
            elif status == "added" and cb:
                add("added", tname, f"Comment added: \u201c{_shorten(cb.text)}\u201d")

    # Stage monitors normalized across detected sprite renames
    rename_map = dict(renamed)
    ma = {(m["key"][0], rename_map.get(m["key"][1], m["key"][1]), m["key"][2]): m for m in pa["monitors"]}
    mb = {m["key"]: m for m in pb["monitors"]}
    for key in set(ma) - set(mb):
        add("removed", "Stage", f"Monitor removed: {ma[key]['label']}")
    for key in set(mb) - set(ma):
        add("added", "Stage", f"Monitor added: {mb[key]['label']}")
    for key in set(ma) & set(mb):
        am, bm = ma[key], mb[key]
        changes = []
        if am["visible"] != bm["visible"]:
            changes.append("shown" if bm["visible"] else "hidden")
        if am["mode"] != bm["mode"]:
            changes.append(f"mode {am['mode']} \u2192 {bm['mode']}")
        if (am["mode"] == "slider" or bm["mode"] == "slider") and am["slider"] != bm["slider"]:
            changes.append(f"slider range {am['slider']} \u2192 {bm['slider']}")
        if am["pos"] != bm["pos"]:
            changes.append(f"moved {am['pos']} \u2192 {bm['pos']}")
        if changes:
            add("modified", "Stage", f"Monitor updated: {bm['label']}", ", ".join(changes))

    counts: dict[str, int] = defaultdict(int)
    for d in diffs:
        counts[d["kind"]] += 1
    total = counts["added"] + counts["removed"] + counts["modified"]
    summary = {
        "added": counts["added"],
        "removed": counts["removed"],
        "modified": counts["modified"],
        "moved": counts["moved"],
        "info": counts["info"],
        "total": total,
        "identical": total == 0,
    }
    return diffs, summary


def render_diff_html(title: str, subtitle: str, summary: dict[str, Any], diffs: list[dict[str, Any]]) -> str:
    esc = html_lib.escape
    cards = []
    for d in diffs:
        kind = d["kind"]
        detail_html = f'<div class="detail">{esc(d["detail"])}</div>' if d.get("detail") else ""
        code_html = ""
        if d.get("diff_lines"):
            rows = []
            for dl in d["diff_lines"]:
                ch = dl["change"]
                cls = {"+": "add", "-": "rem", ".": "ell"}.get(ch, "ctx")
                rows.append(f'<div class="dl {cls}"><span>{esc(ch)}</span> {esc(dl["text"])}</div>')
            code_html = f'<pre class="diffbox">{"".join(rows)}</pre>'
        cards.append(
            f'<div class="card {esc(kind)}"><div class="head"><span class="badge {esc(kind)}">{esc(kind)}</span>'
            f'<span class="target">{esc(d["target"])}</span><strong>{esc(d["title"])}</strong></div>'
            f'{detail_html}{code_html}</div>'
        )
    body = "".join(cards) if cards else '<div class="empty">No visible differences found.</div>'
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{esc(title)}</title><style>"
        ":root{color-scheme:dark;--bg:#0B0E11;--panel:#14191F;--border:#252E38;--text:#E7ECEF;--dim:#9BA5AE;"
        "--add:#4ADE80;--rem:#F16565;--mod:#FBBF24;--mov:#60A5FA;--inf:#3ED9C0}"
        "body{margin:0;padding:28px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--text)}"
        "h1{margin:0 0 6px;font-size:22px}.sub{color:var(--dim);font-size:13px;margin-bottom:20px}"
        ".stats{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}"
        ".stat{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:10px 16px;min-width:86px}"
        ".stat b{display:block;font-size:22px}.stat span{font-size:11px;color:var(--dim);text-transform:uppercase}"
        ".card{background:var(--panel);border:1px solid var(--border);border-left:4px solid var(--border);border-radius:10px;padding:12px 14px;margin-bottom:10px}"
        ".card.added{border-left-color:var(--add)}.card.removed{border-left-color:var(--rem)}"
        ".card.modified{border-left-color:var(--mod)}.card.moved{border-left-color:var(--mov)}.card.info{border-left-color:var(--inf)}"
        ".head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}"
        ".badge{font-size:10px;text-transform:uppercase;font-weight:700;padding:2px 8px;border-radius:99px;background:#1E252E}"
        ".target{color:var(--dim);font-size:12px}.detail{margin-top:6px;color:var(--dim);font-size:12px}"
        ".diffbox{margin:8px 0 0;padding:10px;background:#0A0D10;border-radius:8px;overflow:auto;font-family:ui-monospace,Consolas,monospace;font-size:12px}"
        ".dl.add{color:var(--add);background:rgba(74,222,128,.08)}.dl.rem{color:var(--rem);background:rgba(241,101,101,.08)}"
        ".dl.ell{color:var(--dim);font-style:italic}.empty{padding:24px;color:var(--dim);background:var(--panel);border-radius:10px}"
        f"</style></head><body><h1>{esc(title)}</h1><div class='sub'>{esc(subtitle)}</div>"
        "<div class='stats'>"
        f"<div class='stat'><b>{summary['added']}</b><span>Added</span></div>"
        f"<div class='stat'><b>{summary['removed']}</b><span>Removed</span></div>"
        f"<div class='stat'><b>{summary['modified']}</b><span>Modified</span></div>"
        f"<div class='stat'><b>{summary['moved']}</b><span>Moved</span></div>"
        f"<div class='stat'><b>{summary['info']}</b><span>Info</span></div>"
        f"</div>{body}</body></html>"
    )


def analyse_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for target in data.get("targets", []):
        sprite = target.get("name", "?")
        for v in (target.get("variables") or {}).values():
            if isinstance(v, list) and len(v) >= 2:
                size = len(str(v[1]))
                if size > var_thresh:
                    findings.append({"kind": "variable", "sprite": sprite, "name": v[0], "size": size})
        for lst in (target.get("lists") or {}).values():
            if isinstance(lst, list) and len(lst) >= 2 and isinstance(lst[1], list):
                size = sum(len(str(i)) for i in lst[1])
                if size > list_thresh:
                    findings.append({"kind": "list", "sprite": sprite, "name": lst[0], "items": len(lst[1]), "size": size})
    return findings


def clean_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> tuple[dict[str, Any], list[str]]:
    data = copy.deepcopy(data)
    log: list[str] = []
    for target in data.get("targets", []):
        sprite = target.get("name", "?")
        for v in (target.get("variables") or {}).values():
            if isinstance(v, list) and len(v) >= 2:
                size = len(str(v[1]))
                if size > var_thresh:
                    log.append(f"  [VAR]  '{v[0]}'  (sprite: {sprite})  — {size:,} chars  ->  cleared to \"\"")
                    v[1] = ""
        for lst in (target.get("lists") or {}).values():
            if isinstance(lst, list) and len(lst) >= 2 and isinstance(lst[1], list):
                size = sum(len(str(i)) for i in lst[1])
                if size > list_thresh:
                    log.append(f"  [LIST] '{lst[0]}'  (sprite: {sprite})  — {len(lst[1]):,} items / {size:,} chars  ->  cleared to []")
                    lst[1] = []
    return data, log

# Explicit non-private names are the stable module API.
_DiffItem = DiffItem
_DiffTarget = DiffTarget
