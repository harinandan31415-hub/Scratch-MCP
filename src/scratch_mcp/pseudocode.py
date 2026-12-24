"""Pure-Python Scratch pseudocode renderer and opcode display catalog.

The renderer has no dependency on the MCP SDK, project persistence, or the
legacy server. It accepts ordinary Scratch project dictionaries.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional


# Built-in readable opcode templates used by both fallback pseudocode export
# and semantic diffing when sibling tools are absent.
OPCODE_TEMPLATES: dict[str, str] = {
    # Motion
    "motion_movesteps": "move (STEPS) steps",
    "motion_turnright": "turn right (DEGREES) degrees",
    "motion_turnleft": "turn left (DEGREES) degrees",
    "motion_goto": "go to (TO)",
    "motion_gotoxy": "go to x: (X) y: (Y)",
    "motion_glideto": "glide (SECS) secs to (TO)",
    "motion_glidesecstoxy": "glide (SECS) secs to x: (X) y: (Y)",
    "motion_pointindirection": "point in direction (DIRECTION)",
    "motion_pointtowards": "point towards (TOWARDS)",
    "motion_changexby": "change x by (DX)",
    "motion_setx": "set x to (X)",
    "motion_changeyby": "change y by (DY)",
    "motion_sety": "set y to (Y)",
    "motion_ifonedgebounce": "if on edge, bounce",
    "motion_setrotationstyle": "set rotation style [STYLE]",
    "motion_xposition": "(x position)",
    "motion_yposition": "(y position)",
    "motion_direction": "(direction)",
    # Looks
    "looks_sayforsecs": "say (MESSAGE) for (SECS) seconds",
    "looks_say": "say (MESSAGE)",
    "looks_thinkforsecs": "think (MESSAGE) for (SECS) seconds",
    "looks_think": "think (MESSAGE)",
    "looks_switchcostumeto": "switch costume to (COSTUME)",
    "looks_nextcostume": "next costume",
    "looks_switchbackdropto": "switch backdrop to (BACKDROP)",
    "looks_switchbackdroptoandwait": "switch backdrop to (BACKDROP) and wait",
    "looks_nextbackdrop": "next backdrop",
    "looks_changesizeby": "change size by (CHANGE)",
    "looks_setsizeto": "set size to (SIZE) %",
    "looks_changeeffectby": "change [EFFECT] effect by (CHANGE)",
    "looks_seteffectto": "set [EFFECT] effect to (VALUE)",
    "looks_cleargraphiceffects": "clear graphic effects",
    "looks_show": "show",
    "looks_hide": "hide",
    "looks_gotofrontback": "go to [FRONT_BACK] layer",
    "looks_goforwardbackwardlayers": "go [FORWARD_BACKWARD] (NUM) layers",
    "looks_costumenumbername": "(costume [NUMBER_NAME])",
    "looks_backdropnumbername": "(backdrop [NUMBER_NAME])",
    "looks_size": "(size)",
    # Sound
    "sound_playuntildone": "play sound (SOUND_MENU) until done",
    "sound_play": "start sound (SOUND_MENU)",
    "sound_stopallsounds": "stop all sounds",
    "sound_changeeffectby": "change [EFFECT] effect by (VALUE)",
    "sound_seteffectto": "set [EFFECT] effect to (VALUE)",
    "sound_cleareffects": "clear sound effects",
    "sound_changevolumeby": "change volume by (VOLUME)",
    "sound_setvolumeto": "set volume to (VOLUME) %",
    "sound_volume": "(volume)",
    # Events
    "event_whenflagclicked": "when green flag clicked",
    "event_whenkeypressed": "when [KEY_OPTION] key pressed",
    "event_whenthisspriteclicked": "when this sprite clicked",
    "event_whenstageclicked": "when stage clicked",
    "event_whenbackdropswitchesto": "when backdrop switches to [BACKDROP]",
    "event_whengreaterthan": "when [WHENGREATERTHANMENU] > (VALUE)",
    "event_whenbroadcastreceived": "when I receive [BROADCAST_OPTION]",
    "event_broadcast": "broadcast (BROADCAST_INPUT)",
    "event_broadcastandwait": "broadcast (BROADCAST_INPUT) and wait",
    # Control
    "control_wait": "wait (DURATION) seconds",
    "control_repeat": "repeat (TIMES)",
    "control_forever": "forever",
    "control_if": "if <CONDITION> then",
    "control_if_else": "if <CONDITION> then",
    "control_wait_until": "wait until <CONDITION>",
    "control_repeat_until": "repeat until <CONDITION>",
    "control_while": "while <CONDITION>",
    "control_for_each": "for each [VARIABLE] in (VALUE)",
    "control_stop": "stop [STOP_OPTION]",
    "control_start_as_clone": "when I start as a clone",
    "control_create_clone_of": "create clone of (CLONE_OPTION)",
    "control_delete_this_clone": "delete this clone",
    "control_all_at_once": "all at once",
    # Sensing
    "sensing_touchingobject": "touching (TOUCHINGOBJECTMENU)?",
    "sensing_touchingcolor": "touching color (COLOR)?",
    "sensing_coloristouchingcolor": "color (COLOR) is touching (COLOR2)?",
    "sensing_distanceto": "distance to (DISTANCETOMENU)",
    "sensing_askandwait": "ask (QUESTION) and wait",
    "sensing_answer": "(answer)",
    "sensing_keypressed": "key (KEY_OPTION) pressed?",
    "sensing_mousedown": "mouse down?",
    "sensing_mousex": "(mouse x)",
    "sensing_mousey": "(mouse y)",
    "sensing_setdragmode": "set drag mode [DRAG_MODE]",
    "sensing_loudness": "(loudness)",
    "sensing_timer": "(timer)",
    "sensing_resettimer": "reset timer",
    "sensing_of": "([PROPERTY] of (OBJECT))",
    "sensing_current": "(current [CURRENTMENU])",
    "sensing_dayssince2000": "(days since 2000)",
    "sensing_username": "(username)",
    # Operators
    "operator_add": "((NUM1) + (NUM2))",
    "operator_subtract": "((NUM1) - (NUM2))",
    "operator_multiply": "((NUM1) * (NUM2))",
    "operator_divide": "((NUM1) / (NUM2))",
    "operator_random": "pick random (FROM) to (TO)",
    "operator_gt": "<(OPERAND1) > (OPERAND2)>",
    "operator_lt": "<(OPERAND1) < (OPERAND2)>",
    "operator_equals": "<(OPERAND1) = (OPERAND2)>",
    "operator_and": "<<OPERAND1> and <OPERAND2>>",
    "operator_or": "<<OPERAND1> or <OPERAND2>>",
    "operator_not": "<not <OPERAND>>",
    "operator_join": "join (STRING1) (STRING2)",
    "operator_letter_of": "letter (LETTER) of (STRING)",
    "operator_length": "length of (STRING)",
    "operator_contains": "<(STRING1) contains (STRING2)?>",
    "operator_mod": "((NUM1) mod (NUM2))",
    "operator_round": "round (NUM)",
    "operator_mathop": "([OPERATOR] of (NUM))",
    # Variables & Lists
    "data_variable": "[VARIABLE]",
    "data_setvariableto": "set [VARIABLE] to (VALUE)",
    "data_changevariableby": "change [VARIABLE] by (VALUE)",
    "data_showvariable": "show variable [VARIABLE]",
    "data_hidevariable": "hide variable [VARIABLE]",
    "data_listcontents": "[LIST]",
    "data_addtolist": "add (ITEM) to [LIST]",
    "data_deleteoflist": "delete (INDEX) of [LIST]",
    "data_deletealloflist": "delete all of [LIST]",
    "data_inserttolist": "insert (ITEM) at (INDEX) of [LIST]",
    "data_insertatlist": "insert (ITEM) at (INDEX) of [LIST]",
    "data_replaceitemoflist": "replace item (INDEX) of [LIST] with (ITEM)",
    "data_itemoflist": "(item (INDEX) of [LIST])",
    "data_itemnumoflist": "(item # of (ITEM) in [LIST])",
    "data_lengthoflist": "(length of [LIST])",
    "data_listcontainsitem": "<[LIST] contains (ITEM)?>",
    "data_showlist": "show list [LIST]",
    "data_hidelist": "hide list [LIST]",
    # Pen (current + legacy)
    "pen_clear": "erase all",
    "pen_stamp": "stamp",
    "pen_penDown": "pen down",
    "pen_penUp": "pen up",
    "pen_setPenColorToColor": "set pen color to (COLOR)",
    "pen_changePenColorParamBy": "change pen (COLOR_PARAM) by (VALUE)",
    "pen_setPenColorParamTo": "set pen (COLOR_PARAM) to (VALUE)",
    "pen_changePenSizeBy": "change pen size by (SIZE)",
    "pen_setPenSizeTo": "set pen size to (SIZE)",
    "pen_setPenHueToNumber": "set pen hue to (HUE)",
    "pen_changePenHueBy": "change pen hue by (HUE)",
    "pen_setPenShadeToNumber": "set pen shade to (SHADE)",
    "pen_changePenShadeBy": "change pen shade by (SHADE)",
    # Music / TTS / Translate / Video / Makey Makey / Debugger
    "music_playDrumForBeats": "play drum (DRUM) for (BEATS) beats",
    "music_restForBeats": "rest for (BEATS) beats",
    "music_playNoteForBeats": "play note (NOTE) for (BEATS) beats",
    "music_setInstrument": "set instrument to (INSTRUMENT)",
    "music_changeTempo": "change tempo by (TEMPO)",
    "music_setTempo": "set tempo to (TEMPO)",
    "music_getTempo": "(tempo)",
    "text2speech_speakAndWait": "speak (WORDS)",
    "text2speech_setVoice": "set voice to [VOICE]",
    "text2speech_setLanguage": "set language to [LANGUAGE]",
    "translate_getTranslate": "translate (WORDS) to [LANGUAGE]",
    "translate_getViewerLanguage": "(language)",
    "videoSensing_videoOn": "video [ATTRIBUTE] on [SUBJECT]",
    "videoSensing_videoMotion": "video [ATTRIBUTE] on [SUBJECT]",
    "videoSensing_whenMotionGreaterThan": "when video motion > (REFERENCE)",
    "videoSensing_videoToggle": "turn video [VIDEO_STATE]",
    "videoSensing_setVideoTransparency": "set video transparency to (TRANSPARENCY)",
    "makeymakey_whenMakeyKeyPressed": "when [KEY] key pressed",
    "makeymakey_whenCodePressed": "when [SEQUENCE] pressed in order",
    "debugger_breakpoint": "breakpoint",
    "debugger_log": "log (arg0)",
    "debugger_warn": "warn (arg0)",
    "debugger_error": "error (arg0)",
    "debugger_start_timer": "start timer (arg0)",
    "debugger_stop_timer": "stop timer (arg0)",
}

# Dropdown shadow helper definitions: (parent_opcode, input_name) -> (menu_opcode, field_name)
DROPDOWN_MENUS: dict[tuple[str, str], tuple[str, str]] = {
    ("motion_goto", "TO"): ("motion_goto_menu", "TO"),
    ("motion_glideto", "TO"): ("motion_glideto_menu", "TO"),
    ("motion_pointtowards", "TOWARDS"): ("motion_pointtowards_menu", "TOWARDS"),
    ("looks_switchcostumeto", "COSTUME"): ("looks_costume", "COSTUME"),
    ("looks_switchbackdropto", "BACKDROP"): ("looks_backdrops", "BACKDROP"),
    ("looks_switchbackdroptoandwait", "BACKDROP"): ("looks_backdrops", "BACKDROP"),
    ("sound_play", "SOUND_MENU"): ("sound_sounds_menu", "SOUND_MENU"),
    ("sound_playuntildone", "SOUND_MENU"): ("sound_sounds_menu", "SOUND_MENU"),
    ("sensing_touchingobject", "TOUCHINGOBJECTMENU"): ("sensing_touchingobjectmenu", "TOUCHINGOBJECTMENU"),
    ("sensing_distanceto", "DISTANCETOMENU"): ("sensing_distancetomenu", "DISTANCETOMENU"),
    ("sensing_keypressed", "KEY_OPTION"): ("sensing_keyoptions", "KEY_OPTION"),
    ("sensing_of", "OBJECT"): ("sensing_of_object_menu", "OBJECT"),
    ("control_create_clone_of", "CLONE_OPTION"): ("control_create_clone_of_menu", "CLONE_OPTION"),
    ("pen_setPenColorParamTo", "COLOR_PARAM"): ("pen_menu_colorParam", "colorParam"),
    ("pen_changePenColorParamBy", "COLOR_PARAM"): ("pen_menu_colorParam", "colorParam"),
    ("music_playDrumForBeats", "DRUM"): ("music_menu_DRUM", "DRUM"),
    ("music_setInstrument", "INSTRUMENT"): ("music_menu_INSTRUMENT", "INSTRUMENT"),
    ("text2speech_setVoice", "VOICE"): ("text2speech_menu_voices", "voices"),
    ("text2speech_setLanguage", "LANGUAGE"): ("text2speech_menu_languages", "languages"),
    ("translate_getTranslate", "LANGUAGE"): ("translate_menu_languages", "languages"),
    ("videoSensing_videoOn", "ATTRIBUTE"): ("videoSensing_menu_ATTRIBUTE", "ATTRIBUTE"),
    ("videoSensing_videoOn", "SUBJECT"): ("videoSensing_menu_SUBJECT", "SUBJECT"),
    ("videoSensing_videoToggle", "VIDEO_STATE"): ("videoSensing_menu_VIDEO_STATE", "VIDEO_STATE"),
}

MENU_OPCODES = {v[0] for v in DROPDOWN_MENUS.values()} | {
    "sensing_setdragmodemenu",
    "looks_gotofrontback",
    "looks_goforwardbackwardlayers",
    "event_broadcast_menu",
}


_SLOT_TOKEN_RE = re.compile(r"\(([A-Za-z0-9_]+)\)|\[([A-Za-z0-9_]+)\]|<([A-Za-z0-9_]+)>")


def _sanitize_text(text: str) -> str:
    """Strip stray NUL bytes and replace unpaired UTF-16 surrogates from malformed JSON."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


