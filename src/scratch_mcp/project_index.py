"""Semantic Scratch project index used by project context and dependency tools.

This module intentionally receives a renderer factory instead of importing the
legacy server. That keeps the index independent of MCP registration and lets
the modular implementation reuse the existing pseudocode renderer during the
incremental v4-to-v5 extraction.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Optional


def _field_parts(value: Any) -> tuple[str, Optional[str]]:
    if isinstance(value, list) and value:
        return str(value[0]), (str(value[1]) if len(value) > 1 and value[1] is not None else None)
    return str(value), None


def _iter_input_primitive_slots(inputs: dict[str, Any]):
    for input_name, inp in inputs.items():
        if not isinstance(inp, list):
            continue
        for slot in inp[1:]:
            if isinstance(slot, list) and len(slot) >= 2 and isinstance(slot[0], int):
                yield input_name, slot


def build_project_index(data: dict[str, Any], renderer_factory: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    """Build a compact semantic index in one pass for traces and context tools."""
    stage = next((t for t in data.get("targets", []) if t.get("isStage")), {})
    global_vars = stage.get("variables") or {}
    global_lists = stage.get("lists") or {}
    var_defs: dict[str, dict[str, Any]] = {}
    list_defs: dict[str, dict[str, Any]] = {}
    broadcast_defs = {str(k): str(v) for k, v in (stage.get("broadcasts") or {}).items()}
    for target in data.get("targets", []):
        tn = str(target.get("name", "?"))
        for vid, v in (target.get("variables") or {}).items():
            if isinstance(v, list) and len(v) >= 2:
                var_defs[str(vid)] = {"id": str(vid), "name": str(v[0]), "scope": "global" if target.get("isStage") else tn, "value": v[1], "cloud": bool(v[2]) if len(v) > 2 else False}
        for lid, v in (target.get("lists") or {}).items():
            if isinstance(v, list) and len(v) >= 2:
                items = v[1] if isinstance(v[1], list) else []
                list_defs[str(lid)] = {"id": str(lid), "name": str(v[0]), "scope": "global" if target.get("isStage") else tn, "length": len(items)}
    var_names: dict[str, list[str]] = defaultdict(list)
    list_names: dict[str, list[str]] = defaultdict(list)
    for vid, v in var_defs.items():
        var_names[v["name"]].append(vid)
    for lid, v in list_defs.items():
        list_names[v["name"]].append(lid)

    scripts: list[dict[str, Any]] = []
    target_rows: list[dict[str, Any]] = []
    broadcast_rows: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"senders": set(), "receivers": set()})
    symbol_uses: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    all_opcodes: dict[str, int] = defaultdict(int)
    renderer = renderer_factory(data)

    for target in data.get("targets", []):
        tn = str(target.get("name", "?"))
        blocks = target.get("blocks") or {}
        summaries = renderer.script_summaries(target)
        script_by_top = {s["top_id"]: s for s in summaries}
        block_to_script: dict[str, str] = {}
        for top_id in script_by_top:
            todo = [top_id]
            seen: set[str] = set()
            while todo:
                bid = todo.pop()
                if bid in seen or bid not in blocks:
                    continue
                seen.add(bid)
                block_to_script[bid] = top_id
                b = blocks.get(bid)
                if not isinstance(b, dict):
                    continue
                if b.get("next"):
                    todo.append(b["next"])
                for inp in (b.get("inputs") or {}).values():
                    if isinstance(inp, list):
                        todo.extend(x for x in inp[1:] if isinstance(x, str) and x in blocks)
        target_rows.append({
            "name": tn, "is_stage": bool(target.get("isStage")),
            "scripts": len(summaries), "blocks": len(blocks),
            "costumes": len(target.get("costumes") or []), "sounds": len(target.get("sounds") or []),
            "variables": len(target.get("variables") or {}), "lists": len(target.get("lists") or {}),
        })
        for summary in summaries:
            top_id = summary["top_id"]
            rows: dict[str, set[str]] = {"variables_read": set(), "variables_written": set(), "lists": set(), "broadcasts_sent": set(), "broadcasts_received": set(), "procedures": set(), "opcodes": set(), "assets": set()}
            used_blocks: list[str] = []
            for bid, b in blocks.items():
                if not isinstance(b, dict) or block_to_script.get(bid) != top_id:
                    continue
                used_blocks.append(bid)
                op = str(b.get("opcode", ""))
                all_opcodes[op] += 1
                rows["opcodes"].add(op)
                fields = b.get("fields") or {}
                inputs = b.get("inputs") or {}
                if "VARIABLE" in fields:
                    nm, refid = _field_parts(fields["VARIABLE"])
                    vid = refid if refid in var_defs else next((x for x in (var_names.get(nm) or []) if var_defs[x]["scope"] in ("global", tn)), None)
                    if vid:
                        mode = "write" if op in ("data_setvariableto", "data_changevariableby", "control_for_each") else "read"
                        rows["variables_written" if mode == "write" else "variables_read"].add(var_defs[vid]["name"])
                        symbol_uses[("variable", var_defs[vid]["name"])].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": mode, "opcode": op, "symbol_id": vid, "scope": var_defs[vid]["scope"]})
                if "LIST" in fields:
                    nm, refid = _field_parts(fields["LIST"])
                    lid = refid if refid in list_defs else next((x for x in (list_names.get(nm) or []) if list_defs[x]["scope"] in ("global", tn)), None)
                    if lid:
                        rows["lists"].add(list_defs[lid]["name"])
                        symbol_uses[("list", list_defs[lid]["name"])].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "use", "opcode": op, "symbol_id": lid, "scope": list_defs[lid]["scope"]})
                if op == "event_whenbroadcastreceived":
                    val = (fields.get("BROADCAST_OPTION") or [None])[0]
                    if val is not None:
                        msg = str(val)
                        rows["broadcasts_received"].add(msg)
                        broadcast_rows[msg]["receivers"].add(tn)
                        symbol_uses[("broadcast", msg)].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "receive", "opcode": op})
                elif op in ("event_broadcast", "event_broadcastandwait"):
                    inp = inputs.get("BROADCAST_INPUT")
                    if isinstance(inp, list):
                        for _, slot in _iter_input_primitive_slots({"BROADCAST_INPUT": inp}):
                            if slot[0] == 11:
                                msg = str(slot[1])
                                rows["broadcasts_sent"].add(msg)
                                broadcast_rows[msg]["senders"].add(tn)
                                symbol_uses[("broadcast", msg)].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "send", "opcode": op})
                if op in ("procedures_call", "procedures_definition", "procedures_prototype"):
                    proc = str((b.get("mutation") or {}).get("proccode", ""))
                    if proc:
                        rows["procedures"].add(proc)
                        symbol_uses[("procedure", proc)].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "call" if op == "procedures_call" else "define", "opcode": op})
                for input_name, slot in _iter_input_primitive_slots(inputs):
                    if slot[0] == 12:
                        nm = str(slot[1])
                        refid = str(slot[2]) if len(slot) > 2 else ""
                        vid = refid if refid in var_defs else next((x for x in (var_names.get(nm) or []) if var_defs[x]["scope"] in ("global", tn)), None)
                        if vid:
                            rows["variables_read"].add(var_defs[vid]["name"])
                            symbol_uses[("variable", var_defs[vid]["name"])].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "read", "opcode": op, "symbol_id": vid, "scope": var_defs[vid]["scope"]})
                    elif slot[0] == 13:
                        nm = str(slot[1])
                        refid = str(slot[2]) if len(slot) > 2 else ""
                        lid = refid if refid in list_defs else next((x for x in (list_names.get(nm) or []) if list_defs[x]["scope"] in ("global", tn)), None)
                        if lid:
                            rows["lists"].add(list_defs[lid]["name"])
                            symbol_uses[("list", list_defs[lid]["name"])].append({"target": tn, "script_id": top_id, "block_id": bid, "mode": "use", "opcode": op, "symbol_id": lid, "scope": list_defs[lid]["scope"]})
            scripts.append({
                "target": tn, "id": top_id, "hat": summary["hat"], "opcode": summary["opcode"],
                "block_count": len(used_blocks), "line_count": summary["line_count"],
                "code": summary["code"], "block_ids": used_blocks, **{k: sorted(v) for k, v in rows.items()},
            })
    return {
        "targets": target_rows, "scripts": scripts,
        "variables": list(var_defs.values()), "lists": list(list_defs.values()),
        "broadcasts": {k: {a: sorted(v) for a, v in d.items()} for k, d in broadcast_rows.items()},
        "symbol_uses": {f"{k[0]}::{k[1]}": v for k, v in symbol_uses.items()},
        "opcodes": dict(all_opcodes),
        "counts": {
            "targets": len(target_rows), "scripts": len(scripts),
            "blocks": sum(t["blocks"] for t in target_rows),
            "costumes": sum(t["costumes"] for t in target_rows),
            "sounds": sum(t["sounds"] for t in target_rows),
            "variables": len(var_defs), "lists": len(list_defs), "broadcasts": len(broadcast_defs),
        },
    }