class BuiltinPseudocodeRenderer:
    """Converts Scratch project.json targets into clean, collision-safe pseudocode."""

    def __init__(self, project_data: dict[str, Any]) -> None:
        self.project_data = project_data
        self.name_map = self._build_name_map()

    def _build_name_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for t in self.project_data.get("targets", []):
            for vid, v in (t.get("variables") or {}).items():
                mapping[vid] = v[0] if isinstance(v, list) and v else str(v)
            for lid, l in (t.get("lists") or {}).items():
                mapping[lid] = l[0] if isinstance(l, list) and l else str(l)
            for bid, b in (t.get("broadcasts") or {}).items():
                mapping[bid] = str(b)
        return mapping

    def _block_comment_map(self, target: dict[str, Any]) -> tuple[dict[str, str], list[tuple[float, float, str]]]:
        block_comments: dict[str, str] = {}
        standalone: list[tuple[float, float, str]] = []
        for c in (target.get("comments") or {}).values():
            if not isinstance(c, dict):
                continue
            txt = c.get("text", "")
            if not txt:
                continue
            bid = c.get("blockId")
            if bid:
                block_comments[bid] = f"{block_comments[bid]}; {txt}" if bid in block_comments else txt
            else:
                standalone.append((c.get("y", 0) or 0, c.get("x", 0) or 0, txt))
        standalone.sort(key=lambda item: (item[0], item[1]))
        return block_comments, standalone

    def script_summaries(self, target: dict[str, Any]) -> list[dict[str, Any]]:
        """Return structured summaries for every top-level script on a target."""
        blocks = target.get("blocks") or {}
        block_comments, _ = self._block_comment_map(target)
        out: list[dict[str, Any]] = []
        for bid, b in blocks.items():
            if not isinstance(b, dict) or not b.get("topLevel"):
                continue
            lines: list[str] = []
            visited: set[str] = set()
            self._traverse(blocks, block_comments, bid, 0, lines, visited)
            code = _sanitize_text("\n".join(lines))
            out.append({
                "top_id": bid,
                "x": round(float(b.get("x", 0) or 0), 1),
                "y": round(float(b.get("y", 0) or 0), 1),
                "opcode": b.get("opcode", ""),
                "hat": lines[0] if lines else "(empty script)",
                "block_count": len(visited),
                "line_count": len(lines),
                "comment": block_comments.get(bid, ""),
                "code": code,
            })
        out.sort(key=lambda s: (s["y"], s["x"]))
        return out

    def render_project(self, target_name: Optional[str] = None) -> str:
        lines: list[str] = []
        targets = self.project_data.get("targets", [])
        if target_name:
            targets = [t for t in targets if t.get("name") == target_name]
            if not targets:
                raise ValueError(f"Target '{target_name}' not found.")
        for t in targets:
            lines.append(self.render_target(t, include_header=(target_name is None)))
        return _sanitize_text("\n".join(lines).strip() + "\n")

    def render_target(self, target: dict[str, Any], include_header: bool = True) -> str:
        lines: list[str] = []
        if include_header:
            lines.append("=" * 40)
            lines.append(f"Target: {target.get('name', '?')}")
            lines.append("=" * 40)

        variables = target.get("variables") or {}
        lists = target.get("lists") or {}
        if variables or lists:
            scope = "Global variables / lists (For all sprites)" if target.get("isStage") else "Local variables / lists (For this sprite only)"
            lines.append(f"\n--- {scope} ---")
            if variables:
                lines.append("  Variables:")
                for v in variables.values():
                    if isinstance(v, list) and len(v) >= 2:
                        lines.append(f"    {v[0]} = {v[1]!r}")
            if lists:
                lines.append("  Lists:")
                for l in lists.values():
                    if isinstance(l, list) and len(l) >= 2:
                        items = l[1] if isinstance(l[1], list) else []
                        shown = ", ".join(repr(i) for i in items[:20])
                        if len(items) > 20:
                            shown += f", ... (+{len(items) - 20} more)"
                        lines.append(f"    {l[0]} = [{shown}]")
            lines.append("")

        block_comments, standalone = self._block_comment_map(target)
        if standalone:
            lines.append("--- Comments (not attached to a block) ---")
            for _, _, txt in standalone:
                for cline in txt.split("\n"):
                    lines.append(f"# {cline}")
            lines.append("")

        blocks = target.get("blocks") or {}
        top_level = [
            bid for bid, b in blocks.items()
            if isinstance(b, dict) and b.get("topLevel")
        ]
        for bid in top_level:
            self._traverse(blocks, block_comments, bid, 0, lines, set())
            lines.append("")
        return _sanitize_text("\n".join(lines).rstrip())

    def _is_dropdown_block(self, block: dict[str, Any]) -> bool:
        if block.get("shadow"):
            return True
        op = block.get("opcode", "")
        return op.endswith("_menu") or op.endswith("_option") or op in MENU_OPCODES

    def _traverse(
        self,
        blocks: dict[str, Any],
        block_comments: dict[str, str],
        start_id: Optional[str],
        indent: int,
        out: list[str],
        visited: set[str],
    ) -> None:
        curr = start_id
        while curr:
            if curr in visited:
                out.append("    " * indent + "# (cycle detected)")
                break
            visited.add(curr)
            block = blocks.get(curr)
            if not isinstance(block, dict):
                break
            line = self.format_block(blocks, block)
            comment = block_comments.get(curr)
            if comment:
                line = f"{line}  # {' '.join(comment.split())}"
            out.append("    " * indent + line)

            inputs = block.get("inputs") or {}
            if "SUBSTACK" in inputs:
                sub = inputs["SUBSTACK"][1] if len(inputs["SUBSTACK"]) > 1 else None
                if isinstance(sub, str):
                    self._traverse(blocks, block_comments, sub, indent + 1, out, visited)
                else:
                    out.append("    " * (indent + 1) + "(empty)")
            if "SUBSTACK2" in inputs:
                out.append("    " * indent + "else:")
                sub2 = inputs["SUBSTACK2"][1] if len(inputs["SUBSTACK2"]) > 1 else None
                if isinstance(sub2, str):
                    self._traverse(blocks, block_comments, sub2, indent + 1, out, visited)
                else:
                    out.append("    " * (indent + 1) + "(empty)")
            # Catch extension C-blocks with SUBSTACK3+
            for key in sorted(k for k in inputs if k.startswith("SUBSTACK") and k not in ("SUBSTACK", "SUBSTACK2")):
                out.append("    " * indent + f"{key.lower()}:")
                sub_extra = inputs[key][1] if len(inputs[key]) > 1 else None
                if isinstance(sub_extra, str):
                    self._traverse(blocks, block_comments, sub_extra, indent + 1, out, visited)
            curr = block.get("next")

    def format_block(self, blocks: dict[str, Any], block: dict[str, Any]) -> str:
        opcode = block.get("opcode", "unknown")
        if opcode == "procedures_definition":
            return self._fmt_custom_def(blocks, block)
        if opcode == "procedures_call":
            return self._fmt_custom_call(blocks, block)
        if opcode in ("argument_reporter_string_number", "argument_reporter_boolean"):
            val = (block.get("fields") or {}).get("VALUE", [opcode])
            return str(val[0] if isinstance(val, list) else val)

        fields = block.get("fields") or {}
        inputs = {k: v for k, v in (block.get("inputs") or {}).items() if not k.startswith("SUBSTACK")}
        if self._is_dropdown_block(block) and not inputs and len(fields) == 1:
            fv = next(iter(fields.values()))
            return str(fv[0] if isinstance(fv, list) and fv else fv)

        template = OPCODE_TEMPLATES.get(opcode)
        if template is None:
            parts = [f"[{opcode}]"]
            for fn, fv in fields.items():
                parts.append(f"{fn}=[{fv[0] if isinstance(fv, list) and fv else fv}]")
            for iname, iv in inputs.items():
                parts.append(f"{iname}=({self._resolve_input(blocks, iv)})")
            return " ".join(parts)

        # Build slot replacement dictionary and perform ONE single-pass regex substitution
        # so literal strings like "(NUM2)" inside an earlier input are never corrupted.
        repl: dict[str, str] = {}
        for fn, fv in fields.items():
            raw_val = fv[0] if isinstance(fv, list) and fv else fv
            fid = fv[1] if isinstance(fv, list) and len(fv) > 1 else None
            repl[fn] = self.name_map.get(fid, str(raw_val)) if fid else str(raw_val)
        for iname, iv in inputs.items():
            repl[iname] = self._resolve_input(blocks, iv)

        used_keys: set[str] = set()

        def _sub(match: re.Match[str]) -> str:
            if match.group(1) is not None:
                key = match.group(1)
                if key in repl:
                    used_keys.add(key)
                    return f"({repl[key]})"
                return match.group(0)
            if match.group(2) is not None:
                key = match.group(2)
                if key in repl:
                    used_keys.add(key)
                    return f"[{repl[key]}]"
                return match.group(0)
            key = match.group(3)
            if key in repl:
                used_keys.add(key)
                return f"<{repl[key]}>"
            return match.group(0)

        rendered = _SLOT_TOKEN_RE.sub(_sub, template)
        # Preserve unexpected/extension fields or inputs so edits never vanish from diffs
        leftovers = [f"{k}={repl[k]}" for k in sorted(repl) if k not in used_keys]
        if leftovers:
            rendered += "  [" + ", ".join(leftovers) + "]"
        return rendered

    def _resolve_input(self, blocks: dict[str, Any], inp: Any) -> str:
        if not isinstance(inp, list) or len(inp) < 2:
            return ""
        payload = inp[1]
        if payload is None and len(inp) >= 3:
            payload = inp[2]
        if isinstance(payload, str):
            nested = blocks.get(payload)
            if isinstance(nested, dict):
                return self.format_block(blocks, nested)
            return self.name_map.get(payload, payload)
        if isinstance(payload, list) and len(payload) >= 2:
            ptype = payload[0]
            if ptype == 12:
                return f"${payload[1]}"
            if ptype == 13:
                return f"@{payload[1]}"
            return str(payload[1])
        return ""

    def _fmt_custom_def(self, blocks: dict[str, Any], block: dict[str, Any]) -> str:
        proto_entry = (block.get("inputs") or {}).get("custom_block") or []
        proto_id = proto_entry[1] if len(proto_entry) > 1 else None
        mut = (blocks.get(proto_id) or {}).get("mutation") or {}
        proccode = mut.get("proccode", "")
        names = mut.get("argumentnames", "[]")
        if isinstance(names, str):
            try:
                names = json.loads(names)
            except json.JSONDecodeError:
                names = []
        parts = re.split(r"(%[sbn])", proccode)
        out: list[str] = []
        idx = 0
        for part in parts:
            if part in ("%s", "%n", "%b"):
                nm = names[idx] if idx < len(names) else f"arg{idx + 1}"
                out.append(f"<{nm}>" if part == "%b" else f"({nm})")
                idx += 1
            else:
                out.append(part)
        warp = mut.get("warp") in (True, "true")
        suffix = "  [run without screen refresh]" if warp else ""
        return "define " + "".join(out).strip() + suffix

    def _fmt_custom_call(self, blocks: dict[str, Any], block: dict[str, Any]) -> str:
        mut = block.get("mutation") or {}
        proccode = mut.get("proccode", "")
        ids = mut.get("argumentids", "[]")
        if isinstance(ids, str):
            try:
                ids = json.loads(ids)
            except json.JSONDecodeError:
                ids = []
        inputs = block.get("inputs") or {}
        parts = re.split(r"(%[sbn])", proccode)
        out: list[str] = []
        idx = 0
        for part in parts:
            if part in ("%s", "%n", "%b"):
                aid = ids[idx] if idx < len(ids) else None
                val = self._resolve_input(blocks, inputs.get(aid)) if aid and aid in inputs else ""
                out.append(f"<{val}>" if part == "%b" else f"({val})")
                idx += 1
            else:
                out.append(part)
        return "".join(out).strip()


