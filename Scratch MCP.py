#!/usr/bin/env python3
"""
Scratch Studio MCP Server (v4.0 — AI-First Single-File Edition)
==============================================================
A single-file MCP server for inspecting, editing, testing, debugging, and
packaging Scratch 3 (.sb3) and PenguinMod (.pmp) projects. The core project
reader/editor, semantic index, validator, SVG editor, PCM WAV editor, and
built-in VM use Python's standard library. Running the MCP transport requires
the official `mcp` Python package. The optional full TurboWarp/PenguinMod VM,
headless browser screenshots, and packager use Node.js/npm sidecar dependencies.

AI-FIRST WORKFLOW
  - `project_context`: bounded, cached project summaries; choose only the
    relevant focus (overview/scripts/state/dependencies/assets/diagnostics).
  - `project_trace`, `script_explain`, and `project_impact_analysis`: targeted
    reference tracing and script understanding without dumping whole projects.
  - `project_notes`: durable per-project decisions/invariants in an adjacent
    JSON file, kept separate from and never inserted into the Scratch archive.
  - `project_edit`: batch changes in an isolated transaction, inspect a compact
    preview, run optional tests, then commit or roll back.
  - `project_generate_test_plan`, `project_optimize`, and `project_autofix`:
    generate grounded test inventories, evidence-based suggestions, and repairs.

EDITOR / PROJECT CAPABILITIES
  - Safe atomic .sb3/.pmp ZIP read/write, backups, CRC checks, and deep graph
    validation; project reports, semantic diffs, similarity, cleanup, and search.
  - Stage/sprite CRUD; variables, lists, broadcasts, monitors, comments, custom
    blocks, declarative block construction, AST edits, and script layout.
  - Costume/sound import/export; batched SVG vector edits and PCM WAV processing;
    fonts, extensions, TurboWarp configuration, and sprite3 interchange.
  - Built-in Python VM with breakpoints, state watches, execution profiling,
    test runner, and visited-block coverage; optional real TurboWarp/PenguinMod
    VM, Playwright screenshots, and standalone HTML/ZIP packaging through Node.js.

EFFICIENCY / SAFETY
  - Metadata-only ZIP reads for AI context, a bounded in-memory semantic-index
    cache, compact JSON responses, capped result sizes, and batch edit calls.
  - Optimistic concurrency checks prevent a transaction overwriting a project
    that changed after editing began. Edits remain isolated until commit.
  - The built-in VM is useful for quick tests, but real Scratch/TurboWarp runtime
    behavior should be verified with the optional matching VM where available.

CLI
  python "Scratch MCP.py" --self-test
  python "Scratch MCP.py" --list-tools     # requires the MCP Python package
  python "Scratch MCP.py"                  # starts MCP stdio transport
  python "Scratch MCP.py" --http           # Streamable HTTP transport

The source distribution is one Python file. Optional external runtimes are
installed separately in a managed sidecar directory; they are not embedded.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import contextvars
import copy
import csv
import datetime
import difflib
import fnmatch
import glob
import hashlib
import html as html_lib
import io
import json
import logging
import math
import os
import pathlib
import queue
import random
import re
import shutil
import stat as stat_lib
import string
import struct
import subprocess
import sys
import tempfile
import uuid
import weakref
import threading
import time
import wave
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Optional

# MCP injects this request context into tool handlers. The context parameter is
# runtime-only and is excluded from the frozen v4 public tool schema.
try:
    from mcp.server.mcpserver import Context as MCPContext  # MCP SDK v2
except ImportError:
    try:
        from mcp.server.fastmcp import Context as MCPContext  # MCP SDK v1
    except ImportError:
        class MCPContext:  # type: ignore[no-redef]
            """Import-time placeholder when the optional MCP SDK is absent."""
            pass

# ---------------------------------------------------------------------------
# Logging (ALWAYS stderr so stdio MCP JSON-RPC frames on stdout stay intact)
# ---------------------------------------------------------------------------
SERVER_NAME = "scratch-studio-mcp"
SERVER_VERSION = "4.0.0"

logging.basicConfig(
    level=os.environ.get("SCRATCH_MCP_LOG_LEVEL", "INFO").upper(),
    format="[%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
LOG = logging.getLogger(SERVER_NAME)

# ---------------------------------------------------------------------------
# Constants & Dictionaries (Scratch 3 + Extensions + TurboWarp/PenguinMod)
# ---------------------------------------------------------------------------
DIFF_MOVE_TOLERANCE_PX = 8
DIFF_FUZZY_THRESHOLD = 0.35
DIFF_RENAME_THRESHOLD = 0.45
SIMILARITY_QUICK_RATIO_FLOOR = 0.35
SIMILARITY_DEFAULT_THRESHOLD = 0.60
TEMPLATE_MATCH_THRESHOLD = 0.90
CODE_SIMILARITY_WEIGHT = 0.70
ASSET_SIMILARITY_WEIGHT = 0.30

# Limits, thresholds, and runtime defaults
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
SCRATCH_JSON_LIMIT_BYTES = 5 * 1024 * 1024
SCRATCH_ASSET_LIMIT_BYTES = 10 * 1024 * 1024
SCRATCH_MAX_CLOUD_VARS = 10
SCRATCH_MAX_CLOUD_LEN = 256
DEFAULT_VAR_THRESHOLD = 10_000
DEFAULT_LIST_THRESHOLD = 50_000
CLEAN_OUTPUT_SUFFIX = "_cleaned"
BACKUP_DIR_NAME = ".scratch_mcp_backups"
TWCONFIG_MARKER = "// _twconfig_"
SIDECAR_DEFAULT_DIR = str(pathlib.Path.home() / ".scratch_mcp" / "sidecar")

# Official Scratch 3 extension ID -> human-readable name catalog
OFFICIAL_EXTENSIONS: dict[str, str] = {
    "pen": "Pen",
    "wedo2": "LEGO WeDo 2.0",
    "music": "Music",
    "microbit": "micro:bit",
    "text2speech": "Text to Speech",
    "translate": "Translate",
    "videoSensing": "Video Sensing",
    "ev3": "LEGO MINDSTORMS EV3",
    "makeymakey": "Makey Makey",
    "boost": "LEGO BOOST",
    "gdxfor": "Go Direct Force & Acceleration",
    "faceSensing": "Face Sensing",
}

IMG_MIME_BY_EXT: dict[str, str] = {
    "svg": "image/svg+xml",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "bmp": "image/bmp",
    "gif": "image/gif",
}

MONITOR_LABEL_TEMPLATES: dict[str, str] = {
    "data_variable": "{VARIABLE}",
    "data_listcontents": "{LIST}",
    "sensing_timer": "timer",
    "sensing_answer": "answer",
    "sensing_loudness": "loudness",
    "sensing_username": "username",
    "sensing_dayssince2000": "days since 2000",
    "sensing_current": "current {CURRENTMENU}",
    "sensing_of": "{PROPERTY} of {OBJECT}",
    "looks_size": "size",
    "looks_costumenumbername": "costume {NUMBER_NAME}",
    "looks_backdropnumbername": "backdrop {NUMBER_NAME}",
    "sound_volume": "volume",
    "motion_xposition": "x position",
    "motion_yposition": "y position",
    "motion_direction": "direction",
    "music_getTempo": "tempo",
}

BOOLEAN_INPUT_NAMES: set[str] = {
    "CONDITION", "CONDITION2", "OPERAND", "OPERAND1", "OPERAND2",
}

BOOLEAN_PARENT_OPCODES: set[str] = {
    "operator_and", "operator_or", "operator_not",
    "control_if", "control_if_else", "control_wait_until",
    "control_repeat_until", "control_while",
}

VALID_IMAGE_EXTS = {"svg", "png", "jpg", "jpeg", "bmp", "gif"}
VALID_SOUND_EXTS = {"wav", "mp3"}
VALID_FONT_EXTS = {"ttf", "otf", "woff", "woff2"}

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

DEFAULT_WHITE_BACKDROP_SVG = (
    '<svg version="1.1" xmlns="http://www.w3.org/2000/svg" '
    'width="480" height="360" viewBox="0 0 480 360">'
    '<rect width="480" height="360" fill="#ffffff"/>'
    "</svg>"
)

DEFAULT_SPRITE_SVG = (
    '<svg version="1.1" xmlns="http://www.w3.org/2000/svg" '
    'width="80" height="80" viewBox="0 0 80 80">'
    '<circle cx="40" cy="40" r="34" fill="#6C5CE7" stroke="#2D3436" stroke-width="4"/>'
    '<circle cx="29" cy="33" r="5" fill="#ffffff"/>'
    '<circle cx="51" cy="33" r="5" fill="#ffffff"/>'
    '<circle cx="30" cy="33" r="2.2" fill="#2D3436"/>'
    '<circle cx="52" cy="33" r="2.2" fill="#2D3436"/>'
    '<path d="M 27 49 Q 40 60 53 49" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="round"/>'
    "</svg>"
)

# ---------------------------------------------------------------------------
# Generic Helpers (IDs, hashing, sanitization, JSON parsing, safe pathing)
# ---------------------------------------------------------------------------
_ID_ALPHABET = string.ascii_letters + string.digits + "_"
_SLOT_TOKEN_RE = re.compile(r"\(([A-Za-z0-9_]+)\)|\[([A-Za-z0-9_]+)\]|<([A-Za-z0-9_]+)>")


def _sanitize_text(text: str) -> str:
    """Strip stray NUL bytes and replace unpaired UTF-16 surrogates from malformed JSON."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def gen_id(length: int = 20) -> str:
    """Generate a collision-resistant Scratch-safe identifier."""
    return "".join(random.choices(_ID_ALPHABET, k=length))


def md5_hex(data: bytes) -> str:
    """FIPS-safe MD5 fingerprint used strictly for Scratch content-addressed asset IDs."""
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()
    except TypeError:
        return hashlib.md5(data).hexdigest()


# Load the shared v5 security package when running from the source repository.
# A generated single-file distribution will bundle these modules; a bare legacy
# script keeps compatibility behavior unless strict mode is explicitly requested.
_V5_SRC_DIR = pathlib.Path(__file__).resolve().parent / "src"
if _V5_SRC_DIR.is_dir() and str(_V5_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_V5_SRC_DIR))
try:
    from scratch_mcp.security.archives import (
        ArchiveSecurityError as _ArchiveSecurityError,
        require_unique_member as _require_unique_archive_member,
        validate_output_member_names as _validate_output_archive_names,
        validate_zip_infos as _validate_archive_infos,
    )
    from scratch_mcp.security.paths import (
        PathPolicyError as _PathPolicyError,
        atomic_output_file as _atomic_output_file,
        atomic_output_file_in_directory as _atomic_output_file_in_directory,
        create_temporary_directory_in_directory as _create_temporary_directory_in_directory,
        create_temporary_directory_anchor as _create_temporary_directory_anchor,
        open_file_in_directory as _open_file_in_directory,
        rename_directory_in_directory as _rename_directory_in_directory,
        remove_tree_in_directory as _remove_tree_in_directory,
        unlink_file_in_directory as _unlink_file_in_directory,
        exclusive_output_file as _exclusive_output_file,
        open_authorized_file as _open_authorized_file,
        open_directory_anchor as _open_directory_anchor,
        descriptor_relative_io_available as _descriptor_relative_io_available,
        native_windows_handle_io_available as _native_windows_handle_io_available,
        directory_anchor_subprocess_cwd as _directory_anchor_subprocess_cwd,
        path_policy_status as _path_policy_status,
        resolve_configured_path as _resolve_configured_path,
    )
    from scratch_mcp.security.urls import (
        ExtensionNetworkError as _ExtensionNetworkError,
        resolve_extension_host_addresses as _resolve_extension_host_addresses,
        ExtensionTrustError as _ExtensionTrustError,
        configured_trusted_extension_urls as _configured_trusted_extension_urls,
        require_trusted_extension_url as _require_trusted_extension_url,
        validate_extension_url as _validate_extension_url,
    )
    from scratch_mcp.security.process import (
        ProcessSandboxError as _ProcessSandboxError,
        build_linux_bubblewrap_command as _build_linux_bubblewrap_command,
        run_windows_appcontainer_process as _run_windows_appcontainer_process,
    )
    _V5_SECURITY_AVAILABLE = True
    _V5_SECURITY_IMPORT_ERROR = None
except ImportError as _security_exc:
    _V5_SECURITY_AVAILABLE = False
    _V5_SECURITY_IMPORT_ERROR = str(_security_exc)
    _ArchiveSecurityError = ValueError
    _require_unique_archive_member = None
    _validate_output_archive_names = None
    _validate_archive_infos = None
    _PathPolicyError = PermissionError
    _atomic_output_file = None
    _atomic_output_file_in_directory = None
    _create_temporary_directory_in_directory = None
    _create_temporary_directory_anchor = None
    _open_file_in_directory = None
    _rename_directory_in_directory = None
    _remove_tree_in_directory = None
    _unlink_file_in_directory = None
    _exclusive_output_file = None
    _open_authorized_file = None
    _open_directory_anchor = None
    _descriptor_relative_io_available = None
    _native_windows_handle_io_available = None
    _directory_anchor_subprocess_cwd = None
    _path_policy_status = None
    _resolve_configured_path = None
    _resolve_extension_host_addresses = None
    _validate_extension_url = None
    _ExtensionNetworkError = PermissionError
    _ExtensionTrustError = PermissionError
    _configured_trusted_extension_urls = None
    _require_trusted_extension_url = None
    _ProcessSandboxError = RuntimeError
    _build_linux_bubblewrap_command = None
    _run_windows_appcontainer_process = None



try:
    from scratch_mcp.project_index import build_project_index as _v5_build_project_index
    from scratch_mcp.pseudocode import BuiltinPseudocodeRenderer as _v5_BuiltinPseudocodeRenderer
except ImportError as _index_import_exc:
    _v5_build_project_index = None
    _v5_BuiltinPseudocodeRenderer = None
    _V5_PROJECT_INDEX_IMPORT_ERROR = str(_index_import_exc)
else:
    _V5_PROJECT_INDEX_IMPORT_ERROR = None

try:
    import scratch_mcp.semantic_diff as _v5_semantic_diff
except ImportError as _semantic_diff_exc:
    _v5_semantic_diff = None
    _V5_SEMANTIC_DIFF_IMPORT_ERROR = str(_semantic_diff_exc)
else:
    _V5_SEMANTIC_DIFF_IMPORT_ERROR = None

try:
    import scratch_mcp.similarity as _v5_similarity
except ImportError as _similarity_import_exc:
    _v5_similarity = None
    _V5_SIMILARITY_IMPORT_ERROR = str(_similarity_import_exc)
else:
    _V5_SIMILARITY_IMPORT_ERROR = None

def ensure_file_path(path: str) -> pathlib.Path:
    if _resolve_configured_path is not None:
        return _resolve_configured_path(path)
    mode = os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower()
    if mode == "strict":
        raise RuntimeError(
            "Strict workspace mode requires the Scratch MCP v5 security package. "
            "Run from the complete source distribution or generated single-file build."
        )
    if mode == "warn":
        LOG.warning("Workspace policy module unavailable; falling back to legacy path resolution.")
    return pathlib.Path(path).expanduser().resolve()


def _trusted_extension_urls_for_project(
    project_data: dict[str, Any],
    *,
    requested_urls: Optional[list[str]] = None,
    enable_remote: bool = False,
) -> list[str]:
    """Select only project URLs explicitly trusted by the host, never by model input."""
    if not enable_remote:
        return []
    if _configured_trusted_extension_urls is None or _require_trusted_extension_url is None:
        raise PermissionError(
            "Host-controlled extension trust requires the v5 security package."
        )
    trusted = _configured_trusted_extension_urls()
    requested = (
        {_require_trusted_extension_url(url) for url in requested_urls}
        if requested_urls is not None else None
    )
    if requested is not None:
        requested &= trusted

    project_urls: set[str] = set()
    values = (project_data.get("extensionURLs") or {}).values()
    for raw_url in values:
        try:
            validated = _validate_extension_url(raw_url) if _validate_extension_url else None
        except (ValueError, TypeError):
            continue
        if validated and validated in trusted and (requested is None or validated in requested):
            project_urls.add(validated)
    return sorted(project_urls)


def _node_vm_extension_load_plan(
    project_data: dict[str, Any],
    *,
    requested_urls: Optional[list[str]] = None,
    enable_remote: bool = False,
) -> list[str]:
    """Return the fully host-trusted URL set, or refuse incomplete Node VM policy.

    This is a policy preflight only. The persistent Node VM remains unable to
    execute remote custom extensions until its editor-specific worker bridge can
    enforce connection-pinned script loading.
    """
    if not isinstance(project_data, dict):
        raise TypeError("project_data must be an object.")
    extension_urls = project_data.get("extensionURLs") or {}
    if not isinstance(extension_urls, dict):
        raise ValueError("Project extensionURLs must be an object keyed by extension ID.")
    raw_urls = list(extension_urls.values())
    if len(raw_urls) > 100:
        raise ValueError("A project may declare at most 100 custom extension URLs.")
    if not raw_urls:
        return []
    if not enable_remote:
        raise PermissionError(
            "The project declares remote custom extensions. Set allow_remote_extensions=true "
            "and configure every exact URL in the host-owned SCRATCH_MCP_TRUSTED_EXTENSION_URLS policy."
        )
    if _validate_extension_url is None:
        raise PermissionError("Custom extension URL validation requires the v5 security package.")

    for raw_url in raw_urls:
        if not isinstance(raw_url, str):
            raise PermissionError("Project custom extension URLs must be text values.")
        try:
            validated = _validate_extension_url(raw_url)
        except (ValueError, TypeError) as exc:
            raise PermissionError(f"Project contains an invalid custom extension URL: {exc}") from exc
        if validated != raw_url or not raw_url.lower().startswith(("https://", "http://")):
            raise PermissionError("Only exact validated HTTP(S) custom extension URLs are eligible for host trust.")

    trusted_urls = _trusted_extension_urls_for_project(
        project_data,
        requested_urls=requested_urls,
        enable_remote=True,
    )
    missing = set(raw_urls).difference(trusted_urls)
    if missing:
        raise PermissionError(
            f"{len(missing)} project custom extension URL(s) are not both host-trusted and explicitly selected."
        )
    return trusted_urls


def _parse_json_or_obj(value: Any, label: str = "JSON") -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid {label}: {exc}") from exc
    return value


def _estimate_svg_center(svg_bytes: bytes) -> tuple[float, float]:
    """Infer reasonable rotationCenterX/Y from an SVG's viewBox or width/height."""
    try:
        text = svg_bytes.decode("utf-8", errors="ignore")
        vb = re.search(r'viewBox\s*=\s*["\']\s*([-\d.]+)[,\s]+([-\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)', text)
        if vb:
            x0, y0, w, h = (float(vb.group(i)) for i in range(1, 5))
            return round(x0 + w / 2.0, 2), round(y0 + h / 2.0, 2)
        wm = re.search(r'\bwidth\s*=\s*["\']([\d.]+)', text)
        hm = re.search(r'\bheight\s*=\s*["\']([\d.]+)', text)
        if wm and hm:
            return round(float(wm.group(1)) / 2.0, 2), round(float(hm.group(1)) / 2.0, 2)
    except Exception:
        pass
    return 0.0, 0.0


def _read_wav_info(wav_bytes: bytes) -> tuple[int, int]:
    """Extract (sample_rate, sample_count) from WAV bytes using stdlib `wave`."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            return int(wf.getframerate()), int(wf.getnframes())
    except Exception:
        return 44100, 0


def _slugify(text: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s+", "-", slug).strip("-") or "section"


def _fence_for(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _friendly_ext_name(ext_id: str) -> str:
    if ext_id in OFFICIAL_EXTENSIONS:
        return OFFICIAL_EXTENSIONS[ext_id]
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", ext_id).replace("_", " ").strip()
    return spaced.title() if spaced else ext_id


def _shorten(text: str, limit: int = 72) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: max(1, limit - 1)] + "\u2026"


def _format_scalar(value: Any) -> str:
    return f'"{value}"' if isinstance(value, str) else str(value)


def _monitor_label(opcode: str, params: dict[str, Any]) -> str:
    template = MONITOR_LABEL_TEMPLATES.get(opcode)
    if template:
        try:
            return template.format(**params)
        except (KeyError, IndexError):
            pass
    name = re.sub(r"^[a-zA-Z0-9]+_", "", opcode)
    name = re.sub(r"(?<!^)(?=[A-Z])", " ", name).replace("_", " ").strip().lower() or opcode
    if params:
        name += " (" + ", ".join(str(v) for v in params.values()) + ")"
    return name


def _unique_slugs(headings: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for h in headings:
        base = _slugify(h)
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(base if n == 0 else f"{base}-{n}")
    return out


_PROJECT_SYNC_LOCKS_GUARD = threading.Lock()
_PROJECT_SYNC_LOCKS: weakref.WeakValueDictionary[str, Any] = weakref.WeakValueDictionary()


def _project_sync_lock(path: str | os.PathLike[str]) -> Any:
    """Return the shared re-entrant lock for one canonical project path.

    Weak values avoid retaining locks forever after projects are no longer active.
    The guard protects registry creation; callers hold a strong reference while
    entering the returned lock. Re-entrancy lets save_atomic share the same lock
    when it is called from a transaction's larger commit critical section.
    """
    raw_path = os.fspath(path)
    try:
        canonical = str(pathlib.Path(raw_path).resolve(strict=False))
    except (OSError, RuntimeError):
        canonical = os.path.abspath(raw_path)
    key = os.path.normcase(canonical)
    with _PROJECT_SYNC_LOCKS_GUARD:
        lock = _PROJECT_SYNC_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PROJECT_SYNC_LOCKS[key] = lock
        return lock


def _create_project_backup(
    source: pathlib.Path,
    backup_dir: pathlib.Path,
    *,
    label: Optional[str] = None,
) -> pathlib.Path:
    """Create an exclusive, collision-resistant backup and verify its exact bytes."""
    source = ensure_file_path(str(source))
    backup_dir = ensure_file_path(str(backup_dir))
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "", label or "")[:32]
    with _project_sync_lock(source):
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        label_part = f".{safe_label}" if safe_label else ""

        def _stream_sha256(stream: Any) -> str:
            digest = hashlib.sha256()
            stream.seek(0)
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            stream.seek(0)
            return digest.hexdigest()

        for _ in range(8):
            token = uuid.uuid4().hex
            backup = backup_dir / f"{source.stem}.{stamp}.{token}{label_part}{source.suffix}"
            if _open_authorized_file is not None and _exclusive_output_file is not None:
                try:
                    with _open_authorized_file(source) as original:
                        source_before = _stream_sha256(original)
                        source_mode = os.fstat(original.fileno()).st_mode
                        with _exclusive_output_file(backup, create_parents=True) as destination:
                            original.seek(0)
                            shutil.copyfileobj(original, destination, 1024 * 1024)
                            if hasattr(os, "fchmod"):
                                os.fchmod(destination.fileno(), stat_lib.S_IMODE(source_mode))
                            source_after = _stream_sha256(original)
                            backup_hash = _stream_sha256(destination)
                            if source_before != source_after or source_after != backup_hash:
                                raise IOError(f"Backup integrity verification failed for '{source}'.")
                    return backup
                except FileExistsError:
                    continue

            # Frozen v4 fallback when the centralized security package is absent.
            if not source.is_file():
                raise FileNotFoundError(f"Project file not found: {source}")
            backup_dir.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            try:
                fd = os.open(str(backup), flags, 0o600)
            except FileExistsError:
                continue
            try:
                source_before = _project_fingerprint(str(source))
                with os.fdopen(fd, "wb") as destination:
                    with source.open("rb") as original:
                        shutil.copyfileobj(original, destination, 1024 * 1024)
                    destination.flush()
                    os.fsync(destination.fileno())
                shutil.copystat(source, backup)
                source_after = _project_fingerprint(str(source))
                backup_fingerprint = _project_fingerprint(str(backup))
                if source_before != source_after or source_after != backup_fingerprint:
                    raise IOError(f"Backup integrity verification failed for '{source}'.")
                return backup
            except Exception:
                backup.unlink(missing_ok=True)
                raise
        raise FileExistsError(f"Could not allocate a unique backup name for '{source}'.")


# ---------------------------------------------------------------------------
# Atomic .sb3 / .pmp Archive Store
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def _legacy_atomic_output_file(path: pathlib.Path):
    """Compatibility fallback when the v5 path-security package is unavailable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary_path = pathlib.Path(temporary_name)
    try:
        with os.fdopen(fd, "w+b") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _atomic_output_stream(path: str | os.PathLike[str]):
    """Write through the shared atomic publisher, with a legacy fallback."""
    output_context = (
        _atomic_output_file(path)
        if _atomic_output_file is not None
        else _legacy_atomic_output_file(pathlib.Path(path))
    )
    with output_context as stream:
        yield stream


@contextlib.contextmanager
def _atomic_runtime_child_stream(
    directory: str | os.PathLike[str],
    filename: str,
    *,
    anchor: Any = None,
):
    """Publish a fixed host-managed runtime child through its retained directory anchor."""
    if _atomic_output_file_in_directory is not None:
        output_context = _atomic_output_file_in_directory(
            anchor if anchor is not None else directory, filename
        )
    else:
        mode = os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower()
        if mode == "strict":
            raise RuntimeError(
                "Strict mode requires the Scratch MCP v5 runtime-directory output helper."
            )
        output_context = _legacy_atomic_output_file(pathlib.Path(directory) / filename)
    with output_context as stream:
        yield stream


def _unlink_transaction_child(directory: str | os.PathLike[str], filename: str) -> None:
    """Remove one transaction-private child without reopening its parent by path."""
    if _unlink_file_in_directory is not None:
        _unlink_file_in_directory(directory, filename, missing_ok=True)
        return
    if os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower() == "strict":
        raise RuntimeError(
            "Strict mode requires the Scratch MCP v5 transaction-child deletion helper."
        )
    (pathlib.Path(directory) / filename).unlink(missing_ok=True)


@contextlib.contextmanager
def _authorized_input_stream(path: str | os.PathLike[str]):
    """Open an authorized input through no-follow handles when available."""
    if _open_authorized_file is not None:
        with _open_authorized_file(path) as stream:
            yield stream
        return
    with pathlib.Path(path).open("rb") as stream:
        yield stream


def _runtime_subprocess_cwd_kwargs(
    directory: str | os.PathLike[str],
    anchor: Any,
) -> dict[str, Any]:
    """Build process cwd arguments from the retained runtime root where possible."""
    mode = os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower()
    if anchor is not None and _directory_anchor_subprocess_cwd is not None:
        try:
            cwd, pass_fds = _directory_anchor_subprocess_cwd(anchor)
        except (_PathPolicyError, OSError, NotImplementedError) as exc:
            if mode == "strict":
                raise RuntimeError(
                    "Strict workspace mode requires a handle-backed runtime subprocess working directory."
                ) from exc
            LOG.warning(
                "Safe runtime subprocess cwd is unavailable; using the compatibility pathname fallback: %s",
                exc,
            )
            return {"cwd": str(directory)}
        options: dict[str, Any] = {"cwd": cwd}
        if pass_fds:
            options["pass_fds"] = pass_fds
        return options
    if mode == "strict":
        raise RuntimeError(
            "Strict workspace mode requires a handle-backed runtime subprocess working directory."
        )
    return {"cwd": str(directory)}


class ProjectStore:
    """Thread-safe atomic reader/writer for Scratch 3 (.sb3) and PenguinMod (.pmp) ZIPs."""

    @staticmethod
    def load(path: str) -> tuple[dict[str, Any], dict[str, bytes]]:
        p = ensure_file_path(path)
        assets: dict[str, bytes] = {}
        try:
            if _open_authorized_file is not None:
                archive_source = _open_authorized_file(p)
            else:
                if not p.is_file():
                    raise FileNotFoundError(f"Project file not found: {p}")
                archive_source = contextlib.closing(p.open("rb"))
            with archive_source as source_stream:
                with zipfile.ZipFile(source_stream, "r") as zf:
                    infos = zf.infolist()
                    if _validate_archive_infos is not None:
                        archive_stats = _validate_archive_infos(infos)
                        total_uncompressed = archive_stats["uncompressed_bytes"]
                    else:
                        total_uncompressed = sum(zi.file_size for zi in infos)
                        if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                            raise ValueError(
                                f"Archive '{p.name}' expands to {total_uncompressed:,} bytes "
                                f"(exceeds safety limit of {MAX_ARCHIVE_UNCOMPRESSED_BYTES:,} bytes)."
                            )
                    if _require_unique_archive_member is not None:
                        project_info = _require_unique_archive_member(infos, "project.json")
                    else:
                        project_info = next((zi for zi in infos if zi.filename == "project.json"), None)
                        if project_info is None:
                            raise ValueError(f"'{p.name}' has no project.json — invalid .sb3/.pmp archive.")
                    if project_info.file_size > SCRATCH_JSON_LIMIT_BYTES:
                        raise ValueError(
                            f"project.json expands to {project_info.file_size:,} bytes "
                            f"(limit {SCRATCH_JSON_LIMIT_BYTES:,} bytes)."
                        )
                    raw_json = zf.read(project_info)
                    for info in infos:
                        if info.filename == "project.json" or info.is_dir():
                            continue
                        assets[info.filename] = zf.read(info)
        except zipfile.BadZipFile as exc:
            raise ValueError(f"'{p.name}' is not a valid ZIP/.sb3/.pmp archive.") from exc

        try:
            data = json.loads(raw_json.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"project.json in '{p.name}' is not valid UTF-8 JSON: {exc}") from exc

        if not isinstance(data, dict) or not isinstance(data.get("targets"), list):
            raise ValueError(f"project.json in '{p.name}' does not match Scratch 3 schema (missing targets list).")
        return data, assets

    @staticmethod
    def save_atomic(
        path: str,
        project_data: dict[str, Any],
        assets: dict[str, bytes],
        *,
        create_backup: bool = True,
        prune_unused_assets: bool = False,
    ) -> dict[str, Any]:
        """Serialize writes to a project path, including its backup and replacement."""
        with _project_sync_lock(path):
            return ProjectStore._save_atomic_unlocked(
                path,
                project_data,
                assets,
                create_backup=create_backup,
                prune_unused_assets=prune_unused_assets,
            )

    @staticmethod
    def _save_atomic_unlocked(
        path: str,
        project_data: dict[str, Any],
        assets: dict[str, bytes],
        *,
        create_backup: bool = True,
        prune_unused_assets: bool = False,
    ) -> dict[str, Any]:
        """Serialize project.json + assets to a temp ZIP, verify integrity, optionally
        back up the previous file, and atomically replace `path`."""
        p = ensure_file_path(path)

        if prune_unused_assets:
            used = ProjectStore.referenced_assets(project_data)
            assets = {k: v for k, v in assets.items() if k in used}

        # Verify JSON round-trips cleanly before writing.
        json_bytes = json.dumps(project_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        json.loads(json_bytes.decode("utf-8"))

        # Validate names before writing unknown or editor-specific asset entries.
        if _validate_output_archive_names is not None:
            _validate_output_archive_names(["project.json", *assets.keys()])

        # Check every referenced costume/sound asset exists in assets dict.
        missing = sorted(a for a in ProjectStore.referenced_assets(project_data) if a not in assets)
        if missing:
            raise ValueError(f"Refusing to save corrupted project; missing asset(s): {missing[:10]}")

        backup_path: Optional[str] = None
        size_bytes = 0
        with _atomic_output_stream(p) as temporary_stream:
            with zipfile.ZipFile(
                temporary_stream, "w", compression=zipfile.ZIP_DEFLATED
            ) as zf:
                zf.writestr("project.json", json_bytes)
                for asset_name, blob in sorted(assets.items()):
                    zf.writestr(asset_name, blob)

            temporary_stream.flush()
            size_bytes = os.fstat(temporary_stream.fileno()).st_size
            temporary_stream.seek(0)

            # Verify the exact bytes that will be published, before replacement.
            with zipfile.ZipFile(temporary_stream, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise IOError(f"ZIP CRC verification failed on entry: {bad}")
                check = json.loads(zf.read("project.json").decode("utf-8"))
                if not isinstance(check.get("targets"), list):
                    raise IOError("Verification readback failed: targets missing.")

            if create_backup:
                if _open_authorized_file is not None:
                    try:
                        with _open_authorized_file(p):
                            pass
                    except FileNotFoundError:
                        project_exists = False
                    else:
                        project_exists = True
                else:
                    project_exists = p.is_file()
                if project_exists:
                    bdir = p.parent / BACKUP_DIR_NAME
                    backup_path = str(_create_project_backup(p, bdir))

        # Keep AI read indexes coherent after every atomic project write.
        _invalidate = globals().get("_invalidate_project_cache")
        if callable(_invalidate):
            _invalidate(str(p))

        return {
            "path": str(p),
            "size_bytes": size_bytes,
            "project_json_bytes": len(json_bytes),
            "asset_count": len(assets),
            "backup_path": backup_path,
        }

    @staticmethod
    def referenced_assets(project_data: dict[str, Any]) -> set[str]:
        refs: set[str] = set()
        for t in project_data.get("targets", []):
            for entry in (t.get("costumes") or []) + (t.get("sounds") or []):
                md5ext = entry.get("md5ext")
                if not md5ext and entry.get("assetId") and entry.get("dataFormat"):
                    md5ext = f"{entry['assetId']}.{entry['dataFormat']}"
                if md5ext:
                    refs.add(md5ext)
        for font in project_data.get("customFonts") or []:
            if isinstance(font, dict) and font.get("md5ext"):
                refs.add(font["md5ext"])
        return refs

    @staticmethod
    def find_target(project_data: dict[str, Any], name: str) -> dict[str, Any]:
        for t in project_data.get("targets", []):
            if t.get("name") == name:
                return t
        available = [t.get("name") for t in project_data.get("targets", [])]
        raise ValueError(f"Target '{name}' not found. Available targets: {available}")

    @staticmethod
    def find_stage(project_data: dict[str, Any]) -> dict[str, Any]:
        for t in project_data.get("targets", []):
            if t.get("isStage"):
                return t
        raise ValueError("Project has no Stage target.")

    @staticmethod
    def export_sprite3(project_path: str, target_name: str, output_sprite3: str) -> dict[str, Any]:
        """Package a single sprite (JSON + referenced assets) as a portable .sprite3 archive."""
        data, assets = ProjectStore.load(project_path)
        target = copy.deepcopy(ProjectStore.find_target(data, target_name))
        if target.get("isStage"):
            raise ValueError("Cannot export the Stage as a .sprite3 archive; choose a sprite.")

        # Strip Stage-only fields and gather only this sprite's referenced assets
        needed: set[str] = set()
        for entry in (target.get("costumes") or []) + (target.get("sounds") or []):
            md5ext = entry.get("md5ext") or (
                f"{entry['assetId']}.{entry['dataFormat']}"
                if entry.get("assetId") and entry.get("dataFormat") else None
            )
            if md5ext:
                needed.add(md5ext)
        missing = sorted(a for a in needed if a not in assets)
        if missing:
            raise ValueError(f"Sprite '{target_name}' references missing asset(s): {missing[:10]}")

        # Attach any broadcasts used by this sprite so importing into another project preserves them
        stage_bcasts = ProjectStore.find_stage(data).get("broadcasts") or {}
        used_bcasts: dict[str, str] = {}
        for b in (target.get("blocks") or {}).values():
            if not isinstance(b, dict):
                continue
            fbo = (b.get("fields") or {}).get("BROADCAST_OPTION")
            if isinstance(fbo, list) and len(fbo) >= 2 and fbo[1] in stage_bcasts:
                used_bcasts[fbo[1]] = stage_bcasts[fbo[1]]
            for inp in (b.get("inputs") or {}).values():
                if isinstance(inp, list):
                    for slot in inp[1:]:
                        if isinstance(slot, list) and len(slot) >= 3 and slot[0] == 11 and slot[2] in stage_bcasts:
                            used_bcasts[slot[2]] = stage_bcasts[slot[2]]
        if used_bcasts:
            target.setdefault("broadcasts", {}).update(used_bcasts)

        if _validate_output_archive_names is not None:
            _validate_output_archive_names(["sprite.json", *needed])
        out = ensure_file_path(output_sprite3)
        sprite_json = json.dumps(target, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with _atomic_output_stream(out) as output_stream:
            with zipfile.ZipFile(output_stream, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("sprite.json", sprite_json)
                for asset_name in sorted(needed):
                    zf.writestr(asset_name, assets[asset_name])
            output_stream.flush()
            output_stream.seek(0)
            with zipfile.ZipFile(output_stream, "r") as verification:
                bad_member = verification.testzip()
                if bad_member is not None:
                    raise IOError(f".sprite3 ZIP CRC verification failed on entry: {bad_member}")
        return {
            "sprite": target_name,
            "output_sprite3": str(out),
            "size_bytes": out.stat().st_size,
            "asset_count": len(needed),
            "broadcasts_bundled": sorted(used_bcasts.values()),
        }

    @staticmethod
    def import_sprite3(project_path: str, sprite3_path: str, sprite_name: Optional[str] = None) -> dict[str, Any]:
        """Import a .sprite3 archive into an existing .sb3/.pmp project safely."""
        sp = ensure_file_path(sprite3_path)
        if not sp.is_file():
            raise FileNotFoundError(f".sprite3 file not found: {sp}")
        sp_assets: dict[str, bytes] = {}
        with _authorized_input_stream(sp) as sprite_stream, zipfile.ZipFile(sprite_stream, "r") as zf:
            infos = zf.infolist()
            if _validate_archive_infos is not None:
                _validate_archive_infos(infos)
            else:
                total = sum(zi.file_size for zi in infos)
                if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise ValueError(f"'{sp.name}' exceeds safety expansion limit.")
            if _require_unique_archive_member is not None:
                sprite_info = _require_unique_archive_member(infos, "sprite.json")
            else:
                sprite_info = next((zi for zi in infos if zi.filename == "sprite.json"), None)
                if sprite_info is None:
                    raise ValueError(f"'{sp.name}' has no sprite.json — invalid .sprite3 archive.")
            if sprite_info.file_size > SCRATCH_JSON_LIMIT_BYTES:
                raise ValueError(f"'{sp.name}' sprite.json exceeds the JSON size limit.")
            sprite_data = json.loads(zf.read(sprite_info).decode("utf-8"))
            for info in infos:
                if info.filename == "sprite.json" or info.is_dir():
                    continue
                sp_assets[info.filename] = zf.read(info)

        if not isinstance(sprite_data, dict) or sprite_data.get("isStage"):
            raise ValueError("sprite.json does not represent a valid Scratch sprite.")

        data, assets = ProjectStore.load(project_path)
        existing_names = {t.get("name") for t in data.get("targets", [])}
        desired = sprite_name or sprite_data.get("name") or sp.stem
        final_name = desired
        suffix = 2
        while final_name in existing_names:
            final_name = f"{desired}_{suffix}"
            suffix += 1
        sprite_data["name"] = final_name
        sprite_data["isStage"] = False
        sprite_data["layerOrder"] = len(data["targets"])

        # Promote bundled broadcasts to the project Stage without clobbering existing IDs
        stage_bcasts = ProjectStore.find_stage(data).setdefault("broadcasts", {})
        for bid, bname in (sprite_data.get("broadcasts") or {}).items():
            if bid not in stage_bcasts and bname not in stage_bcasts.values():
                stage_bcasts[bid] = bname

        assets.update(sp_assets)
        data["targets"].append(sprite_data)
        save_info = ProjectStore.save_atomic(project_path, data, assets)
        return {
            "imported_as": final_name,
            "assets_added": len(sp_assets),
            "save_info": save_info,
        }


# ---------------------------------------------------------------------------
# Built-in Pseudocode Renderer (collision-safe single-pass slot formatting)
# ---------------------------------------------------------------------------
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


# The modular renderer is canonical in the source distribution. Keep the
# original class above as a fallback for users running this file by itself.
if _v5_BuiltinPseudocodeRenderer is not None:
    BuiltinPseudocodeRenderer = _v5_BuiltinPseudocodeRenderer


# ---------------------------------------------------------------------------
# Full Built-in Semantic Diff, Batch Compare & Similarity Engine
# (absorbed directly from ScratchDiff.py — zero external files required)
# ---------------------------------------------------------------------------
@dataclass
class _DiffItem:
    text: str
    pos: tuple[int, int]
    hat: str = ""
    lines: list[str] = dc_field(default_factory=list)
    block_count: int = 0


@dataclass
class _DiffTarget:
    name: str
    kind: str
    scripts: list[_DiffItem]
    comments: list[_DiffItem]
    variables: dict[str, Any]
    lists: dict[str, list[Any]]
    broadcast_names: set[str]
    costumes: dict[str, dict[str, Any]]
    sounds: dict[str, dict[str, Any]]
    properties: dict[str, Any]
    current_costume_name: Optional[str]


def _legacy_extract_diff_project(data: dict[str, Any]) -> dict[str, Any]:
    renderer = BuiltinPseudocodeRenderer(data)
    targets: dict[str, _DiffTarget] = {}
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
        scripts: list[_DiffItem] = []
        for bid, b in blocks.items():
            if isinstance(b, dict) and b.get("topLevel"):
                lines: list[str] = []
                visited: set[str] = set()
                renderer._traverse(blocks, block_comments, bid, 0, lines, visited)
                scripts.append(_DiffItem(
                    text="\n".join(lines),
                    pos=(round(float(b.get("x", 0) or 0)), round(float(b.get("y", 0) or 0))),
                    hat=lines[0] if lines else "(empty script)",
                    lines=lines,
                    block_count=len(visited),
                ))
        comments = [
            _DiffItem(text=txt, pos=(round(float(x or 0)), round(float(y or 0))))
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

        targets[name] = _DiffTarget(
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
        label = _monitor_label(m.get("opcode", ""), params)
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
        "twconfig": _read_twconfig(data),
    }


def _legacy_match_diff_items(items_a: list[_DiffItem], items_b: list[_DiffItem]) -> list[tuple[str, Optional[_DiffItem], Optional[_DiffItem]]]:
    by_a: dict[str, list[_DiffItem]] = defaultdict(list)
    by_b: dict[str, list[_DiffItem]] = defaultdict(list)
    for it in items_a:
        by_a[md5_hex(it.text.encode("utf-8"))].append(it)
    for it in items_b:
        by_b[md5_hex(it.text.encode("utf-8"))].append(it)
    results: list[tuple[str, Optional[_DiffItem], Optional[_DiffItem]]] = []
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


def _legacy_collapsed_diff_lines(lines_a: list[str], lines_b: list[str], context: int = 2) -> list[dict[str, str]]:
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


def _legacy_builtin_diff_projects(path_a: str, path_b: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Full semantic diff comparing editor-visible changes (renames, monitors, comments, scripts)."""
    raw_a, _ = ProjectStore.load(path_a)
    raw_b, _ = ProjectStore.load(path_b)
    pa = _extract_diff_project(raw_a)
    pb = _extract_diff_project(raw_b)
    diffs: list[dict[str, Any]] = []

    def add(kind: str, target: str, title: str, detail: str = "", diff_lines: Optional[list[dict[str, str]]] = None) -> None:
        diffs.append({"kind": kind, "target": target, "title": title, "detail": detail, "diff_lines": diff_lines or []})

    for e in sorted(pa["extensions"] - pb["extensions"]):
        add("removed", "Project", f"Extension removed: {_friendly_ext_name(e)}")
    for e in sorted(pb["extensions"] - pa["extensions"]):
        add("added", "Project", f"Extension added: {_friendly_ext_name(e)}")
    if pa["twconfig"] != pb["twconfig"]:
        add("modified", "Project", "TurboWarp _twconfig_ changed", f"{pa['twconfig']} -> {pb['twconfig']}")

    ta_map: dict[str, _DiffTarget] = pa["targets"]
    tb_map: dict[str, _DiffTarget] = pb["targets"]
    common = set(ta_map) & set(tb_map)
    only_a = set(ta_map) - common
    only_b = set(tb_map) - common
    pairs = [(n, n) for n in sorted(common)]
    renamed: list[tuple[str, str]] = []

    if only_a and only_b:
        def _fp(t: _DiffTarget) -> set[tuple[str, str]]:
            s = {("script", md5_hex(sc.text.encode("utf-8"))) for sc in t.scripts}
            s |= {("costume_key", c["key"]) for c in t.costumes.values() if c.get("key")}
            s |= {("sound_key", snd["key"]) for snd in t.sounds.values() if snd.get("key")}
            return s

        def _asset_keys(t: _DiffTarget) -> set[str]:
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

        for status, sa, sb in _match_diff_items(ta.scripts, tb.scripts):
            if status == "same":
                continue
            if status == "moved" and sa and sb:
                add("moved", tname, f"Script moved: {_shorten(sa.hat)}", f"position {sa.pos} \u2192 {sb.pos}")
            elif status == "modified" and sa and sb:
                add("modified", tname, f"Script edited: {_shorten(sb.hat)}", diff_lines=_collapsed_diff_lines(sa.lines, sb.lines))
            elif status == "removed" and sa:
                add("removed", tname, f"Script removed: {_shorten(sa.hat)}", diff_lines=[{"change": "-", "text": l} for l in sa.lines])
            elif status == "added" and sb:
                add("added", tname, f"Script added: {_shorten(sb.hat)}", diff_lines=[{"change": "+", "text": l} for l in sb.lines])

        for status, ca, cb in _match_diff_items(ta.comments, tb.comments):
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


def _legacy_render_diff_html(title: str, subtitle: str, summary: dict[str, Any], diffs: list[dict[str, Any]]) -> str:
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


def _legacy_builtin_analyse_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> list[dict[str, Any]]:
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


def _legacy_builtin_clean_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> tuple[dict[str, Any], list[str]]:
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


# The modular semantic diff engine is canonical in the source distribution.
# Keep the original implementations above as a fallback for a bare legacy script.
def _extract_diff_project(data: dict[str, Any]) -> dict[str, Any]:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.extract_diff_project(
            data, BuiltinPseudocodeRenderer,
            monitor_label=_monitor_label, read_twconfig=_read_twconfig,
        )
    return _legacy_extract_diff_project(data)


def _match_diff_items(items_a: list[_DiffItem], items_b: list[_DiffItem]) -> list[tuple[str, Optional[_DiffItem], Optional[_DiffItem]]]:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.match_diff_items(items_a, items_b)
    return _legacy_match_diff_items(items_a, items_b)


def _collapsed_diff_lines(lines_a: list[str], lines_b: list[str], context: int = 2) -> list[dict[str, str]]:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.collapsed_diff_lines(lines_a, lines_b, context)
    return _legacy_collapsed_diff_lines(lines_a, lines_b, context)


def _builtin_diff_projects(path_a: str, path_b: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if _v5_semantic_diff is not None:
        raw_a, _ = ProjectStore.load(path_a)
        raw_b, _ = ProjectStore.load(path_b)
        return _v5_semantic_diff.diff_project_data(
            raw_a, raw_b, BuiltinPseudocodeRenderer,
            monitor_label=_monitor_label, read_twconfig=_read_twconfig,
            friendly_ext_name=_friendly_ext_name,
        )
    return _legacy_builtin_diff_projects(path_a, path_b)


def _render_diff_html(title: str, subtitle: str, summary: dict[str, Any], diffs: list[dict[str, Any]]) -> str:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.render_diff_html(title, subtitle, summary, diffs)
    return _legacy_render_diff_html(title, subtitle, summary, diffs)


def _builtin_analyse_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> list[dict[str, Any]]:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.analyse_project(data, var_thresh, list_thresh)
    return _legacy_builtin_analyse_project(data, var_thresh, list_thresh)


def _builtin_clean_project(data: dict[str, Any], var_thresh: int, list_thresh: int) -> tuple[dict[str, Any], list[str]]:
    if _v5_semantic_diff is not None:
        return _v5_semantic_diff.clean_project(data, var_thresh, list_thresh)
    return _legacy_builtin_clean_project(data, var_thresh, list_thresh)


# ---------------------------------------------------------------------------
# Declarative Block-Chain Compiler (AI-friendly AST builder -> Scratch JSON)
# ---------------------------------------------------------------------------
class BlockBuilder:
    """Compiles compact JSON block specs into valid Scratch 3 block dictionaries.

    Spec format examples:
      Statement node:
        {"opcode": "event_whenflagclicked"}
        {"opcode": "looks_say", "inputs": {"MESSAGE": "Hello!"}}
        {"opcode": "data_setvariableto", "fields": {"VARIABLE": "score"}, "inputs": {"VALUE": 0}}
        {"opcode": "control_if", "inputs": {"CONDITION": {"opcode": "operator_gt", "inputs": {"OPERAND1": {"$var": "score"}, "OPERAND2": 5}}}, "substack": [...]}
        {"opcode": "control_if_else", "inputs": {...}, "substack": [...], "substack2": [...]}
        {"opcode": "procedures_call", "proccode": "jump %s", "args": [10], "warp": false}

      Input value shortcuts:
        int / float             -> [1, [4, str(v)]]
        str                     -> [1, [10, v]]
        {"$var": "score"}       -> variable reporter [3, [12, name, vid], [10, ""]]
        {"$list": "items"}      -> list reporter [3, [13, name, lid], [10, ""]]
        {"$arg": "pts"}         -> custom block string/number argument reporter
        {"$bool_arg": "flag"}   -> custom block boolean argument reporter
        {"$color": "#ff0000"}   -> [1, [9, "#ff0000"]]
        {"$angle": 90}          -> [1, [8, "90"]]
        {"$broadcast": "start"} -> [1, [11, "start", bid]]
        {"opcode": ...}         -> nested reporter/boolean block
    """

    def __init__(self, project_data: dict[str, Any], target: dict[str, Any]) -> None:
        self.project_data = project_data
        self.target = target
        self.blocks: dict[str, Any] = target.setdefault("blocks", {})

    def _lookup_var(self, name: str) -> tuple[str, str]:
        for scope in (self.target, ProjectStore.find_stage(self.project_data)):
            for vid, info in (scope.get("variables") or {}).items():
                if isinstance(info, list) and info and info[0] == name:
                    return vid, name
        # Auto-create local variable? Better: raise clear error unless stage/target has it
        raise ValueError(f"Variable '{name}' not found on '{self.target.get('name')}' or Stage. Create it first with state_manage.")

    def _lookup_list(self, name: str) -> tuple[str, str]:
        for scope in (self.target, ProjectStore.find_stage(self.project_data)):
            for lid, info in (scope.get("lists") or {}).items():
                if isinstance(info, list) and info and info[0] == name:
                    return lid, name
        raise ValueError(f"List '{name}' not found on '{self.target.get('name')}' or Stage. Create it first with state_manage.")

    def _ensure_broadcast(self, name: str) -> tuple[str, str]:
        stage = ProjectStore.find_stage(self.project_data)
        bcast = stage.setdefault("broadcasts", {})
        for bid, bname in bcast.items():
            if bname == name:
                return bid, name
        new_id = gen_id()
        bcast[new_id] = name
        return new_id, name

    def _find_custom_proto(self, proccode: str) -> Optional[dict[str, Any]]:
        for b in self.blocks.values():
            if isinstance(b, dict) and b.get("opcode") == "procedures_prototype":
                if (b.get("mutation") or {}).get("proccode") == proccode:
                    return b.get("mutation")
        return None

    def add_chain(self, specs: list[dict[str, Any]], *, x: int = 0, y: int = 0, top_level: bool = True, parent: Optional[str] = None) -> list[str]:
        if not specs:
            return []
        ids: list[str] = []
        prev_id: Optional[str] = None
        for idx, spec in enumerate(specs):
            bid = self._compile_block(
                spec,
                parent=(parent if idx == 0 else prev_id),
                top_level=(top_level and idx == 0),
                x=x if (top_level and idx == 0) else 0,
                y=y if (top_level and idx == 0) else 0,
            )
            if prev_id is not None:
                self.blocks[prev_id]["next"] = bid
            ids.append(bid)
            prev_id = bid
        return ids

    def _compile_block(self, spec: dict[str, Any], *, parent: Optional[str], top_level: bool, x: int = 0, y: int = 0) -> str:
        opcode = spec.get("opcode")
        if not opcode or not isinstance(opcode, str):
            raise ValueError(f"Block spec missing string 'opcode': {spec!r}")
        bid = spec.get("id") or gen_id()
        block: dict[str, Any] = {
            "opcode": opcode,
            "next": None,
            "parent": parent,
            "inputs": {},
            "fields": {},
            "shadow": bool(spec.get("shadow", False)),
            "topLevel": top_level,
        }
        if top_level:
            block["x"] = x
            block["y"] = y
        self.blocks[bid] = block

        # Raw fields with automatic variable/list ID binding
        for fname, fval in (spec.get("fields") or {}).items():
            if isinstance(fval, list):
                block["fields"][fname] = fval
            elif fname == "VARIABLE":
                vid, vname = self._lookup_var(str(fval))
                block["fields"][fname] = [vname, vid]
            elif fname == "LIST":
                lid, lname = self._lookup_list(str(fval))
                block["fields"][fname] = [lname, lid]
            elif fname == "BROADCAST_OPTION":
                bcid, bcname = self._ensure_broadcast(str(fval))
                block["fields"][fname] = [bcname, bcid]
            else:
                block["fields"][fname] = [str(fval), None]

        # Custom block call helper
        if opcode == "procedures_call":
            proccode = spec.get("proccode")
            if not proccode and "mutation" in spec:
                block["mutation"] = copy.deepcopy(spec["mutation"])
            else:
                if not proccode:
                    raise ValueError("procedures_call requires 'proccode' or 'mutation'.")
                proto_mut = self._find_custom_proto(proccode)
                if proto_mut:
                    arg_ids = json.loads(proto_mut["argumentids"]) if isinstance(proto_mut.get("argumentids"), str) else list(proto_mut.get("argumentids") or [])
                    warp = spec.get("warp", proto_mut.get("warp", "false"))
                else:
                    placeholders = re.findall(r"%[sbn]", proccode)
                    arg_ids = [f"arg{i}" for i in range(len(placeholders))]
                    warp = spec.get("warp", False)
                block["mutation"] = {
                    "tagName": "mutation",
                    "children": [],
                    "proccode": proccode,
                    "argumentids": json.dumps(arg_ids),
                    "warp": "true" if warp in (True, "true") else "false",
                }
                args = spec.get("args") or []
                for aid, val in zip(arg_ids, args):
                    block["inputs"][aid] = self._encode_input(bid, opcode, aid, val)
        elif "mutation" in spec:
            block["mutation"] = copy.deepcopy(spec["mutation"])

        # Inputs
        for iname, ival in (spec.get("inputs") or {}).items():
            block["inputs"][iname] = self._encode_input(bid, opcode, iname, ival)

        # Nested substacks
        for sub_key, input_name in (("substack", "SUBSTACK"), ("substack2", "SUBSTACK2")):
            sub_specs = spec.get(sub_key)
            if sub_specs:
                sub_ids = self.add_chain(sub_specs, top_level=False, parent=bid)
                if sub_ids:
                    block["inputs"][input_name] = [2, sub_ids[0]]

        return bid

    def _encode_input(self, parent_id: str, parent_opcode: str, input_name: str, val: Any) -> list[Any]:
        # Already a raw Scratch input tuple (e.g., [1, [10, "hi"]] or [2, id])
        if isinstance(val, list) and len(val) >= 2 and val[0] in (1, 2, 3):
            return val

        # Dropdown menu block shortcut (e.g. COSTUME="costume1" -> shadow menu block)
        menu_info = DROPDOWN_MENUS.get((parent_opcode, input_name))
        if menu_info and isinstance(val, str):
            menu_opcode, menu_field = menu_info
            menu_id = gen_id()
            self.blocks[menu_id] = {
                "opcode": menu_opcode,
                "next": None,
                "parent": parent_id,
                "inputs": {},
                "fields": {menu_field: [val, None]},
                "shadow": True,
                "topLevel": False,
            }
            return [1, menu_id]

        # Broadcast input shortcut
        if parent_opcode in ("event_broadcast", "event_broadcastandwait") and input_name == "BROADCAST_INPUT" and isinstance(val, str):
            bcid, bcname = self._ensure_broadcast(val)
            return [1, [11, bcname, bcid]]

        if isinstance(val, bool):
            # Boolean primitives aren't standalone in SB3; emit operator_equals fallback or empty slot
            return [2, self._compile_block(
                {"opcode": "operator_equals", "inputs": {"OPERAND1": "1" if val else "0", "OPERAND2": "1"}},
                parent=parent_id,
                top_level=False,
            )]

        if isinstance(val, (int, float)):
            return [1, [4, str(val)]]

        if isinstance(val, str):
            return [1, [10, val]]

        if isinstance(val, dict):
            def _slot_fallback() -> Any:
                """Wrap a real shadow menu block behind reporters plugged into dropdowns."""
                if menu_info:
                    menu_opcode, menu_field = menu_info
                    menu_id = gen_id()
                    self.blocks[menu_id] = {
                        "opcode": menu_opcode,
                        "next": None,
                        "parent": parent_id,
                        "inputs": {},
                        "fields": {menu_field: ["", None]},
                        "shadow": True,
                        "topLevel": False,
                    }
                    return menu_id
                return [10, ""]

            if "$var" in val:
                vid, vname = self._lookup_var(str(val["$var"]))
                return [3, [12, vname, vid], _slot_fallback()]
            if "$list" in val:
                lid, lname = self._lookup_list(str(val["$list"]))
                return [3, [13, lname, lid], _slot_fallback()]
            if "$arg" in val:
                child_id = self._compile_block(
                    {"opcode": "argument_reporter_string_number", "fields": {"VALUE": str(val["$arg"])}},
                    parent=parent_id, top_level=False,
                )
                return [3, child_id, _slot_fallback()]
            if "$bool_arg" in val:
                child_id = self._compile_block(
                    {"opcode": "argument_reporter_boolean", "fields": {"VALUE": str(val["$bool_arg"])}},
                    parent=parent_id, top_level=False,
                )
                return [2, child_id]
            if "$color" in val:
                return [1, [9, str(val["$color"])]]
            if "$angle" in val:
                return [1, [8, str(val["$angle"])]]
            if "$broadcast" in val:
                bcid, bcname = self._ensure_broadcast(str(val["$broadcast"]))
                return [1, [11, bcname, bcid]]
            if "opcode" in val:
                child_id = self._compile_block(val, parent=parent_id, top_level=False)
                is_bool_slot = input_name in BOOLEAN_INPUT_NAMES or parent_opcode in BOOLEAN_PARENT_OPCODES
                if is_bool_slot and not menu_info:
                    return [2, child_id]
                return [3, child_id, _slot_fallback()]
        raise ValueError(f"Unsupported input value for {parent_opcode}.{input_name}: {val!r}")


# ---------------------------------------------------------------------------
# Project Validator & Scratch/TurboWarp/PenguinMod Compatibility Linter
# ---------------------------------------------------------------------------


def _deep_project_graph_checks(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    stage = next((t for t in data.get("targets", []) if t.get("isStage")), {})
    global_vars = stage.get("variables") or {}
    global_lists = stage.get("lists") or {}
    for target in data.get("targets", []):
        name = str(target.get("name", "?"))
        blocks = target.get("blocks") or {}
        variables = set((target.get("variables") or {}).keys()) | set(global_vars.keys())
        lists = set((target.get("lists") or {}).keys()) | set(global_lists.keys())
        reverse_refs: dict[str, set[str]] = defaultdict(set)
        graph: dict[str, list[str]] = defaultdict(list)
        for bid, block in blocks.items():
            if not isinstance(block, dict):
                continue
            nxt = block.get("next")
            if isinstance(nxt, str) and nxt in blocks:
                reverse_refs[nxt].add(bid)
                graph[bid].append(nxt)
                child = blocks.get(nxt)
                if isinstance(child, dict) and child.get("parent") not in (None, bid):
                    warnings.append(f"{name}.{nxt}: next-child parent points to '{child.get('parent')}', expected '{bid}'.")
            parent = block.get("parent")
            if parent is not None and parent not in blocks:
                continue  # The base validator already reports dangling parents.
            if parent is not None and block.get("topLevel"):
                warnings.append(f"{name}.{bid}: block has a parent but is marked topLevel.")
            if parent is None and not block.get("topLevel"):
                warnings.append(f"{name}.{bid}: block has no parent and is not topLevel.")
            for input_name, inp in (block.get("inputs") or {}).items():
                if not isinstance(inp, list):
                    warnings.append(f"{name}.{bid}.inputs.{input_name}: input is not an array.")
                    continue
                if len(inp) < 2:
                    warnings.append(f"{name}.{bid}.inputs.{input_name}: input array is too short.")
                    continue
                for slot in inp[1:]:
                    if isinstance(slot, str) and slot in blocks:
                        reverse_refs[slot].add(bid)
                        graph[bid].append(slot)
                        child = blocks.get(slot)
                        if isinstance(child, dict) and child.get("parent") not in (None, bid):
                            warnings.append(f"{name}.{slot}: input-child parent points to '{child.get('parent')}', expected '{bid}'.")
            fields = block.get("fields") or {}
            for field_name, field_value in fields.items():
                raw, refid = _field_parts(field_value)
                if field_name == "VARIABLE" and refid and refid not in variables:
                    warnings.append(f"{name}.{bid}: variable '{raw}' references unknown ID '{refid}'.")
                elif field_name == "LIST" and refid and refid not in lists:
                    warnings.append(f"{name}.{bid}: list '{raw}' references unknown ID '{refid}'.")
            mutation = block.get("mutation")
            if isinstance(mutation, dict):
                for key in ("argumentids", "argumentnames", "argumentdefaults"):
                    val = mutation.get(key)
                    if isinstance(val, str):
                        try:
                            parsed = json.loads(val)
                            if not isinstance(parsed, list):
                                raise ValueError("expected array")
                        except Exception:
                            errors.append(f"{name}.{bid}: invalid custom-block mutation {key} JSON.")
        reachable: set[str] = set()
        stack = [bid for bid, b in blocks.items() if isinstance(b, dict) and b.get("topLevel")]
        while stack:
            bid = stack.pop()
            if bid in reachable or bid not in blocks:
                continue
            reachable.add(bid)
            stack.extend(graph.get(bid, ()))
        unreachable = [bid for bid, b in blocks.items() if isinstance(b, dict) and bid not in reachable]
        if unreachable:
            warnings.append(f"{name}: {len(unreachable)} block(s) are not reachable from a top-level script.")
        color: dict[str, int] = {}
        cycle_nodes: set[str] = set()
        for start in blocks:
            if color.get(start, 0) != 0:
                continue
            color[start] = 1
            stack_dfs: list[tuple[str, int]] = [(start, 0)]
            while stack_dfs:
                node, pos = stack_dfs[-1]
                children = graph.get(node, ())
                if pos >= len(children):
                    color[node] = 2
                    stack_dfs.pop()
                    continue
                child = children[pos]
                stack_dfs[-1] = (node, pos + 1)
                if child not in blocks:
                    continue
                state = color.get(child, 0)
                if state == 1:
                    cycle_nodes.add(child)
                elif state == 0:
                    color[child] = 1
                    stack_dfs.append((child, 0))
        for node in sorted(cycle_nodes):
            errors.append(f"{name}: block connection cycle includes '{node}'.")
        for child, parents in reverse_refs.items():
            cb = blocks.get(child)
            if isinstance(cb, dict) and cb.get("parent") is not None and cb.get("parent") not in parents:
                warnings.append(f"{name}.{child}: parent back-pointer is not represented by an input/next reference.")
    for monitor in data.get("monitors") or []:
        mid = monitor.get("id")
        if mid and not any(mid in (t.get("variables") or {}) or mid in (t.get("lists") or {}) for t in data.get("targets", [])):
            warnings.append(f"Monitor references unknown variable/list ID '{mid}'.")
    return errors, list(dict.fromkeys(warnings))


def validate_project(path: str, target_editor: str = "scratch") -> dict[str, Any]:
    """Validate ZIP structure, block pointers, assets, and editor compatibility."""
    errors: list[str] = []
    warnings: list[str] = []
    p = ensure_file_path(path)
    try:
        data, assets = ProjectStore.load(str(p))
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "stats": {}}

    json_bytes = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    targets = data.get("targets") or []
    if not targets:
        errors.append("Project has zero targets.")
    else:
        if not targets[0].get("isStage"):
            warnings.append("targets[0] is not the Stage; Scratch expects Stage first.")
        stages = [t for t in targets if t.get("isStage")]
        if len(stages) != 1:
            errors.append(f"Expected exactly 1 Stage target, found {len(stages)}.")

    seen_names: set[str] = set()
    total_blocks = 0
    cloud_vars = 0
    mod_opcodes: set[str] = set()
    missing_assets: list[str] = []

    for t in targets:
        tname = t.get("name", "?")
        if tname in seen_names:
            errors.append(f"Duplicate target name: '{tname}'.")
        seen_names.add(tname)

        # Assets check
        for entry in (t.get("costumes") or []) + (t.get("sounds") or []):
            md5ext = entry.get("md5ext") or f"{entry.get('assetId')}.{entry.get('dataFormat')}"
            if md5ext not in assets:
                missing_assets.append(f"{tname}:{md5ext}")

        # Cloud vars check
        for v in (t.get("variables") or {}).values():
            if isinstance(v, list) and len(v) >= 3 and v[2]:
                cloud_vars += 1
                if target_editor == "scratch" and len(str(v[1])) > SCRATCH_MAX_CLOUD_LEN:
                    warnings.append(f"Cloud variable '{v[0]}' exceeds Scratch's {SCRATCH_MAX_CLOUD_LEN}-char limit.")

        # Block graph check
        blocks = t.get("blocks") or {}
        for bid, b in blocks.items():
            if isinstance(b, list):
                continue
            if not isinstance(b, dict):
                errors.append(f"{tname}.{bid}: invalid block entry type {type(b).__name__}.")
                continue
            total_blocks += 1
            op = b.get("opcode", "")
            if op in ("control_all_at_once", "control_while", "control_for_each") or op.startswith("jw") or op.startswith("pm"):
                mod_opcodes.add(op)

            nxt = b.get("next")
            if nxt is not None and nxt not in blocks:
                errors.append(f"{tname}.{bid}: dangling 'next' pointer '{nxt}'.")
            par = b.get("parent")
            if par is not None and par not in blocks:
                errors.append(f"{tname}.{bid}: dangling 'parent' pointer '{par}'.")

            for iname, inp in (b.get("inputs") or {}).items():
                if not isinstance(inp, list):
                    continue
                for slot in inp[1:]:
                    if isinstance(slot, str) and slot not in blocks:
                        errors.append(f"{tname}.{bid}.inputs.{iname}: dangling block ref '{slot}'.")

            # Cycle check from top-level chains
            if b.get("topLevel"):
                seen_chain: set[str] = set()
                cur: Optional[str] = bid
                while cur:
                    if cur in seen_chain:
                        errors.append(f"{tname}: circular block chain involving '{cur}'.")
                        break
                    seen_chain.add(cur)
                    cb = blocks.get(cur)
                    cur = cb.get("next") if isinstance(cb, dict) else None

    if missing_assets:
        errors.append(f"Missing assets referenced in project.json: {missing_assets[:10]}")

    ext_urls = data.get("extensionURLs") or {}
    if ext_urls and target_editor == "scratch":
        warnings.append(f"Custom extensionURLs ({list(ext_urls.keys())}) are NOT supported on official Scratch.")
    if mod_opcodes and target_editor == "scratch":
        warnings.append(f"Mod-specific opcodes detected (may break on Scratch): {sorted(mod_opcodes)[:10]}")
    if target_editor == "scratch":
        if len(json_bytes) > SCRATCH_JSON_LIMIT_BYTES:
            warnings.append(f"project.json is {len(json_bytes):,} bytes (exceeds Scratch's 5 MB upload limit).")
        if cloud_vars > SCRATCH_MAX_CLOUD_VARS:
            warnings.append(f"Project has {cloud_vars} cloud variables (Scratch allows max {SCRATCH_MAX_CLOUD_VARS}).")
        for aname, abytes in assets.items():
            if len(abytes) > SCRATCH_ASSET_LIMIT_BYTES:
                warnings.append(f"Asset '{aname}' is {len(abytes):,} bytes (exceeds Scratch's 10 MB limit).")

    # V4 semantic graph checks; uncertain editor-specific cases remain warnings.
    deep_errors, deep_warnings = _deep_project_graph_checks(data)
    errors.extend(deep_errors)
    warnings.extend(deep_warnings)

    # Orphaned assets info
    used = ProjectStore.referenced_assets(data)
    orphaned = sorted(set(assets.keys()) - used)
    if orphaned:
        warnings.append(f"{len(orphaned)} orphaned (unreferenced) asset(s) inside ZIP.")

    return {
        "ok": len(errors) == 0,
        "target_editor": target_editor,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "targets": len(targets),
            "blocks": total_blocks,
            "assets": len(assets),
            "orphaned_assets": len(orphaned),
            "project_json_bytes": len(json_bytes),
            "extensions": data.get("extensions") or [],
            "custom_extension_urls": ext_urls,
            "cloud_variables": cloud_vars,
            "has_twconfig": _read_twconfig(data) is not None,
        },
    }


def _read_twconfig(project_data: dict[str, Any]) -> Optional[dict[str, Any]]:
    try:
        stage = ProjectStore.find_stage(project_data)
    except ValueError:
        return None
    for c in (stage.get("comments") or {}).values():
        if isinstance(c, dict) and TWCONFIG_MARKER in c.get("text", ""):
            raw = c["text"].split(TWCONFIG_MARKER, 1)[0].strip()
            # Replace TurboWarp's non-standard Infinity literal for JSON parsing
            safe = re.sub(r":\s*Infinity\b", ': "Infinity"', raw)
            try:
                return json.loads(safe)
            except json.JSONDecodeError:
                return {"raw": raw}
    return None


def _write_twconfig(project_data: dict[str, Any], cfg: dict[str, Any]) -> str:
    stage = ProjectStore.find_stage(project_data)
    comments = stage.setdefault("comments", {})
    raw_json = json.dumps(cfg, separators=(",", ":"))
    # Restore TurboWarp's native Infinity literal if caller set maxClones="Infinity"
    raw_json = raw_json.replace('"Infinity"', "Infinity")
    text = f"{raw_json} {TWCONFIG_MARKER}"
    for cid, c in comments.items():
        if isinstance(c, dict) and TWCONFIG_MARKER in c.get("text", ""):
            c["text"] = text
            return cid
    cid = gen_id()
    comments[cid] = {
        "blockId": None,
        "x": 50,
        "y": 50,
        "width": 360,
        "height": 170,
        "minimized": False,
        "text": text,
    }
    return cid


# ---------------------------------------------------------------------------
# Pure-Python Built-in Headless Scratch VM (instant zero-setup execution!)
# ---------------------------------------------------------------------------
def _to_num(val: Any) -> float:
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        return 0.0 if math.isnan(val) else float(val)
    s = str(val).strip()
    if s == "":
        return 0.0
    try:
        v = float(s)
        return 0.0 if math.isnan(v) else v
    except ValueError:
        return 0.0


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0 and not math.isnan(val)
    s = str(val).strip().lower()
    return s not in ("", "0", "false")


def _scratch_eq(a: Any, b: Any) -> bool:
    """Matches Scratch 3 equality: numeric compare if both parse cleanly as numbers,
    else case-insensitive string compare."""
    sa, sb = str(a).strip(), str(b).strip()
    try:
        if sa != "" and sb != "":
            return float(sa) == float(sb)
    except ValueError:
        pass
    return str(a).lower() == str(b).lower()


def _format_scratch_num(val: float) -> Any:
    if math.isfinite(val) and abs(val - round(val)) < 1e-12:
        return int(round(val))
    return val


@dataclass
class _SimTarget:
    name: str
    is_stage: bool
    is_original: bool
    template: dict[str, Any]
    variables: dict[str, list[Any]]     # var_id -> [name, value]
    lists: dict[str, list[Any]]         # list_id -> [name, [items]]
    x: float = 0.0
    y: float = 0.0
    direction: float = 90.0
    size: float = 100.0
    visible: bool = True
    costume_index: int = 0
    say_text: str = ""
    think_text: str = ""
    volume: float = 100.0
    layer_order: int = 0
    rotation_style: str = "all around"
    effects: dict[str, float] = dc_field(default_factory=dict)
    pen_down: bool = False
    pen_color: str = "#0000ff"
    pen_size: float = 1.0
    alive: bool = True


@dataclass
class _SimThread:
    id: str
    target: _SimTarget
    frames: list[tuple[Optional[str], Optional[dict[str, Any]]]]  # stack of (next_block_id, frame_ctx)
    wait_until: float = 0.0
    status: str = "running"             # running | waiting | done
    local_args: dict[str, Any] = dc_field(default_factory=dict)
    waiting_on: set[str] = dc_field(default_factory=set)
    hat_id: Optional[str] = None


class BuiltinScratchVM:
    """Fast, deterministic pure-Python subset of scratch-vm for zero-setup
    AI testing when the Node.js TurboWarp/PenguinMod sidecar isn't installed."""

    def __init__(self) -> None:
        self.project_path: Optional[str] = None
        self.project_data: Optional[dict[str, Any]] = None
        self.targets: list[_SimTarget] = []
        self.stage: Optional[_SimTarget] = None
        self.threads: list[_SimThread] = []
        self.keys_down: set[str] = set()
        self.mouse_x: float = 0.0
        self.mouse_y: float = 0.0
        self.mouse_down: bool = False
        self.answer: str = ""
        self.pending_question: Optional[str] = None
        self.virtual_time: float = 0.0
        self.timer_start: float = 0.0
        self.frame_count: int = 0
        self.fps: float = 30.0
        self.logs: list[str] = []
        self.broadcast_history: list[str] = []
        self.pen_strokes: list[dict[str, Any]] = []
        self.monitor_visibility: dict[str, bool] = {}
        self.breakpoints: set[str] = set()
        self.breakpoint_hits: list[dict[str, Any]] = []
        self._breakpoint_skip_once: set[tuple[str, str]] = set()
        self.block_exec_counts: dict[tuple[str, str], int] = defaultdict(int)
        self.opcode_exec_counts: dict[str, int] = defaultdict(int)
        self.profile_total_ops: int = 0
        self._max_clones: int = 300

    def load(self, path: str) -> dict[str, Any]:
        data, _ = ProjectStore.load(path)
        self.project_path = str(ensure_file_path(path))
        self.project_data = data
        self.reset()
        return self.inspect("summary")

    def reset(self) -> None:
        if self.project_data is None:
            raise ValueError("No project loaded.")
        self.targets = []
        self.threads = []
        self.logs = []
        self.broadcast_history = []
        self.pen_strokes = []
        self.breakpoint_hits = []
        self._breakpoint_skip_once = set()
        self.block_exec_counts.clear()
        self.opcode_exec_counts.clear()
        self.profile_total_ops = 0
        self.pending_question = None
        self.virtual_time = 0.0
        self.timer_start = 0.0
        self.frame_count = 0
        self.stage = None
        self.monitor_visibility = {
            str(m.get("id")): bool(m.get("visible", True))
            for m in (self.project_data.get("monitors") or []) if m.get("id")
        }

        for idx, t in enumerate(self.project_data.get("targets", [])):
            sim = _SimTarget(
                name=t.get("name", "?"),
                is_stage=bool(t.get("isStage")),
                is_original=True,
                template=t,
                variables={vid: [v[0], copy.deepcopy(v[1])] for vid, v in (t.get("variables") or {}).items() if isinstance(v, list) and len(v) >= 2},
                lists={lid: [l[0], copy.deepcopy(l[1])] for lid, l in (t.get("lists") or {}).items() if isinstance(l, list) and len(l) >= 2},
                x=float(t.get("x", 0) or 0),
                y=float(t.get("y", 0) or 0),
                direction=float(t.get("direction", 90) or 90),
                size=float(t.get("size", 100) or 100),
                visible=bool(t.get("visible", True)),
                costume_index=int(t.get("currentCostume", 0) or 0),
                volume=float(t.get("volume", 100) if t.get("volume") is not None else 100),
                layer_order=int(t.get("layerOrder", idx) or idx),
                rotation_style=str(t.get("rotationStyle", "all around")),
            )
            self.targets.append(sim)
            if sim.is_stage:
                self.stage = sim

    def green_flag(self) -> int:
        self.stop_all()
        self.timer_start = self.virtual_time
        for t in self.targets:
            t.say_text = ""
            t.think_text = ""
            t.effects.clear()
        return self._start_hats("event_whenflagclicked")

    def stop_all(self) -> None:
        self.threads.clear()
        self.pending_question = None
        # Remove clones on stop
        self.targets = [t for t in self.targets if t.is_original]

    def broadcast(self, message: str) -> list[str]:
        self.broadcast_history.append(message)
        return self._start_hats_ids(
            "event_whenbroadcastreceived",
            field_filter=("BROADCAST_OPTION", message),
            restart_running=True,
        )

    def _move_target(self, target: _SimTarget, new_x: float, new_y: float) -> None:
        """Move target and emit a pen stroke segment when pen is down."""
        old_x, old_y = target.x, target.y
        target.x, target.y = new_x, new_y
        if target.pen_down and not target.is_stage and (old_x != new_x or old_y != new_y):
            self.pen_strokes.append({
                "type": "line",
                "x1": round(old_x, 2), "y1": round(old_y, 2),
                "x2": round(new_x, 2), "y2": round(new_y, 2),
                "color": target.pen_color,
                "size": max(0.5, target.pen_size),
            })

    def key_down(self, key: str) -> list[str]:
        norm = key.lower()
        was_down = norm in self.keys_down
        self.keys_down.add(norm)
        if was_down:
            return []
        started = self._start_hats_ids("event_whenkeypressed", field_filter=("KEY_OPTION", norm))
        started.extend(self._start_hats_ids("event_whenkeypressed", field_filter=("KEY_OPTION", "any")))
        return started

    def click_target(self, target_name: str) -> list[str]:
        t = next((x for x in self.targets if x.is_original and x.name == target_name), None)
        if not t:
            return []
        op = "event_whenstageclicked" if t.is_stage else "event_whenthisspriteclicked"
        return self._start_hats_ids(op, only_target=t)

    def _start_hats(self, opcode: str, field_filter: Optional[tuple[str, str]] = None, only_target: Optional[_SimTarget] = None) -> int:
        return len(self._start_hats_ids(opcode, field_filter=field_filter, only_target=only_target))

    def _start_hats_ids(
        self,
        opcode: str,
        field_filter: Optional[tuple[str, str]] = None,
        only_target: Optional[_SimTarget] = None,
        restart_running: bool = False,
    ) -> list[str]:
        started: list[str] = []
        targets = [only_target] if only_target else list(self.targets)
        for t in targets:
            if not t.alive:
                continue
            blocks = t.template.get("blocks") or {}
            for bid, b in blocks.items():
                if not isinstance(b, dict) or b.get("opcode") != opcode:
                    continue
                if field_filter:
                    fname, fval = field_filter
                    fv = (b.get("fields") or {}).get(fname, [""])
                    actual = fv[0] if isinstance(fv, list) and fv else fv
                    if str(actual).lower() != str(fval).lower():
                        continue
                if restart_running:
                    for existing in self.threads:
                        if existing.target is t and existing.hat_id == bid and existing.status != "done":
                            existing.status = "done"
                nxt = b.get("next")
                if nxt:
                    th = _SimThread(id=gen_id(10), target=t, frames=[(nxt, None)], hat_id=bid)
                    self.threads.append(th)
                    started.append(th.id)
        return started

    def _switch_backdrop(self, want: Any) -> list[str]:
        if not self.stage:
            return []
        cos = self.stage.template.get("costumes") or []
        if not cos:
            return []
        if want == "__next__":
            self.stage.costume_index = (self.stage.costume_index + 1) % len(cos)
        else:
            for idx, c in enumerate(cos):
                if c.get("name") == str(want):
                    self.stage.costume_index = idx
                    break
            else:
                if str(want).lstrip("-").isdigit():
                    self.stage.costume_index = (int(want) - 1) % len(cos)
        bname = cos[self.stage.costume_index].get("name", "")
        return self._start_hats_ids(
            "event_whenbackdropswitchesto",
            field_filter=("BACKDROP", bname),
            restart_running=True,
        )

    def _target_half_size(self, target: _SimTarget) -> tuple[float, float]:
        """Estimate sprite half-width/half-height in Scratch stage units."""
        scale = max(0.05, abs(target.size) / 100.0)
        cos = target.template.get("costumes") or []
        if cos:
            c = cos[target.costume_index % len(cos)]
            res = max(1.0, float(c.get("bitmapResolution", 1) or 1))
            rcx = abs(float(c.get("rotationCenterX", 0) or 0)) / res
            rcy = abs(float(c.get("rotationCenterY", 0) or 0)) / res
            if rcx > 0 and rcy > 0:
                return min(240.0, rcx * scale), min(180.0, rcy * scale)
        return 24.0 * scale, 24.0 * scale

    def _is_touching(self, target: _SimTarget, obj_name: str) -> bool:
        """Approximate Scratch edge, mouse-pointer, and sprite-sprite touching checks."""
        if target.is_stage:
            return False
        hw, hh = self._target_half_size(target)
        if obj_name == "_edge_":
            return (
                target.x + hw >= 240.0
                or target.x - hw <= -240.0
                or target.y + hh >= 180.0
                or target.y - hh <= -180.0
            )
        if obj_name == "_mouse_":
            return abs(self.mouse_x - target.x) <= hw and abs(self.mouse_y - target.y) <= hh
        if not target.visible:
            return False
        for other in self.targets:
            if other is target or not other.alive or other.is_stage or not other.visible:
                continue
            if other.name != obj_name:
                continue
            ohw, ohh = self._target_half_size(other)
            if abs(target.x - other.x) <= (hw + ohw) and abs(target.y - other.y) <= (hh + ohh):
                return True
        return False

    def step(self, frames: int = 1, max_ops_per_thread: int = 50000) -> dict[str, Any]:
        """Advance all active VM threads by the requested number of virtual frames."""
        for _ in range(max(1, int(frames))):
            self.virtual_time += 1.0 / self.fps
            self.frame_count += 1
            live_ids = {t.id for t in self.threads if t.status != "done" and t.target.alive}
            for th in list(self.threads):
                if not th.target.alive:
                    th.status = "done"
                    continue
                if th.status == "waiting":
                    if th.waiting_on:
                        if not (th.waiting_on & live_ids):
                            th.waiting_on.clear()
                            th.status = "running"
                    elif self.virtual_time >= th.wait_until:
                        th.status = "running"
                if th.status == "running":
                    self._exec_thread(th, max_ops=max_ops_per_thread)
            self.threads = [t for t in self.threads if t.status != "done" and t.target.alive]
        return self.inspect("summary")

    def run_until(self, predicate: Callable[[dict[str, Any]], bool], max_frames: int = 300) -> dict[str, Any]:
        """Step one frame at a time until `predicate(snapshot)` returns True."""
        limit = max(1, int(max_frames))
        for i in range(1, limit + 1):
            self.step(1)
            snap = self.inspect("all")
            if predicate(snap):
                return {"hit": True, "frames": i, "state": snap}
        return {"hit": False, "frames": limit, "state": self.inspect("all")}

    def _exec_thread(self, th: _SimThread, max_ops: int = 50000) -> int:
        """Execute a single thread's instruction stack for up to one frame slice."""
        blocks = th.target.template.get("blocks") or {}
        ops = 0
        while th.frames and th.status == "running" and ops < max_ops:
            bid, ctx = th.frames.pop()
            if bid is None:
                if ctx is None:
                    continue
                ctype = ctx.get("type")
                if ctype == "proc":
                    th.local_args = ctx["saved_args"]
                    continue
                if ctype == "repeat":
                    if ctx["remaining"] > 0:
                        ctx["remaining"] -= 1
                        th.frames.append((None, ctx))
                        th.frames.append((ctx["body"], None))
                        break
                    continue
                if ctype == "forever":
                    th.frames.append((None, ctx))
                    th.frames.append((ctx["body"], None))
                    break
                if ctype == "repeat_until":
                    if not _to_bool(self._eval_input(th, ctx["cond"])):
                        th.frames.append((None, ctx))
                        th.frames.append((ctx["body"], None))
                        break
                    continue
                if ctype == "while":
                    if _to_bool(self._eval_input(th, ctx["cond"])):
                        th.frames.append((None, ctx))
                        th.frames.append((ctx["body"], None))
                        break
                    continue
                if ctype == "for_each":
                    if ctx["idx"] < ctx["end"]:
                        ctx["idx"] += 1
                        if ctx["var"] is not None:
                            ctx["var"][1] = ctx["idx"]
                        th.frames.append((None, ctx))
                        th.frames.append((ctx["body"], None))
                        break
                    continue
                continue

            block = blocks.get(bid)
            if not isinstance(block, dict):
                continue
            skip_key = (th.id, str(bid))
            if bid in self.breakpoints and skip_key not in self._breakpoint_skip_once:
                th.frames.append((bid, None))
                th.status = "paused"
                self.breakpoint_hits.append({
                    "thread_id": th.id, "target": th.target.name,
                    "block_id": str(bid), "opcode": str(block.get("opcode", "")),
                    "frame": self.frame_count,
                })
                if len(self.breakpoint_hits) > 50:
                    del self.breakpoint_hits[:-50]
                break
            self._breakpoint_skip_once.discard(skip_key)
            ops += 1
            op = block.get("opcode", "")
            self.block_exec_counts[(th.target.name, str(bid))] += 1
            self.opcode_exec_counts[str(op)] += 1
            self.profile_total_ops += 1
            inputs = block.get("inputs") or {}
            fields = block.get("fields") or {}
            nxt = block.get("next")

            # Control flow & clones
            if op == "control_wait":
                dur = max(0.0, _to_num(self._eval_input(th, inputs.get("DURATION"))))
                th.wait_until = self.virtual_time + dur
                th.status = "waiting"
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "control_repeat":
                count = int(round(_to_num(self._eval_input(th, inputs.get("TIMES")))))
                body = self._substack_id(inputs, "SUBSTACK")
                if nxt:
                    th.frames.append((nxt, None))
                if count > 0 and body:
                    th.frames.append((None, {"type": "repeat", "remaining": count - 1, "body": body}))
                    th.frames.append((body, None))
                continue
            elif op == "control_forever":
                body = self._substack_id(inputs, "SUBSTACK")
                if body:
                    th.frames.append((None, {"type": "forever", "body": body}))
                    th.frames.append((body, None))
                    continue
                break
            elif op in ("control_if", "control_if_else"):
                cond = _to_bool(self._eval_input(th, inputs.get("CONDITION")))
                if nxt:
                    th.frames.append((nxt, None))
                if cond:
                    body = self._substack_id(inputs, "SUBSTACK")
                    if body:
                        th.frames.append((body, None))
                elif op == "control_if_else":
                    body2 = self._substack_id(inputs, "SUBSTACK2")
                    if body2:
                        th.frames.append((body2, None))
                continue
            elif op == "control_wait_until":
                if not _to_bool(self._eval_input(th, inputs.get("CONDITION"))):
                    th.frames.append((bid, None))
                    break
            elif op == "control_repeat_until":
                cond_inp = inputs.get("CONDITION")
                body = self._substack_id(inputs, "SUBSTACK")
                if not _to_bool(self._eval_input(th, cond_inp)):
                    if nxt:
                        th.frames.append((nxt, None))
                    if body:
                        th.frames.append((None, {"type": "repeat_until", "cond": cond_inp, "body": body}))
                        th.frames.append((body, None))
                        continue
                    th.frames.append((bid, None))
                    break
            elif op == "control_while":
                cond_inp = inputs.get("CONDITION")
                body = self._substack_id(inputs, "SUBSTACK")
                if _to_bool(self._eval_input(th, cond_inp)):
                    if nxt:
                        th.frames.append((nxt, None))
                    if body:
                        th.frames.append((None, {"type": "while", "cond": cond_inp, "body": body}))
                        th.frames.append((body, None))
                        continue
                    th.frames.append((bid, None))
                    break
            elif op == "control_for_each":
                vobj = self._resolve_var(th.target, fields.get("VARIABLE"))
                total = int(_to_num(self._eval_input(th, inputs.get("VALUE"))))
                body = self._substack_id(inputs, "SUBSTACK")
                if nxt:
                    th.frames.append((nxt, None))
                if total >= 1 and body:
                    if vobj is not None:
                        vobj[1] = 1
                    th.frames.append((None, {"type": "for_each", "var": vobj, "idx": 1, "end": total, "body": body}))
                    th.frames.append((body, None))
                continue
            elif op == "control_all_at_once":
                if nxt:
                    th.frames.append((nxt, None))
                body = self._substack_id(inputs, "SUBSTACK")
                if body:
                    th.frames.append((body, None))
                continue
            elif op == "control_stop":
                stop_opt = self._field_str(fields, "STOP_OPTION").lower()
                if stop_opt == "all":
                    self.stop_all()
                    return ops
                if stop_opt == "other scripts in sprite":
                    for other_th in self.threads:
                        if other_th is not th and other_th.target is th.target:
                            other_th.status = "done"
                else:
                    th.status = "done"
                    return ops
            elif op == "control_create_clone_of":
                if sum(1 for x in self.targets if not x.is_original and x.alive) < self._max_clones:
                    who = str(self._eval_input(th, inputs.get("CLONE_OPTION")))
                    src = th.target if who in ("_myself_", "", th.target.name) else next(
                        (x for x in self.targets if x.is_original and not x.is_stage and x.name == who),
                        None,
                    )
                    if src and not src.is_stage:
                        cl = _SimTarget(
                            name=src.name,
                            is_stage=False,
                            is_original=False,
                            template=src.template,
                            variables=copy.deepcopy(src.variables),
                            lists=copy.deepcopy(src.lists),
                            x=src.x, y=src.y,
                            direction=src.direction,
                            size=src.size,
                            visible=src.visible,
                            costume_index=src.costume_index,
                            volume=src.volume,
                            layer_order=src.layer_order,
                            rotation_style=src.rotation_style,
                            effects=dict(src.effects),
                            pen_down=False,
                            pen_color=src.pen_color,
                            pen_size=src.pen_size,
                        )
                        self.targets.append(cl)
                        self._start_hats("control_start_as_clone", only_target=cl)
            elif op == "control_delete_this_clone":
                if not th.target.is_original:
                    th.target.alive = False
                    th.status = "done"
                    return ops
            elif op == "event_broadcast":
                msg = str(self._eval_input(th, inputs.get("BROADCAST_INPUT")))
                self.broadcast(msg)
            elif op == "event_broadcastandwait":
                msg = str(self._eval_input(th, inputs.get("BROADCAST_INPUT")))
                spawned = self.broadcast(msg)
                if spawned:
                    th.waiting_on = set(spawned)
                    th.status = "waiting"
                    if nxt:
                        th.frames.append((nxt, None))
                    break
            # Variables & Lists
            elif op == "data_setvariableto":
                vobj = self._resolve_var(th.target, fields.get("VARIABLE"))
                if vobj is not None:
                    vobj[1] = self._eval_input(th, inputs.get("VALUE"))
            elif op == "data_changevariableby":
                vobj = self._resolve_var(th.target, fields.get("VARIABLE"))
                if vobj is not None:
                    vobj[1] = _format_scratch_num(_to_num(vobj[1]) + _to_num(self._eval_input(th, inputs.get("VALUE"))))
            elif op == "data_addtolist":
                lobj = self._resolve_list(th.target, fields.get("LIST"))
                if lobj is not None:
                    lobj[1].append(self._eval_input(th, inputs.get("ITEM")))
            elif op == "data_deleteoflist":
                lobj = self._resolve_list(th.target, fields.get("LIST"))
                if lobj is not None:
                    raw_idx = str(self._eval_input(th, inputs.get("INDEX"))).lower()
                    if raw_idx == "all":
                        lobj[1].clear()
                    else:
                        idx = len(lobj[1]) - 1 if raw_idx == "last" else (0 if raw_idx == "random" else int(_to_num(raw_idx)) - 1)
                        if 0 <= idx < len(lobj[1]):
                            lobj[1].pop(idx)
            elif op == "data_deletealloflist":
                lobj = self._resolve_list(th.target, fields.get("LIST"))
                if lobj is not None:
                    lobj[1].clear()
            elif op == "data_inserttolist":
                lobj = self._resolve_list(th.target, fields.get("LIST"))
                if lobj is not None:
                    idx = max(0, min(len(lobj[1]), int(_to_num(self._eval_input(th, inputs.get("INDEX")))) - 1))
                    lobj[1].insert(idx, self._eval_input(th, inputs.get("ITEM")))
            elif op == "data_replaceitemoflist":
                lobj = self._resolve_list(th.target, fields.get("LIST"))
                if lobj is not None:
                    idx = int(_to_num(self._eval_input(th, inputs.get("INDEX")))) - 1
                    if 0 <= idx < len(lobj[1]):
                        lobj[1][idx] = self._eval_input(th, inputs.get("ITEM"))
            # Motion
            elif op == "motion_movesteps":
                steps = _to_num(self._eval_input(th, inputs.get("STEPS")))
                rad = math.radians(90.0 - th.target.direction)
                self._move_target(th.target, th.target.x + steps * math.cos(rad), th.target.y + steps * math.sin(rad))
            elif op == "motion_gotoxy":
                self._move_target(th.target, _to_num(self._eval_input(th, inputs.get("X"))), _to_num(self._eval_input(th, inputs.get("Y"))))
            elif op == "motion_setx":
                self._move_target(th.target, _to_num(self._eval_input(th, inputs.get("X"))), th.target.y)
            elif op == "motion_sety":
                self._move_target(th.target, th.target.x, _to_num(self._eval_input(th, inputs.get("Y"))))
            elif op == "motion_changexby":
                self._move_target(th.target, th.target.x + _to_num(self._eval_input(th, inputs.get("DX"))), th.target.y)
            elif op == "motion_changeyby":
                self._move_target(th.target, th.target.x, th.target.y + _to_num(self._eval_input(th, inputs.get("DY"))))
            elif op == "motion_turnright":
                th.target.direction += _to_num(self._eval_input(th, inputs.get("DEGREES")))
            elif op == "motion_turnleft":
                th.target.direction -= _to_num(self._eval_input(th, inputs.get("DEGREES")))
            elif op == "motion_pointindirection":
                th.target.direction = _to_num(self._eval_input(th, inputs.get("DIRECTION")))
            elif op == "motion_setrotationstyle":
                th.target.rotation_style = self._field_str(fields, "STYLE") or "all around"
            elif op == "motion_goto":
                dest = str(self._eval_input(th, inputs.get("TO")))
                if dest == "_mouse_":
                    self._move_target(th.target, self.mouse_x, self.mouse_y)
                elif dest == "_random_":
                    self._move_target(th.target, random.uniform(-240, 240), random.uniform(-180, 180))
                else:
                    other = next((x for x in self.targets if x.is_original and x.name == dest), None)
                    if other:
                        self._move_target(th.target, other.x, other.y)
            elif op == "motion_glideto":
                dest = str(self._eval_input(th, inputs.get("TO")))
                if dest == "_mouse_":
                    self._move_target(th.target, self.mouse_x, self.mouse_y)
                elif dest == "_random_":
                    self._move_target(th.target, random.uniform(-240, 240), random.uniform(-180, 180))
                else:
                    other = next((x for x in self.targets if x.is_original and x.name == dest), None)
                    if other:
                        self._move_target(th.target, other.x, other.y)
                dur = max(0.0, _to_num(self._eval_input(th, inputs.get("SECS"))))
                th.wait_until = self.virtual_time + dur
                th.status = "waiting"
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "motion_glidesecstoxy":
                self._move_target(th.target, _to_num(self._eval_input(th, inputs.get("X"))), _to_num(self._eval_input(th, inputs.get("Y"))))
                dur = max(0.0, _to_num(self._eval_input(th, inputs.get("SECS"))))
                th.wait_until = self.virtual_time + dur
                th.status = "waiting"
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "motion_pointtowards":
                dest = str(self._eval_input(th, inputs.get("TOWARDS")))
                tx, ty = (self.mouse_x, self.mouse_y) if dest == "_mouse_" else (None, None)
                if tx is None:
                    other = next((x for x in self.targets if x.is_original and x.name == dest), None)
                    if other:
                        tx, ty = other.x, other.y
                if tx is not None and ty is not None:
                    dx, dy = tx - th.target.x, ty - th.target.y
                    if dx or dy:
                        th.target.direction = 90.0 - math.degrees(math.atan2(dy, dx))
            elif op == "motion_ifonedgebounce":
                hw, hh = self._target_half_size(th.target)
                rad = math.radians(90.0 - th.target.direction)
                vx, vy = math.cos(rad), math.sin(rad)
                if th.target.x + hw > 240:
                    th.target.x = 240 - hw
                    vx = -abs(vx)
                elif th.target.x - hw < -240:
                    th.target.x = -240 + hw
                    vx = abs(vx)
                if th.target.y + hh > 180:
                    th.target.y = 180 - hh
                    vy = -abs(vy)
                elif th.target.y - hh < -180:
                    th.target.y = -180 + hh
                    vy = abs(vy)
                th.target.direction = 90.0 - math.degrees(math.atan2(vy, vx))
            # Looks / Sound / Debug / Sensing
            elif op == "looks_say":
                msg = str(self._eval_input(th, inputs.get("MESSAGE")))
                th.target.say_text = msg
                if msg:
                    self.logs.append(f"[{th.target.name}] say: {msg}")
            elif op == "looks_sayforsecs":
                msg = str(self._eval_input(th, inputs.get("MESSAGE")))
                dur = max(0.0, _to_num(self._eval_input(th, inputs.get("SECS"))))
                th.target.say_text = msg
                self.logs.append(f"[{th.target.name}] say ({dur}s): {msg}")
                th.wait_until = self.virtual_time + dur
                th.status = "waiting"
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "looks_think":
                th.target.think_text = str(self._eval_input(th, inputs.get("MESSAGE")))
                th.target.say_text = ""
            elif op == "looks_thinkforsecs":
                msg = str(self._eval_input(th, inputs.get("MESSAGE")))
                dur = max(0.0, _to_num(self._eval_input(th, inputs.get("SECS"))))
                th.target.think_text = msg
                th.target.say_text = ""
                th.wait_until = self.virtual_time + dur
                th.status = "waiting"
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "looks_seteffectto":
                eff = self._field_str(fields, "EFFECT").lower()
                if eff:
                    th.target.effects[eff] = _to_num(self._eval_input(th, inputs.get("VALUE")))
            elif op == "looks_changeeffectby":
                eff = self._field_str(fields, "EFFECT").lower()
                if eff:
                    th.target.effects[eff] = th.target.effects.get(eff, 0.0) + _to_num(self._eval_input(th, inputs.get("CHANGE")))
            elif op == "looks_cleargraphiceffects":
                th.target.effects.clear()
            elif op == "looks_gotofrontback":
                if not th.target.is_stage:
                    if self._field_str(fields, "FRONT_BACK") == "front":
                        th.target.layer_order = max((x.layer_order for x in self.targets), default=1) + 1
                    else:
                        th.target.layer_order = min((x.layer_order for x in self.targets if not x.is_stage), default=1) - 1
            elif op == "looks_goforwardbackwardlayers":
                if not th.target.is_stage:
                    delta = int(round(_to_num(self._eval_input(th, inputs.get("NUM")))))
                    if self._field_str(fields, "FORWARD_BACKWARD") == "backward":
                        delta = -delta
                    th.target.layer_order += delta
            elif op == "sound_setvolumeto":
                th.target.volume = max(0.0, min(100.0, _to_num(self._eval_input(th, inputs.get("VOLUME")))))
            elif op == "sound_changevolumeby":
                th.target.volume = max(0.0, min(100.0, th.target.volume + _to_num(self._eval_input(th, inputs.get("VOLUME")))))
            elif op == "pen_clear":
                self.pen_strokes.clear()
            elif op == "pen_penDown":
                th.target.pen_down = True
                if not th.target.is_stage:
                    self.pen_strokes.append({
                        "type": "dot",
                        "x": round(th.target.x, 2), "y": round(th.target.y, 2),
                        "color": th.target.pen_color, "size": max(0.5, th.target.pen_size),
                    })
            elif op == "pen_penUp":
                th.target.pen_down = False
            elif op == "pen_setPenColorToColor":
                th.target.pen_color = str(self._eval_input(th, inputs.get("COLOR")) or "#0000ff")
            elif op == "pen_setPenSizeTo":
                th.target.pen_size = max(1.0, _to_num(self._eval_input(th, inputs.get("SIZE"))))
            elif op == "pen_changePenSizeBy":
                th.target.pen_size = max(1.0, th.target.pen_size + _to_num(self._eval_input(th, inputs.get("SIZE"))))
            elif op == "pen_stamp":
                if not th.target.is_stage:
                    self.pen_strokes.append({
                        "type": "stamp", "target": th.target.name,
                        "x": round(th.target.x, 2), "y": round(th.target.y, 2),
                        "direction": th.target.direction, "size": th.target.size,
                        "costumeIndex": th.target.costume_index,
                    })
            elif op in ("data_showvariable", "data_hidevariable"):
                vf = fields.get("VARIABLE")
                vid = vf[1] if isinstance(vf, list) and len(vf) > 1 else None
                if vid:
                    self.monitor_visibility[vid] = (op == "data_showvariable")
            elif op in ("data_showlist", "data_hidelist"):
                lf = fields.get("LIST")
                lid = lf[1] if isinstance(lf, list) and len(lf) > 1 else None
                if lid:
                    self.monitor_visibility[lid] = (op == "data_showlist")
            elif op == "looks_show":
                th.target.visible = True
            elif op == "looks_hide":
                th.target.visible = False
            elif op == "looks_setsizeto":
                th.target.size = _to_num(self._eval_input(th, inputs.get("SIZE")))
            elif op == "looks_changesizeby":
                th.target.size += _to_num(self._eval_input(th, inputs.get("CHANGE")))
            elif op == "looks_nextcostume":
                cos = th.target.template.get("costumes") or []
                if cos:
                    th.target.costume_index = (th.target.costume_index + 1) % len(cos)
            elif op == "looks_switchcostumeto":
                want = self._eval_input(th, inputs.get("COSTUME"))
                cos = th.target.template.get("costumes") or []
                for idx, c in enumerate(cos):
                    if c.get("name") == str(want):
                        th.target.costume_index = idx
                        break
                else:
                    if str(want).isdigit() and cos:
                        th.target.costume_index = (int(want) - 1) % len(cos)
            elif op == "looks_switchbackdropto":
                want = self._eval_input(th, inputs.get("BACKDROP"))
                self._switch_backdrop(want)
            elif op == "looks_switchbackdroptoandwait":
                want = self._eval_input(th, inputs.get("BACKDROP"))
                spawned = self._switch_backdrop(want)
                if spawned:
                    th.waiting_on = set(spawned)
                    th.status = "waiting"
                    if nxt:
                        th.frames.append((nxt, None))
                    break
            elif op == "looks_nextbackdrop":
                self._switch_backdrop("__next__")
            elif op == "sensing_resettimer":
                self.timer_start = self.virtual_time
            elif op == "sensing_askandwait":
                self.pending_question = str(self._eval_input(th, inputs.get("QUESTION")))
                th.status = "waiting"
                th.wait_until = float("inf")
                if nxt:
                    th.frames.append((nxt, None))
                break
            elif op == "debugger_log":
                self.logs.append(f"[debug] {self._eval_input(th, inputs.get('arg0'))}")
            elif op == "debugger_warn":
                self.logs.append(f"[warn] {self._eval_input(th, inputs.get('arg0'))}")
            elif op == "debugger_error":
                self.logs.append(f"[error] {self._eval_input(th, inputs.get('arg0'))}")
            # Custom procedure call
            elif op == "procedures_call":
                mut = block.get("mutation") or {}
                proccode = mut.get("proccode", "")
                def_entry = self._find_proc_def(blocks, proccode)
                if def_entry:
                    body_start, arg_names, arg_ids = def_entry
                    if body_start:
                        saved = dict(th.local_args)
                        new_args: dict[str, Any] = {}
                        for aname, aid in zip(arg_names, arg_ids):
                            new_args[aname] = self._eval_input(th, inputs.get(aid))
                        if nxt:
                            th.frames.append((nxt, None))
                        th.frames.append((None, {"type": "proc", "saved_args": saved}))
                        th.local_args = new_args
                        th.frames.append((body_start, None))
                        continue

            if nxt:
                th.frames.append((nxt, None))

        if not th.frames and th.status == "running":
            th.status = "done"
        return ops

    def _find_proc_def(self, blocks: dict[str, Any], proccode: str) -> Optional[tuple[Optional[str], list[str], list[str]]]:
        for b in blocks.values():
            if not isinstance(b, dict) or b.get("opcode") != "procedures_definition":
                continue
            pe = (b.get("inputs") or {}).get("custom_block") or []
            pid = pe[1] if len(pe) > 1 else None
            proto = blocks.get(pid) if isinstance(pid, str) else None
            if not isinstance(proto, dict):
                continue
            mut = proto.get("mutation") or {}
            if mut.get("proccode") == proccode:
                anames = json.loads(mut.get("argumentnames", "[]")) if isinstance(mut.get("argumentnames"), str) else (mut.get("argumentnames") or [])
                aids = json.loads(mut.get("argumentids", "[]")) if isinstance(mut.get("argumentids"), str) else (mut.get("argumentids") or [])
                return b.get("next"), anames, aids
        return None

    def _substack_id(self, inputs: dict[str, Any], name: str) -> Optional[str]:
        entry = inputs.get(name)
        if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], str):
            return entry[1]
        return None

    def _field_str(self, fields: dict[str, Any], name: str) -> str:
        fv = fields.get(name)
        if isinstance(fv, list) and fv:
            return str(fv[0])
        return str(fv or "")

    def _resolve_var(self, target: _SimTarget, field_val: Any) -> Optional[list[Any]]:
        vid = field_val[1] if isinstance(field_val, list) and len(field_val) > 1 else None
        vname = field_val[0] if isinstance(field_val, list) and field_val else str(field_val or "")
        if vid and vid in target.variables:
            return target.variables[vid]
        if self.stage and vid and vid in self.stage.variables:
            return self.stage.variables[vid]
        for scope in (target, self.stage):
            if scope:
                for info in scope.variables.values():
                    if info[0] == vname:
                        return info
        return None

    def _resolve_list(self, target: _SimTarget, field_val: Any) -> Optional[list[Any]]:
        lid = field_val[1] if isinstance(field_val, list) and len(field_val) > 1 else None
        lname = field_val[0] if isinstance(field_val, list) and field_val else str(field_val or "")
        if lid and lid in target.lists:
            return target.lists[lid]
        if self.stage and lid and lid in self.stage.lists:
            return self.stage.lists[lid]
        for scope in (target, self.stage):
            if scope:
                for info in scope.lists.values():
                    if info[0] == lname:
                        return info
        return None

    def _eval_input(self, th: _SimThread, inp: Any) -> Any:
        if not isinstance(inp, list) or len(inp) < 2:
            return ""
        payload = inp[1]
        if payload is None and len(inp) >= 3:
            payload = inp[2]
        if isinstance(payload, list):
            if not payload:
                return ""
            ptype = payload[0]
            if ptype == 12:
                vid = payload[2] if len(payload) > 2 else None
                vobj = self._resolve_var(th.target, [payload[1], vid])
                return vobj[1] if vobj is not None else 0
            if ptype == 13:
                lid = payload[2] if len(payload) > 2 else None
                lobj = self._resolve_list(th.target, [payload[1], lid])
                return " ".join(str(x) for x in lobj[1]) if lobj is not None else ""
            return payload[1] if len(payload) > 1 else ""
        if isinstance(payload, str):
            blocks = th.target.template.get("blocks") or {}
            b = blocks.get(payload)
            if not isinstance(b, dict):
                return ""
            return self._eval_block(th, b)
        return ""

    def _eval_block(self, th: _SimThread, b: dict[str, Any]) -> Any:
        op = b.get("opcode", "")
        inputs = b.get("inputs") or {}
        fields = b.get("fields") or {}

        if b.get("shadow") and not inputs and len(fields) == 1:
            return self._field_str(fields, next(iter(fields)))
        if op in ("argument_reporter_string_number", "argument_reporter_boolean"):
            return th.local_args.get(self._field_str(fields, "VALUE"), 0)
        # Math & Operators
        if op == "operator_add":
            return _format_scratch_num(_to_num(self._eval_input(th, inputs.get("NUM1"))) + _to_num(self._eval_input(th, inputs.get("NUM2"))))
        if op == "operator_subtract":
            return _format_scratch_num(_to_num(self._eval_input(th, inputs.get("NUM1"))) - _to_num(self._eval_input(th, inputs.get("NUM2"))))
        if op == "operator_multiply":
            return _format_scratch_num(_to_num(self._eval_input(th, inputs.get("NUM1"))) * _to_num(self._eval_input(th, inputs.get("NUM2"))))
        if op == "operator_divide":
            d = _to_num(self._eval_input(th, inputs.get("NUM2")))
            return _format_scratch_num(_to_num(self._eval_input(th, inputs.get("NUM1"))) / d) if d != 0 else float("inf")
        if op == "operator_mod":
            a, m = _to_num(self._eval_input(th, inputs.get("NUM1"))), _to_num(self._eval_input(th, inputs.get("NUM2")))
            return _format_scratch_num(a % m) if m != 0 else 0
        if op == "operator_round":
            return int(round(_to_num(self._eval_input(th, inputs.get("NUM")))))
        if op == "operator_random":
            lo = _to_num(self._eval_input(th, inputs.get("FROM")))
            hi = _to_num(self._eval_input(th, inputs.get("TO")))
            if lo > hi:
                lo, hi = hi, lo
            if float(lo).is_integer() and float(hi).is_integer():
                return random.randint(int(lo), int(hi))
            return random.uniform(lo, hi)
        if op == "operator_gt":
            return _to_num(self._eval_input(th, inputs.get("OPERAND1"))) > _to_num(self._eval_input(th, inputs.get("OPERAND2")))
        if op == "operator_lt":
            return _to_num(self._eval_input(th, inputs.get("OPERAND1"))) < _to_num(self._eval_input(th, inputs.get("OPERAND2")))
        if op == "operator_equals":
            return _scratch_eq(self._eval_input(th, inputs.get("OPERAND1")), self._eval_input(th, inputs.get("OPERAND2")))
        if op == "operator_and":
            return _to_bool(self._eval_input(th, inputs.get("OPERAND1"))) and _to_bool(self._eval_input(th, inputs.get("OPERAND2")))
        if op == "operator_or":
            return _to_bool(self._eval_input(th, inputs.get("OPERAND1"))) or _to_bool(self._eval_input(th, inputs.get("OPERAND2")))
        if op == "operator_not":
            return not _to_bool(self._eval_input(th, inputs.get("OPERAND")))
        if op == "operator_join":
            return str(self._eval_input(th, inputs.get("STRING1"))) + str(self._eval_input(th, inputs.get("STRING2")))
        if op == "operator_letter_of":
            idx = int(_to_num(self._eval_input(th, inputs.get("LETTER")))) - 1
            s = str(self._eval_input(th, inputs.get("STRING")))
            return s[idx] if 0 <= idx < len(s) else ""
        if op == "operator_length":
            return len(str(self._eval_input(th, inputs.get("STRING"))))
        if op == "operator_contains":
            return str(self._eval_input(th, inputs.get("STRING2"))).lower() in str(self._eval_input(th, inputs.get("STRING1"))).lower()
        if op == "operator_mathop":
            fn = self._field_str(fields, "OPERATOR")
            n = _to_num(self._eval_input(th, inputs.get("NUM")))
            ops_map = {
                "abs": abs, "floor": math.floor, "ceiling": math.ceil, "sqrt": lambda x: math.sqrt(max(0.0, x)),
                "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)),
                "tan": lambda x: math.tan(math.radians(x)), "ln": lambda x: math.log(x) if x > 0 else float("-inf"),
                "log": lambda x: math.log10(x) if x > 0 else float("-inf"), "e ^": math.exp, "10 ^": lambda x: 10.0 ** x,
                "asin": lambda x: math.degrees(math.asin(max(-1.0, min(1.0, x)))),
                "acos": lambda x: math.degrees(math.acos(max(-1.0, min(1.0, x)))),
                "atan": lambda x: math.degrees(math.atan(x)),
            }
            return _format_scratch_num(ops_map[fn](n)) if fn in ops_map else 0
        # Reporters
        if op == "motion_xposition":
            return _format_scratch_num(th.target.x)
        if op == "motion_yposition":
            return _format_scratch_num(th.target.y)
        if op == "motion_direction":
            return _format_scratch_num(th.target.direction)
        if op == "looks_size":
            return _format_scratch_num(th.target.size)
        if op == "sound_volume":
            return _format_scratch_num(th.target.volume)
        if op == "looks_costumenumbername":
            cos = th.target.template.get("costumes") or []
            if self._field_str(fields, "NUMBER_NAME") == "name" and cos:
                return cos[th.target.costume_index % len(cos)].get("name", "")
            return th.target.costume_index + 1
        if op == "looks_backdropnumbername":
            if self.stage:
                cos = self.stage.template.get("costumes") or []
                if self._field_str(fields, "NUMBER_NAME") == "name" and cos:
                    return cos[self.stage.costume_index % len(cos)].get("name", "")
                return self.stage.costume_index + 1
            return 1
        if op == "sensing_touchingobject":
            return self._is_touching(th.target, str(self._eval_input(th, inputs.get("TOUCHINGOBJECTMENU"))))
        if op == "sensing_distanceto":
            dest = str(self._eval_input(th, inputs.get("DISTANCETOMENU")))
            if dest == "_mouse_":
                return round(math.hypot(self.mouse_x - th.target.x, self.mouse_y - th.target.y), 3)
            other = next((x for x in self.targets if x.is_original and x.name == dest), None)
            return round(math.hypot(other.x - th.target.x, other.y - th.target.y), 3) if other else 10000
        if op == "sensing_of":
            prop = self._field_str(fields, "PROPERTY")
            obj_name = str(self._eval_input(th, inputs.get("OBJECT")))
            other = self.stage if obj_name == "_stage_" else next((x for x in self.targets if x.is_original and x.name == obj_name), None)
            if not other:
                return ""
            prop_map = {
                "x position": _format_scratch_num(other.x),
                "y position": _format_scratch_num(other.y),
                "direction": _format_scratch_num(other.direction),
                "size": _format_scratch_num(other.size),
                "costume #": other.costume_index + 1,
                "backdrop #": other.costume_index + 1,
            }
            if prop in prop_map:
                return prop_map[prop]
            for v in other.variables.values():
                if v[0] == prop:
                    return v[1]
            return ""
        if op == "sensing_current":
            now = datetime.datetime.now()
            menu = self._field_str(fields, "CURRENTMENU").upper()
            return {
                "YEAR": now.year, "MONTH": now.month, "DATE": now.day,
                "DAYOFWEEK": (now.isoweekday() % 7) + 1, "HOUR": now.hour,
                "MINUTE": now.minute, "SECOND": now.second,
            }.get(menu, 0)
        if op == "sensing_dayssince2000":
            epoch = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)
            delta = datetime.datetime.now(datetime.timezone.utc) - epoch
            return round(delta.total_seconds() / 86400.0, 6)
        if op == "sensing_username":
            return "mcp_tester"
        if op == "data_variable":
            vobj = self._resolve_var(th.target, fields.get("VARIABLE"))
            return vobj[1] if vobj is not None else 0
        if op == "data_listcontents":
            lobj = self._resolve_list(th.target, fields.get("LIST"))
            return " ".join(str(x) for x in lobj[1]) if lobj is not None else ""
        if op == "sensing_timer":
            return round(self.virtual_time - self.timer_start, 3)
        if op == "sensing_mousex":
            return self.mouse_x
        if op == "sensing_mousey":
            return self.mouse_y
        if op == "sensing_mousedown":
            return self.mouse_down
        if op == "sensing_answer":
            return self.answer
        if op == "sensing_keypressed":
            key = str(self._eval_input(th, inputs.get("KEY_OPTION"))).lower()
            return bool(self.keys_down) if key == "any" else (key in self.keys_down)
        if op == "data_itemoflist":
            lobj = self._resolve_list(th.target, fields.get("LIST"))
            if lobj is not None:
                raw_idx = str(self._eval_input(th, inputs.get("INDEX"))).lower()
                idx = len(lobj[1]) - 1 if raw_idx == "last" else int(_to_num(raw_idx)) - 1
                return lobj[1][idx] if 0 <= idx < len(lobj[1]) else ""
            return ""
        if op == "data_lengthoflist":
            lobj = self._resolve_list(th.target, fields.get("LIST"))
            return len(lobj[1]) if lobj is not None else 0
        if op == "data_itemnumoflist":
            lobj = self._resolve_list(th.target, fields.get("LIST"))
            want = self._eval_input(th, inputs.get("ITEM"))
            if lobj is not None:
                for i, item in enumerate(lobj[1]):
                    if _scratch_eq(item, want):
                        return i + 1
            return 0
        if op == "data_listcontainsitem":
            lobj = self._resolve_list(th.target, fields.get("LIST"))
            want = self._eval_input(th, inputs.get("ITEM"))
            return any(_scratch_eq(x, want) for x in lobj[1]) if lobj is not None else False
        return ""

    def answer_ask(self, text: str) -> None:
        self.answer = text
        self.pending_question = None
        for th in self.threads:
            if th.status == "waiting" and th.wait_until == float("inf"):
                th.status = "running"
                th.wait_until = 0.0

    def inspect(self, what: str = "summary") -> dict[str, Any]:
        vars_out = {t.name: {v[0]: v[1] for v in t.variables.values()} for t in self.targets if t.is_original}
        lists_out = {t.name: {l[0]: l[1] for l in t.lists.values()} for t in self.targets if t.is_original}
        targets_out = [
            {
                "name": t.name,
                "isStage": t.is_stage,
                "isOriginal": t.is_original,
                "x": round(t.x, 3),
                "y": round(t.y, 3),
                "direction": round(t.direction, 3),
                "size": round(t.size, 3),
                "visible": t.visible,
                "volume": round(t.volume, 2),
                "layerOrder": t.layer_order,
                "rotationStyle": t.rotation_style,
                "effects": dict(t.effects),
                "penDown": t.pen_down,
                "penColor": t.pen_color,
                "penSize": round(t.pen_size, 2),
                "costumeIndex": t.costume_index,
                "sayText": t.say_text,
                "thinkText": t.think_text,
            }
            for t in self.targets if t.alive
        ]
        summary = {
            "engine": "builtin",
            "projectPath": self.project_path,
            "frames": self.frame_count,
            "virtualTime": round(self.virtual_time, 3),
            "activeThreads": len(self.threads),
            "cloneCount": sum(1 for t in self.targets if not t.is_original and t.alive),
            "penStrokeCount": len(self.pen_strokes),
            "pendingQuestion": self.pending_question,
            "recentLogs": self.logs[-25:],
            "recentBroadcasts": self.broadcast_history[-25:],
            "pausedThreads": sum(1 for t in self.threads if t.status == "paused"),
            "breakpoints": len(self.breakpoints),
        }
        if what == "summary":
            return summary
        if what == "variables":
            return {**summary, "variables": vars_out}
        if what == "lists":
            return {**summary, "lists": lists_out}
        if what == "targets":
            return {**summary, "targets": targets_out}
        if what == "threads":
            return {**summary, "threads": [{
                "id": t.id, "target": t.target.name, "status": t.status,
                "depth": len(t.frames), "current_block": (str(t.frames[-1][0]) if t.frames and t.frames[-1][0] else None),
                "hat_id": t.hat_id,
            } for t in self.threads], "breakpoint_hits": self.breakpoint_hits[-20:]}
        return {**summary, "targets": targets_out, "variables": vars_out, "lists": lists_out}

    def render_stage_svg(self, assets: Optional[dict[str, bytes]] = None) -> str:
        """Render the live VM frame (backdrop, pen strokes, sprites, bubbles, monitors) as SVG."""
        if self.project_data is None:
            raise ValueError("No project loaded in built-in VM.")
        if assets is None and self.project_path and os.path.isfile(self.project_path):
            _, assets = ProjectStore.load(self.project_path)
        assets = assets or {}
        live_targets: list[dict[str, Any]] = []
        for t in self.targets:
            if not t.alive:
                continue
            live_targets.append({
                "name": t.name,
                "isStage": t.is_stage,
                "x": t.x, "y": t.y,
                "direction": t.direction,
                "size": t.size,
                "visible": t.visible,
                "layerOrder": t.layer_order,
                "rotationStyle": t.rotation_style,
                "effects": dict(t.effects),
                "currentCostume": t.costume_index,
                "costumes": t.template.get("costumes") or [],
                "sayText": t.say_text,
                "thinkText": t.think_text,
                "variables": t.variables,
                "lists": t.lists,
            })
        monitors = copy.deepcopy(self.project_data.get("monitors") or [])
        for m in monitors:
            mid = str(m.get("id", ""))
            if mid in self.monitor_visibility:
                m["visible"] = self.monitor_visibility[mid]
        return _render_stage_snapshot_svg(live_targets, assets, monitors=monitors, pen_strokes=self.pen_strokes)


# ---------------------------------------------------------------------------
# Managed Node.js Sidecar (TurboWarp scratch-vm / PenguinMod-Vm / Packager / Screenshots)
# ---------------------------------------------------------------------------
_NODE_SIDECAR_JS = r"""
'use strict';
const fs = require('fs');
const path = require('path');
const readline = require('readline');

let vm = null;
let loadedPath = null;


const SCRATCH_VM_EXTENSION_SCRIPT_LIMIT = 4 * 1024 * 1024;
const SCRATCH_VM_EXTENSION_TOTAL_LIMIT = 20 * 1024 * 1024;
const SCRATCH_VM_EXTENSION_WORKER_LIMIT = 32;
const SCRATCH_VM_EXTENSION_FETCH_TIMEOUT_MS = 15000;
const SCRATCH_VM_EXTENSION_SCRIPT_TIMEOUT_MS = 10000;

let activeScratchVmWorkerPolicy = null;
let scratchVmExtensionWorkerClass = null;
let scratchVmExtensionWorkerCount = 0;
const scratchVmExtensionWorkers = new Set();
let scratchVmExtensionWorkerBundlePath = null;

function createScratchVmExtensionPolicy(extensionPolicy = {}) {
  const rawUrls = extensionPolicy.allowedExtensionUrls || [];
  const rawHosts = extensionPolicy.allowedExtensionHosts || {};
  if (!Array.isArray(rawUrls) || rawUrls.length > 100) {
    throw new Error('A bounded host-approved Scratch extension URL list is required.');
  }
  if (!rawHosts || typeof rawHosts !== 'object' || Array.isArray(rawHosts)) {
    throw new Error('Pinned Scratch extension host addresses must be an object.');
  }

  const net = require('node:net');
  const allowedUrls = new Set();
  const pinnedHosts = Object.create(null);
  for (const rawUrl of rawUrls) {
    if (typeof rawUrl !== 'string' || rawUrl.length > 8192) {
      throw new Error('Invalid host-approved Scratch extension URL.');
    }
    let parsed;
    try {
      parsed = new URL(rawUrl);
    } catch (_) {
      throw new Error('Invalid host-approved Scratch extension URL.');
    }
    if (
      !['https:', 'http:'].includes(parsed.protocol) ||
      !parsed.hostname || parsed.username || parsed.password
    ) {
      throw new Error('Only credential-free HTTP(S) Scratch extension scripts are supported.');
    }
    const hostKey = parsed.hostname
      .replace(/^\[|\]$/g, '')
      .replace(/\.$/, '')
      .toLowerCase();
    if (!Object.prototype.hasOwnProperty.call(rawHosts, hostKey)) {
      throw new Error('A Scratch extension host has no connection-time pinned address.');
    }
    const pinnedAddress = rawHosts[hostKey];
    if (typeof pinnedAddress !== 'string' || net.isIP(pinnedAddress) === 0) {
      throw new Error('A Scratch extension host has an invalid pinned numeric IP address.');
    }
    pinnedHosts[hostKey] = pinnedAddress;
    allowedUrls.add(parsed.href);
  }
  return {allowedUrls, pinnedHosts};
}

function resolveScratchVmExtensionWorkerBundle() {
  if (scratchVmExtensionWorkerBundlePath) return scratchVmExtensionWorkerBundlePath;
  const vmEntry = require('node:fs').realpathSync(require.resolve('scratch-vm'));
  const vmDirectory = require('node:path').dirname(vmEntry);
  const workerPath = require('node:path').join(vmDirectory, 'extension-worker.js');
  const fs = require('node:fs');
  const metadata = fs.lstatSync(workerPath);
  if (!metadata.isFile() || metadata.isSymbolicLink() || metadata.size <= 0 || metadata.size > 32 * 1024 * 1024) {
    throw new Error('The pinned Scratch VM Node extension-worker.js bundle is missing or unsafe.');
  }
  const realWorkerPath = fs.realpathSync(workerPath);
  if (require('node:path').dirname(realWorkerPath) !== vmDirectory) {
    throw new Error('The Scratch VM extension worker is not adjacent to its verified Node entry.');
  }
  const workerSource = fs.readFileSync(realWorkerPath, 'utf8');
  for (const requiredMarker of ['allocateWorker', 'onWorkerInit', 'importScripts']) {
    if (!workerSource.includes(requiredMarker)) {
      throw new Error('The installed Scratch VM extension worker does not match the pinned dispatch contract.');
    }
  }
  scratchVmExtensionWorkerBundlePath = realWorkerPath;
  return realWorkerPath;
}

function fetchPinnedScratchExtensionScript(parsed, pinnedAddress) {
  return new Promise((resolve, reject) => {
    const net = require('node:net');
    const tls = require('node:tls');
    const transport = parsed.protocol === 'https:' ? require('node:https') :
      (parsed.protocol === 'http:' ? require('node:http') : null);
    const originalHostname = parsed.hostname.replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase();
    if (
      !transport ||
      net.isIP(pinnedAddress) === 0 ||
      !['https:', 'http:'].includes(parsed.protocol) ||
      parsed.username ||
      parsed.password
    ) {
      reject(new Error('Invalid or unsupported pinned Scratch extension destination.'));
      return;
    }

    const options = {
      protocol: parsed.protocol,
      hostname: pinnedAddress,
      port: Number(parsed.port || (parsed.protocol === 'https:' ? 443 : 80)),
      method: 'GET',
      path: (parsed.pathname || '/') + parsed.search,
      headers: {
        Host: parsed.host,
        Accept: 'application/javascript, text/javascript, application/ecmascript, text/ecmascript, text/plain;q=0.9, */*;q=0.1',
        'Accept-Encoding': 'identity',
        Connection: 'close'
      },
      timeout: SCRATCH_VM_EXTENSION_FETCH_TIMEOUT_MS
    };
    if (parsed.protocol === 'https:') {
      options.rejectUnauthorized = true;
      options.checkServerIdentity = (_hostname, certificate) =>
        tls.checkServerIdentity(originalHostname, certificate);
      if (net.isIP(originalHostname) === 0) options.servername = originalHostname;
    }

    let settled = false;
    let request;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      if (request) request.destroy();
      reject(error);
    };
    request = transport.request(options, (response) => {
      const statusCode = response.statusCode || 502;
      if (statusCode >= 300 && statusCode < 400) {
        fail(new Error('Scratch extension redirects are blocked.'));
        return;
      }
      if (statusCode !== 200) {
        fail(new Error('Scratch extension server returned a non-success status.'));
        return;
      }
      const contentEncoding = String(response.headers['content-encoding'] || 'identity').toLowerCase();
      if (contentEncoding !== 'identity') {
        fail(new Error('Compressed Scratch extension responses are not supported.'));
        return;
      }
      const contentType = String(response.headers['content-type'] || '')
        .split(';', 1)[0].trim().toLowerCase();
      const javascriptTypes = new Set([
        '', 'application/javascript', 'text/javascript', 'application/ecmascript',
        'text/ecmascript', 'application/x-javascript', 'text/plain'
      ]);
      if (!javascriptTypes.has(contentType)) {
        fail(new Error('Scratch extension response is not a supported JavaScript content type.'));
        return;
      }
      const declaredLength = response.headers['content-length'];
      if (declaredLength !== undefined) {
        const parsedLength = Number(declaredLength);
        if (!Number.isSafeInteger(parsedLength) || parsedLength < 0 ||
            parsedLength > SCRATCH_VM_EXTENSION_SCRIPT_LIMIT) {
          fail(new Error('Scratch extension response exceeds the script size limit.'));
          return;
        }
      }

      const chunks = [];
      let totalBytes = 0;
      response.on('data', (chunk) => {
        if (settled) return;
        totalBytes += chunk.length;
        if (totalBytes > SCRATCH_VM_EXTENSION_SCRIPT_LIMIT) {
          fail(new Error('Scratch extension response exceeds the script size limit.'));
          return;
        }
        chunks.push(chunk);
      });
      response.on('error', fail);
      response.on('end', () => {
        if (settled) return;
        if (declaredLength !== undefined && totalBytes !== Number(declaredLength)) {
          fail(new Error('Scratch extension response length did not match its declared size.'));
          return;
        }
        settled = true;
        resolve(Buffer.concat(chunks, totalBytes));
      });
    });
    request.on('timeout', () => fail(new Error('Scratch extension request timed out.')));
    request.on('error', fail);
    request.end();
  });
}

function scratchVmExtensionWorkerMain() {
  const {parentPort, workerData} = require('node:worker_threads');
  const vm = require('node:vm');
  const nodeTimers = require('node:timers');
  const activeTimers = new Map();
  let sandboxContext = null;
  let totalScriptBytes = 0;

  function requestExtensionScript(url) {
    const parsed = new URL(String(url));
    if (!workerData.allowedExtensionUrls.includes(parsed.href)) {
      throw new Error('Requested extension script is not in the host-pinned URL allowlist.');
    }
    const shared = new SharedArrayBuffer(8 + workerData.maxScriptBytes);
    const control = new Int32Array(shared, 0, 2);
    parentPort.postMessage({
      kind: 'scratch-mcp:fetch-extension-script',
      nonce: workerData.nonce,
      url: parsed.href,
      shared
    });
    const waitResult = Atomics.wait(control, 0, 0, workerData.fetchTimeoutMs + 5000);
    if (waitResult === 'timed-out') {
      throw new Error('Pinned Scratch extension script request timed out.');
    }
    if (Atomics.load(control, 0) !== 1) {
      throw new Error('Pinned Scratch extension script request was rejected.');
    }
    const length = Atomics.load(control, 1);
    if (length < 0 || length > workerData.maxScriptBytes) {
      throw new Error('Pinned Scratch extension script response exceeded its size limit.');
    }
    totalScriptBytes += length;
    if (totalScriptBytes > workerData.maxTotalScriptBytes) {
      throw new Error('Scratch extension worker exceeded its cumulative script size limit.');
    }
    return new TextDecoder('utf-8', {fatal: true})
      .decode(new Uint8Array(shared, 8, length));
  }

  function runExtensionScript(url) {
    if (!sandboxContext) throw new Error('Scratch extension sandbox is not initialized.');
    const parsed = new URL(String(url));
    const source = requestExtensionScript(parsed.href);
    return vm.runInContext(source, sandboxContext, {
      filename: parsed.href,
      timeout: workerData.scriptTimeoutMs,
      displayErrors: true
    });
  }

  function registerExtensionNative(extension, callback) {
    try {
      const register = globalThis.Scratch &&
        globalThis.Scratch.extensions &&
        globalThis.Scratch.extensions.register;
      if (typeof register !== 'function') {
        callback('Scratch extension registration API is unavailable.');
        return;
      }
      Promise.resolve(register(extension)).then(
        () => callback(null),
        error => callback(String(error && error.message || error))
      );
    } catch (error) {
      callback(String(error && error.message || error));
    }
  }

  function scheduleTimerNative(id, delay, repeat) {
    const numericDelay = Number(delay);
    const boundedDelay = Number.isFinite(numericDelay)
      ? Math.max(0, Math.min(2147483647, numericDelay))
      : 0;
    const invoke = () => {
      try {
        vm.runInContext('__scratchMcpRunTimer(' + Number(id) + ')', sandboxContext, {
          timeout: workerData.scriptTimeoutMs,
          displayErrors: true
        });
      } catch (_) {
        // A timer callback failure must not escape the extension worker boundary.
      }
      if (!repeat) activeTimers.delete(id);
    };
    const handle = repeat
      ? nodeTimers.setInterval(invoke, boundedDelay)
      : nodeTimers.setTimeout(invoke, boundedDelay);
    activeTimers.set(id, {handle, repeat});
  }

  function cancelTimerNative(id) {
    const entry = activeTimers.get(id);
    if (!entry) return;
    if (entry.repeat) nodeTimers.clearInterval(entry.handle);
    else nodeTimers.clearTimeout(entry.handle);
    activeTimers.delete(id);
  }

  function buildExtensionSandbox() {
    const apiText = JSON.stringify({
      ArgumentType: globalThis.Scratch.ArgumentType || {},
      BlockType: globalThis.Scratch.BlockType || {},
      TargetType: globalThis.Scratch.TargetType || {}
    });
    sandboxContext = vm.createContext(Object.create(null), {
      codeGeneration: {strings: false, wasm: false}
    });
    const setupSource = [
      '(function (nativeRegister, nativeImport, nativeSchedule, nativeCancel, apiText) {',
      "  'use strict';",
      '  const api = JSON.parse(apiText);',
      '  const timerRegistry = new Map();',
      '  let nextTimerId = 1;',
      '  const scratch = Object.create(null);',
      '  scratch.ArgumentType = Object.freeze(api.ArgumentType || Object.create(null));',
      '  scratch.BlockType = Object.freeze(api.BlockType || Object.create(null));',
      '  scratch.TargetType = Object.freeze(api.TargetType || Object.create(null));',
      '  scratch.extensions = Object.freeze({',
      '    register: function (extension) {',
      '      return new Promise(function (resolve, reject) {',
      '        try {',
      '          nativeRegister(extension, function (error) {',
      '            if (error) reject(new Error(String(error))); else resolve();',
      '          });',
      '        } catch (error) {',
      '          reject(new Error(String(error && error.message || error)));',
      '        }',
      '      });',
      '    }',
      '  });',
      "  Object.defineProperty(globalThis, 'Scratch', {value: Object.freeze(scratch), enumerable: true, configurable: false, writable: false});",
      "  Object.defineProperty(globalThis, 'self', {value: globalThis, enumerable: true, configurable: false, writable: false});",
      "  Object.defineProperty(globalThis, 'importScripts', {value: function (...urls) {",
      '    for (const url of urls) {',
      '      try { nativeImport(String(url)); }',
      '      catch (error) { throw new Error(String(error && error.message || error)); }',
      '    }',
      '  }, configurable: false, writable: false});',
      '  function makeTimer(callback, delay, args, repeat) {',
      "    if (typeof callback !== 'function') throw new TypeError('Timer callback must be a function.');",
      '    const id = nextTimerId++;',
      '    timerRegistry.set(id, {callback, args, repeat});',
      '    nativeSchedule(id, Number(delay) || 0, repeat);',
      '    return id;',
      '  }',
      "  Object.defineProperty(globalThis, 'setTimeout', {value: function (callback, delay, ...args) { return makeTimer(callback, delay, args, false); }});",
      "  Object.defineProperty(globalThis, 'setInterval', {value: function (callback, delay, ...args) { return makeTimer(callback, delay, args, true); }});",
      "  Object.defineProperty(globalThis, 'clearTimeout', {value: function (id) { timerRegistry.delete(Number(id)); nativeCancel(Number(id)); }});",
      "  Object.defineProperty(globalThis, 'clearInterval', {value: function (id) { timerRegistry.delete(Number(id)); nativeCancel(Number(id)); }});",
      "  Object.defineProperty(globalThis, '__scratchMcpRunTimer', {value: function (id) {",
      '    const timer = timerRegistry.get(Number(id));',
      '    if (!timer) return;',
      '    if (!timer.repeat) timerRegistry.delete(Number(id));',
      '    timer.callback.apply(globalThis, timer.args);',
      '  }, configurable: false, writable: false});',
      '  globalThis.console = Object.freeze({log: function () {}, info: function () {}, warn: function () {}, error: function () {}});',
      '})(globalThis.__scratchMcpRegisterNative, globalThis.__scratchMcpImportNative, globalThis.__scratchMcpScheduleNative, globalThis.__scratchMcpCancelNative, globalThis.__scratchMcpApiText);'
    ].join('\n');
    sandboxContext.__scratchMcpRegisterNative = registerExtensionNative;
    sandboxContext.__scratchMcpImportNative = runExtensionScript;
    sandboxContext.__scratchMcpScheduleNative = scheduleTimerNative;
    sandboxContext.__scratchMcpCancelNative = cancelTimerNative;
    sandboxContext.__scratchMcpApiText = apiText;
    vm.runInContext(setupSource, sandboxContext, {
      timeout: 1000,
      displayErrors: true
    });
    delete sandboxContext.__scratchMcpRegisterNative;
    delete sandboxContext.__scratchMcpImportNative;
    delete sandboxContext.__scratchMcpScheduleNative;
    delete sandboxContext.__scratchMcpCancelNative;
    delete sandboxContext.__scratchMcpApiText;
  }

  globalThis.self = globalThis;
  globalThis.onmessage = null;
  globalThis.postMessage = data => parentPort.postMessage(data);
  const messageListeners = new Set();
  globalThis.addEventListener = (type, listener) => {
    if (type === 'message' && typeof listener === 'function') messageListeners.add(listener);
  };
  globalThis.removeEventListener = (type, listener) => {
    if (type === 'message') messageListeners.delete(listener);
  };
  globalThis.dispatchEvent = event => {
    if (!event || event.type !== 'message') return false;
    if (typeof globalThis.onmessage === 'function') globalThis.onmessage.call(globalThis, event);
    for (const listener of messageListeners) listener.call(globalThis, event);
    return true;
  };
  globalThis.importScripts = (...urls) => {
    if (!sandboxContext) throw new Error('Scratch extension sandbox is not ready.');
    for (const url of urls) runExtensionScript(url);
  };
  globalThis.location = {href: require('node:url').pathToFileURL(workerData.workerBundle).href};

  parentPort.on('message', data => {
    globalThis.dispatchEvent({
      data,
      type: 'message',
      target: globalThis,
      currentTarget: globalThis
    });
  });
  parentPort.on('close', () => {
    for (const id of activeTimers.keys()) cancelTimerNative(id);
  });

  require(workerData.workerBundle);
  buildExtensionSandbox();
}

function installScratchVmExtensionWorkerBridge(extensionPolicy = {}) {
  activeScratchVmWorkerPolicy = createScratchVmExtensionPolicy(extensionPolicy);
  if (!scratchVmExtensionWorkerClass) {
    const {Worker: NodeWorker} = require('node:worker_threads');
    const crypto = require('node:crypto');
    class ScratchVmExtensionWorker {
      constructor(workerScript, options) {
        if (workerScript !== './extension-worker.js' || options !== undefined) {
          throw new Error('Scratch VM requested an unsupported extension worker path or option.');
        }
        if (!activeScratchVmWorkerPolicy) {
          throw new Error('Scratch VM extension worker policy is unavailable.');
        }
        if (scratchVmExtensionWorkerCount >= SCRATCH_VM_EXTENSION_WORKER_LIMIT) {
          throw new Error('Scratch VM extension worker limit exceeded.');
        }
        const workerBundle = resolveScratchVmExtensionWorkerBundle();
        this._policy = activeScratchVmWorkerPolicy;
        this._nonce = crypto.randomBytes(24).toString('hex');
        this._closed = false;
        this._released = false;
        this.onmessage = null;
        this.onerror = null;
        this._thread = new NodeWorker(
          '(' + scratchVmExtensionWorkerMain.toString() + ')()',
          {
            eval: true,
            workerData: {
              workerBundle,
              nonce: this._nonce,
              allowedExtensionUrls: Array.from(this._policy.allowedUrls),
              maxScriptBytes: SCRATCH_VM_EXTENSION_SCRIPT_LIMIT,
              maxTotalScriptBytes: SCRATCH_VM_EXTENSION_TOTAL_LIMIT,
              fetchTimeoutMs: SCRATCH_VM_EXTENSION_FETCH_TIMEOUT_MS,
              scriptTimeoutMs: SCRATCH_VM_EXTENSION_SCRIPT_TIMEOUT_MS
            },
            resourceLimits: {
              maxOldGenerationSizeMb: 96,
              maxYoungGenerationSizeMb: 24,
              stackSizeMb: 4
            }
          }
        );
        scratchVmExtensionWorkerCount += 1;
        scratchVmExtensionWorkers.add(this);
        this._thread.on('message', message => {
          if (message && message.kind === 'scratch-mcp:fetch-extension-script') {
            if (message.nonce === this._nonce) {
              this._handlePinnedScriptRequest(message);
            }
            return;
          }
          if (typeof this.onmessage === 'function') {
            this.onmessage({data: message, type: 'message', target: this, currentTarget: this});
          }
        });
        this._thread.on('error', error => {
          if (typeof this.onerror === 'function') {
            this.onerror({error, message: String(error && error.message || error), type: 'error', target: this});
          }
        });
        this._thread.on('exit', () => {
          this._closed = true;
          this._release();
        });
      }

      postMessage(message, transferList) {
        this._thread.postMessage(message, transferList);
      }

      terminate() {
        if (this._closed) return Promise.resolve(0);
        this._closed = true;
        return this._thread.terminate().finally(() => this._release());
      }

      _release() {
        if (this._released) return;
        this._released = true;
        scratchVmExtensionWorkers.delete(this);
        scratchVmExtensionWorkerCount = Math.max(0, scratchVmExtensionWorkerCount - 1);
      }

      _handlePinnedScriptRequest(message) {
        let control = null;
        try {
          if (
            !(message.shared instanceof SharedArrayBuffer) ||
            message.shared.byteLength !== 8 + SCRATCH_VM_EXTENSION_SCRIPT_LIMIT
          ) {
            throw new Error('Invalid shared buffer for pinned Scratch extension loading.');
          }
          control = new Int32Array(message.shared, 0, 2);
          const parsed = new URL(message.url);
          if (!this._policy.allowedUrls.has(parsed.href)) {
            throw new Error('Scratch VM requested a URL outside the host-pinned extension allowlist.');
          }
          const hostKey = parsed.hostname
            .replace(/^\[|\]$/g, '')
            .replace(/\.$/, '')
            .toLowerCase();
          if (!Object.prototype.hasOwnProperty.call(this._policy.pinnedHosts, hostKey)) {
            throw new Error('Scratch VM requested an extension host without a pinned address.');
          }
          fetchPinnedScratchExtensionScript(parsed, this._policy.pinnedHosts[hostKey])
            .then(body => {
              new Uint8Array(message.shared, 8, body.length).set(body);
              Atomics.store(control, 1, body.length);
              Atomics.store(control, 0, 1);
              Atomics.notify(control, 0);
            })
            .catch(() => {
              Atomics.store(control, 1, 0);
              Atomics.store(control, 0, -1);
              Atomics.notify(control, 0);
            });
        } catch (_) {
          if (control) {
            Atomics.store(control, 1, 0);
            Atomics.store(control, 0, -1);
            Atomics.notify(control, 0);
          }
        }
      }
    }
    scratchVmExtensionWorkerClass = ScratchVmExtensionWorker;
  }
  Object.defineProperty(globalThis, 'Worker', {
    value: scratchVmExtensionWorkerClass,
    configurable: false,
    writable: false
  });
  return activeScratchVmWorkerPolicy;
}


async function terminateScratchVmExtensionWorkers() {
  const workers = Array.from(scratchVmExtensionWorkers);
  const results = await Promise.allSettled(workers.map(worker => worker.terminate()));
  const failed = results.filter(result => result.status === 'rejected');
  if (failed.length) {
    throw new Error('Could not terminate every previous Scratch extension worker.');
  }
  if (scratchVmExtensionWorkers.size !== 0 || scratchVmExtensionWorkerCount !== 0) {
    throw new Error('Scratch extension worker cleanup did not reach a zero-worker state.');
  }
}


function loadVM(engine, extensionPolicy = {}) {
  const pkg = engine === 'penguinmod' ? 'penguinmod-vm' : 'scratch-vm';
  const requestedUrls = extensionPolicy.allowedExtensionUrls || [];
  if (engine === 'penguinmod' && requestedUrls.length) {
    throw new Error('PenguinMod Node VM custom extension loading remains disabled; its pinned worker and dispatch pipeline requires a separate bridge.');
  }
  let workerPolicy = null;
  if (engine !== 'penguinmod') {
    workerPolicy = installScratchVmExtensionWorkerBridge(extensionPolicy);
  }
  if (engine === 'penguinmod') {
    const { DOMParser, parseHTML } = require('linkedom');
    if (typeof globalThis.DOMParser === 'undefined') {
      if (typeof DOMParser !== 'function') {
        throw new Error('The PenguinMod Node runtime requires a DOMParser implementation.');
      }
      globalThis.DOMParser = DOMParser;
    }
    if (typeof globalThis.window === 'undefined') {
      globalThis.window = parseHTML('<!doctype html><html><head></head><body></body></html>');
    }
    if (typeof globalThis.document === 'undefined' && globalThis.window.document) {
      globalThis.document = globalThis.window.document;
    }
    if (typeof globalThis.location === 'undefined') {
      globalThis.location = new URL('https://scratch-mcp.invalid/');
    }
  }
  const VirtualMachine = require(pkg);
  const instance = new VirtualMachine();
  installNodeExtensionLoadPolicy(instance, engine, workerPolicy);
  return instance;
}


function installNodeExtensionLoadPolicy(instance, engine, workerPolicy) {
  const manager = instance && instance.extensionManager;
  if (
    !manager ||
    typeof manager.loadExtensionIdSync !== 'function' ||
    typeof manager.isExtensionLoaded !== 'function' ||
    typeof manager.loadExtensionURL !== 'function'
  ) {
    throw new Error(
      'This Node VM build has no supported built-in extension loader; custom extension loading fails closed.'
    );
  }
  const loadBuiltinExtension = manager.loadExtensionIdSync.bind(manager);
  const isExtensionLoaded = manager.isExtensionLoaded.bind(manager);
  const loadExtensionURL = manager.loadExtensionURL.bind(manager);
  manager.loadExtensionURL = async (identifier) => {
    if (typeof identifier !== 'string' || !identifier || identifier.length > 8192) {
      throw new Error('Invalid extension identifier.');
    }
    if (/^[A-Za-z][A-Za-z0-9]*$/.test(identifier)) {
      if (isExtensionLoaded(identifier)) return;
      loadBuiltinExtension(identifier);
      if (!isExtensionLoaded(identifier)) {
        throw new Error(
          'Extension "' + identifier + '" is not a bundled built-in extension.'
        );
      }
      return;
    }

    let parsed;
    try {
      parsed = new URL(identifier);
    } catch (_) {
      throw new Error(
        'Custom extension paths and unsupported identifiers are disabled in the persistent Node VM.'
      );
    }
    if (
      engine !== 'turbowarp' ||
      !workerPolicy ||
      !workerPolicy.allowedUrls.has(parsed.href)
    ) {
      throw new Error(
        'Custom extension URL is not in the exact host-pinned Scratch extension script policy.'
      );
    }
    if (isExtensionLoaded(identifier)) return;
    return loadExtensionURL(identifier);
  };
}

function snapshot(what) {
  if (!vm) throw new Error('No project loaded in Node sidecar.');
  const targets = vm.runtime.targets.map((t) => ({
    name: t.sprite.name,
    isStage: t.isStage,
    isOriginal: t.isOriginal,
    x: t.x, y: t.y, direction: t.direction, size: t.size,
    visible: t.visible, currentCostume: t.currentCostume,
    variables: Object.fromEntries(
      Object.values(t.variables).filter((v) => v.type !== 'list').map((v) => [v.name, v.value])
    ),
    lists: Object.fromEntries(
      Object.values(t.variables).filter((v) => v.type === 'list').map((v) => [v.name, v.value])
    ),
  }));
  const threads = vm.runtime.threads.map((th) => ({
    target: th.target && th.target.sprite ? th.target.sprite.name : '?',
    topBlock: th.topBlock,
    status: th.status,
  }));
  const summary = {
    engine: 'node',
    projectPath: loadedPath,
    activeThreads: threads.length,
    cloneCount: targets.filter((t) => !t.isOriginal).length,
    targetCount: targets.length,
  };
  if (what === 'summary') return summary;
  if (what === 'threads') return { ...summary, threads };
  if (what === 'targets') return { ...summary, targets };
  if (what === 'variables') return { ...summary, variables: Object.fromEntries(targets.filter((t) => t.isOriginal).map((t) => [t.name, t.variables])) };
  if (what === 'lists') return { ...summary, lists: Object.fromEntries(targets.filter((t) => t.isOriginal).map((t) => [t.name, t.lists])) };
  return { ...summary, targets, threads };
}

function fetchPinnedExtensionResponse(parsed, pinnedAddress, requestHeaders = {}) {
  return new Promise((resolve, reject) => {
    const net = require('net');
    const tls = require('tls');
    const transport = parsed.protocol === 'https:' ? require('https') :
      (parsed.protocol === 'http:' ? require('http') : null);
    const originalHostname = parsed.hostname.replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase();
    if (!transport || net.isIP(pinnedAddress) === 0) {
      reject(new Error('Invalid or unsupported pinned extension destination.'));
      return;
    }

    const port = Number(parsed.port || (parsed.protocol === 'https:' ? 443 : 80));
    const headers = {
      Host: parsed.host,
      Accept: typeof requestHeaders.accept === 'string' ? requestHeaders.accept : '*/*',
      'Accept-Encoding': 'identity',
      Connection: 'close'
    };
    for (const name of ['origin', 'referer', 'user-agent']) {
      if (typeof requestHeaders[name] === 'string' && !/[\r\n]/.test(requestHeaders[name])) {
        headers[name] = requestHeaders[name];
      }
    }

    const options = {
      protocol: parsed.protocol,
      hostname: pinnedAddress,
      port,
      method: 'GET',
      path: (parsed.pathname || '/') + parsed.search,
      headers,
      timeout: 15000
    };
    if (parsed.protocol === 'https:') {
      const tlsOptions = {
        servername: parsed.hostname,
        rejectUnauthorized: true,
        checkServerIdentity: (_hostname, certificate) =>
          tls.checkServerIdentity(originalHostname, certificate)
      };
      if (net.isIP(originalHostname) !== 0) delete tlsOptions.servername;
      Object.assign(options, tlsOptions);
    }

    let settled = false;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    };
    const request = transport.request(options, (response) => {
      const statusCode = response.statusCode || 502;
      if (statusCode >= 300 && statusCode < 400) {
        response.resume();
        fail(new Error('Extension redirects are blocked.'));
        return;
      }

      const chunks = [];
      let totalBytes = 0;
      response.on('data', (chunk) => {
        totalBytes += chunk.length;
        if (totalBytes > 20 * 1024 * 1024) {
          fail(new Error('Extension response exceeds the screenshot resource limit.'));
          request.destroy();
          return;
        }
        chunks.push(chunk);
      });
      response.on('error', fail);
      response.on('end', () => {
        if (settled) return;
        settled = true;
        const body = Buffer.concat(chunks);
        const responseHeaders = {};
        const hopByHop = new Set([
          'connection', 'keep-alive', 'transfer-encoding',
          'proxy-authenticate', 'proxy-authorization', 'upgrade', 'trailer', 'content-length'
        ]);
        for (const [name, value] of Object.entries(response.headers)) {
          if (value === undefined || hopByHop.has(name.toLowerCase())) continue;
          responseHeaders[name] = Array.isArray(value) ? value.join(', ') : String(value);
        }
        responseHeaders['content-length'] = String(body.length);
        resolve({status: statusCode, headers: responseHeaders, body});
      });
    });
    request.on('timeout', () => request.destroy(new Error('Extension request timed out.')));
    request.on('error', fail);
    request.end();
  });
}


function installNetworkEgressGuards(scope, guardSource) {
  const blockedNetworkTransport = function () {
    throw new scope.DOMException(
      'This network transport is disabled in the screenshot sandbox.',
      'NotAllowedError'
    );
  };

  for (const name of [
    'RTCPeerConnection',
    'webkitRTCPeerConnection',
    'mozRTCPeerConnection',
    'WebTransport',
    'WebSocket',
    'EventSource'
  ]) {
    const NativeConstructor = scope[name];
    if (typeof NativeConstructor !== 'function') continue;

    const prototype = NativeConstructor.prototype;
    if (
      prototype &&
      Object.prototype.hasOwnProperty.call(prototype, 'constructor')
    ) {
      try {
        scope.Object.defineProperty(prototype, 'constructor', {
          value: blockedNetworkTransport,
          configurable: false,
          writable: false
        });
      } catch (_) {
        throw new Error('Could not lock network constructor prototype: ' + name);
      }
    }

    try {
      scope.Object.defineProperty(scope, name, {
        value: blockedNetworkTransport,
        configurable: false,
        writable: false
      });
    } catch (_) {
      throw new Error('Could not disable browser network transport: ' + name);
    }
  }

  const installWorkerGuard = (constructorName) => {
    const NativeWorker = scope[constructorName];
    if (typeof NativeWorker !== 'function' || NativeWorker.__scratchMcpEgressGuarded) {
      return;
    }
    const GuardedWorker = new scope.Proxy(NativeWorker, {
      construct(target, args) {
        if (!scope.Blob || !scope.URL || !scope.location || typeof guardSource !== 'string') {
          throw new Error('Worker egress guard bootstrap is unavailable.');
        }
        const originalUrl = args[0] instanceof scope.URL ? args[0].href : String(args[0]);
        const resolvedUrl = new scope.URL(originalUrl, scope.location.href).href;
        if (!/^(https?:|blob:|file:|data:)/i.test(resolvedUrl)) {
          throw new Error('Unsupported worker script scheme in screenshot sandbox.');
        }

        const workerOptions = args[1] && typeof args[1] === 'object' ? args[1] : {};
        const moduleWorker = workerOptions.type === 'module';
        const classicImportScriptsGuard = moduleWorker
          ? ''
          : 'const originalImportScripts = self.importScripts.bind(self);\n' +
            'self.importScripts = (...urls) => originalImportScripts(...urls.map((url) => new URL(url, ' +
            JSON.stringify(resolvedUrl) + ').href));\n';
        const workerBootstrap =
          '(' + guardSource + ')(self, ' + JSON.stringify(guardSource) + ');\n' +
          classicImportScriptsGuard +
          (moduleWorker
            ? 'import(' + JSON.stringify(resolvedUrl) + ').finally(() => URL.revokeObjectURL(location.href));\n'
            : 'try { importScripts(' + JSON.stringify(resolvedUrl) + '); } finally { URL.revokeObjectURL(location.href); }\n');
        const bootstrapUrl = scope.URL.createObjectURL(
          new scope.Blob([workerBootstrap], {type: 'text/javascript'})
        );
        const worker = scope.Reflect.construct(target, [bootstrapUrl, ...args.slice(1)]);
        const releaseBootstrap = () => {
          try {
            scope.URL.revokeObjectURL(bootstrapUrl);
          } catch (_) {}
        };
        worker.addEventListener('error', releaseBootstrap, {once: true});
        const originalTerminate = worker.terminate.bind(worker);
        worker.terminate = () => {
          releaseBootstrap();
          return originalTerminate();
        };
        return worker;
      }
    });
    scope.Object.defineProperty(GuardedWorker, '__scratchMcpEgressGuarded', {
      value: true,
      configurable: false,
      writable: false
    });
    scope.Object.defineProperty(scope, 'Worker', {
      value: GuardedWorker,
      configurable: false,
      writable: false
    });
    scope.Object.defineProperty(scope.Worker.prototype, 'constructor', {
      value: GuardedWorker,
      configurable: false,
      writable: false
    });
  };

  installWorkerGuard('Worker');

  if (typeof scope.SharedWorker === 'function') {
    const sharedWorkerPrototype = scope.SharedWorker.prototype;
    if (
      sharedWorkerPrototype &&
      Object.prototype.hasOwnProperty.call(sharedWorkerPrototype, 'constructor')
    ) {
      scope.Object.defineProperty(sharedWorkerPrototype, 'constructor', {
        value: blockedNetworkTransport,
        configurable: false,
        writable: false
      });
    }
    scope.Object.defineProperty(scope, 'SharedWorker', {
      value: blockedNetworkTransport,
      configurable: false,
      writable: false
    });
  }
}

async function handle(method, params = {}) {
  switch (method) {
    case 'ping':
      return { ok: true, node: process.version };
    case 'load': {
      const engine = params.engine || 'turbowarp';
      const extensionPolicy = {
        allowedExtensionUrls: params.allowedExtensionUrls || [],
        allowedExtensionHosts: params.allowedExtensionHosts || {}
      };
      if (
        engine === 'penguinmod' &&
        Array.isArray(extensionPolicy.allowedExtensionUrls) &&
        extensionPolicy.allowedExtensionUrls.length
      ) {
        throw new Error('PenguinMod remote custom extensions remain disabled until its distinct worker pipeline has a separately audited bridge.');
      }
      const buf = fs.readFileSync(params.path);
      if (vm) {
        if (typeof vm.stopAll === 'function') vm.stopAll();
        if (typeof vm.quit === 'function') vm.quit();
      }
      await terminateScratchVmExtensionWorkers();
      vm = loadVM(engine, extensionPolicy);
      try {
        await vm.loadProject(buf);
      } catch (loadError) {
        if (typeof vm.stopAll === 'function') vm.stopAll();
        if (typeof vm.quit === 'function') vm.quit();
        vm = null;
        loadedPath = null;
        await terminateScratchVmExtensionWorkers();
        throw loadError;
      }
      loadedPath = params.path;
      return snapshot('summary');
    }
    case 'greenFlag':
      vm.greenFlag();
      return snapshot('summary');
    case 'stopAll':
      vm.stopAll();
      return snapshot('summary');
    case 'step': {
      const frames = Math.max(1, Number(params.frames || 1));
      for (let i = 0; i < frames; i++) vm.runtime._step();
      return snapshot(params.what || 'summary');
    }
    case 'input': {
      const a = params.action;
      if (a === 'keyDown') vm.postIOData('keyboard', { key: params.key, isDown: true });
      else if (a === 'keyUp') vm.postIOData('keyboard', { key: params.key, isDown: false });
      else if (a === 'mouseMove') vm.postIOData('mouse', { x: params.x, y: params.y, canvasWidth: 480, canvasHeight: 360 });
      else if (a === 'mouseDown') vm.postIOData('mouse', { x: params.x || 0, y: params.y || 0, canvasWidth: 480, canvasHeight: 360, isDown: true });
      else if (a === 'mouseUp') vm.postIOData('mouse', { x: params.x || 0, y: params.y || 0, canvasWidth: 480, canvasHeight: 360, isDown: false });
      else if (a === 'broadcast') vm.runtime.startHats('event_whenbroadcastreceived', { BROADCAST_OPTION: params.message });
      else if (a === 'answer') vm.runtime.emit('ANSWER', String(params.text || ''));
      else throw new Error(`Unknown input action: ${a}`);
      return snapshot('summary');
    }
    case 'inspect':
      return snapshot(params.what || 'all');
    case 'package': {
      const Packager = require('@turbowarp/packager');
      const projectData = fs.readFileSync(params.path);
      const loaded = await Packager.loadProject(projectData);
      const packager = new Packager.Packager();
      packager.project = loaded;
      const opts = params.options || {};
      if (opts.target) packager.options.target = opts.target;
      if (typeof opts.turbo === 'boolean') packager.options.turbo = opts.turbo;
      if (opts.framerate) packager.options.framerate = Number(opts.framerate);
      if (opts.title) packager.options.app.windowTitle = String(opts.title);
      const result = await packager.package();
      fs.writeFileSync(params.outputPath, Buffer.from(result.data));
      return { outputPath: params.outputPath, filename: result.filename, mime: result.type, bytes: result.data.byteLength };
    }
    case 'screenshot': {
      const { chromium } = require('playwright');
      const scaffPkg = require.resolve('@turbowarp/scaffolding/min');
      const scaffCode = fs.readFileSync(scaffPkg, 'utf8');
      const projectB64 = fs.readFileSync(params.path).toString('base64');
      const browser = await chromium.launch({ headless: true });
      let context = null;
      try {
        context = await browser.newContext({
          viewport: { width: 520, height: 420 },
          serviceWorkers: 'block'
        });
        if (typeof context.routeWebSocket !== 'function') {
          throw new Error(
            'Playwright 1.48 or newer is required to block WebSocket egress in the screenshot sandbox.'
          );
        }
        await context.routeWebSocket('**/*', async (webSocketRoute) => {
          await webSocketRoute.close({
            code: 1008,
            reason: 'WebSocket egress is disabled in the screenshot sandbox.'
          });
        });
        await context.addInitScript(
          installNetworkEgressGuards,
          installNetworkEgressGuards.toString()
        );
        const page = await context.newPage();
        const allowedExtensionUrls = new Set(
          (params.allowedExtensionUrls || []).map((value) => new URL(value).href)
        );
        const allowedExtensionHosts = params.allowedExtensionHosts || {};
        await context.route('**/*', async (route) => {
          const request = route.request();
          const url = request.url();
          if (url.startsWith('data:') || url.startsWith('about:') || url.startsWith('blob:')) {
            return route.continue();
          }
          try {
            const parsed = new URL(url);
            if (
              request.method() !== 'GET' ||
              !allowedExtensionUrls.has(parsed.href)
            ) {
              return route.abort();
            }
            const hostKey = parsed.hostname
              .replace(/^\[|\]$/g, '')
              .replace(/\.$/, '')
              .toLowerCase();
            if (!Object.prototype.hasOwnProperty.call(allowedExtensionHosts, hostKey)) {
              return route.abort();
            }
            const pinnedAddress = allowedExtensionHosts[hostKey];
            if (!pinnedAddress) return route.abort();
            const response = await fetchPinnedExtensionResponse(
              parsed, pinnedAddress, request.headers()
            );
            return route.fulfill(response);
          } catch (_) {
            // Invalid URLs, redirects and network failures fail closed.
            return route.abort();
          }
        });
        await page.setContent('<!doctype html><html><body style="margin:0;background:#111"><div id="stage" style="width:480px;height:360px"></div><script>' + scaffCode + '</script></body></html>');
        await page.evaluate(async ({ b64, frames }) => {
          const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
          const scaffolding = new Scaffolding.Scaffolding();
          scaffolding.width = 480;
          scaffolding.height = 360;
          scaffolding.setup();
          scaffolding.appendTo(document.getElementById('stage'));
          await scaffolding.loadProject(raw.buffer);
          scaffolding.greenFlag();
          for (let i = 0; i < frames; i++) scaffolding.vm.runtime._step();
        }, { b64: projectB64, frames: Number(params.frames || 5) });
        await page.locator('#stage').screenshot({ path: params.outputPath });
      } finally {
        if (context) await context.close();
        await browser.close();
      }
      return { outputPath: params.outputPath };
    }
    default:
      throw new Error(`Unknown method: ${method}`);
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', async (line) => {
  if (!line.trim()) return;
  let req;
  try {
    req = JSON.parse(line);
  } catch (e) {
    process.stdout.write(JSON.stringify({ id: null, error: 'Invalid JSON request' }) + '\n');
    return;
  }
  try {
    const result = await handle(req.method, req.params);
    process.stdout.write(JSON.stringify({ id: req.id, result }) + '\n');
  } catch (e) {
    process.stdout.write(JSON.stringify({ id: req.id, error: String(e && e.stack ? e.message : e) }) + '\n');
  }
});
""".lstrip()


class NodeSidecarClient:
    """Lazy persistent JSON-RPC bridge to the local Node.js TurboWarp/PenguinMod sidecar."""

    def __init__(self, runtime_dir: Optional[str] = None) -> None:
        configured_runtime = (
            runtime_dir
            if runtime_dir is not None
            else os.environ.get("SCRATCH_MCP_RUNTIME_DIR")
        )
        self._runtime_dir_is_host_default = configured_runtime is None
        if configured_runtime is None:
            configured_runtime = SIDECAR_DEFAULT_DIR
        self.runtime_dir = pathlib.Path(configured_runtime).expanduser()
        if not self.runtime_dir.is_absolute():
            self.runtime_dir = pathlib.Path(os.path.abspath(self.runtime_dir))
        self._proc: Optional[subprocess.Popen[str]] = None
        self._stdout_lines: Optional[queue.Queue[Optional[str]]] = None
        self._stderr_file: Any = None
        self._lock = threading.Lock()
        self._req_id = 0

    def _runtime_child_path(self, name: str) -> pathlib.Path:
        """Resolve a fixed sidecar child and refuse symlink escapes from its root."""
        root = self.runtime_dir.expanduser()
        if not root.is_absolute():
            root = pathlib.Path(os.path.abspath(root))
        candidate = root / name
        try:
            resolved = candidate.resolve(strict=False)
            resolved.relative_to(root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise PermissionError(
                f"Runtime sidecar path '{candidate}' escapes or cannot be resolved "
                f"inside '{root}'."
            ) from exc
        return resolved

    def is_ready(self) -> bool:
        sidecar_path = self._runtime_child_path("sidecar.js")
        node_modules_path = self._runtime_child_path("node_modules")
        return (
            sidecar_path.is_file()
            and node_modules_path.is_dir()
            and shutil.which("node") is not None
        )

    def setup(self, *, install: bool = False, include_penguinmod: bool = False, include_packager: bool = True, include_scaffolding: bool = False) -> dict[str, Any]:
        """Prepare the host-managed runtime root before writing any sidecar files."""
        requested_root = self.runtime_dir.expanduser()
        if not requested_root.is_absolute():
            requested_root = pathlib.Path(os.path.abspath(requested_root))

        # The default app-data root is host-managed. Explicit paths must pass the
        # configured workspace policy before any directory is created.
        if not self._runtime_dir_is_host_default:
            requested_root = ensure_file_path(str(requested_root))
        self.runtime_dir = requested_root

        has_native_anchor = bool(
            _open_directory_anchor is not None
            and (
                (_descriptor_relative_io_available is not None and _descriptor_relative_io_available())
                or (
                    os.name == "nt"
                    and _native_windows_handle_io_available is not None
                    and _native_windows_handle_io_available()
                )
            )
        )
        anchor = None
        if has_native_anchor:
            anchor = _open_directory_anchor(
                requested_root,
                writable=True,
                create=True,
                create_mode=0o700,
            )
            self.runtime_dir = anchor.path
        else:
            mode = os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower()
            if mode == "strict":
                raise RuntimeError(
                    "Strict mode requires native no-follow directory creation for the runtime root."
                )
            # Compatibility fallback only when no native directory backend exists.
            self.runtime_dir.mkdir(parents=True, exist_ok=True)

        try:
            return self._setup_with_anchor(
                anchor,
                install=install,
                include_penguinmod=include_penguinmod,
                include_packager=include_packager,
                include_scaffolding=include_scaffolding,
            )
        finally:
            if anchor is not None:
                anchor.close()

    def _setup_with_anchor(
        self,
        anchor,
        *,
        install: bool,
        include_penguinmod: bool,
        include_packager: bool,
        include_scaffolding: bool,
    ) -> dict[str, Any]:
        # Lifecycle hooks remain disabled by default. Network-enabled
        # dependency acquisition is separated from offline hook execution:
        # bubblewrap on Linux and a no-capability AppContainer on Windows.
        allow_npm_lifecycle_scripts = (
            os.environ.get("SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS", "").strip() == "1"
        )
        npm_lifecycle_sandbox_mode = os.environ.get(
            "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX", ""
        ).strip().lower()
        if npm_lifecycle_sandbox_mode not in {"", "bubblewrap", "appcontainer"}:
            raise ValueError(
                "SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX must be unset, 'bubblewrap', or 'appcontainer'."
            )
        npm_lifecycle_sandbox_enabled = bool(
            install and allow_npm_lifecycle_scripts
            and npm_lifecycle_sandbox_mode in {"bubblewrap", "appcontainer"}
        )
        bubblewrap_executable = None
        node_executable = None
        windows_node_path = None
        windows_npm_root = None
        if npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "bubblewrap":
            if sys.platform != "linux":
                raise RuntimeError(
                    "The requested bubblewrap lifecycle sandbox is supported only on Linux."
                )
            if _build_linux_bubblewrap_command is None:
                raise RuntimeError(
                    "The Linux bubblewrap sandbox requires the complete Scratch MCP security package."
                )
            bubblewrap_executable = shutil.which("bwrap")
            if not bubblewrap_executable:
                raise RuntimeError(
                    "The npm lifecycle sandbox was requested, but bubblewrap (bwrap) "
                    "is not available. Lifecycle scripts were not run."
                )
            node_executable = shutil.which("node")
            if not node_executable:
                raise RuntimeError(
                    "The npm lifecycle sandbox requires Node.js on the host PATH."
                )
        elif npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "appcontainer":
            if sys.platform != "win32":
                raise RuntimeError(
                    "The AppContainer npm lifecycle sandbox is supported only on Windows."
                )
            if _run_windows_appcontainer_process is None:
                raise RuntimeError(
                    "The Windows AppContainer sandbox requires the complete Scratch MCP security package."
                )
            node_executable = shutil.which("node")
            npm_executable = shutil.which("npm")
            if not node_executable or not npm_executable:
                raise RuntimeError(
                    "The Windows AppContainer sandbox requires Node.js and npm on the host PATH."
                )
            try:
                windows_node_path = pathlib.Path(node_executable).resolve(strict=True)
                npm_command_path = pathlib.Path(npm_executable).resolve(strict=True)
                windows_node_modules = windows_node_path.parent / "node_modules"
                windows_npm_root = windows_node_modules / "npm"
                for runtime_directory in (windows_node_modules, windows_npm_root):
                    metadata = runtime_directory.lstat()
                    if (
                        stat_lib.S_ISLNK(metadata.st_mode)
                        or not stat_lib.S_ISDIR(metadata.st_mode)
                        or getattr(metadata, "st_file_attributes", 0) & 0x400
                    ):
                        raise RuntimeError(
                            "The Windows AppContainer npm toolchain must not contain "
                            "a symlink or reparse-point package directory."
                        )
                windows_npm_root = windows_npm_root.resolve(strict=True)
                windows_npm_cli = (windows_npm_root / "bin" / "npm-cli.js").resolve(strict=True)
                windows_npm_cli.relative_to(windows_npm_root)
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(
                    "The Windows AppContainer sandbox requires the standard Node.js "
                    "installation layout with node_modules/npm/bin/npm-cli.js."
                ) from exc
            if (
                not windows_node_path.is_file()
                or not npm_command_path.is_file()
                or npm_command_path.parent != windows_node_path.parent
                or not windows_npm_root.is_dir()
                or not windows_npm_cli.is_file()
            ):
                raise RuntimeError(
                    "The Windows AppContainer sandbox requires node.exe, npm.cmd, and "
                    "node_modules/npm/bin/npm-cli.js from the same Node.js installation."
                )

        # Authorize each generated/consumed child, not just the runtime root:
        # a pre-existing symlink must not redirect writes or npm into another tree.
        sidecar_path = self._runtime_child_path("sidecar.js")
        package_json = self._runtime_child_path("package.json")
        lock_path = self._runtime_child_path("package-lock.json")
        _node_modules_path = self._runtime_child_path("node_modules")
        with _atomic_runtime_child_stream(self.runtime_dir, "sidecar.js", anchor=anchor) as sidecar_stream:
            sidecar_stream.write(_NODE_SIDECAR_JS.encode("utf-8"))
        version_env = {
            "scratch-vm": "SCRATCH_MCP_SCRATCH_VM_VERSION",
            "penguinmod-vm": "SCRATCH_MCP_PENGUINMOD_VM_GIT_REF",
            "linkedom": "SCRATCH_MCP_LINKEDOM_VERSION",
            "@turbowarp/packager": "SCRATCH_MCP_PACKAGER_VERSION",
            "@turbowarp/scaffolding": "SCRATCH_MCP_SCAFFOLDING_VERSION",
            "playwright": "SCRATCH_MCP_PLAYWRIGHT_VERSION",
        }

        def _dep_version(package: str) -> str:
            configured = os.environ.get(version_env[package], "").strip()
            if package == "penguinmod-vm":
                if not configured:
                    return "latest"
                if not re.fullmatch(r"[0-9a-fA-F]{40}", configured):
                    raise ValueError(
                        "PenguinMod VM must be pinned to a full 40-character "
                        "commit SHA. Set SCRATCH_MCP_PENGUINMOD_VM_GIT_REF."
                    )
                return (
                    "git+https://github.com/PenguinMod/PenguinMod-Vm.git#"
                    + configured.lower()
                )
            return configured or "latest"

        deps: dict[str, str] = {"scratch-vm": _dep_version("scratch-vm")}
        if include_penguinmod:
            deps["penguinmod-vm"] = _dep_version("penguinmod-vm")
            deps["linkedom"] = _dep_version("linkedom")
        if include_packager:
            deps["@turbowarp/packager"] = _dep_version("@turbowarp/packager")
        if include_scaffolding:
            deps["@turbowarp/scaffolding"] = _dep_version("@turbowarp/scaffolding")
            deps["playwright"] = _dep_version("playwright")

        if install:
            semver_pin = r"[0-9]+[.][0-9]+[.][0-9]+(?:-[0-9A-Za-z.-]+)?(?:[+][0-9A-Za-z.-]+)?"

            def _is_exact_dependency_pin(name: str, version: str) -> bool:
                if name == "penguinmod-vm":
                    return bool(re.fullmatch(
                        r"git\+https://github[.]com/PenguinMod/PenguinMod-Vm[.]git#[0-9a-f]{40}",
                        version,
                    ))
                return bool(re.fullmatch(semver_pin, version))

            unpinned = {
                name: version for name, version in deps.items()
                if not _is_exact_dependency_pin(name, version)
            }
            if unpinned:
                required = ", ".join(f"{name}={version_env[name]}" for name in unpinned)
                raise ValueError(
                    "Reproducible installation requires exact registry version pins "
                    "and a full Git commit pin for the PenguinMod VM. "
                    f"Set these environment variables: {required}"
                )

        pkg = {
            "name": "scratch-mcp-runtime-sidecar",
            "private": True,
            "version": SERVER_VERSION,
            "dependencies": deps,
        }
        package_bytes = (json.dumps(pkg, indent=2) + chr(10)).encode("utf-8")
        with _atomic_runtime_child_stream(self.runtime_dir, "package.json", anchor=anchor) as package_stream:
            package_stream.write(package_bytes)

        result: dict[str, Any] = {
            "runtime_dir": str(self.runtime_dir),
            "sidecar_js": str(sidecar_path),
            "dependencies": deps,
            "exact_versions_required_for_install": True,
            "lockfile": str(lock_path),
            "lockfile_present": lock_path.is_file(),
            "reproducible": bool(lock_path.is_file() and all(v != "latest" for v in deps.values())),
            "node_available": shutil.which("node") is not None,
            "npm_installed": False,
            "npm_lifecycle_scripts_enabled": bool(install and allow_npm_lifecycle_scripts),
            "npm_lifecycle_scripts_policy": (
                "host_opt_in" if allow_npm_lifecycle_scripts else "disabled_by_default"
            ),
            "npm_lifecycle_scripts_sandboxed": npm_lifecycle_sandbox_enabled,
            "npm_lifecycle_scripts_sandbox_policy": (
                "linux_bubblewrap_network_isolated"
                if npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "bubblewrap"
                else "windows_appcontainer_network_isolated"
                if npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "appcontainer"
                else "same_identity_unsandboxed"
                if install and allow_npm_lifecycle_scripts
                else "configured_but_scripts_disabled"
                if npm_lifecycle_sandbox_mode in {"bubblewrap", "appcontainer"}
                else "not_requested"
            ),
        }
        if install:
            npm = shutil.which("npm")
            if not npm:
                raise RuntimeError("npm not found on PATH. Install Node.js 20+ first.")

            lockfile_present = False
            if anchor is not None and _open_file_in_directory is not None:
                try:
                    with _open_file_in_directory(anchor, "package-lock.json"):
                        lockfile_present = True
                except FileNotFoundError:
                    lockfile_present = False
            else:
                lockfile_present = lock_path.is_file()

            anchored_install = bool(
                anchor is not None
                and _create_temporary_directory_anchor is not None
                and _open_file_in_directory is not None
                and _remove_tree_in_directory is not None
                and _rename_directory_in_directory is not None
            )
            staging_name = None
            staging_anchor = None
            staging_context = None
            staging_path: pathlib.Path
            install_error = None
            try:
                if anchored_install:
                    staging_name, staging_anchor = _create_temporary_directory_anchor(
                        anchor, prefix=".scratch-mcp-npm-install-"
                    )
                    staging_path = staging_anchor.path
                    staging_cwd_kwargs = _runtime_subprocess_cwd_kwargs(
                        staging_path, staging_anchor
                    )
                    with _atomic_runtime_child_stream(
                        staging_path, "package.json", anchor=staging_anchor
                    ) as staging_package_stream:
                        staging_package_stream.write(package_bytes)
                    if lockfile_present:
                        with _open_file_in_directory(anchor, "package-lock.json") as existing_lock:
                            with _atomic_runtime_child_stream(
                                staging_path, "package-lock.json", anchor=staging_anchor
                            ) as staged_lock:
                                shutil.copyfileobj(existing_lock, staged_lock, 1024 * 1024)
                else:
                    # Compatibility-only fallback for platforms without native
                    # directory anchors. Strict mode has already failed closed
                    # while authorizing/opening the runtime root or subprocess cwd.
                    staging_context = tempfile.TemporaryDirectory(
                        prefix=".scratch-mcp-npm-install-", dir=str(self.runtime_dir)
                    )
                    staging_path = pathlib.Path(staging_context.name)
                    (staging_path / "package.json").write_bytes(package_bytes)
                    if lockfile_present:
                        shutil.copyfile(lock_path, staging_path / "package-lock.json")
                    staging_cwd_kwargs = {"cwd": str(staging_path)}

                sandbox_command = None
                sandbox_pass_fds: tuple[int, ...] = ()
                if npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "bubblewrap":
                    if (
                        not anchored_install
                        or staging_anchor is None
                        or staging_anchor.descriptor is None
                    ):
                        raise RuntimeError(
                            "Bubblewrap lifecycle execution requires a retained POSIX "
                            "staging-directory descriptor; no pathname fallback is allowed."
                        )
                    try:
                        sandbox_command, sandbox_pass_fds = _build_linux_bubblewrap_command(
                            bubblewrap_executable=bubblewrap_executable,
                            npm_executable=npm,
                            node_executable=node_executable,
                            staging_descriptor=staging_anchor.descriptor,
                        )
                    except _ProcessSandboxError as exc:
                        raise RuntimeError(
                            f"Cannot configure the requested npm lifecycle sandbox: {exc}"
                        ) from exc

                if not lockfile_present:
                    lock_cmd = [
                        npm, "install", "--package-lock-only", "--ignore-scripts",
                        "--no-audit", "--no-fund",
                    ]
                    lock_result = subprocess.run(
                        lock_cmd, **staging_cwd_kwargs, capture_output=True, text=True,
                        timeout=300, close_fds=True, shell=False,
                    )
                    if lock_result.returncode != 0:
                        raise RuntimeError(
                            f"npm lockfile generation failed:\n{lock_result.stderr[-1500:]}"
                        )
                    if anchored_install:
                        with _open_file_in_directory(
                            staging_anchor, "package-lock.json"
                        ) as generated_lock:
                            with _atomic_runtime_child_stream(
                                self.runtime_dir, "package-lock.json", anchor=anchor
                            ) as published_lock:
                                shutil.copyfileobj(generated_lock, published_lock, 1024 * 1024)
                    else:
                        generated_lock = staging_path / "package-lock.json"
                        with generated_lock.open("rb") as source_stream:
                            with _atomic_runtime_child_stream(
                                self.runtime_dir, "package-lock.json", anchor=anchor
                            ) as published_lock:
                                shutil.copyfileobj(source_stream, published_lock, 1024 * 1024)
                    lockfile_present = True

                # npm ci now builds the complete dependency tree away from the
                # live runtime root. Its cwd is tied to the private staging
                # directory; it reads the staged lockfile and writes only into
                # the staged node_modules child.
                npm_ci_command = [npm, "ci", "--no-audit", "--no-fund"]
                if not allow_npm_lifecycle_scripts or npm_lifecycle_sandbox_enabled:
                    # In bubblewrap mode, dependency acquisition remains
                    # network-enabled but script-free. Hooks run in a separate
                    # offline namespace after npm ci has unpacked the packages.
                    npm_ci_command.append("--ignore-scripts")
                proc = subprocess.run(
                    npm_ci_command,
                    **staging_cwd_kwargs, capture_output=True, text=True,
                    timeout=900, close_fds=True, shell=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"npm ci failed:\n{proc.stderr[-1500:]}")
                staged_modules = staging_path / "node_modules"
                if not staged_modules.is_dir() or staged_modules.is_symlink():
                    raise RuntimeError(
                        "npm ci completed without producing an ordinary node_modules directory."
                    )

                if npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "bubblewrap":
                    assert sandbox_command is not None
                    lifecycle_proc = subprocess.run(
                        sandbox_command,
                        capture_output=True,
                        text=True,
                        timeout=900,
                        close_fds=True,
                        shell=False,
                        pass_fds=sandbox_pass_fds,
                    )
                    if lifecycle_proc.returncode != 0:
                        raise RuntimeError(
                            "npm lifecycle scripts failed inside the Linux bubblewrap sandbox:\\n"
                            f"{lifecycle_proc.stderr[-1500:]}"
                        )
                    # Report the script phase's output as the overall install summary.
                    proc = lifecycle_proc
                elif npm_lifecycle_sandbox_enabled and npm_lifecycle_sandbox_mode == "appcontainer":
                    if (
                        not anchored_install
                        or staging_anchor is None
                        or _open_directory_anchor is None
                        or windows_node_path is None
                        or windows_npm_root is None
                        or _run_windows_appcontainer_process is None
                    ):
                        raise RuntimeError(
                            "The Windows AppContainer sandbox requires retained staging "
                            "and directory handles; no pathname fallback is allowed."
                        )

                    toolchain_anchor = _open_directory_anchor(
                        staging_path / "toolchain",
                        writable=True,
                        create=True,
                        create_mode=0o700,
                    )
                    try:
                        toolchain_path = toolchain_anchor.path

                        # Grant read/execute access to the exact trusted Node
                        # runtime files in place. Avoid copying the large hosted
                        # Node executable; the AppContainer receives no directory
                        # listing or write access to the host toolcache.
                        node_runtime_files = []
                        for source in windows_node_path.parent.iterdir():
                            try:
                                metadata = source.lstat()
                            except OSError as exc:
                                raise RuntimeError(
                                    f"Cannot inspect the Node runtime entry {source.name}."
                                ) from exc
                            if (
                                stat_lib.S_ISLNK(metadata.st_mode)
                                or getattr(metadata, "st_file_attributes", 0) & 0x400
                            ):
                                raise RuntimeError(
                                    f"Refusing a reparse-point Node runtime entry: {source.name}"
                                )
                            if stat_lib.S_ISREG(metadata.st_mode):
                                node_runtime_files.append(str(source))

                        copied_npm_root = toolchain_path / "npm-package"
                        copied_npm_cli = copied_npm_root / "bin" / "npm-cli.js"
                        if (
                            copied_npm_root.exists()
                            or str(windows_node_path) not in node_runtime_files
                        ):
                            raise RuntimeError(
                                "The AppContainer Node/npm runtime inputs are incomplete."
                            )

                        try:
                            lifecycle_proc = _run_windows_appcontainer_process(
                                executable=str(windows_node_path),
                                arguments=[
                                    str(copied_npm_cli),
                                    "rebuild",
                                    "--offline",
                                    "--no-audit",
                                    "--no-fund",
                                ],
                                working_directory=str(staging_path),
                                readable_directories=[
                                    str(staging_path),
                                    str(windows_node_path.parent),
                                ],
                                writable_directories=[str(staged_modules)],
                                readable_files=[
                                    str(staging_path / "package.json"),
                                    str(staging_path / "package-lock.json"),
                                    *node_runtime_files,
                                ],
                                read_only_directory_copies=[
                                    (str(windows_npm_root), str(copied_npm_root)),
                                ],
                                timeout=900,
                            )
                        except _ProcessSandboxError as exc:
                            raise RuntimeError(
                                "Cannot configure the requested Windows AppContainer "
                                f"npm lifecycle sandbox: {exc}"
                            ) from exc
                    finally:
                        toolchain_anchor.close()

                    if lifecycle_proc.returncode != 0:
                        raise RuntimeError(
                            "npm lifecycle scripts failed inside the Windows AppContainer "
                            "sandbox:\\n"
                            f"{lifecycle_proc.stderr[-1500:]}"
                        )
                    # Report the AppContainer hook phase as the install summary.
                    proc = lifecycle_proc

                if anchored_install:
                    # Retire the old tree without following a raced child link,
                    # then publish the completed staged directory through the
                    # retained runtime-root handle. A reparse/symlink at the
                    # final name causes fail-closed cleanup rather than npm
                    # writing through it.
                    _remove_tree_in_directory(
                        self.runtime_dir,
                        "node_modules",
                        anchor=anchor,
                        missing_ok=True,
                        close_anchor=False,
                    )
                    _rename_directory_in_directory(
                        staging_anchor,
                        "node_modules",
                        anchor,
                        "node_modules",
                    )
                else:
                    live_modules = self.runtime_dir / "node_modules"
                    if live_modules.is_symlink():
                        raise _PathPolicyError(
                            "Refusing to replace a node_modules symlink on the compatibility fallback."
                        )
                    if live_modules.exists():
                        shutil.rmtree(live_modules)
                    os.replace(str(staged_modules), str(live_modules))
            except BaseException as exc:
                install_error = exc
                raise
            finally:
                if staging_anchor is not None:
                    staging_anchor.close()
                if staging_name is not None and anchor is not None:
                    try:
                        _remove_tree_in_directory(
                            self.runtime_dir,
                            staging_name,
                            anchor=anchor,
                            missing_ok=True,
                            close_anchor=False,
                        )
                    except Exception as cleanup_error:
                        if install_error is None:
                            raise
                        if hasattr(install_error, "add_note"):
                            install_error.add_note(
                                f"NPM installation staging cleanup also failed: {cleanup_error}"
                            )
                        LOG.warning(
                            "NPM installation staging cleanup failed after installation error: %s",
                            cleanup_error,
                            exc_info=True,
                        )
                if staging_context is not None:
                    try:
                        staging_context.cleanup()
                    except Exception as cleanup_error:
                        if install_error is None:
                            raise
                        if hasattr(install_error, "add_note"):
                            install_error.add_note(
                                f"NPM compatibility staging cleanup also failed: {cleanup_error}"
                            )
            result["npm_installed"] = True
            result["npm_summary"] = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "ok"
            result["lockfile_present"] = lockfile_present
            result["reproducible"] = bool(lockfile_present)
        return result

    def _read_stdout(self, proc: subprocess.Popen[str], lines: queue.Queue[Optional[str]]) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    def _stderr_tail(self) -> str:
        if self._stderr_file is None:
            return ""
        try:
            self._stderr_file.flush()
            self._stderr_file.seek(0, os.SEEK_END)
            end = self._stderr_file.tell()
            self._stderr_file.seek(max(0, end - 2000), os.SEEK_SET)
            return self._stderr_file.read()
        except (OSError, ValueError):
            return ""

    def _stop_process(self) -> None:
        proc = self._proc
        self._proc = None
        self._stdout_lines = None
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if self._stderr_file is not None:
            try:
                self._stderr_file.close()
            except OSError:
                pass
            self._stderr_file = None

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._proc is not None or self._stderr_file is not None:
            self._stop_process()
        node = shutil.which("node")
        if not node:
            raise RuntimeError("Node.js not found on PATH. Use engine='builtin' or install Node.js 20+.")

        anchor = None
        has_native_anchor = bool(
            _open_directory_anchor is not None
            and (
                (_descriptor_relative_io_available is not None and _descriptor_relative_io_available())
                or (
                    os.name == "nt"
                    and _native_windows_handle_io_available is not None
                    and _native_windows_handle_io_available()
                )
            )
        )
        if has_native_anchor:
            anchor = _open_directory_anchor(self.runtime_dir, writable=False)
        elif os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy").strip().lower() == "strict":
            raise RuntimeError(
                "Strict workspace mode requires native no-follow directory handles for Node startup."
            )
        try:
            sidecar = self._runtime_child_path("sidecar.js")
            node_modules_path = self._runtime_child_path("node_modules")
            if not sidecar.is_file() or not node_modules_path.is_dir():
                raise RuntimeError(f"Sidecar dependencies are not installed at {self.runtime_dir}. Call vm_setup_sidecar(install=True) first.")
            self._stderr_file = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
            self._stdout_lines = queue.Queue()
            cwd_kwargs = (
                _runtime_subprocess_cwd_kwargs(self.runtime_dir, anchor)
                if anchor is not None
                else {"cwd": str(self.runtime_dir)}
            )
            self._proc = subprocess.Popen(
                [node, "sidecar.js"] if anchor is not None else [node, str(sidecar)],
                **cwd_kwargs,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr_file,
                text=True,
                bufsize=1,
                close_fds=True,
                shell=False,
            )
        finally:
            if anchor is not None:
                anchor.close()
        threading.Thread(
            target=self._read_stdout, args=(self._proc, self._stdout_lines),
            name="scratch-mcp-sidecar-reader", daemon=True,
        ).start()

    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> Any:
        with self._lock:
            self._ensure_started()
            assert self._proc and self._proc.stdin and self._stdout_lines is not None
            self._req_id += 1
            rid = self._req_id
            payload = json.dumps({"id": rid, "method": method, "params": params or {}}, separators=(",", ":"))
            try:
                self._proc.stdin.write(payload + chr(10))
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._stop_process()
                raise RuntimeError("Node sidecar stdin closed unexpectedly.") from exc
            try:
                timeout = float(os.environ.get("SCRATCH_MCP_SIDECAR_TIMEOUT_SECONDS", "60"))
                timeout = max(1.0, min(timeout, 900.0))
                line = self._stdout_lines.get(timeout=timeout)
            except queue.Empty as exc:
                self._stop_process()
                raise TimeoutError(f"Node sidecar request {method!r} exceeded {timeout:g}s.") from exc
            if line is None:
                err_tail = self._stderr_tail()
                self._stop_process()
                raise RuntimeError(f"Node sidecar exited without a response. stderr={err_tail[-1500:]}")
            try:
                resp = json.loads(line)
            except json.JSONDecodeError as exc:
                err_tail = self._stderr_tail()
                self._stop_process()
                raise RuntimeError(f"Node sidecar returned invalid JSON-RPC output. stderr={err_tail[-1000:]}") from exc
            if not isinstance(resp, dict):
                self._stop_process()
                raise RuntimeError("Node sidecar returned a non-object JSON-RPC response.")
            if resp.get("id") != rid:
                self._stop_process()
                raise RuntimeError(f"Node sidecar response ID mismatch: expected {rid}, got {resp.get('id')!r}.")
            if resp.get("error"):
                raise RuntimeError(f"Node sidecar error ({method}): {resp['error']}")
            return resp.get("result")

    def close(self) -> None:
        with self._lock:
            self._stop_process()
            if getattr(self, "_stderr_file", None) is not None:
                try:
                    self._stderr_file.close()
                except OSError:
                    pass
                self._stderr_file = None


# ---------------------------------------------------------------------------

# Runtime sessions are keyed by authenticated owner and canonical project path.
# Process-level objects remain only as CLI/self-test fallbacks. MCP tool calls
# bind a per-owner/project session through ContextVar.
@dataclass
class RuntimeSession:
    owner_scope: str
    project_path: Optional[str]
    builtin_vm: BuiltinScratchVM
    node_sidecar: NodeSidecarClient
    active_vm_engine: str = "builtin"
    lock: Any = dc_field(default_factory=threading.RLock)
    last_used: float = dc_field(default_factory=time.monotonic)

    def close(self) -> None:
        self.node_sidecar.close()


def _normalize_runtime_owner_scope(owner_scope: str) -> str:
    """Validate an internal, trusted owner scope before using it as a registry key."""
    if not isinstance(owner_scope, str) or not owner_scope or len(owner_scope) > 512:
        raise ValueError("Invalid internal runtime owner scope.")
    return owner_scope


_RUNTIME_SESSIONS_LOCK = threading.RLock()
_RUNTIME_SESSIONS: dict[tuple[str, Optional[str]], RuntimeSession] = {}
_ACTIVE_RUNTIME_PROJECTS: dict[str, str] = {}
_RUNTIME_DIRS_BY_OWNER: dict[str, str] = {}
_RUNTIME_SESSION_TTL_SECONDS = 2 * 60 * 60
_RUNTIME_SESSION_MAXIMUM = 128
_CURRENT_RUNTIME_SESSION: contextvars.ContextVar[Optional[RuntimeSession]] = (
    contextvars.ContextVar("scratch_mcp_runtime_session", default=None)
)

_DEFAULT_BUILTIN_VM = BuiltinScratchVM()
_DEFAULT_NODE_SIDECAR = NodeSidecarClient()
_DEFAULT_ACTIVE_VM_ENGINE = "builtin"


def _normalize_transaction_owner_scope(owner_scope: str) -> str:
    """Validate and normalize an opaque, already-authenticated owner identifier."""
    if not isinstance(owner_scope, str) or not owner_scope.strip():
        raise ValueError("A non-empty authenticated owner scope is required.")
    normalized = owner_scope.strip()
    if len(normalized) > 512:
        raise ValueError("Owner scope exceeds the supported length.")
    return normalized


def _canonical_runtime_project_path(project_path: Optional[str]) -> Optional[str]:
    if project_path is None:
        return None
    authorized = ensure_file_path(project_path)
    canonical = pathlib.Path(authorized).resolve(strict=True)
    if not canonical.is_file():
        raise ValueError(f"Runtime project path is not a regular file: {canonical}")
    return os.path.normcase(str(canonical))


def _close_runtime_sessions(sessions: list[RuntimeSession]) -> None:
    for session in sessions:
        try:
            session.close()
        except Exception:
            LOG.warning(
                "Could not close a retired runtime session for %s",
                session.project_path,
                exc_info=True,
            )


def _prune_runtime_sessions(*, reserve_slot: bool = False) -> None:
    """Retire expired/overflow sessions without closing one in active use."""
    now = time.monotonic()
    retired: list[RuntimeSession] = []
    with _RUNTIME_SESSIONS_LOCK:
        maximum = _RUNTIME_SESSION_MAXIMUM - (1 if reserve_slot else 0)
        ranked = sorted(_RUNTIME_SESSIONS.items(), key=lambda item: item[1].last_used)
        expired_keys = [
            key for key, session in ranked
            if now - session.last_used > _RUNTIME_SESSION_TTL_SECONDS
        ]
        candidate_keys = list(expired_keys)
        remaining_count = len(ranked) - len(expired_keys)
        overflow = max(0, remaining_count - maximum)
        candidate_keys.extend(
            key for key, _session in ranked
            if key not in expired_keys
        )
        retired_keys: set[tuple[str, Optional[str]]] = set()
        for key in candidate_keys:
            session = _RUNTIME_SESSIONS.get(key)
            if session is None:
                continue
            should_retire = key in expired_keys or overflow > 0
            if not should_retire or not session.lock.acquire(blocking=False):
                continue
            try:
                if _RUNTIME_SESSIONS.get(key) is not session:
                    continue
                _RUNTIME_SESSIONS.pop(key, None)
                owner, project = key
                if _ACTIVE_RUNTIME_PROJECTS.get(owner) == project:
                    _ACTIVE_RUNTIME_PROJECTS.pop(owner, None)
                retired.append(session)
                retired_keys.add(key)
                if key not in expired_keys:
                    overflow -= 1
            finally:
                session.lock.release()
            if overflow <= 0 and all(
                candidate not in _RUNTIME_SESSIONS
                for candidate in expired_keys
            ):
                break
    _close_runtime_sessions(retired)


def _get_runtime_session(
    owner_scope: str,
    project_path: Optional[str],
) -> RuntimeSession:
    owner = _normalize_runtime_owner_scope(owner_scope)
    canonical_path = _canonical_runtime_project_path(project_path)
    key = (owner, canonical_path)
    _prune_runtime_sessions(reserve_slot=True)
    with _RUNTIME_SESSIONS_LOCK:
        session = _RUNTIME_SESSIONS.get(key)
        if session is not None:
            session.last_used = time.monotonic()
            return session
        runtime_dir = _RUNTIME_DIRS_BY_OWNER.get(owner)
        session = RuntimeSession(
            owner_scope=owner,
            project_path=canonical_path,
            builtin_vm=BuiltinScratchVM(),
            node_sidecar=NodeSidecarClient(runtime_dir),
        )
        _RUNTIME_SESSIONS[key] = session
        return session


def _activate_runtime_session(session: RuntimeSession) -> None:
    if session.project_path is None:
        raise RuntimeError("A runtime setup session cannot become the active project session.")
    with _RUNTIME_SESSIONS_LOCK:
        key = (session.owner_scope, session.project_path)
        if _RUNTIME_SESSIONS.get(key) is not session:
            raise RuntimeError("Runtime session is no longer registered.")
        _ACTIVE_RUNTIME_PROJECTS[session.owner_scope] = session.project_path
        session.last_used = time.monotonic()


def _get_active_runtime_session(owner_scope: str) -> RuntimeSession:
    owner = _normalize_runtime_owner_scope(owner_scope)
    _prune_runtime_sessions()
    with _RUNTIME_SESSIONS_LOCK:
        project_path = _ACTIVE_RUNTIME_PROJECTS.get(owner)
        session = _RUNTIME_SESSIONS.get((owner, project_path)) if project_path else None
        if session is None:
            raise RuntimeError(
                "No VM project is active for this client. Call vm_load before using VM controls."
            )
        session.last_used = time.monotonic()
        return session


def _get_optional_active_runtime_session(owner_scope: str) -> Optional[RuntimeSession]:
    try:
        return _get_active_runtime_session(owner_scope)
    except RuntimeError:
        return None


def _discard_runtime_session(
    owner_scope: str,
    project_path: Optional[str],
) -> None:
    """Close and remove one session; safe to call repeatedly, including after project deletion."""
    owner = _normalize_transaction_owner_scope(owner_scope)
    canonical_path = (
        None if project_path is None
        else os.path.normcase(str(pathlib.Path(project_path).resolve()))
    )
    key = (owner, canonical_path)
    with _RUNTIME_SESSIONS_LOCK:
        session = _RUNTIME_SESSIONS.get(key)
        if session is None or not session.lock.acquire(blocking=False):
            return
        _RUNTIME_SESSIONS.pop(key, None)
        if _ACTIVE_RUNTIME_PROJECTS.get(owner) == canonical_path:
            _ACTIVE_RUNTIME_PROJECTS.pop(owner, None)
        if canonical_path is None and not any(
            existing_owner == owner
            for existing_owner, _ in _RUNTIME_SESSIONS
        ):
            _RUNTIME_DIRS_BY_OWNER.pop(owner, None)
    try:
        _close_runtime_sessions([session])
    finally:
        session.lock.release()


def _close_all_runtime_sessions() -> None:
    """Close every owner/project sidecar during server shutdown."""
    with _RUNTIME_SESSIONS_LOCK:
        sessions = list(_RUNTIME_SESSIONS.values())
        _RUNTIME_SESSIONS.clear()
        _ACTIVE_RUNTIME_PROJECTS.clear()
        _RUNTIME_DIRS_BY_OWNER.clear()
    for session in sessions:
        with session.lock:
            _close_runtime_sessions([session])


@contextlib.contextmanager
def _bind_runtime_session(session: RuntimeSession):
    token = _CURRENT_RUNTIME_SESSION.set(session)
    try:
        with session.lock:
            key = (session.owner_scope, session.project_path)
            with _RUNTIME_SESSIONS_LOCK:
                if _RUNTIME_SESSIONS.get(key) is not session:
                    raise RuntimeError(
                        "Runtime session has been retired or replaced."
                    )
                session.last_used = time.monotonic()
            yield session
    finally:
        _CURRENT_RUNTIME_SESSION.reset(token)


@contextlib.contextmanager
def _runtime_session_context(
    context: Any,
    *,
    project_path: Optional[str] = None,
    activate: bool = False,
    setup_session: bool = False,
    transport: Optional[str] = None,
):
    """Bind a request to its active project, a named project, or setup session."""
    owner = _request_owner_scope(context, transport=transport)
    if setup_session:
        if project_path is not None:
            raise ValueError("A setup runtime session cannot be bound to a project path.")
        session = _get_runtime_session(owner, None)
    elif project_path is None:
        session = _get_active_runtime_session(owner)
    else:
        session = _get_runtime_session(owner, project_path)
    with _bind_runtime_session(session):
        yield session
        if activate:
            # Publish the active project only after the VM load/setup body
            # completes successfully. A failed load leaves the previous
            # active session untouched.
            _activate_runtime_session(session)


@contextlib.contextmanager
def _project_edit_runtime_context(
    context: Any,
    *,
    path: Optional[str],
    transaction_id: Optional[str],
    transport: Optional[str] = None,
):
    owner = _request_owner_scope(context, transport=transport)
    project_path = path
    if project_path is None:
        if not transaction_id:
            raise ValueError("A project path or transaction ID is required.")
        transaction = _edit_get(transaction_id, owner_scope=owner)
        project_path = transaction["original_path"]
    with _runtime_session_context(
        context, project_path=project_path, transport=transport
    ):
        yield


def _current_runtime_session() -> Optional[RuntimeSession]:
    return _CURRENT_RUNTIME_SESSION.get()


def _current_active_vm_engine() -> str:
    session = _current_runtime_session()
    return session.active_vm_engine if session is not None else _DEFAULT_ACTIVE_VM_ENGINE


def _set_active_vm_engine(engine: str) -> None:
    global _DEFAULT_ACTIVE_VM_ENGINE
    session = _current_runtime_session()
    if session is not None:
        session.active_vm_engine = str(engine)
    else:
        _DEFAULT_ACTIVE_VM_ENGINE = str(engine)


class _RuntimeComponentProxy:
    __slots__ = ("_component_name", "_fallback")

    def __init__(self, component_name: str, fallback: Any) -> None:
        object.__setattr__(self, "_component_name", component_name)
        object.__setattr__(self, "_fallback", fallback)

    def _target(self) -> Any:
        session = _current_runtime_session()
        if session is not None:
            return getattr(session, self._component_name)
        return self._fallback

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("_component_name", "_fallback"):
            object.__setattr__(self, name, value)
            return
        setattr(self._target(), name, value)

    def __repr__(self) -> str:
        return repr(self._target())


class _ActiveVMEngineProxy:
    def __str__(self) -> str:
        return _current_active_vm_engine()

    def __repr__(self) -> str:
        return repr(_current_active_vm_engine())

    def __eq__(self, other: Any) -> bool:
        return _current_active_vm_engine() == other

    def __ne__(self, other: Any) -> bool:
        return _current_active_vm_engine() != other

    def __format__(self, spec: str) -> str:
        return format(_current_active_vm_engine(), spec)


# Compatibility names route through the request-local runtime binding.
BUILTIN_VM = _RuntimeComponentProxy("builtin_vm", _DEFAULT_BUILTIN_VM)
NODE_SIDECAR = _RuntimeComponentProxy("node_sidecar", _DEFAULT_NODE_SIDECAR)
ACTIVE_VM_ENGINE = _ActiveVMEngineProxy()



# ---------------------------------------------------------------------------
# Core Tool Implementation Functions (shared by MCP tools & --self-test)
# ---------------------------------------------------------------------------
def _impl_server_status(runtime_session: Optional[RuntimeSession] = None) -> dict[str, Any]:
    return {
        "server": SERVER_NAME,
        "version": SERVER_VERSION,
        "mode": "standalone-single-file",
        "active_vm_engine": (
            runtime_session.active_vm_engine
            if runtime_session is not None else _current_active_vm_engine()
        ),
        "node_available": shutil.which("node") is not None,
        "node_sidecar_ready": (
            runtime_session.node_sidecar.is_ready()
            if runtime_session is not None else _DEFAULT_NODE_SIDECAR.is_ready()
        ),
        "goboscript_available": shutil.which("goboscript") is not None,
        "sb2gs_available": shutil.which("sb2gs") is not None,
        "security_modules_available": _V5_SECURITY_AVAILABLE,
        "project_index_available": _v5_build_project_index is not None,
        "pseudocode_renderer_available": _v5_BuiltinPseudocodeRenderer is not None,
        "semantic_diff_available": _v5_semantic_diff is not None,
        "similarity_engine_available": _v5_similarity is not None,
        "archive_validation_available": _validate_archive_infos is not None,
        "extension_url_validation_available": _validate_extension_url is not None,
        "path_security": _path_policy_status() if _path_policy_status is not None else {
            "mode": os.environ.get("SCRATCH_MCP_PATH_MODE", "legacy"),
            "enforced": False,
            "module_unavailable": _V5_SECURITY_IMPORT_ERROR,
        },
    }


def _impl_project_create(
    path: str,
    stage_name: str = "Stage",
    with_starter_sprite: bool = True,
    sprite_name: str = "Sprite1",
    overwrite: bool = False,
) -> dict[str, Any]:
    p = ensure_file_path(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"File already exists: {p}. Pass overwrite=True to replace.")
    bg_bytes = DEFAULT_WHITE_BACKDROP_SVG.encode("utf-8")
    bg_id = md5_hex(bg_bytes)
    assets: dict[str, bytes] = {f"{bg_id}.svg": bg_bytes}

    stage: dict[str, Any] = {
        "isStage": True,
        "name": stage_name,
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": {},
        "comments": {},
        "currentCostume": 0,
        "costumes": [{
            "name": "backdrop1",
            "bitmapResolution": 1,
            "dataFormat": "svg",
            "assetId": bg_id,
            "md5ext": f"{bg_id}.svg",
            "rotationCenterX": 240,
            "rotationCenterY": 180,
        }],
        "sounds": [],
        "volume": 100,
        "layerOrder": 0,
        "tempo": 60,
        "videoTransparency": 50,
        "videoState": "on",
        "textToSpeechLanguage": None,
    }
    targets = [stage]
    if with_starter_sprite:
        sp_bytes = DEFAULT_SPRITE_SVG.encode("utf-8")
        sp_id = md5_hex(sp_bytes)
        assets[f"{sp_id}.svg"] = sp_bytes
        targets.append({
            "isStage": False,
            "name": sprite_name,
            "variables": {},
            "lists": {},
            "broadcasts": {},
            "blocks": {},
            "comments": {},
            "currentCostume": 0,
            "costumes": [{
                "name": "costume1",
                "bitmapResolution": 1,
                "dataFormat": "svg",
                "assetId": sp_id,
                "md5ext": f"{sp_id}.svg",
                "rotationCenterX": 40,
                "rotationCenterY": 40,
            }],
            "sounds": [],
            "volume": 100,
            "layerOrder": 1,
            "visible": True,
            "x": 0,
            "y": 0,
            "size": 100,
            "direction": 90,
            "draggable": False,
            "rotationStyle": "all around",
        })

    project = {
        "targets": targets,
        "monitors": [],
        "extensions": [],
        "meta": {"semver": "3.0.0", "vm": "2.3.0", "agent": f"{SERVER_NAME}/{SERVER_VERSION}"},
    }
    return ProjectStore.save_atomic(str(p), project, assets, create_backup=False)


def _impl_project_inspect(path: str, include_code: bool = False) -> str:
    data, assets = ProjectStore.load(path)
    targets = data.get("targets", [])
    sprites = [t for t in targets if not t.get("isStage")]
    extensions = [_friendly_ext_name(e) for e in (data.get("extensions") or [])]
    broadcasts = sorted({b for t in targets for b in (t.get("broadcasts") or {}).values()})
    if not include_code:
        return json.dumps({
            "sprite_count": len(sprites),
            "has_stage": any(t.get("isStage") for t in targets),
            "extensions": extensions,
            "custom_extension_urls": data.get("extensionURLs") or {},
            "broadcasts": broadcasts,
            "variable_count": sum(len(t.get("variables") or {}) for t in targets),
            "list_count": sum(len(t.get("lists") or {}) for t in targets),
            "block_count": sum(len(t.get("blocks") or {}) for t in targets),
            "monitor_count": len(data.get("monitors") or []),
            "asset_count": len(assets),
            "twconfig": _read_twconfig(data),
        }, indent=2)

    return _build_project_report(path, data, assets, export_format="md", include_code=True, embed_thumbnails=False)["content"]


def _build_project_report(
    path: str,
    data: dict[str, Any],
    assets: dict[str, bytes],
    *,
    export_format: str = "md",
    include_code: bool = True,
    embed_thumbnails: bool = False,
) -> dict[str, Any]:
    """Generate Markdown (with TOC), plain text, or dark-mode HTML project report."""
    renderer = BuiltinPseudocodeRenderer(data)
    targets = data.get("targets", [])
    stage = next((t for t in targets if t.get("isStage")), None)
    sprites = [t for t in targets if not t.get("isStage")]
    ordered = ([stage] if stage else []) + sprites
    extensions = [_friendly_ext_name(e) for e in (data.get("extensions") or [])]
    broadcasts = sorted({b for t in targets for b in (t.get("broadcasts") or {}).values()})
    name = pathlib.Path(path).stem

    headings = [f"Stage ({t.get('name', 'Stage')})" if t.get("isStage") else f"Sprite: {t.get('name', '?')}" for t in ordered]
    slugs = _unique_slugs(headings)

    lines = [
        f"# Scratch Project Report: {name}",
        "",
        "## Project Overview",
        f"- **Sprites:** {len(sprites)}",
        f"- **Extensions used:** {', '.join(extensions) if extensions else 'none'}",
        f"- **Broadcasts:** {', '.join(broadcasts) if broadcasts else 'none'}",
        "",
        "## Table of Contents",
    ]
    for h, s in zip(headings, slugs):
        lines.append(f"- [{h}](#{s})")
    lines.append("")

    html_sections: list[str] = []
    for t, heading, slug in zip(ordered, headings, slugs):
        lines.append(f"## {heading}")
        meta_items: list[str] = []
        if not t.get("isStage"):
            pos_str = (
                f"Position: x={t.get('x', 0)}, y={t.get('y', 0)} · "
                f"Size: {t.get('size', 100)}% · Visible: {'yes' if t.get('visible', True) else 'no'} · "
                f"Rotation: {t.get('rotationStyle', 'all around')}"
            )
            lines.append(f"- **Properties:** {pos_str}")
            meta_items.append(pos_str)
        vars_str = ", ".join(
            f"{v[0]} = {_format_scalar(v[1])}" for v in (t.get("variables") or {}).values() if isinstance(v, list) and len(v) >= 2
        ) or "none"
        lists_parts = []
        for l in (t.get("lists") or {}).values():
            if isinstance(l, list) and len(l) >= 2:
                shown = [_format_scalar(v) for v in (l[1][:8] if isinstance(l[1], list) else [])]
                if isinstance(l[1], list) and len(l[1]) > 8:
                    shown.append("\u2026")
                lists_parts.append(f"{l[0]} = [{', '.join(shown)}]")
        lists_str = "; ".join(lists_parts) or "none"
        cos_entries = t.get("costumes") or []
        snd_entries = t.get("sounds") or []
        lines.append(f"- **Variables:** {vars_str}")
        lines.append(f"- **Lists:** {lists_str}")
        lines.append(f"- **Costumes/Backdrops:** {', '.join(c.get('name', '?') for c in cos_entries) or 'none'}")
        lines.append(f"- **Sounds:** {', '.join(s.get('name', '?') for s in snd_entries) or 'none'}")

        code = renderer.render_target(t, include_header=False) if include_code else ""
        if include_code:
            if code:
                fence = _fence_for(code)
                lines.extend(["", f"{fence}text", code, fence, ""])
            else:
                lines.extend(["", "_No scripts on this target._", ""])

        if export_format == "html":
            thumbs_html = ""
            if embed_thumbnails and cos_entries:
                tcards = []
                for c in cos_entries[:12]:
                    md5ext = c.get("md5ext") or f"{c.get('assetId')}.{c.get('dataFormat')}"
                    ext = str(c.get("dataFormat", "")).lower()
                    mime = IMG_MIME_BY_EXT.get(ext)
                    raw = assets.get(md5ext)
                    if mime and raw:
                        b64 = base64.b64encode(raw).decode("ascii")
                        tcards.append(
                            f"<figure class='thumb'><img src='data:{mime};base64,{b64}' alt='{html_lib.escape(c.get('name', ''))}'>"
                            f"<figcaption>{html_lib.escape(c.get('name', '?'))}</figcaption></figure>"
                        )
                if tcards:
                    thumbs_html = f"<div class='thumbs'>{''.join(tcards)}</div>"
            esc = html_lib.escape
            code_block = f"<pre>{esc(code)}</pre>" if code else ("<p class='dim'>No scripts on this target.</p>" if include_code else "")
            html_sections.append(
                f"<section id='{esc(slug)}' class='card'><h2>{esc(heading)}</h2>"
                + "".join(f"<p class='meta'>{esc(m)}</p>" for m in meta_items)
                + f"<p class='meta'><b>Variables:</b> {esc(vars_str)}</p>"
                + f"<p class='meta'><b>Lists:</b> {esc(lists_str)}</p>"
                + f"<p class='meta'><b>Sounds:</b> {esc(', '.join(s.get('name', '?') for s in snd_entries) or 'none')}</p>"
                + thumbs_html + code_block + "</section>"
            )

    md_text = _sanitize_text("\n".join(lines).rstrip() + "\n")
    if export_format == "txt":
        return {"format": "txt", "content": re.sub(r"[#*_`]+", "", md_text)}
    if export_format == "html":
        esc = html_lib.escape
        toc_links = "".join(f"<a href='#{esc(s)}'>{esc(h)}</a>" for h, s in zip(headings, slugs))
        html_doc = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<title>Scratch Report: {esc(name)}</title><style>"
            ":root{color-scheme:dark;--bg:#0B0E11;--card:#14191F;--border:#252E38;--text:#E7ECEF;--dim:#9BA5AE;--accent:#3ED9C0}"
            "body{margin:0;padding:28px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--text)}"
            "h1{margin:0 0 8px}.toc{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 22px}"
            ".toc a{color:var(--accent);text-decoration:none;background:var(--card);border:1px solid var(--border);padding:4px 10px;border-radius:99px;font-size:12px}"
            ".card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px 18px;margin-bottom:14px}"
            ".meta{font-size:13px;color:var(--dim);margin:4px 0}.dim{color:var(--dim);font-style:italic}"
            ".thumbs{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}"
            ".thumb{margin:0;background:#0A0D10;border:1px solid var(--border);border-radius:8px;padding:6px;width:92px;text-align:center}"
            ".thumb img{max-width:76px;max-height:60px;object-fit:contain;display:block;margin:0 auto 4px}"
            ".thumb figcaption{font-size:11px;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
            "pre{background:#0A0D10;border:1px solid var(--border);border-radius:8px;padding:12px;overflow:auto;font-family:ui-monospace,Consolas,monospace;font-size:12px}"
            f"</style></head><body><h1>Scratch Project Report: {esc(name)}</h1>"
            f"<p class='meta'><b>Sprites:</b> {len(sprites)} · <b>Extensions:</b> {esc(', '.join(extensions) or 'none')} · "
            f"<b>Broadcasts:</b> {esc(', '.join(broadcasts) or 'none')}</p>"
            f"<nav class='toc'>{toc_links}</nav>{''.join(html_sections)}</body></html>"
        )
        return {"format": "html", "content": _sanitize_text(html_doc)}
    return {"format": "md", "content": md_text}


def _impl_project_report_export(
    path: str,
    output_path: Optional[str] = None,
    export_format: str = "md",
    include_code: bool = True,
    embed_thumbnails: bool = True,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    fmt = export_format.lower()
    if fmt not in ("md", "txt", "html"):
        raise ValueError("export_format must be 'md', 'txt', or 'html'.")
    built = _build_project_report(path, data, assets, export_format=fmt, include_code=include_code, embed_thumbnails=embed_thumbnails)
    if output_path:
        dest = ensure_file_path(output_path)
        with _atomic_output_stream(dest) as output_stream:
            output_stream.write(built["content"].encode("utf-8"))
        return {"format": fmt, "output_path": str(dest), "chars": len(built["content"])}
    return {"format": fmt, "content": built["content"], "chars": len(built["content"])}


def _impl_project_read_code(path: str, target_name: Optional[str] = None) -> str:
    data, _ = ProjectStore.load(path)
    return BuiltinPseudocodeRenderer(data).render_project(target_name=target_name)


def _impl_project_diff(path_a: str, path_b: str, output_format: str = "json") -> str:
    pa, pb = str(ensure_file_path(path_a)), str(ensure_file_path(path_b))
    diffs, summary = _builtin_diff_projects(pa, pb)
    fmt = output_format.lower()
    if fmt == "html":
        return _render_diff_html(
            "ScratchDiff Report",
            f"{pathlib.Path(pa).name} \u2192 {pathlib.Path(pb).name}",
            summary, diffs,
        )
    if fmt in ("text", "md", "markdown"):
        sigils = {"added": "+", "removed": "-", "modified": "~", "moved": "<->", "info": "i"}
        out = [f"# ScratchDiff: {pathlib.Path(pa).name} -> {pathlib.Path(pb).name}" if fmt != "text" else f"ScratchDiff Report\n  A: {pathlib.Path(pa).name}\n  B: {pathlib.Path(pb).name}"]
        if summary["identical"]:
            out.append("  No visible differences.")
        else:
            out.append(f"  {summary['total']} visible diff(s): +{summary['added']} -{summary['removed']} ~{summary['modified']} (moved: {summary['moved']}, info: {summary['info']})")
        for d in diffs:
            out.append(f"  [{sigils.get(d['kind'], '?')}] ({d['target']}) {d['title']}")
            if d["detail"]:
                out.append(f"      {d['detail']}")
            if d["diff_lines"]:
                if fmt != "text":
                    out.append("```diff")
                for dl in d["diff_lines"]:
                    out.append(f"{dl['change']} {dl['text']}" if fmt != "text" else f"      {dl['change']} {dl['text']}")
                if fmt != "text":
                    out.append("```")
        return "\n".join(out)
    return json.dumps({"file_a": pathlib.Path(pa).name, "file_b": pathlib.Path(pb).name, "summary": summary, "differences": diffs}, indent=2, ensure_ascii=False)


def _validate_project_filename_pattern(pattern: str) -> None:
    """Keep folder-scan globs within one directory entry name."""
    if (
        not isinstance(pattern, str)
        or not pattern
        or "\x00" in pattern
        or pattern in {".", ".."}
        or "/" in pattern
        or "\\" in pattern
        or pathlib.Path(pattern).is_absolute()
        or pathlib.PureWindowsPath(pattern).is_absolute()
        or pathlib.PureWindowsPath(pattern).drive
    ):
        raise ValueError(
            "pattern must be a filename-only glob (for example '*.sb3'); "
            "use recursive=True to include subdirectories."
        )


def _path_is_link_or_junction(path: pathlib.Path) -> bool:
    """Return true for filesystem redirections without following them.

    Inspect lstat metadata first so Windows name-surrogate reparse points
    (including junctions) are detected on Python versions before 3.12, which
    do not expose Path.is_junction().
    """
    try:
        metadata = path.lstat()
        if stat_lib.S_ISLNK(metadata.st_mode):
            return True
        reparse_attribute = getattr(stat_lib, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if getattr(metadata, "st_file_attributes", 0) & reparse_attribute:
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def _collect_project_files(
    root: pathlib.Path,
    pattern: str,
    recursive: bool,
) -> dict[str, pathlib.Path]:
    """Collect regular project files without traversing or returning escapes.

    The scanner deliberately treats the selected folder as a boundary even in
    legacy/warn modes. Directory symlinks and Windows junctions are never
    descended; matching file paths are independently authorized before any
    file-type check or later project read.
    """
    _validate_project_filename_pattern(pattern)
    authorized_root = ensure_file_path(str(root))
    if not authorized_root.is_dir():
        raise ValueError(f"Folder not found: {authorized_root}")

    collected: dict[str, pathlib.Path] = {}
    for current, dirnames, filenames in os.walk(
        authorized_root, topdown=True, followlinks=False
    ):
        current_path = pathlib.Path(current)
        try:
            current_authorized = ensure_file_path(str(current_path))
            current_authorized.relative_to(authorized_root)
            if not current_authorized.is_dir():
                dirnames[:] = []
                continue
        except (OSError, RuntimeError, ValueError):
            dirnames[:] = []
            continue

        if recursive:
            safe_directories = []
            for name in sorted(dirnames):
                candidate_dir = current_path / name
                if _path_is_link_or_junction(candidate_dir):
                    continue
                try:
                    authorized_dir = ensure_file_path(str(candidate_dir))
                    authorized_dir.relative_to(authorized_root)
                    if authorized_dir.is_dir():
                        safe_directories.append(name)
                except (OSError, RuntimeError, ValueError):
                    continue
            dirnames[:] = safe_directories
        else:
            dirnames[:] = []

        for name in sorted(filenames):
            if not fnmatch.fnmatchcase(name, pattern):
                continue
            candidate = current_path / name
            if _path_is_link_or_junction(candidate):
                continue
            try:
                authorized_file = ensure_file_path(str(candidate))
                relative = authorized_file.relative_to(authorized_root)
                if authorized_file.is_file():
                    collected[str(candidate.relative_to(authorized_root))] = authorized_file
            except (OSError, RuntimeError, ValueError):
                continue

    return dict(sorted(collected.items()))


def _impl_project_diff_batch(folder_a: str, folder_b: str, pattern: str = "*.sb3", recursive: bool = False) -> dict[str, Any]:
    da, db = ensure_file_path(folder_a), ensure_file_path(folder_b)
    if not da.is_dir() or not db.is_dir():
        raise ValueError("Both folder_a and folder_b must be existing directories.")

    map_a = _collect_project_files(da, pattern, recursive)
    map_b = _collect_project_files(db, pattern, recursive)
    results = []
    for rel in sorted(set(map_a) | set(map_b)):
        if rel not in map_a:
            results.append({"file": rel, "status": "only_in_b"})
        elif rel not in map_b:
            results.append({"file": rel, "status": "only_in_a"})
        else:
            try:
                _, summary = _builtin_diff_projects(str(map_a[rel]), str(map_b[rel]))
                results.append({"file": rel, "status": "identical" if summary["identical"] else "changed", "summary": summary})
            except Exception as exc:
                results.append({"file": rel, "status": "error", "error": str(exc)})
    return {
        "folder_a": str(da), "folder_b": str(db),
        "total": len(results),
        "changed": sum(1 for r in results if r["status"] == "changed"),
        "identical": sum(1 for r in results if r["status"] == "identical"),
        "results": results,
    }



def _format_similarity_report(
    root: pathlib.Path,
    threshold: float,
    load_errors: dict[str, str],
    scores: list[dict[str, Any]],
    output_format: str,
) -> str:
    fmt = output_format.lower()
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["file_a", "file_b", "code_similarity_pct", "asset_similarity_pct", "overall_pct", "flagged"])
        for s in scores:
            w.writerow([s["file_a"], s["file_b"], f"{s['code_similarity']*100:.1f}", f"{s['asset_similarity']*100:.1f}", f"{s['overall']*100:.1f}", "yes" if s["flagged"] else ""])
        return buf.getvalue()
    if fmt == "text":
        lines = [f"ScratchDiff Similarity Check ({root.name}), threshold={threshold*100:.0f}%"]
        for s in scores:
            mk = "!!" if s["flagged"] else "  "
            lines.append(f"  {mk} {s['file_a']} <-> {s['file_b']}  overall={s['overall']*100:5.1f}% (code={s['code_similarity']*100:5.1f}%, assets={s['asset_similarity']*100:5.1f}%)")
        return "\n".join(lines)
    if fmt == "html":
        esc = html_lib.escape
        rows = []
        for s in scores:
            cls = "flag" if s["flagged"] else "ok"
            pct = round(s["overall"] * 100, 1)
            rows.append(
                f"<tr class='{cls}'><td>{esc(s['file_a'])}</td><td>{esc(s['file_b'])}</td>"
                f"<td>{s['code_similarity']*100:.1f}%</td><td>{s['asset_similarity']*100:.1f}%</td>"
                f"<td><div class='bar'><span style='width:{min(100.0, pct)}%'></span></div> <b>{pct:.1f}%</b></td>"
                f"<td>{'FLAGGED' if s['flagged'] else 'ok'}</td></tr>"
            )
        body = "".join(rows) or "<tr><td colspan='6'>Fewer than two matching projects found.</td></tr>"
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<title>Similarity Report — {esc(root.name)}</title><style>"
            ":root{color-scheme:dark;--bg:#0B0E11;--panel:#14191F;--border:#252E38;--text:#E7ECEF;--dim:#9BA5AE;--flag:#F16565;--ok:#3ED9C0}"
            "body{margin:0;padding:28px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--text)}"
            "table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--border);border-radius:10px;overflow:hidden}"
            "th,td{padding:10px 12px;border-bottom:1px solid var(--border);text-align:left;font-size:13px}"
            "th{color:var(--dim);font-size:11px;text-transform:uppercase}"
            "tr.flag td:last-child{color:var(--flag);font-weight:700}"
            "tr.ok td:last-child{color:var(--ok)}"
            ".bar{display:inline-block;width:90px;height:8px;background:#0A0D10;border-radius:99px;vertical-align:middle;overflow:hidden;margin-right:6px}"
            ".bar span{display:block;height:100%;background:var(--ok)}tr.flag .bar span{background:var(--flag)}"
            f"</style></head><body><h1>Scratch Similarity Check: {esc(root.name)}</h1>"
            f"<p style='color:var(--dim)'>Threshold: {threshold*100:.0f}% · Pairs: {len(scores)} · Flagged: {sum(1 for s in scores if s['flagged'])}</p>"
            "<table><thead><tr><th>Project A</th><th>Project B</th><th>Code</th><th>Assets</th><th>Overall</th><th>Status</th></tr></thead>"
            f"<tbody>{body}</tbody></table></body></html>"
        )
    return json.dumps({"folder": str(root), "threshold": threshold, "pair_count": len(scores), "flagged_count": sum(1 for s in scores if s["flagged"]), "load_errors": load_errors, "pairs": scores}, indent=2)



def _legacy_impl_project_similarity(
    folder: str,
    threshold: float = SIMILARITY_DEFAULT_THRESHOLD,
    exclude_template: Optional[str] = None,
    pattern: str = "*.sb3",
    recursive: bool = False,
    output_format: str = "json",
) -> str:
    """Compare every project in `folder` against every other for code + asset overlap."""
    root = ensure_file_path(folder)
    if not root.is_dir():
        raise ValueError(f"Folder not found: {root}")
    files = _collect_project_files(root, pattern, recursive)

    excl_hashes: set[str] = set()
    excl_texts: list[str] = []
    excl_assets: set[str] = set()
    if exclude_template:
        tpl_raw, _ = ProjectStore.load(exclude_template)
        tpl = _extract_diff_project(tpl_raw)
        for t in tpl["targets"].values():
            excl_assets.update(c["key"] for c in t.costumes.values())
            excl_assets.update(s["key"] for s in t.sounds.values())
            for sc in t.scripts:
                body = "\n".join(sc.lines[1:]).strip()
                if body:
                    excl_hashes.add(md5_hex(body.encode("utf-8")))
                    excl_texts.append(body)

    fps: list[tuple[str, list[tuple[str, int]], set[str]]] = []
    load_errors: dict[str, str] = {}
    for rel, fp in files.items():
        try:
            raw, _ = ProjectStore.load(str(fp))
            proj = _extract_diff_project(raw)
            scripts_fp: list[tuple[str, int]] = []
            assets_fp: set[str] = set()
            for t in proj["targets"].values():
                assets_fp.update(c["key"] for c in t.costumes.values())
                assets_fp.update(s["key"] for s in t.sounds.values())
                for sc in t.scripts:
                    body = "\n".join(sc.lines[1:]).strip()
                    if not body:
                        continue
                    if md5_hex(body.encode("utf-8")) in excl_hashes:
                        continue
                    if any(
                        difflib.SequenceMatcher(None, body, et, autojunk=False).quick_ratio() >= TEMPLATE_MATCH_THRESHOLD
                        and difflib.SequenceMatcher(None, body, et, autojunk=False).ratio() >= TEMPLATE_MATCH_THRESHOLD
                        for et in excl_texts
                    ):
                        continue
                    scripts_fp.append((body, max(sc.block_count, 1)))
            assets_fp -= excl_assets
            fps.append((rel, scripts_fp, assets_fp))
        except Exception as exc:
            load_errors[rel] = str(exc)

    def _code_sim(sa: list[tuple[str, int]], sb: list[tuple[str, int]]) -> float:
        wa = sum(w for _, w in sa)
        wb = sum(w for _, w in sb)
        if not sa or not sb or (wa + wb) == 0:
            return 0.0
        by_a: dict[str, list[int]] = defaultdict(list)
        by_b: dict[str, list[int]] = defaultdict(list)
        for i, (txt, _) in enumerate(sa):
            by_a[md5_hex(txt.encode("utf-8"))].append(i)
        for j, (txt, _) in enumerate(sb):
            by_b[md5_hex(txt.encode("utf-8"))].append(j)
        used_a: set[int] = set()
        used_b: set[int] = set()
        shared = 0.0
        for h, ia_list in by_a.items():
            ib_list = by_b.get(h)
            while ia_list and ib_list:
                i, j = ia_list.pop(), ib_list.pop()
                used_a.add(i)
                used_b.add(j)
                shared += (sa[i][1] + sb[j][1]) / 2.0
        rem_a = [i for i in range(len(sa)) if i not in used_a]
        rem_b = [j for j in range(len(sb)) if j not in used_b]
        if rem_a and rem_b:
            cands = []
            sm = difflib.SequenceMatcher(None, "", "", autojunk=False)
            for j in rem_b:
                sm.set_seq2(sb[j][0])
                for i in rem_a:
                    sm.set_seq1(sa[i][0])
                    if sm.quick_ratio() >= SIMILARITY_QUICK_RATIO_FLOOR:
                        r = sm.ratio()
                        if r >= SIMILARITY_QUICK_RATIO_FLOOR:
                            cands.append((r, i, j))
            cands.sort(key=lambda t: -t[0])
            for r, i, j in cands:
                if i in used_a or j in used_b:
                    continue
                used_a.add(i)
                used_b.add(j)
                shared += r * (sa[i][1] + sb[j][1]) / 2.0
        return min(1.0, (2.0 * shared) / (wa + wb))

    scores = []
    for i in range(len(fps)):
        for j in range(i + 1, len(fps)):
            na, sa, aa = fps[i]
            nb, sb, ab = fps[j]
            cs = _code_sim(sa, sb)
            asset_union = len(aa | ab)
            asim = (len(aa & ab) / asset_union) if asset_union else 0.0
            overall = CODE_SIMILARITY_WEIGHT * cs + ASSET_SIMILARITY_WEIGHT * asim if asset_union else cs
            scores.append({
                "file_a": na, "file_b": nb,
                "code_similarity": round(cs, 4),
                "asset_similarity": round(asim, 4),
                "overall": round(overall, 4),
                "flagged": overall >= threshold,
            })
    scores.sort(key=lambda s: -s["overall"])

    return _format_similarity_report(root, threshold, load_errors, scores, output_format)



def _impl_project_similarity(
    folder: str,
    threshold: float = SIMILARITY_DEFAULT_THRESHOLD,
    exclude_template: Optional[str] = None,
    pattern: str = "*.sb3",
    recursive: bool = False,
    output_format: str = "json",
) -> str:
    """Compare every project in a folder using the modular fingerprint engine."""
    if _v5_similarity is None:
        return _legacy_impl_project_similarity(
            folder, threshold, exclude_template, pattern, recursive, output_format,
        )

    root = ensure_file_path(folder)
    if not root.is_dir():
        raise ValueError(f"Folder not found: {root}")
    files = _collect_project_files(root, pattern, recursive)

    exclusions = _v5_similarity.EMPTY_TEMPLATE_EXCLUSIONS
    if exclude_template:
        template_raw, _ = ProjectStore.load(exclude_template)
        template_project = _extract_diff_project(template_raw)
        exclusions = _v5_similarity.build_template_exclusions(template_project)

    fingerprints = []
    load_errors: dict[str, str] = {}
    for relative_name, file_path in files.items():
        try:
            raw_project, _ = ProjectStore.load(str(file_path))
            extracted_project = _extract_diff_project(raw_project)
            fingerprints.append(_v5_similarity.fingerprint_project(
                relative_name,
                extracted_project,
                exclusions,
                template_match_threshold=TEMPLATE_MATCH_THRESHOLD,
            ))
        except Exception as exc:
            load_errors[relative_name] = str(exc)

    scores = _v5_similarity.compare_fingerprints(
        fingerprints,
        threshold,
        code_weight=CODE_SIMILARITY_WEIGHT,
        asset_weight=ASSET_SIMILARITY_WEIGHT,
        quick_ratio_floor=SIMILARITY_QUICK_RATIO_FLOOR,
    )
    return _format_similarity_report(root, threshold, load_errors, scores, output_format)



def _scan_project_refs(data: dict[str, Any]) -> dict[str, Any]:
    """Scan all targets to collect variable/list/broadcast/custom/asset refs and dead blocks."""
    stage = ProjectStore.find_stage(data)
    defined_vars: dict[str, dict[str, Any]] = {}
    defined_lists: dict[str, dict[str, Any]] = {}
    defined_broadcasts: dict[str, str] = dict(stage.get("broadcasts") or {})
    used_var_ids: set[str] = set()
    written_var_ids: set[str] = set()
    read_var_ids: set[str] = set()
    used_list_ids: set[str] = set()
    sent_broadcasts: set[str] = set()
    received_broadcasts: set[str] = set()
    custom_defs: dict[tuple[str, str], int] = {}
    custom_calls: list[dict[str, Any]] = []
    orphan_blocks: list[tuple[str, str]] = []
    asset_warnings: list[str] = []

    for t in data.get("targets", []):
        tn = t.get("name", "?")
        for vid, v in (t.get("variables") or {}).items():
            if isinstance(v, list) and len(v) >= 2:
                defined_vars[vid] = {"target": tn, "name": v[0], "value": v[1], "cloud": bool(v[2]) if len(v) > 2 else False}
        for lid, l in (t.get("lists") or {}).items():
            if isinstance(l, list) and len(l) >= 2:
                defined_lists[lid] = {"target": tn, "name": l[0], "length": len(l[1]) if isinstance(l[1], list) else 0}

    for m in data.get("monitors") or []:
        mid = m.get("id")
        if mid in defined_vars and m.get("visible"):
            used_var_ids.add(mid)
        if mid in defined_lists and m.get("visible"):
            used_list_ids.add(mid)

    def _find_var_id(name: str, target: dict[str, Any]) -> Optional[str]:
        for scope in (target, stage):
            for vid, v in (scope.get("variables") or {}).items():
                if isinstance(v, list) and v and v[0] == name:
                    return vid
        return None

    def _find_list_id(name: str, target: dict[str, Any]) -> Optional[str]:
        for scope in (target, stage):
            for lid, l in (scope.get("lists") or {}).items():
                if isinstance(l, list) and l and l[0] == name:
                    return lid
        return None

    for t in data.get("targets", []):
        tn = t.get("name", "?")
        blocks = t.get("blocks") or {}
        cos_names = {c.get("name") for c in (t.get("costumes") or [])}
        bg_names = {c.get("name") for c in (stage.get("costumes") or [])}
        snd_names = {s.get("name") for s in (t.get("sounds") or [])}

        # Reachability from topLevel blocks
        reachable: set[str] = set()
        stack = [bid for bid, b in blocks.items() if isinstance(b, dict) and b.get("topLevel")]
        while stack:
            bid = stack.pop()
            if bid in reachable or bid not in blocks:
                continue
            b = blocks[bid]
            if not isinstance(b, dict):
                continue
            reachable.add(bid)
            if b.get("next"):
                stack.append(b["next"])
            for inp in (b.get("inputs") or {}).values():
                if isinstance(inp, list):
                    for slot in inp[1:]:
                        if isinstance(slot, str):
                            stack.append(slot)
        for bid, b in blocks.items():
            if isinstance(b, dict) and bid not in reachable:
                orphan_blocks.append((tn, bid))

        # Block semantics scan
        for bid, b in blocks.items():
            if not isinstance(b, dict):
                continue
            op = b.get("opcode", "")
            fields = b.get("fields") or {}
            inputs = b.get("inputs") or {}

            if "VARIABLE" in fields and isinstance(fields["VARIABLE"], list):
                fv = fields["VARIABLE"]
                vid = fv[1] if len(fv) > 1 and fv[1] in defined_vars else _find_var_id(str(fv[0]), t)
                if vid:
                    used_var_ids.add(vid)
                    if op in ("data_setvariableto", "data_changevariableby", "control_for_each"):
                        written_var_ids.add(vid)
                    else:
                        read_var_ids.add(vid)
            if "LIST" in fields and isinstance(fields["LIST"], list):
                fl = fields["LIST"]
                lid = fl[1] if len(fl) > 1 and fl[1] in defined_lists else _find_list_id(str(fl[0]), t)
                if lid:
                    used_list_ids.add(lid)
            if op == "event_whenbroadcastreceived" and "BROADCAST_OPTION" in fields:
                received_broadcasts.add(str(fields["BROADCAST_OPTION"][0]))
            if op in ("event_broadcast", "event_broadcastandwait"):
                bi = inputs.get("BROADCAST_INPUT")
                if isinstance(bi, list) and len(bi) >= 2 and isinstance(bi[1], list) and bi[1][0] == 11:
                    sent_broadcasts.add(str(bi[1][1]))

            # Inline primitives inside inputs
            for inp in inputs.values():
                if not isinstance(inp, list):
                    continue
                for slot in inp[1:]:
                    if isinstance(slot, list) and len(slot) >= 2:
                        if slot[0] == 12:
                            vid = slot[2] if len(slot) > 2 and slot[2] in defined_vars else _find_var_id(str(slot[1]), t)
                            if vid:
                                used_var_ids.add(vid)
                                read_var_ids.add(vid)
                        elif slot[0] == 13:
                            lid = slot[2] if len(slot) > 2 and slot[2] in defined_lists else _find_list_id(str(slot[1]), t)
                            if lid:
                                used_list_ids.add(lid)
                        elif slot[0] == 11 and op in ("event_broadcast", "event_broadcastandwait"):
                            sent_broadcasts.add(str(slot[1]))

            # Custom block defs & calls
            if op == "procedures_prototype":
                mut = b.get("mutation") or {}
                pc = mut.get("proccode", "")
                aids = json.loads(mut["argumentids"]) if isinstance(mut.get("argumentids"), str) else (mut.get("argumentids") or [])
                custom_defs[(tn, pc)] = len(aids)
            elif op == "procedures_call":
                mut = b.get("mutation") or {}
                pc = mut.get("proccode", "")
                aids = json.loads(mut["argumentids"]) if isinstance(mut.get("argumentids"), str) else (mut.get("argumentids") or [])
                custom_calls.append({"target": tn, "block_id": bid, "proccode": pc, "arg_count": len(aids)})

            # Static menu asset validation
            def _menu_literal(input_name: str, menu_field: str) -> Optional[str]:
                ie = inputs.get(input_name)
                if isinstance(ie, list) and len(ie) >= 2 and isinstance(ie[1], str):
                    mb = blocks.get(ie[1])
                    if isinstance(mb, dict) and mb.get("shadow"):
                        fv = (mb.get("fields") or {}).get(menu_field)
                        if isinstance(fv, list) and fv:
                            return str(fv[0])
                return None

            if op == "looks_switchcostumeto":
                cv = _menu_literal("COSTUME", "COSTUME")
                if cv and cv not in cos_names and not cv.isdigit():
                    asset_warnings.append(f"{tn}.{bid}: costume '{cv}' does not exist.")
            elif op in ("looks_switchbackdropto", "looks_switchbackdroptoandwait"):
                bv = _menu_literal("BACKDROP", "BACKDROP")
                if bv and bv not in bg_names and bv not in ("next backdrop", "previous backdrop", "random backdrop") and not bv.isdigit():
                    asset_warnings.append(f"{tn}.{bid}: backdrop '{bv}' does not exist.")
            elif op in ("sound_play", "sound_playuntildone"):
                sv = _menu_literal("SOUND_MENU", "SOUND_MENU")
                if sv and sv not in snd_names:
                    asset_warnings.append(f"{tn}.{bid}: sound '{sv}' does not exist.")

    return {
        "defined_vars": defined_vars,
        "defined_lists": defined_lists,
        "defined_broadcasts": defined_broadcasts,
        "used_var_ids": used_var_ids,
        "written_var_ids": written_var_ids,
        "read_var_ids": read_var_ids,
        "used_list_ids": used_list_ids,
        "sent_broadcasts": sent_broadcasts,
        "received_broadcasts": received_broadcasts,
        "custom_defs": custom_defs,
        "custom_calls": custom_calls,
        "orphan_blocks": orphan_blocks,
        "asset_warnings": asset_warnings,
    }


def _impl_project_clean(
    path: str,
    var_threshold: int = DEFAULT_VAR_THRESHOLD,
    list_threshold: int = DEFAULT_LIST_THRESHOLD,
    apply: bool = False,
    output_path: Optional[str] = None,
    prune_orphaned_assets: bool = False,
    prune_orphan_blocks: bool = False,
    prune_unused_state: bool = False,
    strip_comments: bool = False,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    before_bytes = ensure_file_path(path).stat().st_size
    findings = _builtin_analyse_project(data, var_threshold, list_threshold)
    extra_preview: dict[str, Any] = {}
    used_assets = ProjectStore.referenced_assets(data)
    orphaned_assets = sorted(set(assets.keys()) - used_assets)
    refs = _scan_project_refs(data) if (prune_orphan_blocks or prune_unused_state) else None

    if prune_orphaned_assets:
        extra_preview["orphaned_assets"] = orphaned_assets
    if prune_orphan_blocks and refs is not None:
        extra_preview["orphan_blocks"] = [{"target": t, "block_id": b} for t, b in refs["orphan_blocks"]]
    if prune_unused_state and refs is not None:
        extra_preview["unused_variables"] = [v["name"] for vid, v in refs["defined_vars"].items() if vid not in refs["used_var_ids"] and not v["cloud"]]
        extra_preview["unused_lists"] = [l["name"] for lid, l in refs["defined_lists"].items() if lid not in refs["used_list_ids"]]
        extra_preview["unused_broadcasts"] = [bn for bn in refs["defined_broadcasts"].values() if bn not in refs["sent_broadcasts"] and bn not in refs["received_broadcasts"]]
    if strip_comments:
        extra_preview["comments_to_strip"] = sum(
            1 for t in data.get("targets", [])
            for c in (t.get("comments") or {}).values()
            if isinstance(c, dict) and TWCONFIG_MARKER not in c.get("text", "")
        )

    has_extra = any(bool(v) for v in extra_preview.values())
    if not apply:
        return {"applied": False, "before_bytes": before_bytes, "would_clear": findings, "count": len(findings), "extra_cleanup": extra_preview}

    cleaned, log_lines = _builtin_clean_project(data, var_threshold, list_threshold)
    if prune_orphan_blocks and refs is not None:
        for tn, bid in refs["orphan_blocks"]:
            t = ProjectStore.find_target(cleaned, tn)
            if bid in (t.get("blocks") or {}):
                del t["blocks"][bid]
                log_lines.append(f"  [ORPHAN] removed unreachable block '{bid}' on {tn}")
    if prune_unused_state and refs is not None:
        for t in cleaned.get("targets", []):
            vdict = t.get("variables") or {}
            for vid in list(vdict.keys()):
                if vid in refs["defined_vars"] and vid not in refs["used_var_ids"] and not refs["defined_vars"][vid]["cloud"]:
                    log_lines.append(f"  [UNUSED VAR] '{refs['defined_vars'][vid]['name']}' on {t['name']}")
                    del vdict[vid]
                    cleaned["monitors"] = [m for m in (cleaned.get("monitors") or []) if m.get("id") != vid]
            ldict = t.get("lists") or {}
            for lid in list(ldict.keys()):
                if lid in refs["defined_lists"] and lid not in refs["used_list_ids"]:
                    log_lines.append(f"  [UNUSED LIST] '{refs['defined_lists'][lid]['name']}' on {t['name']}")
                    del ldict[lid]
                    cleaned["monitors"] = [m for m in (cleaned.get("monitors") or []) if m.get("id") != lid]
        stage = ProjectStore.find_stage(cleaned)
        bdict = stage.get("broadcasts") or {}
        for bid, bn in list(bdict.items()):
            if bn not in refs["sent_broadcasts"] and bn not in refs["received_broadcasts"]:
                log_lines.append(f"  [UNUSED BROADCAST] '{bn}'")
                del bdict[bid]
    if strip_comments:
        stripped = 0
        for t in cleaned.get("targets", []):
            cdict = t.get("comments") or {}
            for cid in list(cdict.keys()):
                c = cdict[cid]
                if isinstance(c, dict) and TWCONFIG_MARKER not in c.get("text", ""):
                    del cdict[cid]
                    stripped += 1
        if stripped:
            log_lines.append(f"  [COMMENTS] stripped {stripped} comment(s) (preserved // _twconfig_)")
    if prune_orphaned_assets and orphaned_assets:
        log_lines.append(f"  [ASSETS] pruned {len(orphaned_assets)} unreferenced archive asset(s)")

    if not log_lines and not has_extra:
        return {"applied": False, "output_path": None, "before_bytes": before_bytes, "changes": [], "message": "Nothing exceeded thresholds or cleanup rules."}
    if output_path:
        dest = output_path
    else:
        p = ensure_file_path(path)
        dest = str(p.with_name(f"{p.stem}{CLEAN_OUTPUT_SUFFIX}{p.suffix}"))
    save_info = ProjectStore.save_atomic(dest, cleaned, assets, create_backup=True, prune_unused_assets=prune_orphaned_assets)
    after_bytes = save_info["size_bytes"]
    saved_bytes = before_bytes - after_bytes
    return {
        "applied": True,
        "output_path": save_info["path"],
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "saved_bytes": saved_bytes,
        "saved_pct": round((saved_bytes / before_bytes) * 100, 2) if before_bytes > 0 else 0.0,
        "changes": log_lines,
        "save_info": save_info,
    }


def _impl_target_manage(
    path: str,
    action: str,
    name: Optional[str] = None,
    new_name: Optional[str] = None,
    props: Optional[dict[str, Any]] = None,
    index: Optional[int] = None,
) -> dict[str, Any]:
    """Create, inspect, duplicate, rename, delete, update, or reorder Stage/sprite targets."""
    data, assets = ProjectStore.load(path)
    targets = data.setdefault("targets", [])

    if action == "list":
        return {
            "targets": [
                {
                    "name": t.get("name"),
                    "isStage": bool(t.get("isStage")),
                    "layerOrder": t.get("layerOrder"),
                    "block_count": len(t.get("blocks") or {}),
                    "costume_count": len(t.get("costumes") or []),
                    "sound_count": len(t.get("sounds") or []),
                    "variable_count": len(t.get("variables") or {}),
                    "list_count": len(t.get("lists") or {}),
                }
                for t in targets
            ]
        }
    if action == "get":
        if not name:
            raise ValueError("'name' required for get.")
        t = ProjectStore.find_target(data, name)
        return {k: v for k, v in t.items() if k != "blocks"} | {"block_count": len(t.get("blocks") or {})}
    if action == "create":
        if not name:
            raise ValueError("'name' required for create.")
        if any(t.get("name") == name for t in targets):
            raise ValueError(f"Target '{name}' already exists.")
        sp_bytes = DEFAULT_SPRITE_SVG.encode("utf-8")
        sp_id = md5_hex(sp_bytes)
        md5ext = f"{sp_id}.svg"
        assets[md5ext] = sp_bytes
        cx, cy = _estimate_svg_center(sp_bytes)
        sprite: dict[str, Any] = {
            "isStage": False,
            "name": name,
            "variables": {},
            "lists": {},
            "broadcasts": {},
            "blocks": {},
            "comments": {},
            "currentCostume": 0,
            "costumes": [{
                "name": "costume1",
                "bitmapResolution": 1,
                "dataFormat": "svg",
                "assetId": sp_id,
                "md5ext": md5ext,
                "rotationCenterX": cx,
                "rotationCenterY": cy,
            }],
            "sounds": [],
            "volume": 100,
            "layerOrder": len(targets),
            "visible": True,
            "x": 0,
            "y": 0,
            "size": 100,
            "direction": 90,
            "draggable": False,
            "rotationStyle": "all around",
        }
        if props:
            for k, v in props.items():
                if k in ("x", "y", "size", "direction", "visible", "draggable", "rotationStyle", "volume"):
                    sprite[k] = v
        targets.append(sprite)
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"action": "create", "name": name, "save_info": save_info}
    if action == "duplicate":
        if not name or not new_name:
            raise ValueError("'name' and 'new_name' required for duplicate.")
        src = ProjectStore.find_target(data, name)
        if src.get("isStage"):
            raise ValueError("Cannot duplicate the Stage.")
        if any(t.get("name") == new_name for t in targets):
            raise ValueError(f"Target '{new_name}' already exists.")
        dup = _duplicate_target_with_fresh_ids(src, new_name, len(targets))
        targets.append(dup)
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"action": "duplicate", "source": name, "new_name": new_name, "save_info": save_info}
    if action == "rename":
        if not name or not new_name:
            raise ValueError("'name' and 'new_name' required for rename.")
        t = ProjectStore.find_target(data, name)
        if t.get("isStage"):
            raise ValueError("The Stage target cannot be renamed.")
        if any(x.get("name") == new_name for x in targets):
            raise ValueError(f"Target '{new_name}' already exists.")
        t["name"] = new_name
        # Keep menu references and monitor spriteName refs in sync project-wide.
        sprite_menu_fields = {
            "sensing_touchingobjectmenu": "TOUCHINGOBJECTMENU",
            "control_create_clone_of_menu": "CLONE_OPTION",
            "sensing_of_object_menu": "OBJECT",
            "motion_goto_menu": "TO",
            "motion_glideto_menu": "TO",
        }
        for owner in targets:
            for block in (owner.get("blocks") or {}).values():
                if not isinstance(block, dict):
                    continue
                field_name = sprite_menu_fields.get(block.get("opcode"))
                field_value = (block.get("fields") or {}).get(field_name) if field_name else None
                if isinstance(field_value, list) and field_value and field_value[0] == name:
                    field_value[0] = new_name
        # Keep monitor spriteName refs in sync
        for m in data.get("monitors") or []:
            if m.get("spriteName") == name:
                m["spriteName"] = new_name
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"action": "rename", "old_name": name, "new_name": new_name, "save_info": save_info}
    if action == "delete":
        if not name:
            raise ValueError("'name' required for delete.")
        t = ProjectStore.find_target(data, name)
        if t.get("isStage"):
            raise ValueError("Cannot delete the Stage.")
        data["targets"] = [x for x in targets if x.get("name") != name]
        data["monitors"] = [m for m in (data.get("monitors") or []) if m.get("spriteName") != name]
        for idx, x in enumerate(data["targets"]):
            x["layerOrder"] = idx
        save_info = ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)
        return {"action": "delete", "deleted": name, "save_info": save_info}
    if action == "update":
        if not name or not props:
            raise ValueError("'name' and 'props' required for update.")
        t = ProjectStore.find_target(data, name)
        allowed = {"x", "y", "size", "direction", "visible", "draggable", "rotationStyle", "volume", "currentCostume", "layerOrder", "tempo", "videoTransparency", "videoState", "textToSpeechLanguage"}
        updated = {}
        for k, v in props.items():
            if k in allowed:
                t[k] = v
                updated[k] = v
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"action": "update", "name": name, "updated": updated, "save_info": save_info}
    if action == "reorder":
        if not name or index is None:
            raise ValueError("'name' and 'index' required for reorder.")
        t = ProjectStore.find_target(data, name)
        if t.get("isStage"):
            raise ValueError("Stage must stay at layerOrder 0.")
        sprites = [x for x in targets if not x.get("isStage")]
        sprites = [x for x in sprites if x.get("name") != name]
        pos = max(0, min(len(sprites), int(index) - 1))
        sprites.insert(pos, t)
        stage = ProjectStore.find_stage(data)
        data["targets"] = [stage] + sprites
        for i, x in enumerate(data["targets"]):
            x["layerOrder"] = i
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"action": "reorder", "name": name, "new_order": [x["name"] for x in data["targets"]], "save_info": save_info}
    raise ValueError(f"Unknown target action: {action}")


def _impl_state_manage(
    path: str,
    kind: str,
    action: str,
    target: Optional[str] = None,
    name: Optional[str] = None,
    new_name: Optional[str] = None,
    value: Any = 0,
    is_cloud: bool = False,
    items: Optional[list[Any]] = None,
    monitor_opts: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    scope = ProjectStore.find_target(data, target) if target else ProjectStore.find_stage(data)

    if kind == "variable":
        vdict = scope.setdefault("variables", {})
        if action == "list":
            return {"target": scope["name"], "variables": {vid: {"name": v[0], "value": v[1], "cloud": bool(v[2]) if len(v) > 2 else False} for vid, v in vdict.items() if isinstance(v, list) and len(v) >= 2}}
        if action == "create":
            if not name:
                raise ValueError("'name' required.")
            for vid, v in vdict.items():
                if isinstance(v, list) and v and v[0] == name:
                    raise ValueError(f"Variable '{name}' already exists on '{scope['name']}'.")
            vid = gen_id()
            vdict[vid] = [name, value, True] if is_cloud else [name, value]
            if monitor_opts is not None:
                data.setdefault("monitors", []).append({
                    "id": vid, "mode": monitor_opts.get("mode", "default"), "opcode": "data_variable",
                    "params": {"VARIABLE": name}, "spriteName": None if scope.get("isStage") else scope["name"],
                    "value": value, "width": 0, "height": 0,
                    "x": monitor_opts.get("x", 5), "y": monitor_opts.get("y", 5),
                    "visible": bool(monitor_opts.get("visible", True)),
                    "sliderMin": monitor_opts.get("sliderMin", 0), "sliderMax": monitor_opts.get("sliderMax", 100),
                    "isDiscrete": bool(monitor_opts.get("isDiscrete", True)),
                })
            return {"id": vid, "name": name, "save_info": ProjectStore.save_atomic(path, data, assets)}
        if action in ("update", "rename", "delete"):
            match = next(((vid, v) for vid, v in vdict.items() if isinstance(v, list) and v and v[0] == name), None)
            if not match:
                raise ValueError(f"Variable '{name}' not found on '{scope['name']}'.")
            vid, v = match
            if action == "update":
                v[1] = value
            elif action == "rename":
                if not new_name:
                    raise ValueError("'new_name' required.")
                old_name = v[0]
                v[0] = new_name
                for t in data.get("targets", []):
                    for b in (t.get("blocks") or {}).values():
                        if isinstance(b, dict):
                            fv = (b.get("fields") or {}).get("VARIABLE")
                            if isinstance(fv, list) and len(fv) > 1 and fv[1] == vid:
                                fv[0] = new_name
                            for inp in (b.get("inputs") or {}).values():
                                if isinstance(inp, list):
                                    for slot in inp[1:]:
                                        if isinstance(slot, list) and len(slot) >= 2 and slot[0] == 12:
                                            if (len(slot) > 2 and slot[2] == vid) or (len(slot) <= 2 and slot[1] == old_name):
                                                slot[1] = new_name
                for m in data.get("monitors") or []:
                    if m.get("id") == vid:
                        m.setdefault("params", {})["VARIABLE"] = new_name
            elif action == "delete":
                del vdict[vid]
                data["monitors"] = [m for m in (data.get("monitors") or []) if m.get("id") != vid]
            return {"action": action, "id": vid, "save_info": ProjectStore.save_atomic(path, data, assets)}

    if kind == "list":
        ldict = scope.setdefault("lists", {})
        if action == "list":
            return {"target": scope["name"], "lists": {lid: {"name": l[0], "length": len(l[1]), "items": l[1][:100]} for lid, l in ldict.items() if isinstance(l, list) and len(l) >= 2}}
        if action == "create":
            if not name:
                raise ValueError("'name' required.")
            lid = gen_id()
            init_items = list(items) if items is not None else []
            ldict[lid] = [name, init_items]
            if monitor_opts is not None:
                data.setdefault("monitors", []).append({
                    "id": lid, "mode": "list", "opcode": "data_listcontents",
                    "params": {"LIST": name}, "spriteName": None if scope.get("isStage") else scope["name"],
                    "value": init_items, "width": monitor_opts.get("width", 100), "height": monitor_opts.get("height", 200),
                    "x": monitor_opts.get("x", 5), "y": monitor_opts.get("y", 5),
                    "visible": bool(monitor_opts.get("visible", True)),
                })
            return {"id": lid, "name": name, "save_info": ProjectStore.save_atomic(path, data, assets)}
        if action in ("update", "rename", "delete"):
            match = next(((lid, l) for lid, l in ldict.items() if isinstance(l, list) and l and l[0] == name), None)
            if not match:
                raise ValueError(f"List '{name}' not found on '{scope['name']}'.")
            lid, l = match
            if action == "update":
                l[1] = list(items) if items is not None else []
            elif action == "rename":
                if not new_name:
                    raise ValueError("'new_name' required.")
                old_name = l[0]
                l[0] = new_name
                for t in data.get("targets", []):
                    for b in (t.get("blocks") or {}).values():
                        if isinstance(b, dict):
                            fl = (b.get("fields") or {}).get("LIST")
                            if isinstance(fl, list) and len(fl) > 1 and fl[1] == lid:
                                fl[0] = new_name
                            for inp in (b.get("inputs") or {}).values():
                                if isinstance(inp, list):
                                    for slot in inp[1:]:
                                        if isinstance(slot, list) and len(slot) >= 2 and slot[0] == 13:
                                            if (len(slot) > 2 and slot[2] == lid) or (len(slot) <= 2 and slot[1] == old_name):
                                                slot[1] = new_name
                for m in data.get("monitors") or []:
                    if m.get("id") == lid:
                        m.setdefault("params", {})["LIST"] = new_name
            elif action == "delete":
                del ldict[lid]
                data["monitors"] = [m for m in (data.get("monitors") or []) if m.get("id") != lid]
            return {"action": action, "id": lid, "save_info": ProjectStore.save_atomic(path, data, assets)}

    if kind == "broadcast":
        stage = ProjectStore.find_stage(data)
        bdict = stage.setdefault("broadcasts", {})
        if action == "list":
            return {"broadcasts": bdict}
        if action == "create":
            if not name:
                raise ValueError("'name' required.")
            for bid, bname in bdict.items():
                if bname == name:
                    return {"id": bid, "name": bname, "existed": True}
            bid = gen_id()
            bdict[bid] = name
            return {"id": bid, "name": name, "save_info": ProjectStore.save_atomic(path, data, assets)}
        if action in ("rename", "delete"):
            match = next(((bid, bn) for bid, bn in bdict.items() if bn == name), None)
            if not match:
                raise ValueError(f"Broadcast '{name}' not found.")
            bid, _ = match
            if action == "rename":
                if not new_name:
                    raise ValueError("'new_name' required.")
                old_name = bdict[bid]
                bdict[bid] = new_name
                for t in data.get("targets", []):
                    for b in (t.get("blocks") or {}).values():
                        if isinstance(b, dict):
                            fbo = (b.get("fields") or {}).get("BROADCAST_OPTION")
                            if isinstance(fbo, list) and len(fbo) > 0:
                                if (len(fbo) > 1 and fbo[1] == bid) or fbo[0] == old_name:
                                    fbo[0] = new_name
                            for inp in (b.get("inputs") or {}).values():
                                if isinstance(inp, list):
                                    for slot in inp[1:]:
                                        if isinstance(slot, list) and len(slot) >= 2 and slot[0] == 11:
                                            if (len(slot) > 2 and slot[2] == bid) or slot[1] == old_name:
                                                slot[1] = new_name
            else:
                del bdict[bid]
            return {"action": action, "id": bid, "save_info": ProjectStore.save_atomic(path, data, assets)}

    if kind == "monitor":
        monitors = data.setdefault("monitors", [])
        if action == "list":
            return {"monitors": monitors}
        if action == "create":
            if not name:
                raise ValueError("'name' (variable/list name or monitor id) required.")
            opts = monitor_opts or {}
            opcode = opts.get("opcode", "data_variable")
            param_key = "LIST" if opcode == "data_listcontents" else "VARIABLE"
            # Resolve id from target or stage variables/lists when possible
            mid = opts.get("id")
            if not mid:
                key_dict = "lists" if param_key == "LIST" else "variables"
                for sc in (scope, ProjectStore.find_stage(data)):
                    for item_id, item_val in (sc.get(key_dict) or {}).items():
                        if isinstance(item_val, list) and item_val and item_val[0] == name:
                            mid = item_id
                            break
                    if mid:
                        break
            mid = mid or gen_id()
            entry = {
                "id": mid,
                "mode": opts.get("mode", "list" if opcode == "data_listcontents" else "default"),
                "opcode": opcode,
                "params": opts.get("params") or {param_key: name},
                "spriteName": None if scope.get("isStage") else scope["name"],
                "value": value,
                "width": int(opts.get("width", 100 if opcode == "data_listcontents" else 0)),
                "height": int(opts.get("height", 200 if opcode == "data_listcontents" else 0)),
                "x": int(opts.get("x", 5)),
                "y": int(opts.get("y", 5)),
                "visible": bool(opts.get("visible", True)),
                "sliderMin": opts.get("sliderMin", 0),
                "sliderMax": opts.get("sliderMax", 100),
                "isDiscrete": bool(opts.get("isDiscrete", True)),
            }
            data["monitors"] = [m for m in monitors if m.get("id") != mid] + [entry]
            return {"action": "create", "monitor": entry, "save_info": ProjectStore.save_atomic(path, data, assets)}
        if action in ("update", "delete"):
            if not name:
                raise ValueError("'name' (monitor id or displayed variable/list name) required.")
            idx = next(
                (i for i, m in enumerate(monitors) if m.get("id") == name or name in (m.get("params") or {}).values()),
                None,
            )
            if idx is None:
                raise ValueError(f"Monitor '{name}' not found.")
            if action == "delete":
                removed = monitors.pop(idx)
                return {"action": "delete", "removed": removed, "save_info": ProjectStore.save_atomic(path, data, assets)}
            m = monitors[idx]
            for k in ("mode", "visible", "x", "y", "width", "height", "sliderMin", "sliderMax", "isDiscrete"):
                if monitor_opts and k in monitor_opts:
                    m[k] = monitor_opts[k]
            return {"action": "update", "monitor": m, "save_info": ProjectStore.save_atomic(path, data, assets)}

    raise ValueError(f"Unsupported state_manage kind='{kind}' or action='{action}'.")


def _impl_comment_manage(
    path: str,
    target: str,
    action: str,
    comment_id: Optional[str] = None,
    block_id: Optional[str] = None,
    text: str = "",
    x: float = 100,
    y: float = 100,
    width: float = 200,
    height: float = 120,
    minimized: bool = False,
    force_delete_twconfig: bool = False,
) -> dict[str, Any]:
    """Create, update, list, or delete attached/floating comments while guarding _twconfig_."""
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    comments = t.setdefault("comments", {})

    if action == "list":
        return {"target": target, "comments": comments}
    if action == "create":
        if block_id and block_id not in (t.get("blocks") or {}):
            raise ValueError(f"block_id '{block_id}' not found on '{target}'.")
        cid = comment_id or gen_id()
        comments[cid] = {
            "blockId": block_id,
            "x": float(x),
            "y": float(y),
            "width": float(width),
            "height": float(height),
            "minimized": bool(minimized),
            "text": str(text),
        }
        return {"action": "create", "comment_id": cid, "comment": comments[cid], "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action in ("update", "delete"):
        cid = comment_id
        if not cid and block_id:
            cid = next((k for k, c in comments.items() if isinstance(c, dict) and c.get("blockId") == block_id), None)
        if not cid or cid not in comments:
            raise ValueError(f"Comment '{comment_id or block_id}' not found on '{target}'.")
        existing = comments[cid]
        is_tw = isinstance(existing, dict) and TWCONFIG_MARKER in existing.get("text", "")
        if action == "delete":
            if is_tw and not force_delete_twconfig:
                raise ValueError("Refusing to delete TurboWarp // _twconfig_ comment without force_delete_twconfig=True.")
            del comments[cid]
            return {"action": "delete", "comment_id": cid, "save_info": ProjectStore.save_atomic(path, data, assets)}
        if text != "":
            existing["text"] = str(text)
        existing["x"] = float(x)
        existing["y"] = float(y)
        existing["width"] = float(width)
        existing["height"] = float(height)
        existing["minimized"] = bool(minimized)
        if block_id is not None:
            existing["blockId"] = block_id
        return {"action": "update", "comment_id": cid, "comment": existing, "save_info": ProjectStore.save_atomic(path, data, assets)}
    raise ValueError(f"Unknown comment_manage action: {action}. Use list|create|update|delete.")


def _delete_subtree(blocks: dict[str, Any], root_id: str, include_next: bool = True) -> int:
    """Recursively remove a block, its nested reporters/substacks, and optionally chained next blocks,
    cleanly detaching references from its parent so zero dangling pointers remain."""
    root = blocks.get(root_id)
    if not isinstance(root, dict):
        if root_id in blocks:
            del blocks[root_id]
            return 1
        return 0

    # Detach cleanly from parent first
    par_id = root.get("parent")
    next_after = None if include_next else root.get("next")
    if par_id and par_id in blocks and isinstance(blocks[par_id], dict):
        pb = blocks[par_id]
        if pb.get("next") == root_id:
            pb["next"] = next_after
            if next_after and next_after in blocks and isinstance(blocks[next_after], dict):
                blocks[next_after]["parent"] = par_id
        else:
            p_inputs = pb.get("inputs") or {}
            for iname in list(p_inputs.keys()):
                inp = p_inputs[iname]
                if not isinstance(inp, list) or len(inp) < 2:
                    continue
                if inp[1] == root_id:
                    if len(inp) >= 3 and inp[2] is not None:
                        p_inputs[iname] = [1, inp[2]]
                    else:
                        del p_inputs[iname]
                elif len(inp) >= 3 and inp[2] == root_id:
                    p_inputs[iname] = inp[:2]
    elif next_after and next_after in blocks and isinstance(blocks[next_after], dict):
        blocks[next_after]["parent"] = None
        blocks[next_after]["topLevel"] = True

    to_delete: set[str] = set()
    stack: list[str] = [root_id]
    while stack:
        bid = stack.pop()
        if bid in to_delete or bid not in blocks:
            continue
        to_delete.add(bid)
        b = blocks.get(bid)
        if not isinstance(b, dict):
            continue
        if include_next or bid != root_id:
            nxt = b.get("next")
            if isinstance(nxt, str):
                stack.append(nxt)
        for inp in (b.get("inputs") or {}).values():
            if isinstance(inp, list):
                for slot in inp[1:]:
                    if isinstance(slot, str):
                        stack.append(slot)

    for bid in to_delete:
        blocks.pop(bid, None)
    return len(to_delete)


def _clone_subtree(blocks: dict[str, Any], root_id: str) -> tuple[str, dict[str, dict[str, Any]]]:
    """Deep-clone a script subtree assigning fresh block IDs and remapping internal pointers."""
    reachable: set[str] = set()
    stack = [root_id]
    while stack:
        bid = stack.pop()
        if bid in reachable or bid not in blocks:
            continue
        b = blocks[bid]
        if not isinstance(b, dict):
            continue
        reachable.add(bid)
        if b.get("next"):
            stack.append(b["next"])
        for inp in (b.get("inputs") or {}).values():
            if isinstance(inp, list):
                for slot in inp[1:]:
                    if isinstance(slot, str) and slot in blocks:
                        stack.append(slot)
    id_map = {old: gen_id() for old in reachable}
    cloned: dict[str, dict[str, Any]] = {}
    for old in reachable:
        nb = copy.deepcopy(blocks[old])
        if nb.get("next") in id_map:
            nb["next"] = id_map[nb["next"]]
        if nb.get("parent") in id_map:
            nb["parent"] = id_map[nb["parent"]]
        elif old == root_id:
            nb["parent"] = None
        for inp in (nb.get("inputs") or {}).values():
            if isinstance(inp, list):
                for i in range(1, len(inp)):
                    if isinstance(inp[i], str) and inp[i] in id_map:
                        inp[i] = id_map[inp[i]]
        cloned[id_map[old]] = nb
    return id_map[root_id], cloned


def _detach_block_for_reparent(blocks: dict[str, Any], block_id: str, *, preserve_next: bool = True) -> None:
    """Detach a block from its current parent while preserving valid sibling links."""
    block = blocks.get(block_id)
    if not isinstance(block, dict):
        return
    parent_id = block.get("parent")
    next_id = block.get("next")
    parent = blocks.get(parent_id) if parent_id else None
    if isinstance(parent, dict):
        if parent.get("next") == block_id:
            parent["next"] = next_id if preserve_next else None
            if isinstance(next_id, str) and isinstance(blocks.get(next_id), dict):
                if preserve_next:
                    blocks[next_id]["parent"] = parent_id
                    blocks[next_id]["topLevel"] = False
                else:
                    blocks[next_id]["parent"] = None
                    blocks[next_id]["topLevel"] = True
        else:
            inputs = parent.get("inputs") or {}
            for input_name, inp in list(inputs.items()):
                if not isinstance(inp, list) or len(inp) < 2:
                    continue
                if inp[1] == block_id:
                    if len(inp) >= 3 and inp[2] is not None:
                        inputs[input_name] = [inp[0], inp[2]]
                    else:
                        del inputs[input_name]
                elif len(inp) >= 3 and inp[2] == block_id:
                    inputs[input_name] = inp[:2]
    block["parent"] = None
    block["topLevel"] = True


def _block_descendants(blocks: dict[str, Any], root_id: str) -> set[str]:
    found: set[str] = set()
    stack = [root_id]
    while stack:
        bid = stack.pop()
        if bid in found or bid not in blocks:
            continue
        found.add(bid)
        b = blocks.get(bid)
        if not isinstance(b, dict):
            continue
        if isinstance(b.get("next"), str):
            stack.append(b["next"])
        for inp in (b.get("inputs") or {}).values():
            if isinstance(inp, list):
                stack.extend(x for x in inp[1:] if isinstance(x, str) and x in blocks)
    return found


def _duplicate_target_with_fresh_ids(source: dict[str, Any], new_name: str, new_layer: int) -> dict[str, Any]:
    """Duplicate a sprite with fresh block, local variable/list, and comment IDs."""
    dup = copy.deepcopy(source)
    block_map = {str(old): gen_id() for old in (source.get("blocks") or {})}
    var_map = {str(old): gen_id() for old in (source.get("variables") or {})}
    list_map = {str(old): gen_id() for old in (source.get("lists") or {})}
    comment_map = {str(old): gen_id() for old in (source.get("comments") or {})}
    # Procedure argument IDs are separate from block IDs but must also be fresh.
    proc_arg_maps: dict[str, dict[str, str]] = {}
    for block in (source.get("blocks") or {}).values():
        if isinstance(block, dict) and block.get("opcode") == "procedures_prototype":
            mutation = block.get("mutation") or {}
            proccode = str(mutation.get("proccode", ""))
            raw_ids = mutation.get("argumentids", [])
            try:
                old_arg_ids = json.loads(raw_ids) if isinstance(raw_ids, str) else list(raw_ids)
            except Exception:
                old_arg_ids = []
            proc_arg_maps[proccode] = {str(x): gen_id(12) for x in old_arg_ids}
    dup["name"] = new_name
    dup["layerOrder"] = new_layer
    dup["variables"] = {var_map[k]: copy.deepcopy(v) for k, v in (source.get("variables") or {}).items()}
    dup["lists"] = {list_map[k]: copy.deepcopy(v) for k, v in (source.get("lists") or {}).items()}
    new_blocks: dict[str, Any] = {}
    for old_id, original in (source.get("blocks") or {}).items():
        bid = block_map[str(old_id)]
        block = copy.deepcopy(original)
        if isinstance(block, dict):
            for key in ("next", "parent"):
                if block.get(key) in block_map:
                    block[key] = block_map[block[key]]
            for field_name, field_value in (block.get("fields") or {}).items():
                if isinstance(field_value, list) and len(field_value) > 1 and field_value[1] is not None:
                    if field_name == "VARIABLE" and field_value[1] in var_map:
                        field_value[1] = var_map[field_value[1]]
                    elif field_name == "LIST" and field_value[1] in list_map:
                        field_value[1] = list_map[field_value[1]]
            mutation = block.get("mutation")
            if isinstance(mutation, dict):
                proccode = str(mutation.get("proccode", ""))
                arg_map = proc_arg_maps.get(proccode, {})
                for key in ("argumentids",):
                    raw_ids = mutation.get(key)
                    try:
                        old_ids = json.loads(raw_ids) if isinstance(raw_ids, str) else list(raw_ids or [])
                        new_ids = [arg_map.get(str(x), str(x)) for x in old_ids]
                        mutation[key] = json.dumps(new_ids) if isinstance(raw_ids, str) else new_ids
                    except Exception:
                        pass
            inmap = block.get("inputs") or {}
            remapped_inputs: dict[str, Any] = {}
            proc_code = str((mutation or {}).get("proccode", "")) if isinstance(mutation, dict) else ""
            arg_map = proc_arg_maps.get(proc_code, {})
            for input_key, inp in inmap.items():
                remapped_inputs[arg_map.get(str(input_key), str(input_key))] = inp
                if isinstance(inp, list):
                    for i in range(1, len(inp)):
                        slot = inp[i]
                        if isinstance(slot, str) and slot in block_map:
                            inp[i] = block_map[slot]
                        elif isinstance(slot, list) and len(slot) > 2:
                            if slot[0] == 12 and slot[2] in var_map:
                                slot[2] = var_map[slot[2]]
                            elif slot[0] == 13 and slot[2] in list_map:
                                slot[2] = list_map[slot[2]]
            block["inputs"] = remapped_inputs
        new_blocks[bid] = block
    dup["blocks"] = new_blocks
    new_comments: dict[str, Any] = {}
    for old_id, comment in (source.get("comments") or {}).items():
        c = copy.deepcopy(comment)
        if isinstance(c, dict) and c.get("blockId") in block_map:
            c["blockId"] = block_map[c["blockId"]]
        new_comments[comment_map[str(old_id)]] = c
    dup["comments"] = new_comments
    return dup


def _impl_block_patch_ast(path: str, target: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    blocks = t.setdefault("blocks", {})
    comments = t.setdefault("comments", {})
    builder = BlockBuilder(data, t)
    results: list[dict[str, Any]] = []

    for op_item in ops:
        op = op_item.get("op")
        if op == "add_chain":
            ids = builder.add_chain(op_item["chain"], x=int(op_item.get("x", 0)), y=int(op_item.get("y", 0)), top_level=bool(op_item.get("top_level", True)), parent=op_item.get("parent"))
            results.append({"op": op, "top_id": ids[0] if ids else None, "created_count": len(ids)})
        elif op == "insert_after":
            prev_id = op_item["prev_id"]
            if prev_id not in blocks:
                raise ValueError(f"prev_id '{prev_id}' not found.")
            old_next = blocks[prev_id].get("next")
            ids = builder.add_chain(op_item["chain"], top_level=False, parent=prev_id)
            if ids:
                blocks[prev_id]["next"] = ids[0]
                blocks[ids[-1]]["next"] = old_next
                if old_next and old_next in blocks:
                    blocks[old_next]["parent"] = ids[-1]
            results.append({"op": op, "inserted_count": len(ids), "first_id": ids[0] if ids else None, "last_id": ids[-1] if ids else None})
        elif op == "insert_before":
            target_id = op_item["target_id"]
            if target_id not in blocks:
                raise ValueError(f"target_id '{target_id}' not found.")
            tb = blocks[target_id]
            par = tb.get("parent")
            was_top = bool(tb.get("topLevel"))
            ids = builder.add_chain(op_item["chain"], x=int(tb.get("x", 0)), y=int(tb.get("y", 0)), top_level=was_top, parent=par)
            if ids:
                if par and par in blocks:
                    pb = blocks[par]
                    if pb.get("next") == target_id:
                        pb["next"] = ids[0]
                    else:
                        for inp in (pb.get("inputs") or {}).values():
                            if isinstance(inp, list) and len(inp) >= 2 and inp[1] == target_id:
                                inp[1] = ids[0]
                blocks[ids[-1]]["next"] = target_id
                tb["parent"] = ids[-1]
                tb["topLevel"] = False
            results.append({"op": op, "inserted_count": len(ids), "first_id": ids[0] if ids else None})
        elif op == "duplicate_script":
            src_top = op_item["top_id"]
            if src_top not in blocks:
                raise ValueError(f"top_id '{src_top}' not found.")
            new_top, cloned = _clone_subtree(blocks, src_top)
            src_b = blocks[src_top]
            blocks.update(cloned)
            blocks[new_top]["topLevel"] = True
            blocks[new_top]["x"] = int(src_b.get("x", 0)) + int(op_item.get("dx", 40))
            blocks[new_top]["y"] = int(src_b.get("y", 0)) + int(op_item.get("dy", 40))
            results.append({"op": op, "new_top_id": new_top, "cloned_count": len(cloned)})
        elif op == "set_comment":
            bid = op_item["id"]
            if bid not in blocks:
                raise ValueError(f"block '{bid}' not found.")
            txt = str(op_item.get("text", ""))
            existing = next((cid for cid, c in comments.items() if isinstance(c, dict) and c.get("blockId") == bid), None)
            if existing:
                comments[existing]["text"] = txt
                cid = existing
            else:
                cid = gen_id()
                comments[cid] = {"blockId": bid, "x": 0, "y": 0, "width": 200, "height": 100, "minimized": False, "text": txt}
            results.append({"op": op, "block_id": bid, "comment_id": cid})
        elif op == "update_block":
            bid = op_item["id"]
            if bid not in blocks:
                raise ValueError(f"block '{bid}' not found.")
            for k, v in (op_item.get("fields_patch") or {}).items():
                blocks[bid][k] = v
            results.append({"op": op, "id": bid})
        elif op == "upsert_block":
            bid = op_item.get("id") or gen_id()
            blocks[bid] = op_item["block"]
            results.append({"op": op, "id": bid})
        elif op == "delete_block":
            bid = op_item["id"]
            if op_item.get("recursive", False):
                n = _delete_subtree(blocks, bid, include_next=bool(op_item.get("include_next", True)))
                results.append({"op": op, "removed": n})
            else:
                # Non-recursive means remove this block and its nested inputs, but
                # preserve its next sibling and reconnect it to the old parent.
                removed = _delete_subtree(blocks, bid, include_next=False)
                results.append({"op": op, "removed": removed})
        elif op == "delete_script":
            top_id = op_item["top_id"]
            n = _delete_subtree(blocks, top_id, include_next=True)
            results.append({"op": op, "removed": n})
        elif op == "replace_script":
            old_top = op_item["top_id"]
            old_block = blocks.get(old_top) or {}
            x = int(op_item.get("x", old_block.get("x", 0)))
            y = int(op_item.get("y", old_block.get("y", 0)))
            n = _delete_subtree(blocks, old_top, include_next=True)
            ids = builder.add_chain(op_item["chain"], x=x, y=y, top_level=True)
            results.append({"op": op, "removed": n, "new_top_id": ids[0] if ids else None})
        elif op == "connect_next":
            prev_id, next_id = op_item["prev_id"], op_item.get("next_id")
            if prev_id not in blocks or not isinstance(blocks.get(prev_id), dict):
                raise ValueError(f"prev_id '{prev_id}' not found.")
            if next_id is not None and (next_id not in blocks or not isinstance(blocks.get(next_id), dict)):
                raise ValueError(f"next_id '{next_id}' not found.")
            if next_id == prev_id or (next_id is not None and prev_id in _block_descendants(blocks, next_id)):
                raise ValueError("connect_next would create a circular block connection.")
            old_next = blocks[prev_id].get("next")
            if old_next and old_next != next_id and isinstance(blocks.get(old_next), dict):
                blocks[prev_id]["next"] = None
                blocks[old_next]["parent"] = None
                blocks[old_next]["topLevel"] = True
            if next_id is not None and next_id != old_next:
                _detach_block_for_reparent(blocks, next_id, preserve_next=True)
                blocks[prev_id]["next"] = next_id
                blocks[next_id]["parent"] = prev_id
                blocks[next_id]["topLevel"] = False
            elif next_id is None:
                blocks[prev_id]["next"] = None
            results.append({"op": op, "prev_id": prev_id, "next_id": next_id})
        elif op == "set_input":
            bid, iname = op_item["id"], op_item["input_name"]
            if bid not in blocks:
                raise ValueError(f"block '{bid}' not found.")
            encoded = builder._encode_input(bid, blocks[bid].get("opcode", ""), iname, op_item["value"])
            blocks[bid].setdefault("inputs", {})[iname] = encoded
            results.append({"op": op, "id": bid, "input": iname})
        elif op == "set_field":
            bid, fname = op_item["id"], op_item["field_name"]
            if bid not in blocks:
                raise ValueError(f"block '{bid}' not found.")
            fval = op_item["value"]
            blocks[bid].setdefault("fields", {})[fname] = fval if isinstance(fval, list) else [str(fval), op_item.get("field_id")]
            results.append({"op": op, "id": bid, "field": fname})
        elif op == "move_top_level":
            bid = op_item["id"]
            if bid not in blocks or not isinstance(blocks.get(bid), dict):
                raise ValueError(f"block '{bid}' not found.")
            _detach_block_for_reparent(blocks, bid, preserve_next=True)
            blocks[bid]["x"] = int(op_item["x"])
            blocks[bid]["y"] = int(op_item["y"])
            blocks[bid]["parent"] = None
            blocks[bid]["topLevel"] = True
            results.append({"op": op, "id": bid})
        else:
            raise ValueError(f"Unknown AST patch op: {op!r}")

    save_info = ProjectStore.save_atomic(path, data, assets)
    return {"target": target, "results": results, "save_info": save_info}


def _impl_custom_block_add(
    path: str,
    target: str,
    proccode: str,
    arg_names: Optional[list[str]] = None,
    arg_defaults: Optional[list[Any]] = None,
    warp: bool = False,
    body_chain: Optional[list[dict[str, Any]]] = None,
    x: int = 0,
    y: int = 0,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    blocks = t.setdefault("blocks", {})
    placeholders = re.findall(r"%[sbn]", proccode)
    names = list(arg_names or [f"arg{i + 1}" for i in range(len(placeholders))])
    if len(names) != len(placeholders):
        raise ValueError(f"proccode has {len(placeholders)} placeholders ({placeholders}), got {len(names)} arg_names.")
    defaults = [str(d) for d in (arg_defaults or [("false" if ph == "%b" else "") for ph in placeholders])]
    arg_ids = [gen_id(12) for _ in placeholders]

    def_id = gen_id()
    proto_id = gen_id()
    proto_inputs: dict[str, Any] = {}
    for ph, aname, aid in zip(placeholders, names, arg_ids):
        rep_id = gen_id()
        blocks[rep_id] = {
            "opcode": "argument_reporter_boolean" if ph == "%b" else "argument_reporter_string_number",
            "next": None,
            "parent": proto_id,
            "inputs": {},
            "fields": {"VALUE": [aname, None]},
            "shadow": True,
            "topLevel": False,
        }
        proto_inputs[aid] = [1, rep_id]

    blocks[proto_id] = {
        "opcode": "procedures_prototype",
        "next": None,
        "parent": def_id,
        "inputs": proto_inputs,
        "fields": {},
        "shadow": True,
        "topLevel": False,
        "mutation": {
            "tagName": "mutation",
            "children": [],
            "proccode": proccode,
            "argumentids": json.dumps(arg_ids),
            "argumentnames": json.dumps(names),
            "argumentdefaults": json.dumps(defaults),
            "warp": "true" if warp else "false",
        },
    }
    blocks[def_id] = {
        "opcode": "procedures_definition",
        "next": None,
        "parent": None,
        "inputs": {"custom_block": [1, proto_id]},
        "fields": {},
        "shadow": False,
        "topLevel": True,
        "x": x,
        "y": y,
    }

    body_top = None
    if body_chain:
        builder = BlockBuilder(data, t)
        ids = builder.add_chain(body_chain, top_level=False, parent=def_id)
        if ids:
            body_top = ids[0]
            blocks[def_id]["next"] = body_top

    save_info = ProjectStore.save_atomic(path, data, assets)
    return {"definition_id": def_id, "prototype_id": proto_id, "proccode": proccode, "arg_ids": arg_ids, "body_top": body_top, "save_info": save_info}


def _impl_costume_manage(
    path: str,
    target: str,
    action: str,
    name: Optional[str] = None,
    new_name: Optional[str] = None,
    source_svg: Optional[str] = None,
    source_file: Optional[str] = None,
    source_base64: Optional[str] = None,
    data_format: Optional[str] = None,
    rotation_center_x: Optional[float] = None,
    rotation_center_y: Optional[float] = None,
    bitmap_resolution: Optional[int] = None,
    index: Optional[int] = None,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    costumes = t.setdefault("costumes", [])

    if action == "list":
        return {"target": target, "currentCostume": t.get("currentCostume", 0), "costumes": costumes}
    if action == "get_svg":
        if not name:
            raise ValueError("'name' required.")
        c = next((x for x in costumes if x.get("name") == name), None)
        if not c:
            raise ValueError(f"Costume '{name}' not found.")
        raw = assets.get(c["md5ext"], b"")
        return {"name": name, "dataFormat": c.get("dataFormat"), "svg": raw.decode("utf-8", errors="replace") if c.get("dataFormat") == "svg" else None, "size_bytes": len(raw)}
    if action == "upsert":
        if not name:
            raise ValueError("'name' required for upsert.")
        if source_svg is not None:
            blob = source_svg.encode("utf-8")
            fmt = "svg"
        elif source_file:
            sf = ensure_file_path(source_file)
            with _authorized_input_stream(sf) as source_stream:
                blob = source_stream.read()
            fmt = (data_format or sf.suffix.lstrip(".")).lower()
        elif source_base64:
            blob = base64.b64decode(source_base64)
            fmt = (data_format or "png").lower()
        else:
            raise ValueError("Provide one of source_svg, source_file, or source_base64.")
        if fmt not in VALID_IMAGE_EXTS:
            raise ValueError(f"Unsupported costume format: {fmt}. Valid: {sorted(VALID_IMAGE_EXTS)}")
        aid = md5_hex(blob)
        md5ext = f"{aid}.{fmt}"
        assets[md5ext] = blob
        cx, cy = (rotation_center_x, rotation_center_y)
        if cx is None or cy is None:
            if fmt == "svg":
                ecx, ecy = _estimate_svg_center(blob)
                cx = ecx if cx is None else cx
                cy = ecy if cy is None else cy
            else:
                cx = 0.0 if cx is None else cx
                cy = 0.0 if cy is None else cy
        entry = {
            "name": name, "bitmapResolution": int(bitmap_resolution or (1 if fmt == "svg" else 2)),
            "dataFormat": fmt, "assetId": aid, "md5ext": md5ext,
            "rotationCenterX": cx, "rotationCenterY": cy,
        }
        existing_idx = next((i for i, c in enumerate(costumes) if c.get("name") == name), None)
        if existing_idx is not None:
            costumes[existing_idx] = entry
        else:
            costumes.append(entry)
        return {"action": "upsert", "costume": entry, "save_info": ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)}
    if action == "rename":
        if not name or not new_name:
            raise ValueError("'name' and 'new_name' required.")
        c = next((x for x in costumes if x.get("name") == name), None)
        if not c:
            raise ValueError(f"Costume '{name}' not found.")
        c["name"] = new_name
        return {"action": "rename", "old": name, "new": new_name, "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action == "delete":
        if not name:
            raise ValueError("'name' required.")
        if len(costumes) <= 1:
            raise ValueError("Cannot delete the last remaining costume/backdrop.")
        t["costumes"] = [c for c in costumes if c.get("name") != name]
        if t.get("currentCostume", 0) >= len(t["costumes"]):
            t["currentCostume"] = len(t["costumes"]) - 1
        return {"action": "delete", "deleted": name, "save_info": ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)}
    if action == "reorder":
        if not name or index is None:
            raise ValueError("'name' and 'index' required.")
        c = next((x for x in costumes if x.get("name") == name), None)
        if not c:
            raise ValueError(f"Costume '{name}' not found.")
        rest = [x for x in costumes if x.get("name") != name]
        rest.insert(max(0, min(len(rest), int(index))), c)
        t["costumes"] = rest
        return {"action": "reorder", "order": [x["name"] for x in rest], "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action == "set_current":
        if name:
            idx = next((i for i, c in enumerate(costumes) if c.get("name") == name), None)
            if idx is None:
                raise ValueError(f"Costume '{name}' not found.")
            t["currentCostume"] = idx
        elif index is not None:
            t["currentCostume"] = max(0, min(len(costumes) - 1, int(index)))
        else:
            raise ValueError("Provide 'name' or 'index'.")
        return {"currentCostume": t["currentCostume"], "save_info": ProjectStore.save_atomic(path, data, assets)}
    raise ValueError(f"Unknown costume action: {action}")


def _impl_sound_manage(
    path: str,
    target: str,
    action: str,
    name: Optional[str] = None,
    new_name: Optional[str] = None,
    source_file: Optional[str] = None,
    source_base64: Optional[str] = None,
    data_format: Optional[str] = None,
    index: Optional[int] = None,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    sounds = t.setdefault("sounds", [])

    if action == "list":
        return {"target": target, "sounds": sounds}
    if action == "upsert":
        if not name:
            raise ValueError("'name' required.")
        if source_file:
            sf = ensure_file_path(source_file)
            with _authorized_input_stream(sf) as source_stream:
                blob = source_stream.read()
            fmt = (data_format or sf.suffix.lstrip(".")).lower()
        elif source_base64:
            blob = base64.b64decode(source_base64)
            fmt = (data_format or "wav").lower()
        else:
            raise ValueError("Provide source_file or source_base64.")
        if fmt not in VALID_SOUND_EXTS:
            raise ValueError(f"Unsupported sound format: {fmt}. Valid: {sorted(VALID_SOUND_EXTS)}")
        aid = md5_hex(blob)
        md5ext = f"{aid}.{fmt}"
        assets[md5ext] = blob
        rate, sample_count = _read_wav_info(blob) if fmt == "wav" else (44100, 0)
        entry = {"name": name, "assetId": aid, "dataFormat": fmt, "format": "", "rate": rate, "sampleCount": sample_count, "md5ext": md5ext}
        existing_idx = next((i for i, s in enumerate(sounds) if s.get("name") == name), None)
        if existing_idx is not None:
            sounds[existing_idx] = entry
        else:
            sounds.append(entry)
        return {"action": "upsert", "sound": entry, "save_info": ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)}
    if action == "rename":
        if not name or not new_name:
            raise ValueError("'name' and 'new_name' required.")
        s = next((x for x in sounds if x.get("name") == name), None)
        if not s:
            raise ValueError(f"Sound '{name}' not found.")
        s["name"] = new_name
        return {"action": "rename", "old": name, "new": new_name, "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action == "delete":
        if not name:
            raise ValueError("'name' required.")
        t["sounds"] = [s for s in sounds if s.get("name") != name]
        return {"action": "delete", "deleted": name, "save_info": ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)}
    if action == "reorder":
        if not name or index is None:
            raise ValueError("'name' and 'index' required.")
        s = next((x for x in sounds if x.get("name") == name), None)
        if not s:
            raise ValueError(f"Sound '{name}' not found.")
        rest = [x for x in sounds if x.get("name") != name]
        rest.insert(max(0, min(len(rest), int(index))), s)
        t["sounds"] = rest
        return {"action": "reorder", "order": [x["name"] for x in rest], "save_info": ProjectStore.save_atomic(path, data, assets)}
    raise ValueError(f"Unknown sound action: {action}")


def _impl_font_manage(
    path: str,
    action: str,
    name: Optional[str] = None,
    source_file: Optional[str] = None,
    source_base64: Optional[str] = None,
    data_format: Optional[str] = None,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    fonts = data.setdefault("customFonts", [])
    if action == "list":
        return {"customFonts": fonts}
    if action == "add":
        if not name:
            raise ValueError("'name' required.")
        if source_file:
            sf = ensure_file_path(source_file)
            with _authorized_input_stream(sf) as source_stream:
                blob = source_stream.read()
            fmt = (data_format or sf.suffix.lstrip(".")).lower()
        elif source_base64:
            blob = base64.b64decode(source_base64)
            fmt = (data_format or "ttf").lower()
        else:
            raise ValueError("Provide source_file or source_base64.")
        if fmt not in VALID_FONT_EXTS:
            raise ValueError(f"Unsupported font format: {fmt}. Valid: {sorted(VALID_FONT_EXTS)}")
        aid = md5_hex(blob)
        md5ext = f"{aid}.{fmt}"
        assets[md5ext] = blob
        entry = {"system": False, "family": name, "fallback": "sans-serif", "md5ext": md5ext}
        data["customFonts"] = [f for f in fonts if f.get("family") != name] + [entry]
        return {"font": entry, "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action == "delete":
        if not name:
            raise ValueError("'name' required.")
        data["customFonts"] = [f for f in fonts if f.get("family") != name]
        return {"deleted": name, "save_info": ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)}
    raise ValueError(f"Unknown font action: {action}")


def _impl_extension_manage(
    path: str,
    action: str,
    extension_id: Optional[str] = None,
    extension_url: Optional[str] = None,
    allow_unsandboxed: bool = False,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    exts: list[str] = data.setdefault("extensions", [])
    urls: dict[str, str] = data.setdefault("extensionURLs", {})
    if action == "list":
        return {"extensions": exts, "extensionURLs": urls, "official_catalog": OFFICIAL_EXTENSIONS}
    if action == "add":
        if not extension_id:
            raise ValueError("'extension_id' required.")
        if extension_url:
            if not allow_unsandboxed:
                raise ValueError(
                    "Custom URL extensions execute arbitrary JavaScript. "
                    "Pass allow_unsandboxed=True to express intent, and configure "
                    "the exact URL in the host-owned SCRATCH_MCP_TRUSTED_EXTENSION_URLS policy."
                )
            if _require_trusted_extension_url is None:
                raise PermissionError("Custom extension registration requires the v5 host trust policy.")
            extension_url = _require_trusted_extension_url(extension_url)
            urls[extension_id] = extension_url
        if extension_id not in exts:
            exts.append(extension_id)
        return {"extensions": exts, "extensionURLs": urls, "save_info": ProjectStore.save_atomic(path, data, assets)}
    if action == "remove":
        if not extension_id:
            raise ValueError("'extension_id' required.")
        data["extensions"] = [e for e in exts if e != extension_id]
        urls.pop(extension_id, None)
        return {"extensions": data["extensions"], "extensionURLs": urls, "save_info": ProjectStore.save_atomic(path, data, assets)}
    raise ValueError(f"Unknown extension action: {action}")


def _impl_runtime_config(
    path: str,
    action: str = "get",
    stage_width: Optional[int] = None,
    stage_height: Optional[int] = None,
    framerate: Optional[int] = None,
    max_clones: Optional[str] = None,
    fencing: Optional[bool] = None,
    misc_limits: Optional[bool] = None,
    turbo_mode: Optional[bool] = None,
    high_quality_pen: Optional[bool] = None,
    interpolation: Optional[bool] = None,
) -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    current = _read_twconfig(data) or {}
    if action == "get":
        return {"twconfig": current or None}
    cfg = copy.deepcopy(current) if isinstance(current, dict) and "raw" not in current else {}
    ro = cfg.setdefault("runtimeOptions", {})
    if stage_width is not None:
        cfg["width"] = int(stage_width)
    if stage_height is not None:
        cfg["height"] = int(stage_height)
    if framerate is not None:
        cfg["framerate"] = int(framerate)
    if max_clones is not None:
        ro["maxClones"] = "Infinity" if str(max_clones).lower() == "infinity" else int(max_clones)
    if fencing is not None:
        ro["fencing"] = bool(fencing)
    if misc_limits is not None:
        ro["miscLimits"] = bool(misc_limits)
    if turbo_mode is not None:
        cfg["turbo"] = bool(turbo_mode)
    if high_quality_pen is not None:
        cfg["hq"] = bool(high_quality_pen)
    if interpolation is not None:
        cfg["interpolation"] = bool(interpolation)
    if not ro:
        cfg.pop("runtimeOptions", None)
    cid = _write_twconfig(data, cfg)
    return {"comment_id": cid, "twconfig": cfg, "save_info": ProjectStore.save_atomic(path, data, assets)}


def _impl_format_convert(path: str, output_path: str, target_editor: str = "scratch") -> dict[str, Any]:
    data, assets = ProjectStore.load(path)
    report = validate_project(path, target_editor=target_editor)
    save_info = ProjectStore.save_atomic(output_path, data, assets, create_backup=True)
    return {"converted_to": save_info["path"], "validation": report, "save_info": save_info}


def _impl_goboscript_bridge(action: str, path: Optional[str] = None, out_dir: Optional[str] = None) -> dict[str, Any]:
    gs = shutil.which("goboscript")
    sb2gs = shutil.which("sb2gs")
    if action == "status":
        return {"goboscript": gs, "sb2gs": sb2gs}
    if action == "build":
        if not gs:
            raise RuntimeError("goboscript CLI not found on PATH.")
        if not path:
            raise ValueError("'path' (goboscript project dir) required.")
        cmd = [gs, "build"]
        if out_dir:
            cmd.extend(["-o", str(ensure_file_path(out_dir))])
        proc = subprocess.run(
            cmd, cwd=str(ensure_file_path(path)), capture_output=True, text=True,
            timeout=300, close_fds=True, shell=False,
        )
        return {"ok": proc.returncode == 0, "stdout": proc.stdout, "stderr": proc.stderr}
    if action == "decompile":
        if not sb2gs:
            raise RuntimeError("sb2gs CLI not found on PATH.")
        if not path:
            raise ValueError("'path' (.sb3 file) required.")
        source_path = ensure_file_path(path)
        cmd = [sb2gs, str(source_path)]
        if out_dir:
            cmd.extend(["-o", str(ensure_file_path(out_dir))])
        proc = subprocess.run(
            cmd, cwd=str(source_path.parent), capture_output=True, text=True,
            timeout=300, close_fds=True, shell=False,
        )
        return {"ok": proc.returncode == 0, "stdout": proc.stdout, "stderr": proc.stderr}
    raise ValueError(f"Unknown goboscript action: {action}")


# ---------------------------------------------------------------------------
# Pure-Python Stage SVG Renderer + Project Autofix + .sprite3 Portability
# ---------------------------------------------------------------------------
def _media_dims(fmt: str, blob: bytes, default_cx: float, default_cy: float) -> tuple[float, float]:
    """Infer natural (width, height) of an SVG or PNG blob using stdlib only."""
    try:
        if fmt == "svg":
            text = blob.decode("utf-8", errors="ignore")
            vb = re.search(r'viewBox\s*=\s*["\']\s*[-\d.]+[,\s]+[-\d.]+[,\s]+([\d.]+)[,\s]+([\d.]+)', text)
            if vb:
                return max(1.0, float(vb.group(1))), max(1.0, float(vb.group(2)))
            wm = re.search(r'\bwidth\s*=\s*["\']([\d.]+)', text)
            hm = re.search(r'\bheight\s*=\s*["\']([\d.]+)', text)
            if wm and hm:
                return max(1.0, float(wm.group(1))), max(1.0, float(hm.group(1)))
        elif fmt == "png" and len(blob) >= 24 and blob[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", blob[16:24])
            if w > 0 and h > 0:
                return float(w), float(h)
    except Exception:
        pass
    return max(20.0, default_cx * 2.0 or 80.0), max(20.0, default_cy * 2.0 or 80.0)


def _render_stage_snapshot_svg(
    targets: list[dict[str, Any]],
    assets: dict[str, bytes],
    *,
    monitors: Optional[list[dict[str, Any]]] = None,
    pen_strokes: Optional[list[dict[str, Any]]] = None,
) -> str:
    """Compose a crisp 480x360 Scratch Stage snapshot as pure self-contained SVG XML."""
    esc = html_lib.escape
    parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="480" height="360" viewBox="0 0 480 360">',
        '<defs><clipPath id="stageClip"><rect x="0" y="0" width="480" height="360"/></clipPath></defs>',
        '<g clip-path="url(#stageClip)">',
        '<rect x="0" y="0" width="480" height="360" fill="#ffffff"/>',
    ]

    # 1. Backdrop
    stage = next((t for t in targets if t.get("isStage")), None)
    if stage:
        cos = stage.get("costumes") or []
        if cos:
            c = cos[int(stage.get("currentCostume", 0) or 0) % len(cos)]
            md5ext = c.get("md5ext") or f"{c.get('assetId')}.{c.get('dataFormat')}"
            fmt = str(c.get("dataFormat", "")).lower()
            blob = assets.get(md5ext)
            mime = IMG_MIME_BY_EXT.get(fmt)
            if blob and mime:
                b64 = base64.b64encode(blob).decode("ascii")
                parts.append(f'<image href="data:{mime};base64,{b64}" x="0" y="0" width="480" height="360" preserveAspectRatio="xMidYMid slice"/>')

    # 2. Pen strokes & dots
    for stroke in (pen_strokes or []):
        if stroke.get("type") == "line":
            x1, y1 = 240.0 + float(stroke["x1"]), 180.0 - float(stroke["y1"])
            x2, y2 = 240.0 + float(stroke["x2"]), 180.0 - float(stroke["y2"])
            col = esc(str(stroke.get("color", "#0000ff")))
            sw = max(0.5, float(stroke.get("size", 1.0)))
            parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{col}" stroke-width="{sw:.1f}" stroke-linecap="round"/>')
        elif stroke.get("type") == "dot":
            cx, cy = 240.0 + float(stroke["x"]), 180.0 - float(stroke["y"])
            r = max(1.0, float(stroke.get("size", 2.0)) / 2.0)
            col = esc(str(stroke.get("color", "#0000ff")))
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{col}"/>')

    # 3. Visible sprites sorted by layerOrder
    sprites = sorted(
        (t for t in targets if not t.get("isStage") and t.get("visible", True)),
        key=lambda t: int(t.get("layerOrder", 0) or 0),
    )
    bubbles: list[str] = []
    for sp in sprites:
        sx = 240.0 + float(sp.get("x", 0) or 0)
        sy = 180.0 - float(sp.get("y", 0) or 0)
        scale = max(0.05, abs(float(sp.get("size", 100) or 100)) / 100.0)
        direction = float(sp.get("direction", 90) or 90)
        rstyle = sp.get("rotationStyle", "all around")
        ghost = float((sp.get("effects") or {}).get("ghost", 0.0))
        opacity = max(0.0, min(1.0, 1.0 - ghost / 100.0))

        transform = f"translate({sx:.1f},{sy:.1f})"
        if rstyle == "all around":
            transform += f" rotate({direction - 90.0:.1f})"
        elif rstyle == "left-right" and (direction % 360.0) > 180.0:
            transform += " scale(-1,1)"
        transform += f" scale({scale:.3f})"

        cos = sp.get("costumes") or []
        rendered_sprite = False
        if cos:
            c = cos[int(sp.get("currentCostume", 0) or 0) % len(cos)]
            md5ext = c.get("md5ext") or f"{c.get('assetId')}.{c.get('dataFormat')}"
            fmt = str(c.get("dataFormat", "")).lower()
            blob = assets.get(md5ext)
            mime = IMG_MIME_BY_EXT.get(fmt)
            if blob and mime:
                res = max(1.0, float(c.get("bitmapResolution", 1) or 1))
                rcx = float(c.get("rotationCenterX", 0) or 0) / res
                rcy = float(c.get("rotationCenterY", 0) or 0) / res
                raw_w, raw_h = _media_dims(fmt, blob, rcx * res, rcy * res)
                w, h = raw_w / res, raw_h / res
                b64 = base64.b64encode(blob).decode("ascii")
                parts.append(
                    f'<g transform="{transform}" opacity="{opacity:.3f}">'
                    f'<image href="data:{mime};base64,{b64}" x="{-rcx:.1f}" y="{-rcy:.1f}" width="{w:.1f}" height="{h:.1f}"/>'
                    f'</g>'
                )
                rendered_sprite = True
        if not rendered_sprite:
            label = esc(str(sp.get("name", "?"))[:1])
            parts.append(
                f'<g transform="{transform}" opacity="{opacity:.3f}">'
                '<circle cx="0" cy="0" r="24" fill="#6C5CE7" stroke="#2D3436" stroke-width="2"/>'
                f'<text x="0" y="5" text-anchor="middle" fill="#fff" font-family="system-ui,sans-serif" font-size="14" font-weight="700">{label}</text>'
                '</g>'
            )

        say_msg = sp.get("sayText") or ""
        think_msg = sp.get("thinkText") or ""
        bubble_msg = say_msg or think_msg
        if bubble_msg:
            txt = esc(_shorten(bubble_msg, 34))
            bw = max(56.0, min(210.0, len(txt) * 7.0 + 20.0))
            bx = max(6.0, min(474.0 - bw, sx + 18.0))
            by = max(6.0, min(326.0, sy - 58.0))
            dash = ' stroke-dasharray="4 3"' if think_msg and not say_msg else ""
            bubbles.append(
                f'<g><rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="28" rx="10" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.5"{dash}/>'
                f'<text x="{bx + 10:.1f}" y="{by + 18:.1f}" fill="#1e293b" font-family="system-ui,sans-serif" font-size="11" font-weight="600">{txt}</text></g>'
            )

    parts.extend(bubbles)

    # 4. Visible variable/list stage monitors
    var_values: dict[str, Any] = {}
    for t in targets:
        for vid, v in (t.get("variables") or {}).items():
            if isinstance(v, list) and len(v) >= 2:
                var_values[vid] = v[1]
        for lid, l in (t.get("lists") or {}).items():
            if isinstance(l, list) and len(l) >= 2:
                var_values[lid] = f"[{len(l[1])} items]"
    for m in (monitors or []):
        if not m.get("visible", True):
            continue
        mx = max(2.0, min(420.0, float(m.get("x", 5) or 5)))
        my = max(2.0, min(334.0, float(m.get("y", 5) or 5)))
        lbl = esc(_monitor_label(m.get("opcode", ""), m.get("params") or {}))
        val = esc(_shorten(str(var_values.get(m.get("id"), m.get("value", ""))), 18))
        badge_col = "#FF661A" if m.get("opcode") == "data_listcontents" else "#FF8C1A"
        w = max(84.0, min(220.0, (len(lbl) + len(val)) * 6.5 + 32.0))
        parts.append(
            f'<g><rect x="{mx:.1f}" y="{my:.1f}" width="{w:.1f}" height="22" rx="5" fill="#E6F0FF" stroke="#B6C6DC" stroke-width="1"/>'
            f'<text x="{mx + 6:.1f}" y="{my + 15:.1f}" fill="#334155" font-family="system-ui,sans-serif" font-size="10" font-weight="700">{lbl}</text>'
            f'<rect x="{mx + w - max(30.0, len(val) * 6.5 + 12.0):.1f}" y="{my + 3:.1f}" width="{max(26.0, len(val) * 6.5 + 8.0):.1f}" height="16" rx="4" fill="{badge_col}"/>'
            f'<text x="{mx + w - max(30.0, len(val) * 6.5 + 12.0) / 2.0 - 2.0:.1f}" y="{my + 14.5:.1f}" text-anchor="middle" fill="#ffffff" font-family="system-ui,sans-serif" font-size="10" font-weight="700">{val}</text></g>'
        )

    parts.append('<rect x="0.5" y="0.5" width="479" height="359" fill="none" stroke="#cbd5e1" stroke-width="1"/>')
    parts.append("</g></svg>")
    return "\n".join(parts)


def _impl_stage_render_svg(
    path: Optional[str] = None,
    use_live_vm: bool = False,
    output_svg: Optional[str] = None,
) -> dict[str, Any]:
    """Render either a project's initial stage or the live built-in VM frame to SVG."""
    if use_live_vm:
        svg = BUILTIN_VM.render_stage_svg()
        source = f"live_vm:{BUILTIN_VM.project_path}"
    else:
        if not path:
            raise ValueError("Provide 'path' or set use_live_vm=True.")
        data, assets = ProjectStore.load(path)
        svg = _render_stage_snapshot_svg(data.get("targets", []), assets, monitors=data.get("monitors") or [])
        source = str(ensure_file_path(path))
    if output_svg:
        out = ensure_file_path(output_svg)
        with _atomic_output_stream(out) as output_stream:
            output_stream.write(svg.encode("utf-8"))
        return {"source": source, "output_svg": str(out), "bytes": len(svg.encode("utf-8"))}
    return {"source": source, "svg": svg, "bytes": len(svg.encode("utf-8"))}


def _impl_project_autofix(
    path: str,
    target_editor: str = "scratch",
    apply: bool = False,
    output_path: Optional[str] = None,
) -> dict[str, Any]:
    """Safely diagnose and repair common structural .sb3/.pmp corruption issues."""
    data, assets = ProjectStore.load(path)
    fixes: list[str] = []

    # 1. Ensure Stage is first and layerOrders are contiguous
    targets = data.get("targets") or []
    stage_idx = next((i for i, t in enumerate(targets) if t.get("isStage")), None)
    if stage_idx is not None and stage_idx != 0:
        stage = targets.pop(stage_idx)
        targets.insert(0, stage)
        fixes.append("Moved Stage target to index 0.")
    for i, t in enumerate(targets):
        if t.get("layerOrder") != i:
            t["layerOrder"] = i
            fixes.append(f"Normalized layerOrder of '{t.get('name', '?')}' to {i}.")

    # 2. Disambiguate duplicate target names
    seen_names: set[str] = set()
    for t in targets:
        raw_n = t.get("name", "Sprite")
        new_n = raw_n
        k = 2
        while new_n in seen_names:
            new_n = f"{raw_n}_{k}"
            k += 1
        if new_n != raw_n:
            t["name"] = new_n
            fixes.append(f"Disambiguated duplicate target '{raw_n}' -> '{new_n}'.")
        seen_names.add(new_n)

    # 3. Repair costume index bounds and dangling block pointers / back-pointers
    for t in targets:
        tn = t.get("name", "?")
        cos = t.get("costumes") or []
        if cos:
            ci = int(t.get("currentCostume", 0) or 0)
            clamped = max(0, min(len(cos) - 1, ci))
            if clamped != ci:
                t["currentCostume"] = clamped
                fixes.append(f"Clamped currentCostume on '{tn}' from {ci} to {clamped}.")
        blocks = t.get("blocks") or {}
        for bid, b in list(blocks.items()):
            if not isinstance(b, dict):
                continue
            nxt = b.get("next")
            if nxt is not None and nxt not in blocks:
                b["next"] = None
                fixes.append(f"Cleared dangling next pointer '{nxt}' on {tn}.{bid}.")
            par = b.get("parent")
            if par is not None and par not in blocks:
                b["parent"] = None
                b["topLevel"] = True
                fixes.append(f"Cleared dangling parent pointer '{par}' on {tn}.{bid} (promoted to topLevel).")
            if b.get("parent") is not None and b.get("topLevel"):
                b["topLevel"] = False
                fixes.append(f"Cleared invalid topLevel=True on child block {tn}.{bid}.")
            inputs = b.get("inputs") or {}
            for iname in list(inputs.keys()):
                inp = inputs[iname]
                if not isinstance(inp, list) or len(inp) < 2:
                    continue
                if isinstance(inp[1], str) and inp[1] not in blocks:
                    if len(inp) >= 3 and inp[2] is not None and not (isinstance(inp[2], str) and inp[2] not in blocks):
                        inputs[iname] = [1, inp[2]]
                    else:
                        del inputs[iname]
                    fixes.append(f"Removed dangling input block ref '{iname}' on {tn}.{bid}.")
                elif len(inp) >= 3 and isinstance(inp[2], str) and inp[2] not in blocks:
                    inputs[iname] = inp[:2]
                    fixes.append(f"Removed dangling shadow menu ref on {tn}.{bid}.inputs.{iname}.")
            # Ensure referenced child blocks point back to `bid`
            if isinstance(b.get("next"), str) and isinstance(blocks.get(b["next"]), dict):
                if blocks[b["next"]].get("parent") != bid:
                    blocks[b["next"]]["parent"] = bid
                    blocks[b["next"]]["topLevel"] = False
                    fixes.append(f"Repaired parent back-pointer on {tn}.{b['next']}.")
            for inp in inputs.values():
                if isinstance(inp, list):
                    for slot in inp[1:]:
                        if isinstance(slot, str) and isinstance(blocks.get(slot), dict):
                            if blocks[slot].get("parent") != bid:
                                blocks[slot]["parent"] = bid
                                blocks[slot]["topLevel"] = False
                                fixes.append(f"Repaired input parent back-pointer on {tn}.{slot}.")

    used_assets = ProjectStore.referenced_assets(data)
    orphaned = sorted(set(assets.keys()) - used_assets)
    if orphaned:
        fixes.append(f"Will prune {len(orphaned)} orphaned asset(s) from ZIP.")

    if not apply:
        return {"applied": False, "fix_count": len(fixes), "fixes": fixes}
    if not fixes:
        return {"applied": False, "fix_count": 0, "fixes": [], "validation": validate_project(path, target_editor=target_editor)}

    dest = output_path or path
    save_info = ProjectStore.save_atomic(dest, data, assets, create_backup=True, prune_unused_assets=True)
    return {
        "applied": True,
        "fix_count": len(fixes),
        "fixes": fixes,
        "save_info": save_info,
        "validation": validate_project(save_info["path"], target_editor=target_editor),
    }


# ---------------------------------------------------------------------------
# New AI-First Studio Tools (search, audit, graph, refactor, layout,
# checkpoints, asset extraction, procedural WAV synthesis, VM test runner)
# ---------------------------------------------------------------------------
def _impl_scripts_list(path: str, target: Optional[str] = None, include_code: bool = False) -> dict[str, Any]:
    data, _ = ProjectStore.load(path)
    renderer = BuiltinPseudocodeRenderer(data)
    targets = [ProjectStore.find_target(data, target)] if target else data.get("targets", [])
    result = {}
    for t in targets:
        sums = renderer.script_summaries(t)
        if not include_code:
            sums = [{k: v for k, v in s.items() if k != "code"} for s in sums]
        result[t.get("name", "?")] = sums
    return {"targets": result}


def _impl_blocks_layout(path: str, target: Optional[str] = None, columns: int = 3, col_gap: int = 60, row_gap: int = 60) -> dict[str, Any]:
    """Auto-arrange top-level scripts into a clean non-overlapping grid."""
    data, assets = ProjectStore.load(path)
    renderer = BuiltinPseudocodeRenderer(data)
    targets = [ProjectStore.find_target(data, target)] if target else data.get("targets", [])
    arranged: dict[str, int] = {}
    cols = max(1, int(columns))
    for t in targets:
        blocks = t.get("blocks") or {}
        sums = renderer.script_summaries(t)
        # Keep custom definitions grouped first, then hats
        sums.sort(key=lambda s: (0 if s["opcode"] == "procedures_definition" else 1, s["hat"]))
        col_heights = [40] * cols
        col_widths = [380] * cols
        for s in sums:
            lines = s["code"].splitlines() or [""]
            est_w = max(320, min(680, max(len(l) for l in lines) * 8 + 80))
            est_h = max(100, len(lines) * 34 + 60)
            ci = min(range(cols), key=lambda i: col_heights[i])
            x = 40 + sum(col_widths[k] + col_gap for k in range(ci))
            y = col_heights[ci]
            blocks[s["top_id"]]["x"] = x
            blocks[s["top_id"]]["y"] = y
            col_widths[ci] = max(col_widths[ci], est_w)
            col_heights[ci] += est_h + row_gap
        arranged[t.get("name", "?")] = len(sums)
    save_info = ProjectStore.save_atomic(path, data, assets)
    return {"arranged_scripts": arranged, "save_info": save_info}


def _impl_project_search(
    path: str,
    query: str,
    target: Optional[str] = None,
    regex: bool = False,
    case_sensitive: bool = False,
    max_results: int = 100,
) -> dict[str, Any]:
    data, _ = ProjectStore.load(path)
    renderer = BuiltinPseudocodeRenderer(data)
    flags = 0 if case_sensitive else re.IGNORECASE
    pat = re.compile(query if regex else re.escape(query), flags)
    hits: list[dict[str, Any]] = []
    targets = [ProjectStore.find_target(data, target)] if target else data.get("targets", [])

    def _push(hit: dict[str, Any]) -> bool:
        hits.append(hit)
        return len(hits) >= max_results

    for t in targets:
        tn = t.get("name", "?")
        for sc in renderer.script_summaries(t):
            for lno, line in enumerate(sc["code"].splitlines(), start=1):
                if pat.search(line):
                    if _push({"target": tn, "kind": "script", "top_id": sc["top_id"], "hat": sc["hat"], "line": lno, "text": line}):
                        return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for bid, b in (t.get("blocks") or {}).items():
            if isinstance(b, dict) and pat.search(b.get("opcode", "")):
                if _push({"target": tn, "kind": "opcode", "block_id": bid, "text": b.get("opcode", "")}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for cid, c in (t.get("comments") or {}).items():
            if isinstance(c, dict) and pat.search(c.get("text", "")):
                if _push({"target": tn, "kind": "comment", "comment_id": cid, "block_id": c.get("blockId"), "text": c.get("text", "")}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for v in (t.get("variables") or {}).values():
            if isinstance(v, list) and pat.search(str(v[0])):
                if _push({"target": tn, "kind": "variable", "name": v[0], "value_preview": _shorten(str(v[1]), 60)}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for l in (t.get("lists") or {}).values():
            if isinstance(l, list) and pat.search(str(l[0])):
                if _push({"target": tn, "kind": "list", "name": l[0], "length": len(l[1]) if isinstance(l[1], list) else 0}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for bn in (t.get("broadcasts") or {}).values():
            if pat.search(str(bn)):
                if _push({"target": tn, "kind": "broadcast", "name": bn}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for c in t.get("costumes") or []:
            if pat.search(c.get("name", "")):
                if _push({"target": tn, "kind": "costume", "name": c.get("name", "")}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
        for s in t.get("sounds") or []:
            if pat.search(s.get("name", "")):
                if _push({"target": tn, "kind": "sound", "name": s.get("name", "")}):
                    return {"query": query, "truncated": True, "count": len(hits), "hits": hits}
    return {"query": query, "truncated": False, "count": len(hits), "hits": hits}


def _impl_project_audit(path: str, target_editor: str = "scratch") -> dict[str, Any]:
    """Deep static analysis returning structural errors, code smells, and a 0-100 health score."""
    val = validate_project(path, target_editor=target_editor)
    data, assets = ProjectStore.load(path)
    refs = _scan_project_refs(data)

    unused_vars = [f"{v['target']}:{v['name']}" for vid, v in refs["defined_vars"].items() if vid not in refs["used_var_ids"] and not v["cloud"]]
    read_never_written = [f"{v['target']}:{v['name']}" for vid, v in refs["defined_vars"].items() if vid in refs["read_var_ids"] and vid not in refs["written_var_ids"]]
    unused_lists = [f"{l['target']}:{l['name']}" for lid, l in refs["defined_lists"].items() if lid not in refs["used_list_ids"]]
    sent_no_receiver = sorted(refs["sent_broadcasts"] - refs["received_broadcasts"])
    recv_no_sender = sorted(refs["received_broadcasts"] - refs["sent_broadcasts"])
    unused_broadcasts = sorted(set(refs["defined_broadcasts"].values()) - refs["sent_broadcasts"] - refs["received_broadcasts"])

    missing_procs = []
    arity_mismatch = []
    for call in refs["custom_calls"]:
        key = (call["target"], call["proccode"])
        if key not in refs["custom_defs"]:
            missing_procs.append(call)
        elif refs["custom_defs"][key] != call["arg_count"]:
            arity_mismatch.append({**call, "expected": refs["custom_defs"][key]})

    called_procs = {(c["target"], c["proccode"]) for c in refs["custom_calls"]}
    unused_procs = [{"target": tn, "proccode": pc} for (tn, pc) in sorted(refs["custom_defs"]) if (tn, pc) not in called_procs]

    heaviest = sorted(
        [{"target": t.get("name", "?"), "blocks": len(t.get("blocks") or {}), "costumes": len(t.get("costumes") or []), "sounds": len(t.get("sounds") or [])}
         for t in data.get("targets", [])],
        key=lambda x: -x["blocks"],
    )[:10]

    penalty = (
        len(val["errors"]) * 20
        + len(val["warnings"]) * 3
        + len(missing_procs) * 10
        + len(arity_mismatch) * 8
        + len(refs["asset_warnings"]) * 5
        + min(15, len(refs["orphan_blocks"]))
        + min(10, len(sent_no_receiver) * 2)
        + min(10, len(unused_vars) + len(unused_lists) + len(unused_broadcasts))
    )
    score = max(0, 100 - penalty)
    return {
        "health_score": score,
        "validation": val,
        "issues": {
            "missing_custom_blocks": missing_procs,
            "custom_block_arity_mismatch": arity_mismatch,
            "asset_ref_warnings": refs["asset_warnings"],
            "orphan_blocks_count": len(refs["orphan_blocks"]),
            "orphan_blocks_sample": refs["orphan_blocks"][:20],
            "broadcasts_sent_never_received": sent_no_receiver,
            "broadcasts_received_never_sent": recv_no_sender,
            "unused_variables": unused_vars,
            "vars_read_never_written": read_never_written,
            "unused_lists": unused_lists,
            "unused_broadcasts": unused_broadcasts,
            "unused_custom_blocks": unused_procs,
        },
        "hotspots": {
            "heaviest_targets": heaviest,
            "total_asset_bytes": sum(len(v) for v in assets.values()),
        },
    }


def _impl_project_graph(path: str) -> dict[str, Any]:
    """Build target interaction graph (broadcasts, clones, touching, sensing_of) + Mermaid diagram."""
    data, _ = ProjectStore.load(path)
    targets = data.get("targets", [])
    names = [t.get("name", "?") for t in targets]
    senders: dict[str, set[str]] = defaultdict(set)
    receivers: dict[str, set[str]] = defaultdict(set)
    edges: list[dict[str, str]] = []
    mermaid = ["flowchart LR"]

    def _nid(name: str) -> str:
        return "T_" + re.sub(r"[^A-Za-z0-9_]", "_", name)

    for t in targets:
        tn = t.get("name", "?")
        shape = f'{_nid(tn)}["{tn} (Stage)"]' if t.get("isStage") else f'{_nid(tn)}("{tn}")'
        mermaid.append(f"  {shape}")
        blocks = t.get("blocks") or {}
        for b in blocks.values():
            if not isinstance(b, dict):
                continue
            op = b.get("opcode", "")
            fields = b.get("fields") or {}
            inputs = b.get("inputs") or {}
            if op == "event_whenbroadcastreceived" and "BROADCAST_OPTION" in fields:
                receivers[str(fields["BROADCAST_OPTION"][0])].add(tn)
            elif op in ("event_broadcast", "event_broadcastandwait"):
                bi = inputs.get("BROADCAST_INPUT")
                if isinstance(bi, list) and len(bi) >= 2 and isinstance(bi[1], list) and bi[1][0] == 11:
                    senders[str(bi[1][1])].add(tn)
            elif op == "control_create_clone_of":
                ce = inputs.get("CLONE_OPTION")
                if isinstance(ce, list) and len(ce) >= 2 and isinstance(ce[1], str):
                    mb = blocks.get(ce[1])
                    if isinstance(mb, dict):
                        val = ((mb.get("fields") or {}).get("CLONE_OPTION") or [""])[0]
                        if val and val != "_myself_" and val in names:
                            edges.append({"from": tn, "to": val, "kind": "clone"})
                            mermaid.append(f'  {_nid(tn)} -. clones .-> {_nid(val)}')
            elif op == "sensing_touchingobject":
                te = inputs.get("TOUCHINGOBJECTMENU")
                if isinstance(te, list) and len(te) >= 2 and isinstance(te[1], str):
                    mb = blocks.get(te[1])
                    if isinstance(mb, dict):
                        val = ((mb.get("fields") or {}).get("TOUCHINGOBJECTMENU") or [""])[0]
                        if val in names:
                            edges.append({"from": tn, "to": val, "kind": "touches"})
                            mermaid.append(f'  {_nid(tn)} -. touches .-> {_nid(val)}')

    seen_edges: set[tuple[str, str, str]] = set()
    for msg in sorted(set(senders) | set(receivers)):
        for src in sorted(senders[msg]):
            for dst in sorted(receivers[msg]):
                key = (src, dst, f"broadcast:{msg}")
                if key not in seen_edges:
                    seen_edges.add(key)
                    edges.append({"from": src, "to": dst, "kind": "broadcast", "label": msg})
                    mermaid.append(f'  {_nid(src)} -- "{msg}" --> {_nid(dst)}')

    return {
        "targets": names,
        "broadcast_senders": {k: sorted(v) for k, v in sorted(senders.items())},
        "broadcast_receivers": {k: sorted(v) for k, v in sorted(receivers.items())},
        "edges": edges,
        "mermaid": "\n".join(mermaid),
    }


def _impl_project_refactor(
    path: str,
    kind: str,
    old_name: str,
    new_name: str,
    target: Optional[str] = None,
) -> dict[str, Any]:
    """Safely rename sprites, variables, lists, broadcasts, costumes, or sounds across the project."""
    if kind == "sprite":
        return _impl_target_manage(path, "rename", name=old_name, new_name=new_name)
    if kind in ("variable", "list", "broadcast"):
        return _impl_state_manage(path, kind, "rename", target=target, name=old_name, new_name=new_name)
    if kind in ("costume", "sound"):
        if not target:
            raise ValueError(f"'target' is required when renaming a {kind}.")
        data, assets = ProjectStore.load(path)
        t = ProjectStore.find_target(data, target)
        arr = t.get("costumes" if kind == "costume" else "sounds") or []
        entry = next((x for x in arr if x.get("name") == old_name), None)
        if not entry:
            raise ValueError(f"{kind.title()} '{old_name}' not found on '{target}'.")
        entry["name"] = new_name
        menu_opcode = "looks_costume" if kind == "costume" else "sound_sounds_menu"
        menu_field = "COSTUME" if kind == "costume" else "SOUND_MENU"
        refs_updated = 0
        for b in (t.get("blocks") or {}).values():
            if isinstance(b, dict) and b.get("opcode") == menu_opcode:
                fv = (b.get("fields") or {}).get(menu_field)
                if isinstance(fv, list) and fv and fv[0] == old_name:
                    fv[0] = new_name
                    refs_updated += 1
        save_info = ProjectStore.save_atomic(path, data, assets)
        return {"kind": kind, "old_name": old_name, "new_name": new_name, "menu_refs_updated": refs_updated, "save_info": save_info}
    raise ValueError(f"Unsupported refactor kind: {kind}. Use sprite|variable|list|broadcast|costume|sound.")


def _impl_checkpoint_manage(
    path: str,
    action: str,
    label: Optional[str] = None,
    checkpoint_name: Optional[str] = None,
    keep_latest: int = 10,
) -> dict[str, Any]:
    """List, create, diff, restore, or prune snapshots inside .scratch_mcp_backups/."""
    p = ensure_file_path(path)
    bdir = ensure_file_path(str(p.parent / BACKUP_DIR_NAME))
    bdir.mkdir(parents=True, exist_ok=True)
    files: list[pathlib.Path] = []
    for entry in bdir.iterdir():
        if not entry.name.startswith(f"{p.stem}.") or entry.suffix != p.suffix:
            continue
        if _path_is_link_or_junction(entry):
            continue
        try:
            authorized_entry = ensure_file_path(str(entry))
            authorized_entry.relative_to(bdir)
            if authorized_entry.is_file():
                files.append(authorized_entry)
        except (OSError, RuntimeError, ValueError):
            continue
    files.sort(key=lambda entry: entry.stat().st_mtime_ns, reverse=True)
    if action == "list":
        return {"backup_dir": str(bdir), "checkpoints": [{"name": f.name, "size_bytes": f.stat().st_size, "path": str(f)} for f in files]}
    if action == "create":
        if not p.is_file():
            raise FileNotFoundError(f"Project file not found: {p}")
        safe_lbl = re.sub(r"[^A-Za-z0-9_-]", "", label or "manual")[:32] or "manual"
        dest = _create_project_backup(p, bdir, label=safe_lbl)
        return {"created": str(dest), "name": dest.name}
    if action == "prune":
        to_delete = files[max(0, int(keep_latest)):]
        for f in to_delete:
            f.unlink(missing_ok=True)
        return {"deleted_count": len(to_delete), "kept": len(files) - len(to_delete)}
    if action in ("diff", "restore"):
        if not checkpoint_name:
            if not files:
                raise ValueError("No checkpoints found.")
            chosen = files[0]
        else:
            chosen = next((f for f in files if f.name == checkpoint_name or str(f) == checkpoint_name), None)
            if not chosen:
                raise ValueError(f"Checkpoint '{checkpoint_name}' not found.")
        if action == "diff":
            return json.loads(_impl_project_diff(str(chosen), str(p), output_format="json"))
        # Safe atomic restore (backs up current state before overwriting)
        data, assets = ProjectStore.load(str(chosen))
        save_info = ProjectStore.save_atomic(str(p), data, assets, create_backup=True)
        return {"restored_from": chosen.name, "save_info": save_info}
    raise ValueError(f"Unknown checkpoint action: {action}. Use list|create|diff|restore|prune.")


def _impl_asset_extract(
    path: str,
    target: str,
    asset_kind: str,
    name: str,
    output_file: Optional[str] = None,
) -> dict[str, Any]:
    """Extract a costume, backdrop, or sound asset from an .sb3/.pmp to disk or base64."""
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    arr = t.get("costumes" if asset_kind in ("costume", "backdrop") else "sounds") or []
    entry = next((x for x in arr if x.get("name") == name), None)
    if not entry:
        raise ValueError(f"{asset_kind} '{name}' not found on '{target}'.")
    md5ext = entry.get("md5ext") or f"{entry.get('assetId')}.{entry.get('dataFormat')}"
    blob = assets.get(md5ext)
    if blob is None:
        raise ValueError(f"Asset blob '{md5ext}' missing from archive.")
    if output_file:
        out = ensure_file_path(output_file)
        with _atomic_output_stream(out) as output_stream:
            output_stream.write(blob)
        return {"output_file": str(out), "md5ext": md5ext, "size_bytes": len(blob)}
    return {
        "name": name, "md5ext": md5ext, "dataFormat": entry.get("dataFormat"),
        "size_bytes": len(blob),
        "text": blob.decode("utf-8", errors="replace") if entry.get("dataFormat") == "svg" else None,
        "base64": base64.b64encode(blob).decode("ascii") if len(blob) <= 256 * 1024 else None,
    }


def _impl_sound_generate_tone(
    preset: Optional[str] = None,
    waveform: str = "square",
    freq_start: float = 440.0,
    freq_end: float = 880.0,
    duration: float = 0.2,
    volume: float = 0.5,
    sample_rate: int = 22050,
    output_wav: Optional[str] = None,
    add_to_project: Optional[str] = None,
    target: Optional[str] = None,
    sound_name: Optional[str] = None,
) -> dict[str, Any]:
    """Synthesize a clean 16-bit mono WAV sound effect in pure Python stdlib."""
    presets: dict[str, dict[str, Any]] = {
        "beep": {"waveform": "sine", "freq_start": 660, "freq_end": 660, "duration": 0.14},
        "coin": {"waveform": "square", "freq_start": 988, "freq_end": 1319, "duration": 0.18},
        "jump": {"waveform": "square", "freq_start": 220, "freq_end": 660, "duration": 0.16},
        "laser": {"waveform": "saw", "freq_start": 1200, "freq_end": 180, "duration": 0.22},
        "hit": {"waveform": "noise", "freq_start": 240, "freq_end": 90, "duration": 0.15},
        "powerup": {"waveform": "triangle", "freq_start": 330, "freq_end": 1046, "duration": 0.32},
        "click": {"waveform": "sine", "freq_start": 900, "freq_end": 300, "duration": 0.05},
    }
    if preset:
        if preset not in presets:
            raise ValueError(f"Unknown preset '{preset}'. Available: {sorted(presets)}")
        p = presets[preset]
        waveform, freq_start, freq_end, duration = p["waveform"], p["freq_start"], p["freq_end"], p["duration"]

    dur = max(0.02, min(5.0, float(duration)))
    sr = max(8000, min(48000, int(sample_rate)))
    vol = max(0.0, min(1.0, float(volume)))
    n_samples = int(dur * sr)
    phase = 0.0
    frames = bytearray()
    rng = random.Random(42)

    for i in range(n_samples):
        t = i / max(1, n_samples - 1)
        freq = freq_start + (freq_end - freq_start) * t
        phase += (2.0 * math.pi * freq) / sr
        if waveform == "sine":
            raw = math.sin(phase)
        elif waveform == "square":
            raw = 1.0 if math.sin(phase) >= 0 else -1.0
        elif waveform == "triangle":
            raw = (2.0 / math.pi) * math.asin(math.sin(phase))
        elif waveform == "saw":
            raw = 2.0 * ((phase / (2.0 * math.pi)) % 1.0) - 1.0
        elif waveform == "noise":
            raw = rng.uniform(-1.0, 1.0)
        else:
            raise ValueError(f"Unsupported waveform: {waveform}. Use sine|square|triangle|saw|noise.")
        # Smooth 5ms attack & linear decay envelope prevents clicks
        env = min(1.0, i / max(1, int(sr * 0.005))) * (1.0 - 0.85 * t)
        sample = int(max(-32767, min(32767, raw * vol * env * 32767)))
        frames.extend(struct.pack("<h", sample))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))
    wav_bytes = buf.getvalue()

    res: dict[str, Any] = {"sample_rate": sr, "sample_count": n_samples, "duration": dur, "bytes": len(wav_bytes)}
    if output_wav:
        out = ensure_file_path(output_wav)
        with _atomic_output_stream(out) as output_stream:
            output_stream.write(wav_bytes)
        res["output_wav"] = str(out)
    if add_to_project:
        if not target:
            raise ValueError("'target' required when add_to_project is given.")
        sname = sound_name or preset or f"{waveform}_sfx"
        res["project_sound"] = _impl_sound_manage(
            add_to_project, target, "upsert", name=sname,
            source_base64=base64.b64encode(wav_bytes).decode("ascii"), data_format="wav",
        )
    return res


def _impl_vm_run_test(path: str, steps: list[dict[str, Any]], engine: str = "builtin") -> dict[str, Any]:
    """Execute a declarative action + assertion test suite against an .sb3/.pmp project."""
    use_engine = "turbowarp" if (engine == "auto" and NODE_SIDECAR.is_ready()) else ("builtin" if engine == "auto" else engine)
    _set_active_vm_engine(use_engine)
    if use_engine == "builtin":
        BUILTIN_VM.load(path)
    else:
        NODE_SIDECAR.call("load", {"path": str(ensure_file_path(path)), "engine": use_engine})

    def _snap() -> dict[str, Any]:
        return BUILTIN_VM.inspect("all") if use_engine == "builtin" else NODE_SIDECAR.call("inspect", {"what": "all"})

    def _get_var(s: dict[str, Any], target_name: str, var_name: str) -> Any:
        if use_engine == "builtin":
            return (s.get("variables", {}).get(target_name) or {}).get(var_name)
        t = next((x for x in s.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)
        return (t.get("variables") or {}).get(var_name) if t else None

    def _get_list(s: dict[str, Any], target_name: str, list_name: str) -> Any:
        if use_engine == "builtin":
            return (s.get("lists", {}).get(target_name) or {}).get(list_name)
        t = next((x for x in s.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)
        return (t.get("lists") or {}).get(list_name) if t else None

    def _get_target(s: dict[str, Any], target_name: str) -> Optional[dict[str, Any]]:
        return next((x for x in s.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)

    results: list[dict[str, Any]] = []
    failures = 0
    for idx, st in enumerate(steps):
        kind = st.get("do") or st.get("assert")
        is_assert = "assert" in st
        if not is_assert:
            if use_engine == "builtin":
                if kind == "green_flag":
                    BUILTIN_VM.green_flag()
                elif kind == "step":
                    BUILTIN_VM.step(int(st.get("frames", 1)))
                elif kind == "key_down":
                    BUILTIN_VM.key_down(str(st["key"]))
                elif kind == "key_up":
                    BUILTIN_VM.keys_down.discard(str(st["key"]).lower())
                elif kind == "mouse_move":
                    BUILTIN_VM.mouse_x, BUILTIN_VM.mouse_y = float(st["x"]), float(st["y"])
                elif kind == "mouse_down":
                    BUILTIN_VM.mouse_x, BUILTIN_VM.mouse_y, BUILTIN_VM.mouse_down = float(st.get("x", 0)), float(st.get("y", 0)), True
                elif kind == "mouse_up":
                    BUILTIN_VM.mouse_down = False
                elif kind == "click_target":
                    BUILTIN_VM.click_target(str(st["target"]))
                elif kind == "broadcast":
                    BUILTIN_VM.broadcast(str(st["message"]))
                elif kind == "answer":
                    BUILTIN_VM.answer_ask(str(st["text"]))
                else:
                    raise ValueError(f"Unknown test action at step {idx}: {kind}")
            else:
                if kind == "green_flag":
                    NODE_SIDECAR.call("greenFlag")
                elif kind == "step":
                    NODE_SIDECAR.call("step", {"frames": int(st.get("frames", 1))})
                elif kind == "key_down":
                    NODE_SIDECAR.call("input", {"action": "keyDown", "key": st["key"]})
                elif kind == "key_up":
                    NODE_SIDECAR.call("input", {"action": "keyUp", "key": st["key"]})
                elif kind == "mouse_move":
                    NODE_SIDECAR.call("input", {"action": "mouseMove", "x": st["x"], "y": st["y"]})
                elif kind == "mouse_down":
                    NODE_SIDECAR.call("input", {"action": "mouseDown", "x": st.get("x", 0), "y": st.get("y", 0)})
                elif kind == "mouse_up":
                    NODE_SIDECAR.call("input", {"action": "mouseUp", "x": st.get("x", 0), "y": st.get("y", 0)})
                elif kind == "broadcast":
                    NODE_SIDECAR.call("input", {"action": "broadcast", "message": st["message"]})
                elif kind == "answer":
                    NODE_SIDECAR.call("input", {"action": "answer", "text": st["text"]})
                else:
                    raise ValueError(f"Unknown test action for node engine at step {idx}: {kind}")
            continue

        s = _snap()
        ok = False
        actual: Any = None
        expected: Any = st.get("equals")
        if kind == "var":
            actual = _get_var(s, st.get("target", "Stage"), st["name"])
            ok = _scratch_eq(actual, expected)
        elif kind == "list_length":
            lst = _get_list(s, st.get("target", "Stage"), st["name"])
            actual = len(lst) if isinstance(lst, list) else None
            ok = actual == expected
        elif kind == "list_contains":
            lst = _get_list(s, st.get("target", "Stage"), st["name"])
            actual = lst
            ok = isinstance(lst, list) and any(_scratch_eq(x, expected) for x in lst)
        elif kind == "prop":
            t = _get_target(s, st["target"])
            actual = t.get(st["prop"]) if t else None
            if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
                ok = abs(actual - expected) <= float(st.get("tol", 0.5))
            else:
                ok = actual == expected
        elif kind == "clone_count":
            actual = s.get("cloneCount")
            ok = actual == expected
        elif kind == "threads_idle":
            actual = s.get("activeThreads")
            ok = actual == 0
        elif kind == "broadcast_seen":
            actual = s.get("recentBroadcasts", [])
            ok = str(expected) in actual
        elif kind == "log_contains":
            actual = s.get("recentLogs", [])
            ok = any(str(expected) in line for line in actual)
        else:
            raise ValueError(f"Unknown assertion at step {idx}: {kind}")

        if not ok:
            failures += 1
        results.append({"step": idx, "assert": kind, "ok": ok, "expected": expected, "actual": actual})

    return {
        "engine": use_engine,
        "passed": failures == 0,
        "assertions": len(results),
        "failures": failures,
        "results": results,
        "final_state": _snap(),
    }


def _impl_vm_watch(
    kind: str,
    target_name: str,
    name: str,
    condition: str = "changed",
    expected_value: Any = None,
    max_frames: int = 300,
    engine: str = "active",
) -> dict[str, Any]:
    """Poll a compact VM snapshot until one variable/list/property reaches a condition."""
    use_engine = ACTIVE_VM_ENGINE if engine == "active" else engine
    kind = str(kind).lower()
    condition = str(condition).lower()
    if kind not in ("variable", "list", "property"):
        raise ValueError("kind must be variable, list, or property.")
    if condition not in ("changed", "equals", "not_equals", "contains"):
        raise ValueError("condition must be changed, equals, not_equals, or contains.")
    prop_map = {"x": "x", "y": "y", "direction": "direction", "size": "size", "visible": "visible", "volume": "volume", "costume": "currentCostume", "currentcostume": "currentCostume"}
    if kind == "property" and name.lower() not in prop_map:
        raise ValueError(f"Unsupported watched property '{name}'. Supported: {sorted(prop_map)}")

    def _snapshot():
        if use_engine == "builtin":
            return BUILTIN_VM.inspect("all")
        if use_engine in ("turbowarp", "penguinmod", "node"):
            return NODE_SIDECAR.call("inspect", {"what": "all"})
        raise ValueError(f"Unknown VM engine '{use_engine}'. Load a VM first or select builtin/turbowarp/penguinmod.")

    def _read(snap: dict[str, Any]):
        if kind in ("variable", "list"):
            group = "variables" if kind == "variable" else "lists"
            if use_engine == "builtin":
                table = snap.get(group) or {}
                target_map = table.get(target_name) or {}
            else:
                row = next((x for x in snap.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)
                if row is None:
                    raise ValueError(f"VM target '{target_name}' not found.")
                target_map = row.get(group) or {}
            if name not in target_map:
                raise ValueError(f"{kind.title()} '{name}' not found on '{target_name}'.")
            return target_map[name]
        row = next((x for x in snap.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)
        if row is None:
            raise ValueError(f"VM target '{target_name}' not found.")
        key = prop_map[name.lower()]
        if key not in row:
            raise ValueError(f"Property '{name}' is not exposed by the selected VM.")
        return row[key]

    def _summary_value(value: Any):
        if isinstance(value, list):
            return {"length": len(value), "preview": value[:10]}
        if isinstance(value, str) and len(value) > 160:
            return value[:159] + "…"
        return value

    before_snap = _snapshot()
    initial = _read(before_snap)
    def _matches(current: Any) -> bool:
        if condition == "changed":
            return current != initial
        if condition == "equals":
            return _scratch_eq(current, expected_value)
        if condition == "not_equals":
            return not _scratch_eq(current, expected_value)
        if condition == "contains":
            try:
                return expected_value in current
            except TypeError:
                return False
        return False

    limit = max(1, min(int(max_frames), 10000))
    final_snap = before_snap
    hit = False
    frames = 0
    for frames in range(1, limit + 1):
        if use_engine == "builtin":
            BUILTIN_VM.step(1)
        else:
            NODE_SIDECAR.call("step", {"frames": 1, "what": "all"})
        final_snap = _snapshot()
        current = _read(final_snap)
        if _matches(current):
            hit = True
            break
    final = _read(final_snap)
    summary = {k: final_snap.get(k) for k in ("engine", "frames", "virtualTime", "activeThreads", "pausedThreads", "cloneCount") if k in final_snap}
    return {
        "hit": hit, "frames_advanced": frames, "condition": condition,
        "watch": {"kind": kind, "target": target_name, "name": name},
        "initial": _summary_value(initial), "final": _summary_value(final),
        "expected": _summary_value(expected_value) if condition in ("equals", "not_equals", "contains") else None,
        "summary": summary,
    }


def _impl_vm_profile(top_n: int = 30, reset: bool = False) -> dict[str, Any]:
    """Return bounded built-in VM execution counts and static block coverage."""
    if BUILTIN_VM.project_data is None:
        raise RuntimeError("Load a project with vm_load before profiling.")
    top_n = max(1, min(int(top_n), 100))
    known: dict[tuple[str, str], dict[str, Any]] = {}
    executable_total = 0
    for target in BUILTIN_VM.targets:
        blocks = target.template.get("blocks") or {}
        for bid, block in blocks.items():
            if not isinstance(block, dict):
                continue
            executable_total += 1
            known[(target.name, str(bid))] = {"target": target.name, "block_id": str(bid), "opcode": str(block.get("opcode", ""))}
    hot = []
    for key, count in sorted(BUILTIN_VM.block_exec_counts.items(), key=lambda x: (-x[1], x[0][0], x[0][1]))[:top_n]:
        row = dict(known.get(key) or {"target": key[0], "block_id": key[1], "opcode": "unknown"})
        row["executions"] = count
        hot.append(row)
    executed_unique = sum(1 for key in BUILTIN_VM.block_exec_counts if BUILTIN_VM.block_exec_counts[key] > 0)
    total_ops = BUILTIN_VM.profile_total_ops
    result = {
        "engine": "builtin",
        "frames": BUILTIN_VM.frame_count,
        "total_block_executions": total_ops,
        "unique_blocks_executed": executed_unique,
        "static_blocks": executable_total,
        "block_coverage_percent": round(100.0 * executed_unique / executable_total, 2) if executable_total else 0.0,
        "opcode_counts": dict(sorted(BUILTIN_VM.opcode_exec_counts.items(), key=lambda x: (-x[1], x[0]))[:top_n]),
        "hot_blocks": hot,
        "note": "Instruction counts are from the built-in VM subset; coverage is a static block-visited ratio, not branch or path coverage.",
    }
    if reset:
        BUILTIN_VM.block_exec_counts.clear()
        BUILTIN_VM.opcode_exec_counts.clear()
        BUILTIN_VM.profile_total_ops = 0
        result["profile_reset"] = True
    return result


# ---------------------------------------------------------------------------
# Built-in End-to-End Self-Test Suite (`python scratch_mcp_server.py --self-test`)
# ---------------------------------------------------------------------------
def run_self_test() -> int:
    print(f"Running Scratch Studio MCP v{SERVER_VERSION} self-test (100% standalone)...")
    with tempfile.TemporaryDirectory(prefix="scratch_mcp_test_") as td:
        p1 = os.path.join(td, "demo.sb3")
        p2 = os.path.join(td, "demo_v2.sb3")
        p_sp3 = os.path.join(td, "hero.sprite3")
        p_sim = os.path.join(td, "sim_dir")
        os.makedirs(p_sim)

        # 1. Create fresh project + checkpoint
        _impl_project_create(p1, with_starter_sprite=True)
        assert os.path.isfile(p1)
        _impl_checkpoint_manage(p1, "create", label="init")

        # 2. State, monitors, comments (_twconfig_ guard), sprite, costume, and WAV SFX
        _impl_state_manage(p1, "variable", "create", name="score", value=0, monitor_opts={"visible": True, "mode": "large"})
        _impl_state_manage(p1, "list", "create", name="history", items=["boot"])
        _impl_state_manage(p1, "broadcast", "create", name="level_up")
        _impl_state_manage(p1, "broadcast", "create", name="temp_msg")
        _impl_state_manage(p1, "broadcast", "delete", name="temp_msg")
        mon_res = _impl_state_manage(p1, "monitor", "list")
        assert len(mon_res["monitors"]) == 1
        _impl_state_manage(p1, "monitor", "update", name="score", monitor_opts={"x": 16, "y": 14, "visible": True})
        _impl_target_manage(p1, "create", name="Hero", props={"x": -100, "y": 20, "size": 120})
        _impl_costume_manage(
            p1, "Hero", "upsert", name="rocket",
            source_svg='<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60" viewBox="0 0 60 60"><polygon points="30,4 54,54 6,54" fill="#00B894"/></svg>',
        )
        tone = _impl_sound_generate_tone(preset="coin", add_to_project=p1, target="Hero", sound_name="coin_sfx")
        assert tone["bytes"] > 1000
        cm = _impl_comment_manage(p1, "Hero", "create", text="Main player logic", x=40, y=40)
        _impl_comment_manage(p1, "Hero", "update", comment_id=cm["comment_id"], text="Updated hero note")

        # 3. Extensions catalog & custom block using $arg shortcut + pen/effects blocks
        _impl_extension_manage(p1, "add", extension_id="pen")
        assert "faceSensing" in OFFICIAL_EXTENSIONS
        _impl_custom_block_add(
            p1, "Hero", "add_points %s", arg_names=["pts"], warp=True,
            body_chain=[
                {"opcode": "data_changevariableby", "fields": {"VARIABLE": "score"}, "inputs": {"VALUE": {"$arg": "pts"}}},
                {"opcode": "data_addtolist", "fields": {"LIST": "history"}, "inputs": {"ITEM": {"$var": "score"}}},
            ],
            x=20, y=220,
        )
        _impl_block_patch_ast(p1, "Hero", [
            {
                "op": "add_chain",
                "x": 20, "y": 20,
                "chain": [
                    {"opcode": "event_whenflagclicked"},
                    {"opcode": "pen_clear"},
                    {"opcode": "pen_setPenColorToColor", "inputs": {"COLOR": {"$color": "#3ED9C0"}}},
                    {"opcode": "pen_setPenSizeTo", "inputs": {"SIZE": 4}},
                    {"opcode": "pen_penDown"},
                    {"opcode": "motion_gotoxy", "inputs": {"X": 0, "Y": 0}},
                    {"opcode": "looks_seteffectto", "fields": {"EFFECT": "GHOST"}, "inputs": {"VALUE": 10}},
                    {"opcode": "control_repeat", "inputs": {"TIMES": 3}, "substack": [
                        {"opcode": "procedures_call", "proccode": "add_points %s", "args": [5], "warp": True},
                        {"opcode": "motion_changexby", "inputs": {"DX": 10}},
                    ]},
                    {"opcode": "pen_penUp"},
                    {"opcode": "event_broadcastandwait", "inputs": {"BROADCAST_INPUT": "level_up"}},
                    {"opcode": "looks_say", "inputs": {"MESSAGE": {"opcode": "operator_join", "inputs": {"STRING1": "Score=", "STRING2": {"$var": "score"}}}}},
                ],
            },
            {
                "op": "add_chain",
                "x": 360, "y": 20,
                "chain": [
                    {"opcode": "event_whenbroadcastreceived", "fields": {"BROADCAST_OPTION": "level_up"}},
                    {"opcode": "data_changevariableby", "fields": {"VARIABLE": "score"}, "inputs": {"VALUE": 5}},
                ],
            },
        ])

        # Verify recursive delete_script works cleanly without leaving dangling pointers
        tmp_chain = _impl_block_patch_ast(p1, "Hero", [
            {"op": "add_chain", "x": 600, "y": 20, "chain": [{"opcode": "looks_show"}, {"opcode": "looks_hide"}]},
        ])
        _impl_block_patch_ast(p1, "Hero", [
            {"op": "delete_script", "top_id": tmp_chain["results"][0]["top_id"]},
        ])

        # 4. Layout tidy-up + TurboWarp config + _twconfig_ delete guard
        _impl_blocks_layout(p1, target="Hero", columns=2)
        tw_res = _impl_runtime_config(p1, "set", stage_width=640, stage_height=360, framerate=60, max_clones="Infinity", fencing=False)
        blocked = False
        try:
            _impl_comment_manage(p1, "Stage", "delete", comment_id=tw_res["comment_id"])
        except ValueError:
            blocked = True
        assert blocked, "_twconfig_ delete guard failed!"

        # 5. Search, Audit, Graph, Scripts List, HTML Report (with thumbnails) & SVG Stage Render
        hits = _impl_project_search(p1, "add_points")
        assert hits["count"] >= 2, f"Search missed add_points: {hits}"
        audit = _impl_project_audit(p1, target_editor="turbowarp")
        assert audit["validation"]["ok"], f"Audit validation failed: {audit}"
        assert audit["health_score"] >= 80, f"Unexpectedly low health score: {audit}"
        graph = _impl_project_graph(p1)
        assert "flowchart LR" in graph["mermaid"] and "level_up" in graph["mermaid"]
        slist = _impl_scripts_list(p1, target="Hero")
        assert len(slist["targets"]["Hero"]) == 3
        html_rep = _impl_project_report_export(p1, export_format="html", embed_thumbnails=True)
        assert "data:image/svg+xml;base64," in html_rep["content"]
        static_svg = _impl_stage_render_svg(p1)
        assert "<svg" in static_svg["svg"] and "score" in static_svg["svg"]

        # 6. Declarative automated VM test suite (tests pen, ghost effect, broadcastandwait -> 20!)
        test_res = _impl_vm_run_test(p1, [
            {"do": "green_flag"},
            {"do": "step", "frames": 15},
            {"assert": "threads_idle"},
            {"assert": "var", "target": "Stage", "name": "score", "equals": 20},
            {"assert": "prop", "target": "Hero", "prop": "x", "equals": 30},
            {"assert": "prop", "target": "Hero", "prop": "sayText", "equals": "Score=20"},
            {"assert": "prop", "target": "Hero", "prop": "penDown", "equals": False},
            {"assert": "list_length", "target": "Stage", "name": "history", "equals": 4},
            {"assert": "broadcast_seen", "equals": "level_up"},
        ])
        assert test_res["passed"], f"VM test suite failed: {test_res}"
        live_svg = _impl_stage_render_svg(use_live_vm=True)
        assert "<line " in live_svg["svg"] and "Score=20" in live_svg["svg"]

        # 7. .sprite3 export & import round-trip
        sp_exp = ProjectStore.export_sprite3(p1, "Hero", p_sp3)
        assert os.path.isfile(p_sp3) and sp_exp["asset_count"] >= 2
        p_imp = os.path.join(td, "import_target.sb3")
        _impl_project_create(p_imp, with_starter_sprite=False)
        sp_imp = ProjectStore.import_sprite3(p_imp, p_sp3, sprite_name="ImportedHero")
        assert sp_imp["imported_as"] == "ImportedHero"
        assert validate_project(p_imp, target_editor="turbowarp")["ok"]

        # 8. Autofix test (inject dangling pointer + wrong topLevel and repair it!)
        d_fix, a_fix = ProjectStore.load(p1)
        hero_t = ProjectStore.find_target(d_fix, "Hero")
        first_bid = next(iter(hero_t["blocks"]))
        hero_t["blocks"][first_bid]["next"] = "NONEXISTENT_ID"
        ProjectStore.save_atomic(p2, d_fix, a_fix, create_backup=False)
        fix_preview = _impl_project_autofix(p2, apply=False)
        assert fix_preview["fix_count"] >= 1
        fix_done = _impl_project_autofix(p2, apply=True)
        assert fix_done["validation"]["ok"], f"Autofix did not restore validity: {fix_done}"

        # 9. Refactor variable & broadcast rename (verifies inline [12, name, id] updates!)
        shutil.copy2(p1, p2)
        _impl_project_refactor(p2, "variable", "score", "points")
        _impl_project_refactor(p2, "broadcast", "level_up", "stage_clear")
        _impl_project_refactor(p2, "sprite", "Hero", "Pilot")
        _impl_project_refactor(p2, "costume", "rocket", "starship", target="Pilot")
        diff_json = json.loads(_impl_project_diff(p1, p2, output_format="json"))
        assert not diff_json["summary"]["identical"]
        assert any("renamed" in d["title"].lower() for d in diff_json["differences"]), f"Rename detection missed: {diff_json['differences']}"
        diff_html = _impl_project_diff(p1, p2, output_format="html")
        assert "ScratchDiff Report" in diff_html

        # 10. Ensure renamed v2 STILL passes VM tests cleanly!
        v2_res = _impl_vm_run_test(p2, [
            {"do": "green_flag"},
            {"do": "step", "frames": 15},
            {"assert": "var", "target": "Stage", "name": "points", "equals": 20},
            {"assert": "broadcast_seen", "equals": "stage_clear"},
        ])
        assert v2_res["passed"], f"Refactored v2 VM test failed: {v2_res}"

        # 11. Similarity check (JSON + HTML) + cleaner (strip comments & bloat + bytes saved) + extract
        shutil.copy2(p1, os.path.join(p_sim, "a.sb3"))
        shutil.copy2(p2, os.path.join(p_sim, "b.sb3"))
        sim = json.loads(_impl_project_similarity(p_sim, threshold=0.5))
        assert sim["pair_count"] == 1 and sim["pairs"][0]["overall"] > 0.5
        sim_html = _impl_project_similarity(p_sim, threshold=0.5, output_format="html")
        assert "Scratch Similarity Check" in sim_html
        _impl_state_manage(p2, "variable", "create", name="bloat", value="X" * 2000)
        preview = _impl_project_clean(p2, var_threshold=1000, apply=False, prune_unused_state=True, strip_comments=True)
        assert preview["count"] == 1 and preview["extra_cleanup"]["comments_to_strip"] >= 1
        cleaned = _impl_project_clean(p2, var_threshold=1000, apply=True, prune_unused_state=True, strip_comments=True)
        assert cleaned["applied"] and os.path.isfile(cleaned["output_path"]) and "saved_bytes" in cleaned
        ext_svg = _impl_asset_extract(p1, "Hero", "costume", "rocket")
        assert "<polygon" in (ext_svg["text"] or "")

        # 12. Checkpoint list
        cps = _impl_checkpoint_manage(p1, "list")
        assert len(cps["checkpoints"]) >= 1

        # 13. V4 cached compact context, semantic traces, script explanation, impact, test plan
        ctx_v4 = _impl_project_context(p1, focus="all", max_items=50, max_chars=30000)
        parsed_ctx = json.loads(ctx_v4["compact_context"])
        assert parsed_ctx["counts"]["scripts"] >= 2 and ctx_v4["estimated_tokens"] > 0
        idx_v4 = _build_project_index(ProjectStore.load(p1)[0])
        hero_scripts = [s for s in idx_v4["scripts"] if s["target"] == "Hero"]
        assert hero_scripts, "V4 script index failed to find Hero scripts."
        trace_v4 = _impl_project_trace(p1, "variable", "score")
        assert trace_v4["count"] >= 2, f"Variable trace missed score references: {trace_v4}"
        btrace_v4 = _impl_project_trace(p1, "broadcast", "level_up")
        assert btrace_v4["flow"]["senders"] and btrace_v4["flow"]["receivers"]
        explain_v4 = _impl_script_explain(p1, "Hero", hero_scripts[0]["id"])
        assert explain_v4["block_count"] > 0 and explain_v4["pseudocode"]
        impact_v4 = _impl_project_impact(p1, [{"kind": "variable", "name": "score"}])
        assert impact_v4["direct_count"] > 0
        plan_v4 = _impl_project_test_plan(p1)
        assert plan_v4["scenario_count"] >= 2
        optimize_v4 = _impl_project_optimize(p1)
        assert "suggestions" in optimize_v4

        # 14. V4 transaction: isolated multi-edit, preview, validation, conflict-safe commit
        p_tx = os.path.join(td, "transaction.sb3")
        shutil.copy2(p1, p_tx)
        tx = _impl_project_edit("begin", path=p_tx)
        staged = _impl_project_edit("apply", transaction_id=tx["transaction_id"], actions=[
            {"op": "rename", "params": {"kind": "variable", "old_name": "score", "new_name": "points"}},
            {"op": "blocks_layout", "params": {"target": "Hero", "columns": 2}},
        ])
        assert staged["status"] == "staged" and staged["validation"]["ok"], f"V4 transaction apply failed: {staged}"
        assert isinstance(staged["results"][0]["result"], dict)
        tx_preview = _impl_project_edit("preview", transaction_id=tx["transaction_id"])
        assert tx_preview["status"] == "preview" and tx_preview["validation"]["ok"]
        tx_commit = _impl_project_edit("commit", transaction_id=tx["transaction_id"])
        assert tx_commit["status"] == "committed"
        tx_data, _ = ProjectStore.load(p_tx)
        assert any(v[0] == "points" for v in ProjectStore.find_stage(tx_data)["variables"].values())

        # 15. One-call project_edit plan stages and previews a full batch.
        p_plan = os.path.join(td, "plan_preview.sb3")
        shutil.copy2(p1, p_plan)
        plan_result = _impl_project_edit("plan", path=p_plan, actions=[
            {"op": "rename", "params": {"kind": "variable", "old_name": "score", "new_name": "plan_score"}},
            {"op": "blocks_layout", "params": {"target": "Hero", "columns": 2}},
        ])
        assert plan_result["status"] == "ready_to_commit" and plan_result["preview"]["validation"]["ok"]
        committed_plan = _impl_project_edit("commit", transaction_id=plan_result["transaction_id"])
        assert committed_plan["status"] == "committed"

        # 16. V4 rollback never modifies the source project.
        p_rb = os.path.join(td, "rollback.sb3")
        shutil.copy2(p1, p_rb)
        before_rb = _project_fingerprint(p_rb)
        tx_rb = _impl_project_edit("begin", path=p_rb)
        _impl_project_edit("apply", transaction_id=tx_rb["transaction_id"], actions=[
            {"op": "target_manage", "params": {"action": "create", "name": "TemporarySprite"}}
        ])
        rolled = _impl_project_edit("rollback", transaction_id=tx_rb["transaction_id"])
        assert rolled["status"] == "rolled_back" and _project_fingerprint(p_rb) == before_rb

        # 17. Duplicate sprite gets fresh block and custom-procedure argument IDs.
        p_dup = os.path.join(td, "duplicate_sprite.sb3")
        shutil.copy2(p1, p_dup)
        _impl_state_manage(p_dup, "variable", "create", target="Hero", name="localCounter", value=7)
        _impl_target_manage(p_dup, "duplicate", name="Hero", new_name="HeroCopy")
        dup_data, _ = ProjectStore.load(p_dup)
        src_t, copy_t = ProjectStore.find_target(dup_data, "Hero"), ProjectStore.find_target(dup_data, "HeroCopy")
        assert not (set(src_t["blocks"]) & set(copy_t["blocks"])), "Duplicated sprite reused block IDs."
        assert not (set(src_t["variables"]) & set(copy_t["variables"])), "Duplicated sprite reused local variable IDs."
        def _proc_arg_ids(t):
            out = set()
            for b in (t.get("blocks") or {}).values():
                if isinstance(b, dict) and b.get("opcode") == "procedures_prototype":
                    raw_ids = (b.get("mutation") or {}).get("argumentids", "[]")
                    out.update(json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids)
            return out
        assert not (_proc_arg_ids(src_t) & _proc_arg_ids(copy_t)), "Duplicated sprite reused custom-block argument IDs."
        assert validate_project(p_dup, "turbowarp")["ok"], "Duplicated sprite produced invalid project structure."

        # 18. AST detach/reconnect/delete operations preserve valid next and parent links.
        p_ast = os.path.join(td, "ast_edits.sb3")
        _impl_project_create(p_ast, with_starter_sprite=False)
        _impl_target_manage(p_ast, "create", name="TestSprite")
        _impl_block_patch_ast(p_ast, "TestSprite", [{"op": "add_chain", "chain": [
            {"opcode": "event_whenflagclicked"}, {"opcode": "looks_show"}, {"opcode": "looks_hide"}
        ]}])
        ast_data, _ = ProjectStore.load(p_ast)
        ast_blocks = ProjectStore.find_target(ast_data, "TestSprite")["blocks"]
        hat_id = next(bid for bid, b in ast_blocks.items() if b.get("opcode") == "event_whenflagclicked")
        show_id = ast_blocks[hat_id]["next"]
        hide_id = ast_blocks[show_id]["next"]
        _impl_block_patch_ast(p_ast, "TestSprite", [{"op": "delete_block", "id": show_id, "recursive": False}])
        ast_data, _ = ProjectStore.load(p_ast); ast_blocks = ProjectStore.find_target(ast_data, "TestSprite")["blocks"]
        assert ast_blocks[hat_id]["next"] == hide_id and ast_blocks[hide_id]["parent"] == hat_id
        _impl_block_patch_ast(p_ast, "TestSprite", [{"op": "move_top_level", "id": hide_id, "x": 300, "y": 50}])
        ast_data, _ = ProjectStore.load(p_ast); ast_blocks = ProjectStore.find_target(ast_data, "TestSprite")["blocks"]
        assert ast_blocks[hat_id]["next"] is None and ast_blocks[hide_id]["topLevel"] and ast_blocks[hide_id]["parent"] is None
        _impl_block_patch_ast(p_ast, "TestSprite", [{"op": "connect_next", "prev_id": hat_id, "next_id": hide_id}])
        cycle_blocked = False
        try:
            _impl_block_patch_ast(p_ast, "TestSprite", [{"op": "connect_next", "prev_id": hide_id, "next_id": hat_id}])
        except ValueError:
            cycle_blocked = True
        assert cycle_blocked and validate_project(p_ast, "turbowarp")["ok"]

        # 19. Sprite rename updates menu references on other targets; Stage stays immutable.
        p_rename = os.path.join(td, "sprite_rename.sb3")
        _impl_project_create(p_rename, with_starter_sprite=False)
        _impl_target_manage(p_rename, "create", name="OldSprite")
        _impl_target_manage(p_rename, "create", name="Watcher")
        rd, ra = ProjectStore.load(p_rename)
        watcher = ProjectStore.find_target(rd, "Watcher")
        watcher.setdefault("blocks", {})["test_menu"] = {"opcode": "sensing_touchingobjectmenu", "next": None, "parent": None, "inputs": {}, "fields": {"TOUCHINGOBJECTMENU": ["OldSprite", None]}, "shadow": True, "topLevel": False}
        ProjectStore.save_atomic(p_rename, rd, ra, create_backup=False)
        _impl_project_refactor(p_rename, "sprite", "OldSprite", "NewSprite")
        rd, _ = ProjectStore.load(p_rename)
        assert ProjectStore.find_target(rd, "Watcher")["blocks"]["test_menu"]["fields"]["TOUCHINGOBJECTMENU"][0] == "NewSprite"
        stage_rename_blocked = False
        try:
            _impl_project_refactor(p_rename, "sprite", "Stage", "MainStage")
        except ValueError:
            stage_rename_blocked = True
        assert stage_rename_blocked

        # 20. Same-named local/global symbols are distinguishable by stable ID.
        p_symbols = os.path.join(td, "symbol_scopes.sb3")
        shutil.copy2(p1, p_symbols)
        _impl_state_manage(p_symbols, "variable", "create", target="Hero", name="score", value=99)
        scoped_data, _ = ProjectStore.load(p_symbols)
        local_score_id = next(vid for vid, row in ProjectStore.find_target(scoped_data, "Hero")["variables"].items() if row[0] == "score")
        symbol_trace = _impl_project_trace(p_symbols, "variable", "score")
        assert symbol_trace["ambiguous_name"] and len(symbol_trace["symbols"]) == 2
        local_trace = _impl_project_trace(p_symbols, "variable", "score", target="Hero", symbol_id=local_score_id)
        assert local_trace["symbol_count"] == 1 and local_trace["symbols"][0]["id"] == local_score_id
        assert all(row.get("symbol_id") == local_score_id for row in local_trace["references"])

        # 21. SVG vector editing and PCM WAV processing are safe, repeatable batches.
        svg_res = _impl_costume_svg_edit(p1, "Hero", "rocket", [
            {"op": "add_rect", "id": "mcp_test_rect", "x": 2, "y": 3, "width": 8, "height": 9, "fill": "#ff0000"},
            {"op": "set_transform", "id": "mcp_test_rect", "transform": "translate(1 2)"},
        ])
        assert svg_res["changed_count"] == 2 and svg_res["svg_bytes"] > 0
        svg_remove = _impl_costume_svg_edit(p1, "Hero", "rocket", [{"op": "remove_element", "id": "mcp_test_rect"}])
        assert svg_remove["changed_count"] == 1
        invalid_viewbox_blocked = False
        try:
            _impl_costume_svg_edit(p1, "Hero", "rocket", [{"op": "set_viewbox", "viewBox": [0, 0, float("nan"), 10]}])
        except ValueError:
            invalid_viewbox_blocked = True
        assert invalid_viewbox_blocked
        wav_res = _impl_sound_wav_process(p1, "Hero", "coin_sfx", [
            {"op": "volume", "factor": 0.8}, {"op": "fade_out", "seconds": 0.02}, {"op": "append_silence", "seconds": 0.01}
        ])
        assert wav_res["frames"] > 0 and wav_res["duration_seconds"] > 0

        # 22. A failed transaction batch rolls back all of that batch's actions.
        p_batch = os.path.join(td, "batch_atomic.sb3")
        shutil.copy2(p1, p_batch)
        tx_batch = _impl_project_edit("begin", path=p_batch)
        batch_fail = _impl_project_edit("apply", transaction_id=tx_batch["transaction_id"], actions=[
            {"op": "rename", "params": {"kind": "variable", "old_name": "score", "new_name": "points"}},
            {"op": "not_a_real_operation", "params": {}},
        ])
        assert batch_fail["status"] == "apply_failed" and batch_fail["rolled_back_batch"]
        staged_ctx = json.loads(_impl_project_context(_EDIT_SESSIONS[tx_batch["transaction_id"]]["staged_path"], focus="state")["compact_context"])
        assert any(v["name"] == "score" for v in staged_ctx.get("variables", [])) and not any(v["name"] == "points" for v in staged_ctx.get("variables", []))
        _impl_project_edit("rollback", transaction_id=tx_batch["transaction_id"])

        # 23. AI context cache invalidates immediately after writes; query truncation is accurate.
        p_cache = os.path.join(td, "cache_invalidation.sb3")
        _impl_project_create(p_cache, with_starter_sprite=False)
        before_ctx = _impl_project_context(p_cache, focus="overview")
        _impl_target_manage(p_cache, "create", name="CacheProbe")
        after_ctx = _impl_project_context(p_cache, focus="overview")
        after_counts = json.loads(after_ctx["compact_context"])["counts"]
        before_counts = json.loads(before_ctx["compact_context"])["counts"]
        assert after_counts["targets"] == before_counts["targets"] + 1
        bounded_ctx = _impl_project_context(p1, focus="all", max_items=200, max_chars=1200)
        assert len(bounded_ctx["compact_context"]) <= 1200
        assert json.loads(bounded_ctx["compact_context"])["counts"]["targets"] >= 1

        # 24. Built-in VM breakpoints pause before a block and can resume once.
        p_debug = os.path.join(td, "debug_breakpoints.sb3")
        _impl_project_create(p_debug, with_starter_sprite=False)
        _impl_target_manage(p_debug, "create", name="Debugger")
        _impl_state_manage(p_debug, "variable", "create", name="counter", value=0)
        _impl_block_patch_ast(p_debug, "Debugger", [{"op": "add_chain", "chain": [
            {"opcode": "event_whenflagclicked"},
            {"opcode": "data_changevariableby", "fields": {"VARIABLE": "counter"}, "inputs": {"VALUE": 1}},
            {"opcode": "data_changevariableby", "fields": {"VARIABLE": "counter"}, "inputs": {"VALUE": 2}},
        ]}])
        dd, _ = ProjectStore.load(p_debug)
        dt = ProjectStore.find_target(dd, "Debugger")
        second_change = next(bid for bid, b in dt["blocks"].items() if b.get("opcode") == "data_changevariableby" and b.get("next") is None)
        BUILTIN_VM.load(p_debug)
        BUILTIN_VM.breakpoints = {second_change}
        BUILTIN_VM.green_flag()
        debug_limit = None
        for _ in range(20):
            BUILTIN_VM.step(1)
            if any(t.status == "paused" for t in BUILTIN_VM.threads):
                debug_limit = BUILTIN_VM.inspect("threads")
                break
        assert debug_limit and debug_limit["pausedThreads"] == 1
        paused_value = BUILTIN_VM.inspect("variables")["variables"]["Stage"]["counter"]
        assert paused_value == 1
        paused_thread = next(t for t in BUILTIN_VM.threads if t.status == "paused")
        BUILTIN_VM._breakpoint_skip_once.add((paused_thread.id, second_change))
        paused_thread.status = "running"
        BUILTIN_VM.breakpoints.clear()
        BUILTIN_VM.run_until(lambda snap: snap["activeThreads"] == 0, max_frames=20)
        final_value = BUILTIN_VM.inspect("variables")["variables"]["Stage"]["counter"]
        assert final_value == 3

        # 25. Tool discovery works without the optional MCP SDK installed.
        listed_tools = _registered_server_names("tool")
        listed_resources = _registered_server_names("resource")
        assert {"project_context", "project_edit", "project_notes", "vm_debug", "vm_watch", "vm_profile", "costume_svg_edit", "sound_wav_process"}.issubset(set(listed_tools))
        assert {"scratch://guide/ai-workflow", "scratch://guide/debugging"}.issubset(set(listed_resources))

        # 26. Project notes persist independently of the .sb3 and are retrievable.
        plan_fp_before_notes = _project_fingerprint(p_plan)
        notes_set = _impl_project_notes(p_plan, "set", key="architecture", value={"engine": "Scratch", "invariant": "Stage cannot be renamed"}, category="decision")
        assert _project_fingerprint(p_plan) == plan_fp_before_notes, "Project notes modified the .sb3 archive."
        notes_get = _impl_project_notes(p_plan, "get", key="architecture")
        notes_list = _impl_project_notes(p_plan, "list")
        assert notes_set["status"] == "saved" and notes_get["found"] and notes_get["note"]["value"]["engine"] == "Scratch"
        assert notes_list["note_count"] == 1
        _impl_project_notes(p_plan, "delete", key="architecture")
        assert _impl_project_notes(p_plan, "summary")["note_count"] == 0

        # 27. vm_watch detects a state change and reports bounded values.
        BUILTIN_VM.load(p_debug)
        BUILTIN_VM.green_flag()
        watch_result = _impl_vm_watch("variable", "Stage", "counter", condition="changed", max_frames=20, engine="builtin")
        assert watch_result["hit"] and watch_result["initial"] == 0 and watch_result["final"] == 3
        profile_result = _impl_vm_profile(top_n=10)
        assert profile_result["total_block_executions"] >= 2 and profile_result["unique_blocks_executed"] >= 2
        assert profile_result["block_coverage_percent"] > 0

        print(f"ALL V{SERVER_VERSION} SELF-TESTS PASSED!")
        print(json.dumps({
            "status": _impl_server_status(),
            "health_score": audit["health_score"],
            "similarity": sim["pairs"][0]["overall"],
            "pen_strokes": test_res["final_state"]["penStrokeCount"],
            "cleaned_saved_bytes": cleaned["saved_bytes"],
        }, indent=2))
    return 0


# ---------------------------------------------------------------------------
# V4 AI-FIRST PROJECT INTELLIGENCE, TOKEN-EFFICIENT CONTEXT & TRANSACTIONS
# ---------------------------------------------------------------------------
# The original editor/runtime APIs remain the low-level compatibility layer.
# These additions provide compact read paths, reusable indexes, dependency
# tracing, impact analysis, and optimistic transactions for multi-step edits.

from collections import OrderedDict

_PROJECT_READ_CACHE: "OrderedDict[tuple[str, int, int], dict[str, Any]]" = OrderedDict()
_PROJECT_READ_CACHE_LOCK = threading.RLock()
_PROJECT_READ_CACHE_MAX = 8
_PROJECT_READ_CACHE_MAX_WEIGHT = 64 * 1024 * 1024  # rough in-memory weight, not exact RSS


def _invalidate_project_cache(path: str) -> None:
    """Drop all cached versions of one project path after any write."""
    try:
        resolved = str(ensure_file_path(path).resolve())
    except Exception:
        resolved = str(pathlib.Path(path).resolve())
    with _PROJECT_READ_CACHE_LOCK:
        for key in list(_PROJECT_READ_CACHE):
            if key[0] == resolved:
                _PROJECT_READ_CACHE.pop(key, None)


_EDIT_SESSIONS: dict[str, dict[str, Any]] = {}
_EDIT_SESSIONS_LOCK = threading.RLock()
_STDIO_OWNER_SCOPE = "stdio:" + uuid.uuid4().hex


def _get_authenticated_mcp_access_token() -> Any:
    """Return the SDK-verified OAuth token for this request, never client metadata."""
    try:
        from mcp.server.auth.middleware.auth_context import get_access_token
    except ImportError:
        return None
    try:
        return get_access_token()
    except LookupError:
        return None


def _request_owner_scope(ctx: Any, transport: Optional[str] = None) -> str:
    """Resolve a stable owner from trusted authentication, or this stdio process.

    HTTP headers and MCP _meta are caller-controlled and are never treated as
    identity. Streamable HTTP transactions require an SDK-verified OAuth token.
    Stdio has exactly one connection per process, so a random process scope is
    the appropriate boundary for that transport.
    """
    selected_transport = transport
    if selected_transport is None:
        selected_transport = "stdio" if getattr(ctx, "headers", None) is None else "streamable-http"
    if selected_transport == "stdio":
        return _STDIO_OWNER_SCOPE
    if selected_transport != "streamable-http":
        raise ValueError(f"Unsupported MCP transport for transaction ownership: {selected_transport}")

    token = _get_authenticated_mcp_access_token()
    if token is None:
        raise PermissionError(
            "HTTP project transactions require an authenticated OAuth access token; "
            "caller-supplied client identifiers are not trusted."
        )
    claims = getattr(token, "claims", None) or {}
    issuer = claims.get("iss") if isinstance(claims, dict) else None
    subject = getattr(token, "subject", None) or (claims.get("sub") if isinstance(claims, dict) else None)
    resource = getattr(token, "resource", None)
    client_id = getattr(token, "client_id", None)
    if not all(isinstance(value, str) and value.strip() for value in (issuer, subject, resource)):
        raise PermissionError("The authenticated OAuth token must identify its issuer, subject, and resource.")
    identity = {
        "issuer": issuer.strip(),
        "subject": subject.strip(),
        "resource": resource.strip(),
        "client_id": client_id.strip() if isinstance(client_id, str) else "",
    }
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return "oauth:" + digest

_EDIT_SESSION_TTL_SECONDS = 2 * 60 * 60
_PROJECT_NOTES_LOCK = threading.RLock()
_PROJECT_NOTES_MAX_ITEMS = 200
_PROJECT_NOTE_MAX_CHARS = 20000
_PROJECT_NOTES_SCHEMA = 1


def _project_notes_path(path: str) -> pathlib.Path:
    project = ensure_file_path(path)
    if not project.is_file():
        raise FileNotFoundError(project)
    return ensure_file_path(str(project.with_name(project.name + ".scratch-mcp-notes.json")))


def _impl_project_notes(
    path: str,
    action: str,
    key: Optional[str] = None,
    value: Any = None,
    category: str = "note",
    max_items: int = 100,
) -> dict[str, Any]:
    """Read/write persistent project knowledge beside (not inside) the .sb3/.pmp file."""
    action = str(action).lower()
    notes_path = _project_notes_path(path)
    project = ensure_file_path(path)
    st = project.stat()
    signature = {"size_bytes": int(st.st_size), "modified_ns": int(st.st_mtime_ns)}
    with _PROJECT_NOTES_LOCK:
        try:
            with _authorized_input_stream(notes_path) as notes_stream:
                store = json.loads(notes_stream.read().decode("utf-8"))
        except FileNotFoundError:
            store = {"schema": _PROJECT_NOTES_SCHEMA, "project": project.name, "source_signature": signature, "notes": {}}
        except PermissionError:
            # Preserve authorization failures instead of disguising a denied path
            # as an invalid notes document.
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Project notes file is invalid or unreadable: {notes_path}") from exc
        if not isinstance(store, dict) or not isinstance(store.get("notes", {}), dict):
            raise ValueError("Project notes file does not match the expected schema.")
        notes = store.setdefault("notes", {})
        stale = store.get("source_signature") != signature

        def _save() -> None:
            store["schema"] = _PROJECT_NOTES_SCHEMA
            store["project"] = project.name
            store["source_signature"] = signature
            store["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            blob = json.dumps(store, ensure_ascii=False, indent=2).encode("utf-8")
            if len(blob) > 2_000_000:
                raise ValueError("Project notes would exceed the 2 MB total safety limit.")
            with _atomic_output_stream(notes_path) as out:
                out.write(blob)

        if action == "set":
            if not key or not str(key).strip() or len(str(key)) > 120:
                raise ValueError("set requires a non-empty key of at most 120 characters.")
            if key not in notes and len(notes) >= _PROJECT_NOTES_MAX_ITEMS:
                raise ValueError(f"Project notes are limited to {_PROJECT_NOTES_MAX_ITEMS} entries.")
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
            if len(encoded) > _PROJECT_NOTE_MAX_CHARS:
                raise ValueError(f"Each note is limited to {_PROJECT_NOTE_MAX_CHARS:,} JSON characters.")
            notes[str(key)] = {"category": _shorten(str(category), 60), "value": value, "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
            _save()
            return {"status": "saved", "key": str(key), "category": _shorten(str(category), 60), "notes_file": str(notes_path), "note_count": len(notes)}
        if action == "get":
            row = notes.get(str(key)) if key is not None else None
            return {"found": row is not None, "key": key, "note": row, "stale_against_project": stale, "notes_file": str(notes_path)}
        if action in ("list", "summary"):
            rows = [{"key": k, "category": (v.get("category", "note") if isinstance(v, dict) else "note"), "updated_at": (v.get("updated_at") if isinstance(v, dict) else None)} for k, v in notes.items()]
            rows = rows[:max(1, min(int(max_items), 200))]
            return {"project": project.name, "note_count": len(notes), "notes": rows, "truncated": len(notes) > len(rows), "stale_against_project": stale, "notes_file": str(notes_path)}
        if action == "delete":
            if key not in notes:
                return {"status": "not_found", "key": key, "note_count": len(notes)}
            del notes[key]
            _save()
            return {"status": "deleted", "key": key, "note_count": len(notes)}
        if action == "clear":
            count = len(notes)
            store["notes"] = {}
            notes = store["notes"]
            _save()
            return {"status": "cleared", "deleted_count": count, "note_count": 0}
        raise ValueError("action must be set, get, list, delete, or clear.")


def _project_fingerprint(path: str) -> str:
    """Streaming SHA-256 fingerprint used for optimistic edit concurrency."""
    p = ensure_file_path(path)
    h = hashlib.sha256()
    with _authorized_input_stream(p) as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_project_json_cached(path: str) -> tuple[dict[str, Any], dict[str, Any], tuple[str, int, int]]:
    """Load only project.json and ZIP metadata; do not decompress costume/audio assets."""
    p = ensure_file_path(path)
    with _authorized_input_stream(p) as project_stream:
        st = os.fstat(project_stream.fileno())
        key = (str(p), int(st.st_size), int(st.st_mtime_ns))
        with _PROJECT_READ_CACHE_LOCK:
            cached = _PROJECT_READ_CACHE.get(key)
            if cached is not None:
                _PROJECT_READ_CACHE.move_to_end(key)
                return cached["data"], cached["archive"], key
        with zipfile.ZipFile(project_stream, "r") as zf:
            infos = zf.infolist()
            if _validate_archive_infos is not None:
                archive_stats = _validate_archive_infos(infos)
                total_uncompressed = archive_stats["uncompressed_bytes"]
            else:
                total_uncompressed = sum(x.file_size for x in infos)
                if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise ValueError(f"Archive expands to {total_uncompressed:,} bytes (limit {MAX_ARCHIVE_UNCOMPRESSED_BYTES:,}).")
            if _require_unique_archive_member is not None:
                project_info = _require_unique_archive_member(infos, "project.json")
            else:
                project_info = next((x for x in infos if x.filename == "project.json"), None)
                if project_info is None:
                    raise ValueError(f"'{p.name}' has no project.json.")
            if project_info.file_size > SCRATCH_JSON_LIMIT_BYTES:
                raise ValueError("project.json exceeds the configured safety limit.")
            raw = zf.read(project_info)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid project.json: {exc}") from exc
            if not isinstance(data, dict) or not isinstance(data.get("targets"), list):
                raise ValueError("project.json is missing a valid targets list.")
            archive = {
                "file_size": int(st.st_size),
                "project_json_bytes": len(raw),
                "uncompressed_bytes": total_uncompressed,
                "archive_entries": len(infos),
                "asset_entries": sum(1 for x in infos if x.filename != "project.json" and not x.filename.endswith("/")),
                "asset_bytes": sum(x.file_size for x in infos if x.filename != "project.json" and not x.filename.endswith("/")),
            }
    # Parsed Python objects and their semantic index are substantially larger
    # than source JSON; use a conservative multiplier for the cache weight.
    cache_weight = len(raw) * 4
    entry = {"data": data, "archive": archive, "index": None, "cache_weight": cache_weight}
    if cache_weight <= _PROJECT_READ_CACHE_MAX_WEIGHT:
        with _PROJECT_READ_CACHE_LOCK:
            _PROJECT_READ_CACHE[key] = entry
            _PROJECT_READ_CACHE.move_to_end(key)
            while len(_PROJECT_READ_CACHE) > _PROJECT_READ_CACHE_MAX or sum(int(v.get("cache_weight", 0)) for v in _PROJECT_READ_CACHE.values()) > _PROJECT_READ_CACHE_MAX_WEIGHT:
                _PROJECT_READ_CACHE.popitem(last=False)
    return data, archive, key

def _project_cache_entry(key: tuple[str, int, int]) -> Optional[dict[str, Any]]:
    with _PROJECT_READ_CACHE_LOCK:
        return _PROJECT_READ_CACHE.get(key)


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


def _build_project_index(data: dict[str, Any]) -> dict[str, Any]:
    """Build a compact semantic index in one pass for traces and context tools."""
    if _v5_build_project_index is not None:
        return _v5_build_project_index(data, BuiltinPseudocodeRenderer)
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
    renderer = BuiltinPseudocodeRenderer(data)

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


def _get_project_index(path: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], tuple[str, int, int]]:
    data, archive, key = _load_project_json_cached(path)
    cached = _project_cache_entry(key)
    if cached is not None and cached.get("index") is not None:
        return data, archive, cached["index"], key
    index = _build_project_index(data)
    with _PROJECT_READ_CACHE_LOCK:
        cached = _PROJECT_READ_CACHE.get(key)
        if cached is not None:
            cached["index"] = index
    return data, archive, index, key


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _estimate_tokens(text: str) -> int:
    # Deliberately conservative heuristic, not a tokenizer guarantee.
    return max(1, (len(text) + 3) // 4)


def _impl_project_context(
    path: str,
    focus: str = "overview",
    target: Optional[str] = None,
    query: Optional[str] = None,
    include_code: bool = False,
    max_items: int = 30,
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Return bounded, compact, relevant context without decompressing media assets."""
    focus = (focus or "overview").lower()
    allowed = {"overview", "scripts", "state", "dependencies", "assets", "diagnostics", "all"}
    if focus not in allowed:
        raise ValueError(f"focus must be one of {sorted(allowed)}")
    max_items = max(1, min(int(max_items), 200))
    max_chars = max(1200, min(int(max_chars), 40000))
    data, archive, idx, _ = _get_project_index(path)
    targets = [t for t in idx["targets"] if target is None or t["name"] == target]
    if target and not targets:
        raise ValueError(f"Target '{target}' not found.")
    scripts = [s for s in idx["scripts"] if target is None or s["target"] == target]
    out: dict[str, Any] = {
        "project": pathlib.Path(path).name,
        "focus": focus,
        "counts": idx["counts"],
        "archive": archive,
    }
    if focus in ("overview", "all"):
        out["targets"] = targets[:max_items]
        out["extensions"] = sorted(set(data.get("extensions") or []) | set((data.get("extensionURLs") or {}).keys()))
        out["runtime"] = {"twconfig": _read_twconfig(data), "monitors": len(data.get("monitors") or [])}
    if focus in ("scripts", "all"):
        rows = []
        matched_count = 0
        pat = re.compile(re.escape(query), re.IGNORECASE) if query else None
        for s in scripts:
            if pat and not (pat.search(s["hat"]) or pat.search(s["code"]) or pat.search(s["target"])):
                continue
            matched_count += 1
            if len(rows) >= max_items:
                continue
            row = {k: s[k] for k in ("target", "id", "hat", "opcode", "block_count", "variables_read", "variables_written", "lists", "broadcasts_sent", "broadcasts_received", "procedures")}
            if include_code:
                row["code"] = s["code"][:1600]
            rows.append(row)
        out["scripts"] = rows
        out["scripts_matched"] = matched_count
        out["scripts_truncated"] = matched_count > len(rows)
    if focus in ("state", "all"):
        out["variables"] = [{"name": v["name"], "scope": v["scope"], "value_preview": _shorten(str(v["value"]), 80), "cloud": v["cloud"]} for v in idx["variables"][:max_items]]
        out["lists"] = [{k: v[k] for k in ("name", "scope", "length")} for v in idx["lists"][:max_items]]
        out["broadcasts"] = list(sorted(idx["broadcasts"].keys()))[:max_items]
    if focus in ("dependencies", "all"):
        out["broadcast_flows"] = [
            {"message": name, "senders": flow["senders"], "receivers": flow["receivers"]}
            for name, flow in sorted(idx["broadcasts"].items())[:max_items]
        ]
        out["cross_target_state"] = [
            {"kind": kind, "name": name, "scripts": len(rows), "targets": sorted({r["target"] for r in rows})}
            for key, rows in idx["symbol_uses"].items()
            for kind, name in [key.split("::", 1)]
            if kind in ("variable", "list") and len({r["target"] for r in rows}) > 1
        ][:max_items]
    if focus in ("assets", "all"):
        out["assets"] = [
            {"target": t.get("name"), "costumes": [{"name": c.get("name"), "format": c.get("dataFormat"), "asset": c.get("md5ext")} for c in (t.get("costumes") or [])[:max_items]],
             "sounds": [{"name": s.get("name"), "format": s.get("dataFormat"), "asset": s.get("md5ext")} for s in (t.get("sounds") or [])[:max_items]]}
            for t in data.get("targets", []) if target is None or t.get("name") == target
        ][:max_items]
    if focus in ("diagnostics", "all"):
        refs = _scan_project_refs(data)
        out["diagnostics"] = {
            "orphan_blocks": len(refs["orphan_blocks"]),
            "unused_variables": [v["name"] for k, v in refs["defined_vars"].items() if k not in refs["used_var_ids"] and not v["cloud"]][:max_items],
            "unused_lists": [v["name"] for k, v in refs["defined_lists"].items() if k not in refs["used_list_ids"]][:max_items],
            "sent_without_receiver": sorted(refs["sent_broadcasts"] - refs["received_broadcasts"])[:max_items],
            "received_without_sender": sorted(refs["received_broadcasts"] - refs["sent_broadcasts"])[:max_items],
        }
    serialized = _compact_json(out)
    truncated_sections: dict[str, int] = {}
    if len(serialized) > max_chars:
        # Keep the response valid JSON while reducing low-priority detail.
        # Prefer dropping source code, then tail items from verbose collections.
        work = copy.deepcopy(out)
        for row in work.get("scripts", []):
            if isinstance(row, dict) and "code" in row:
                row.pop("code", None)
                truncated_sections["script_code"] = truncated_sections.get("script_code", 0) + 1
        trim_order = ("scripts", "assets", "broadcast_flows", "cross_target_state", "variables", "lists", "broadcasts", "targets")
        for key in trim_order:
            rows = work.get(key)
            while len(_compact_json(work)) > max_chars and isinstance(rows, list) and rows:
                remove_n = max(1, (len(rows) + 1) // 2)
                del rows[-remove_n:]
                truncated_sections[key] = truncated_sections.get(key, 0) + remove_n
        if len(_compact_json(work)) > max_chars:
            # Diagnostics and runtime metadata can be secondary for a hard cap.
            for key in ("diagnostics", "runtime", "extensions", "archive", "cross_target_state", "broadcast_flows", "assets"):
                if key in work and len(_compact_json(work)) > max_chars:
                    work.pop(key, None)
                    truncated_sections[key] = -1
        work["truncated"] = True
        if truncated_sections:
            work["truncated_sections"] = truncated_sections
        serialized = _compact_json(work)
        if len(serialized) > max_chars:
            # Tiny stable fallback with project identity and counts intact.
            fallback = {"project": pathlib.Path(path).name, "focus": focus, "counts": idx["counts"], "truncated": True, "note": "Use a narrower focus, target, query, or higher max_chars to retrieve detail."}
            serialized = _compact_json(fallback)
        out = {"compact_context": serialized, "truncated": True}
    else:
        out = {"compact_context": serialized, "truncated": False}
    out["estimated_tokens"] = _estimate_tokens(out["compact_context"])
    out["estimate_method"] = "approximate characters / 4; not an exact model tokenizer"
    return out


def _impl_project_trace(path: str, kind: str, name: str, target: Optional[str] = None, max_results: int = 100, symbol_id: Optional[str] = None) -> dict[str, Any]:
    """Trace references for a variable, list, broadcast, or custom procedure."""
    kind = kind.lower()
    if kind not in ("variable", "list", "broadcast", "procedure", "asset"):
        raise ValueError("kind must be variable, list, broadcast, procedure, or asset")
    data, _, idx, _ = _get_project_index(path)
    if kind == "asset":
        script_for_block = {(s["target"], bid): s["id"] for s in idx["scripts"] for bid in s["block_ids"]}
        asset_rows = []
        menu_specs = {
            "looks_switchcostumeto": ("COSTUME", "COSTUME", "costume"),
            "looks_switchbackdropto": ("BACKDROP", "BACKDROP", "backdrop"),
            "looks_switchbackdroptoandwait": ("BACKDROP", "BACKDROP", "backdrop"),
            "sound_play": ("SOUND_MENU", "SOUND_MENU", "sound"),
            "sound_playuntildone": ("SOUND_MENU", "SOUND_MENU", "sound"),
        }
        for t in data.get("targets", []):
            tn = str(t.get("name", "?"))
            if target and tn != target:
                continue
            blocks = t.get("blocks") or {}
            for bid, block in blocks.items():
                if not isinstance(block, dict) or block.get("opcode") not in menu_specs:
                    continue
                input_name, field_name, asset_kind = menu_specs[block["opcode"]]
                inp = (block.get("inputs") or {}).get(input_name)
                if not isinstance(inp, list) or len(inp) < 2 or not isinstance(inp[1], str):
                    continue
                menu = blocks.get(inp[1])
                fields = (menu.get("fields") or {}) if isinstance(menu, dict) else {}
                asset_name = (fields.get(field_name) or [None])[0]
                if str(asset_name) == name:
                    asset_rows.append({"target": tn, "script_id": script_for_block.get((tn, bid)), "block_id": bid, "asset_kind": asset_kind, "mode": "use", "opcode": block.get("opcode")})
        return {"kind": "asset", "name": name, "count": len(asset_rows), "truncated": len(asset_rows) > max_results, "references": asset_rows[:max(1, min(int(max_results), 500))]}
    key = f"{kind}::{name}"
    rows = idx["symbol_uses"].get(key, [])
    if target:
        rows = [r for r in rows if r["target"] == target]
    if symbol_id:
        rows = [r for r in rows if r.get("symbol_id") == symbol_id]
    max_results = max(1, min(int(max_results), 500))
    unique: dict[tuple[str, str, str, str, Optional[str]], dict[str, Any]] = {}
    for row in rows:
        unique[(row["target"], row["script_id"], row["block_id"], row["mode"], row.get("symbol_id"))] = row
    rows = list(unique.values())[:max_results]
    definitions = idx["variables"] if kind == "variable" else idx["lists"] if kind == "list" else []
    symbols = sorted({(str(item["id"]), str(item["scope"])) for item in definitions if item.get("name") == name and (not symbol_id or str(item["id"]) == str(symbol_id))})
    result: dict[str, Any] = {"kind": kind, "name": name, "count": len(unique), "truncated": len(unique) > len(rows), "references": rows}
    if kind in ("variable", "list"):
        result["symbols"] = [{"id": sid, "scope": scope} for sid, scope in symbols]
        result["symbol_count"] = len(symbols)
        result["ambiguous_name"] = len(symbols) > 1
    if kind == "broadcast":
        result["flow"] = idx["broadcasts"].get(name, {"senders": [], "receivers": []})
    return result


def _impl_script_explain(path: str, target: str, script_id: str, max_chars: int = 10000) -> dict[str, Any]:
    _, _, idx, _ = _get_project_index(path)
    script = next((s for s in idx["scripts"] if s["target"] == target and s["id"] == script_id), None)
    if script is None:
        # Accept a block ID belonging to the script as a convenience.
        script = next((s for s in idx["scripts"] if s["target"] == target and script_id in s["block_ids"]), None)
    if script is None:
        raise ValueError(f"Script '{script_id}' not found on target '{target}'. Use project_context(focus='scripts').")
    summary = {k: script[k] for k in ("target", "id", "hat", "block_count", "variables_read", "variables_written", "lists", "broadcasts_sent", "broadcasts_received", "procedures", "opcodes")}
    summary["pseudocode"] = script["code"][:max(500, min(int(max_chars), 30000))]
    summary["pseudocode_truncated"] = len(script["code"]) > len(summary["pseudocode"])
    summary["control_flow_notes"] = [
        note for condition, note in [
            ("control_repeat", "Contains a counted loop."),
            ("control_forever", "Contains a forever loop; ensure it yields or waits where appropriate."),
            ("control_if", "Contains a conditional branch."),
            ("control_if_else", "Contains a two-branch conditional."),
            ("control_repeat_until", "Contains a condition-controlled loop."),
            ("control_wait_until", "May pause until a condition becomes true."),
            ("control_create_clone_of", "Creates clones; inspect clone-start scripts and deletion paths."),
            ("procedures_call", "Calls a custom block; check recursion and warp settings."),
        ] if condition in script["opcodes"]
    ]
    return summary


def _impl_project_impact(path: str, changes: list[dict[str, Any]], max_results: int = 100) -> dict[str, Any]:
    """Estimate directly and indirectly affected scripts before a proposed change."""
    _, _, idx, _ = _get_project_index(path)
    direct: dict[tuple[str, str], dict[str, Any]] = {}
    reasons: dict[tuple[str, str], set[str]] = defaultdict(set)
    for change in changes:
        kind, name = str(change.get("kind", "")), str(change.get("name", ""))
        if not kind or not name:
            continue
        trace = idx["symbol_uses"].get(f"{kind}::{name}", [])
        for row in trace:
            key = (row["target"], row["script_id"])
            direct[key] = {"target": row["target"], "script_id": row["script_id"], "hat": next((s["hat"] for s in idx["scripts"] if s["target"] == row["target"] and s["id"] == row["script_id"]), "")}
            reasons[key].add(f"{kind}:{name}:{row['mode']}")
    # Broadcast sender changes can affect receivers and vice versa; surface related scripts.
    indirect: dict[tuple[str, str], dict[str, Any]] = {}
    for change in changes:
        if change.get("kind") != "broadcast":
            continue
        flow = idx["broadcasts"].get(str(change.get("name")), {})
        involved = set(flow.get("senders", [])) | set(flow.get("receivers", []))
        for s in idx["scripts"]:
            key = (s["target"], s["id"])
            if s["target"] in involved and key not in direct:
                if str(change.get("name")) in s["broadcasts_sent"] or str(change.get("name")) in s["broadcasts_received"]:
                    indirect[key] = {"target": s["target"], "script_id": s["id"], "hat": s["hat"]}
    direct_rows = list(direct.values())[:max_results]
    for row in direct_rows:
        row["reasons"] = sorted(reasons[(row["target"], row["script_id"])])
    return {
        "change_count": len(changes), "direct_affected_scripts": direct_rows,
        "indirect_related_scripts": list(indirect.values())[:max_results],
        "direct_count": len(direct), "indirect_count": len(indirect),
        "truncated": len(direct) + len(indirect) > max_results * 2,
        "note": "Static dependency estimate; dynamic effects and unknown extension behavior may add dependencies.",
    }


def _impl_project_optimize(path: str, target_editor: str = "scratch", max_items: int = 50) -> dict[str, Any]:
    """Return evidence-based optimization opportunities without changing the project."""
    data, archive, idx, _ = _get_project_index(path)
    refs = _scan_project_refs(data)
    suggestions: list[dict[str, Any]] = []
    for vid, v in refs["defined_vars"].items():
        if vid not in refs["used_var_ids"] and not v["cloud"]:
            suggestions.append({"type": "unused_variable", "target": v["target"], "name": v["name"], "risk": "low"})
    for lid, v in refs["defined_lists"].items():
        if lid not in refs["used_list_ids"]:
            suggestions.append({"type": "unused_list", "target": v["target"], "name": v["name"], "risk": "low"})
    for tn, bid in refs["orphan_blocks"]:
        suggestions.append({"type": "unreachable_block", "target": tn, "block_id": bid, "risk": "medium"})
    if archive["asset_entries"] > len(ProjectStore.referenced_assets(data)):
        suggestions.append({"type": "orphaned_assets", "count": archive["asset_entries"] - len(ProjectStore.referenced_assets(data)), "risk": "low"})
    large_lists = []
    for t in data.get("targets", []):
        for item in (t.get("lists") or {}).values():
            if isinstance(item, list) and len(item) > 1 and isinstance(item[1], list) and len(item[1]) > 1000:
                large_lists.append({"target": t.get("name"), "name": item[0], "items": len(item[1])})
    for item in large_lists:
        suggestions.append({"type": "large_list", **item, "risk": "review"})
    return {
        "project": pathlib.Path(path).name, "archive_bytes": archive["file_size"],
        "asset_bytes": archive["asset_bytes"], "counts": idx["counts"],
        "suggestions": suggestions[:max(1, min(int(max_items), 500))],
        "suggestion_count": len(suggestions),
        "safe_to_auto_apply": [],
        "note": "Suggestions only. Unused state can be intentional (for extensions, monitors, or future scripts); review before removal.",
    }


def _impl_project_test_plan(path: str, max_scripts: int = 100) -> dict[str, Any]:
    """Generate non-speculative runtime test scenarios from actual event hats."""
    _, _, idx, _ = _get_project_index(path)
    scenarios = []
    for script in idx["scripts"][:max(1, min(int(max_scripts), 500))]:
        op = script["opcode"]
        trigger: dict[str, Any]
        if op == "event_whenflagclicked":
            trigger = {"do": "green_flag"}
        elif op == "event_whenkeypressed":
            trigger = {"manual_input_required": "key", "script_id": script["id"]}
        elif op == "event_whenthisspriteclicked":
            trigger = {"do": "click_target", "target": script["target"]}
        elif op == "event_whenbroadcastreceived":
            bcast = next(iter(script["broadcasts_received"]), None)
            trigger = {"do": "broadcast", "message": bcast} if bcast else {"manual_input_required": "broadcast"}
        elif op == "event_whenbackdropswitchesto":
            trigger = {"manual_input_required": "backdrop", "script_id": script["id"]}
        elif op == "event_whenstageclicked":
            trigger = {"manual_input_required": "stage_click", "script_id": script["id"]}
        else:
            trigger = {"manual_input_required": "event", "opcode": op, "script_id": script["id"]}
        scenarios.append({"target": script["target"], "script_id": script["id"], "hat": script["hat"], "trigger": trigger, "expected_results": "Not inferred; add assertions based on intended behavior."})
    return {"scenario_count": len(scenarios), "scenarios": scenarios, "coverage_note": "This is a trigger inventory, not proof of behavioral correctness. Add known expected values and properties before running regression tests."}


def _edit_cleanup(session: dict[str, Any]) -> None:
    raw_work_dir = session.get("work_dir")
    if not raw_work_dir:
        return
    if _remove_tree_in_directory is None:
        raise RuntimeError(
            "Safe recursive transaction cleanup is unavailable; refusing pathname-based deletion."
        )
    work_dir = pathlib.Path(raw_work_dir)
    _remove_tree_in_directory(
        work_dir.parent,
        work_dir.name,
        anchor=session.get("work_dir_anchor"),
        missing_ok=True,
    )


def _edit_prune_expired() -> None:
    now = time.time()
    with _EDIT_SESSIONS_LOCK:
        expired = [
            key for key, session in _EDIT_SESSIONS.items()
            if now - session.get("updated", now) > _EDIT_SESSION_TTL_SECONDS
        ]
        for key in expired:
            session = _EDIT_SESSIONS.get(key)
            if session is None:
                continue
            try:
                _edit_cleanup(session)
            except Exception as exc:
                session["cleanup_error"] = str(exc)
                LOG.warning(
                    "Expired transaction %s could not be cleaned; retaining it for retry: %s",
                    key, exc, exc_info=True,
                )
                continue
            _EDIT_SESSIONS.pop(key, None)


def _edit_get(transaction_id: str, owner_scope: str = "local") -> dict[str, Any]:
    _edit_prune_expired()
    with _EDIT_SESSIONS_LOCK:
        session = _EDIT_SESSIONS.get(transaction_id)
        if session is None or session.get("owner_scope", "local") != owner_scope:
            # Do not disclose whether a different authenticated owner has this ID.
            raise ValueError("Unknown or expired transaction_id. Start with project_edit(action='begin').")
        if session.get("cleanup_error") or session.get("finalized"):
            raise RuntimeError(
                "This transaction is finalized or expired and its staging cleanup is still pending; cleanup will be retried during subsequent requests."
            )
        session["updated"] = time.time()
        return session


def _edit_apply_one(staged_path: str, action: dict[str, Any]) -> dict[str, Any]:
    """Apply one declarative edit to a transaction's isolated working copy."""
    op = str(action.get("op", ""))
    params = dict(action.get("params") or {})
    if op == "rename":
        return _impl_project_refactor(staged_path, str(params["kind"]), str(params["old_name"]), str(params["new_name"]), target=params.get("target"))
    if op == "block_patch":
        return _impl_block_patch_ast(staged_path, str(params["target"]), list(params["ops"]))
    if op == "target_manage":
        return _impl_target_manage(staged_path, params.pop("action"), params.get("name"), params.get("new_name"), params.get("props"), params.get("index"))
    if op == "state_manage":
        return _impl_state_manage(staged_path, params.pop("kind"), params.pop("action"), params.get("target"), params.get("name"), params.get("new_name"), params.get("value", 0), params.get("is_cloud", False), params.get("items"), params.get("monitor_opts"))
    if op == "comment_manage":
        return _impl_comment_manage(staged_path, params.pop("target"), params.pop("action"), **params)
    if op == "blocks_layout":
        return _impl_blocks_layout(staged_path, params.get("target"), params.get("columns", 3), params.get("col_gap", 60), params.get("row_gap", 60))
    if op == "autofix":
        return _impl_project_autofix(staged_path, params.get("target_editor", "scratch"), True, staged_path)
    if op == "custom_block_add":
        return _impl_custom_block_add(staged_path, **params)
    if op == "costume_manage":
        return _impl_costume_manage(staged_path, **params)
    if op == "sound_manage":
        return _impl_sound_manage(staged_path, **params)
    if op == "costume_svg_edit":
        return _impl_costume_svg_edit(staged_path, **params)
    if op == "sound_wav_process":
        return _impl_sound_wav_process(staged_path, **params)
    if op == "runtime_config":
        return _impl_runtime_config(staged_path, **params)
    if op == "extension_manage":
        # Legacy field retained for input compatibility only; a model-supplied
        # approved_by_user boolean is not an authorization decision.
        params.pop("approved_by_user", None)
        return _impl_extension_manage(staged_path, **params)
    raise ValueError(f"Unsupported transactional edit op '{op}'. Allowed: rename, block_patch, target_manage, state_manage, comment_manage, blocks_layout, autofix, custom_block_add, costume_manage, sound_manage, costume_svg_edit, sound_wav_process, runtime_config, extension_manage.")


def _compact_edit_payload(value: Any, depth: int = 0) -> Any:
    """Bound nested edit results so one large batch does not flood the model context."""
    if depth >= 5:
        return "…"
    if isinstance(value, dict):
        out = {}
        for i, (key, item) in enumerate(value.items()):
            if i >= 40:
                out["_omitted_keys"] = len(value) - 40
                break
            out[str(key)] = _compact_edit_payload(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        rows = [_compact_edit_payload(item, depth + 1) for item in list(value)[:15]]
        if len(value) > 15:
            rows.append({"_omitted_items": len(value) - 15})
        return rows
    if isinstance(value, str):
        return value if len(value) <= 600 else value[:599] + "…"
    return value


def _impl_project_edit_impl(
    action: str,
    path: Optional[str] = None,
    transaction_id: Optional[str] = None,
    actions: Optional[list[dict[str, Any]]] = None,
    allow_invalid: bool = False,
    tests: Optional[list[dict[str, Any]]] = None,
    engine: str = "builtin",
    detail: str = "compact",
    commit: bool = False,
    owner_scope: str = "local",
) -> dict[str, Any]:
    """Transactional edit API: begin, apply many edits, preview, commit, rollback, or one-call plan."""
    action = action.lower()
    _edit_prune_expired()
    if action == "plan":
        if not path or not actions:
            raise ValueError("action='plan' requires path and a non-empty actions list.")
        if detail not in ("compact", "full"):
            raise ValueError("detail must be compact or full.")
        begun = _impl_project_edit_impl("begin", path=path, owner_scope=owner_scope)
        txid = begun["transaction_id"]
        try:
            applied = _impl_project_edit_impl("apply", transaction_id=txid, actions=actions, detail=detail, owner_scope=owner_scope)
            if applied.get("status") != "staged":
                _impl_project_edit_impl("rollback", transaction_id=txid, owner_scope=owner_scope)
                return {"status": "plan_failed", "transaction_id": txid, "apply": applied}
            preview = _impl_project_edit_impl("preview", transaction_id=txid, owner_scope=owner_scope)
            if commit:
                committed = _impl_project_edit_impl("commit", transaction_id=txid, allow_invalid=allow_invalid, tests=tests, engine=engine, owner_scope=owner_scope)
                return {"status": "committed", "transaction_id": txid, "apply": applied, "preview": preview, "commit": committed}
            return {"status": "ready_to_commit", "transaction_id": txid, "apply": applied, "preview": preview, "note": "Review the preview, then call project_edit(action='commit', transaction_id=...) or rollback."}
        except Exception:
            with _EDIT_SESSIONS_LOCK:
                still_open = txid in _EDIT_SESSIONS
            if still_open:
                _impl_project_edit_impl("rollback", transaction_id=txid, owner_scope=owner_scope)
            raise
    if action == "begin":
        if not path:
            raise ValueError("path is required for action='begin'.")
        source = ensure_file_path(path)
        if not source.is_file():
            raise FileNotFoundError(source)
        # Stage beside the authorized source project so strict workspace mode
        # also authorizes every intermediate read/write in this transaction.
        if _create_temporary_directory_in_directory is None:
            raise RuntimeError(
                "Safe transaction staging requires a POSIX descriptor-relative or native Windows directory-creation backend."
            )
        work_dir, work_dir_anchor = _create_temporary_directory_in_directory(
            source.parent, prefix=".scratch-mcp-edit-"
        )
        try:
            staged = pathlib.Path(work_dir) / source.name
            if _exclusive_output_file is not None:
                with _authorized_input_stream(source) as source_stream:
                    with _exclusive_output_file(
                        staged, create_parents=False
                    ) as staged_stream:
                        shutil.copyfileobj(
                            source_stream, staged_stream, 1024 * 1024
                        )
            else:
                # Frozen v4 fallback when the v5 path helpers are unavailable.
                shutil.copy2(source, staged)
            base_fingerprint = _project_fingerprint(str(source))
            # Finish all fallible initialization before publishing the session.
            _, archive, idx, _ = _get_project_index(str(staged))
            txid = transaction_id or gen_id(12)
            session = {
                "transaction_id": txid, "original_path": str(source.resolve()), "staged_path": str(staged),
                "work_dir": work_dir, "work_dir_anchor": work_dir_anchor,
                "base_fingerprint": base_fingerprint,
                "created": time.time(), "updated": time.time(), "applied": [], "owner_scope": owner_scope, "lock": threading.RLock(),
            }
            with _EDIT_SESSIONS_LOCK:
                if txid in _EDIT_SESSIONS:
                    raise ValueError(f"transaction_id '{txid}' already exists.")
                _EDIT_SESSIONS[txid] = session
            return {"transaction_id": txid, "status": "open", "base_fingerprint": base_fingerprint, "project": source.name, "counts": idx["counts"], "archive_bytes": archive["file_size"]}
        except Exception as exc:
            # Covers copy, fingerprint, index, and duplicate-ID failures.
            try:
                _edit_cleanup({
                    "work_dir": work_dir,
                    "work_dir_anchor": work_dir_anchor,
                })
            except Exception as cleanup_error:
                # Initialization itself failed; no session exists to retry later.
                # Report the cleanup failure without hiding the original exception.
                try:
                    work_dir_anchor.close()
                except Exception:
                    pass
                if hasattr(exc, "add_note"):
                    exc.add_note(
                        f"Transaction staging cleanup also failed: {cleanup_error}"
                    )
                LOG.error(
                    "Transaction initialization failed and staging cleanup was incomplete: %s",
                    cleanup_error, exc_info=True,
                )
            raise

    if not transaction_id:
        raise ValueError("transaction_id is required for this action.")
    session = _edit_get(transaction_id, owner_scope=owner_scope)
    staged_path = session["staged_path"]
    original_path = session["original_path"]
    if action == "apply":
        if not actions:
            raise ValueError("actions must contain at least one declarative edit.")
        if len(actions) > 100:
            raise ValueError("A single transaction batch is limited to 100 actions; split larger edits into multiple apply batches.")
        if detail not in ("compact", "full"):
            raise ValueError("detail must be compact or full.")
        results = []
        # A batch is all-or-nothing. Preserve the previous staged state when
        # any operation fails, so the AI never has to reason about partial edits.
        snapshot = pathlib.Path(session["work_dir"]) / f"batch-{gen_id(8)}.snapshot"
        if _exclusive_output_file is not None:
            with _authorized_input_stream(staged_path) as previous_state:
                with _exclusive_output_file(
                    snapshot, create_parents=False
                ) as snapshot_stream:
                    shutil.copyfileobj(previous_state, snapshot_stream, 1024 * 1024)
        else:
            # Frozen v4 fallback when the v5 path helpers are unavailable.
            shutil.copy2(staged_path, snapshot)
        applied_before = list(session["applied"])
        try:
            for i, item in enumerate(actions):
                result = _edit_apply_one(staged_path, dict(item))
                results.append({"index": i, "op": item.get("op"), "ok": True, "result": result if detail == "full" else _compact_edit_payload(result)})
                session["applied"].append({"op": item.get("op"), "params": item.get("params") or {}})
        except Exception as exc:
            results.append({"index": len(results), "op": (actions[len(results)].get("op") if len(results) < len(actions) else None), "ok": False, "error": str(exc)})
            with _authorized_input_stream(snapshot) as snapshot_stream:
                if _atomic_output_file_in_directory is not None:
                    with _atomic_output_file_in_directory(
                        session["work_dir"], pathlib.Path(staged_path).name
                    ) as staged_stream:
                        shutil.copyfileobj(snapshot_stream, staged_stream, 1024 * 1024)
                else:
                    with _atomic_output_stream(staged_path) as staged_stream:
                        shutil.copyfileobj(snapshot_stream, staged_stream, 1024 * 1024)
            _unlink_transaction_child(session["work_dir"], snapshot.name)
            session["applied"] = applied_before
            _invalidate_project_cache(staged_path)
            return {"transaction_id": transaction_id, "status": "apply_failed", "rolled_back_batch": True, "results": results, "applied_count": len(session["applied"]), "note": "The entire failed batch was reverted; earlier transaction batches remain staged."}
        else:
            _unlink_transaction_child(session["work_dir"], snapshot.name)
        validation = validate_project(staged_path)
        return {"transaction_id": transaction_id, "status": "staged", "applied_count": len(session["applied"]), "results": results, "validation": {"ok": validation["ok"], "errors": validation["errors"][:20], "warnings": validation["warnings"][:20]}}
    if action == "preview":
        validation = validate_project(staged_path)
        diff_text = _impl_project_diff(original_path, staged_path, output_format="json")
        try:
            diff = json.loads(diff_text)
            diff_summary = diff.get("summary", {})
            difference_titles = [x.get("title", "change") for x in diff.get("differences", [])[:40]]
        except Exception:
            diff_summary, difference_titles = {}, []
        _, _, idx, _ = _get_project_index(staged_path)
        return {"transaction_id": transaction_id, "status": "preview", "applied_count": len(session["applied"]), "validation": {"ok": validation["ok"], "errors": validation["errors"][:30], "warnings": validation["warnings"][:30]}, "diff_summary": diff_summary, "changes": difference_titles, "counts": idx["counts"]}
    if action == "commit":
        validation = validate_project(staged_path)
        if not validation["ok"] and not allow_invalid:
            raise ValueError(f"Commit refused: staged project has {len(validation['errors'])} validation error(s). Preview or repair it, or set allow_invalid=true only when intentional.")
        test_result = None
        if tests:
            test_result = _impl_vm_run_test(staged_path, tests, engine=engine)
            if not test_result.get("passed"):
                raise ValueError("Commit refused: supplied regression tests failed. The transaction remains open for repair.")
        data, assets = ProjectStore.load(staged_path)
        # The optimistic check and the final replacement must be one critical
        # section. Direct ProjectStore writes use this same per-project lock.
        with _project_sync_lock(original_path):
            current = _project_fingerprint(original_path)
            if current != session["base_fingerprint"]:
                raise RuntimeError("Original project changed after edit_begin; commit refused to prevent overwriting newer work. Roll back and restart from the latest file.")
            saved = ProjectStore.save_atomic(original_path, data, assets, create_backup=True)
        cleanup_result = {"ok": True}
        try:
            _edit_cleanup(session)
        except Exception as cleanup_error:
            cleanup_result = {"ok": False, "error": str(cleanup_error)}
            session["cleanup_error"] = str(cleanup_error)
            session["finalized"] = "committed"
            session["updated"] = 0
            LOG.warning(
                "Transaction %s committed, but staging cleanup is pending: %s",
                transaction_id, cleanup_error, exc_info=True,
            )
        else:
            with _EDIT_SESSIONS_LOCK:
                _EDIT_SESSIONS.pop(transaction_id, None)
        return {"transaction_id": transaction_id, "status": "committed", "validation": {"ok": validation["ok"], "warnings": validation["warnings"][:20]}, "test_result": test_result, "saved": saved, "cleanup": cleanup_result}
    if action == "rollback":
        _edit_cleanup(session)
        with _EDIT_SESSIONS_LOCK:
            _EDIT_SESSIONS.pop(transaction_id, None)
        return {"transaction_id": transaction_id, "status": "rolled_back"}
    raise ValueError("action must be plan, begin, apply, preview, commit, or rollback.")


def _impl_project_edit(
    action: str,
    path: Optional[str] = None,
    transaction_id: Optional[str] = None,
    actions: Optional[list[dict[str, Any]]] = None,
    allow_invalid: bool = False,
    tests: Optional[list[dict[str, Any]]] = None,
    engine: str = "builtin",
    detail: str = "compact",
    commit: bool = False,
    owner_scope: str = "local",
) -> dict[str, Any]:
    """Serialize operations on the same transaction while enforcing owner scope."""
    if str(action).lower() != "begin" and transaction_id:
        with _EDIT_SESSIONS_LOCK:
            current = _EDIT_SESSIONS.get(transaction_id)
            if current is not None and current.get("owner_scope", "local") != owner_scope:
                raise ValueError("Unknown or expired transaction_id. Start with project_edit(action='begin').")
            tx_lock = current.get("lock") if current else None
        if tx_lock is not None:
            with tx_lock:
                return _impl_project_edit_impl(action, path, transaction_id, actions, allow_invalid, tests, engine, detail, commit, owner_scope)
    return _impl_project_edit_impl(action, path, transaction_id, actions, allow_invalid, tests, engine, detail, commit, owner_scope)


# ---------------------------------------------------------------------------
# V4 PURE-STDLIB ASSET EDITING (SVG VECTOR + PCM WAV)
# ---------------------------------------------------------------------------

def _impl_costume_svg_edit(path: str, target: str, costume_name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply declarative, dependency-free edits to one SVG costume."""
    import xml.etree.ElementTree as ET

    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    costume = next((c for c in (t.get("costumes") or []) if c.get("name") == costume_name), None)
    if costume is None:
        raise ValueError(f"Costume '{costume_name}' not found on '{target}'.")
    if costume.get("dataFormat") != "svg":
        raise ValueError("costume_svg_edit only edits SVG costumes. Raster images can still be replaced via costume_manage.")
    blob = assets.get(costume.get("md5ext", ""))
    if not blob:
        raise ValueError("SVG costume asset is missing from the project archive.")
    if len(blob) > SCRATCH_ASSET_LIMIT_BYTES:
        raise ValueError(f"SVG asset exceeds the configured {SCRATCH_ASSET_LIMIT_BYTES:,}-byte editing limit.")
    text = blob.decode("utf-8", errors="strict")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise ValueError("SVG with DTD/entity declarations is not accepted.")
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG XML: {exc}") from exc
    if root.tag.split("}")[-1].lower() != "svg":
        raise ValueError("Root element must be <svg>.")
    ns = root.tag.split("}")[0] + "}" if "}" in root.tag else ""
    changed = 0
    results: list[dict[str, Any]] = []

    def by_id(element_id: str):
        return next((e for e in root.iter() if e.get("id") == element_id), None)

    for item in operations:
        op = str(item.get("op", ""))
        if op == "recolor":
            old = str(item["old"]).lower()
            new = str(item["new"])
            count = 0
            for element in root.iter():
                for key, value in list(element.attrib.items()):
                    if key.lower() in ("fill", "stroke", "stop-color", "color") and str(value).lower() == old:
                        element.set(key, new); count += 1
                    elif key.lower() == "style":
                        updated = re.sub(re.escape(str(item["old"])), new, str(value), flags=re.IGNORECASE)
                        if updated != value:
                            element.set(key, updated); count += 1
            changed += count
            results.append({"op": op, "replacements": count})
        elif op == "set_size":
            if item.get("width") is not None:
                root.set("width", str(item["width"]))
            if item.get("height") is not None:
                root.set("height", str(item["height"]))
            changed += 1; results.append({"op": op})
        elif op == "set_viewbox":
            values = item.get("viewBox") or item.get("viewbox")
            if not isinstance(values, (list, tuple)) or len(values) != 4:
                raise ValueError("set_viewbox requires viewBox=[minX,minY,width,height].")
            numeric = [float(x) for x in values]
            if not all(math.isfinite(x) for x in numeric) or numeric[2] <= 0 or numeric[3] <= 0:
                raise ValueError("set_viewbox values must be finite and width/height must be positive.")
            root.set("viewBox", " ".join(str(x) for x in numeric))
            changed += 1; results.append({"op": op})
        elif op in ("add_rect", "add_circle", "add_ellipse", "add_line", "add_polygon", "add_path", "add_text"):
            tag = {"add_rect": "rect", "add_circle": "circle", "add_ellipse": "ellipse", "add_line": "line", "add_polygon": "polygon", "add_path": "path", "add_text": "text"}[op]
            element = ET.SubElement(root, ns + tag)
            for attr in ("x", "y", "width", "height", "rx", "ry", "cx", "cy", "r", "x1", "y1", "x2", "y2", "fill", "stroke", "stroke-width", "opacity", "transform", "id", "font-size", "font-family", "font-weight", "text-anchor"):
                if attr in item and item[attr] is not None:
                    element.set(attr, str(item[attr]))
            if op == "add_polygon":
                points = item.get("points")
                if isinstance(points, list):
                    points = " ".join(f"{float(x)},{float(y)}" for x, y in points)
                if not points:
                    raise ValueError("add_polygon requires points as text or [[x,y],...].")
                element.set("points", str(points))
            if op == "add_path":
                if not item.get("d"):
                    raise ValueError("add_path requires path data 'd'.")
                element.set("d", str(item["d"]))
            if op == "add_text":
                element.text = str(item.get("text", ""))
            changed += 1; results.append({"op": op, "id": element.get("id")})
        elif op == "set_text":
            element = by_id(str(item["id"]))
            if element is None:
                raise ValueError(f"SVG element id '{item['id']}' not found.")
            element.text = str(item.get("text", ""))
            changed += 1; results.append({"op": op, "id": item["id"]})
        elif op == "set_transform":
            element = by_id(str(item["id"]))
            if element is None:
                raise ValueError(f"SVG element id '{item['id']}' not found.")
            transform = str(item.get("transform", ""))
            if not transform or re.search(r"[<>\x00-\x1f]", transform):
                raise ValueError("set_transform requires a non-empty SVG transform value.")
            element.set("transform", transform)
            changed += 1; results.append({"op": op, "id": item["id"]})
        elif op == "remove_element":
            element_id = str(item["id"])
            if root.get("id") == element_id:
                raise ValueError("Cannot remove the SVG root element.")
            parent = next((e for e in root.iter() if any(c.get("id") == element_id for c in list(e))), None)
            element = by_id(element_id)
            if element is None or parent is None:
                raise ValueError(f"SVG element id '{element_id}' not found or is the root.")
            parent.remove(element)
            changed += 1; results.append({"op": op, "id": element_id})
        elif op == "wrap_transform":
            # Apply an SVG transform to all current artwork without altering path data.
            transform = str(item.get("transform", ""))
            if not transform or re.search(r"[<>\x00-\x1f]", transform):
                raise ValueError("wrap_transform requires a valid transform string.")
            group = ET.Element(ns + "g", {"transform": transform})
            children = list(root)
            for child in children:
                root.remove(child); group.append(child)
            root.append(group)
            changed += 1; results.append({"op": op, "wrapped_children": len(children)})
        elif op == "set_rotation_center":
            costume["rotationCenterX"] = float(item["x"])
            costume["rotationCenterY"] = float(item["y"])
            changed += 1; results.append({"op": op, "x": costume["rotationCenterX"], "y": costume["rotationCenterY"]})
        else:
            raise ValueError(f"Unknown SVG edit op '{op}'.")

    # Remove scriptable elements and event-handler attributes before saving.
    removed_unsafe = 0
    for parent in root.iter():
        for child in list(parent):
            if child.tag.split("}")[-1].lower() in ("script", "foreignobject"):
                parent.remove(child); removed_unsafe += 1
        for key in list(parent.attrib):
            low = key.lower()
            val = parent.attrib[key].strip().lower()
            if low.startswith("on") or (low.endswith("href") and (val.startswith(("http:", "https:", "javascript:", "file:", "ftp:", "//")))):
                del parent.attrib[key]; removed_unsafe += 1
    new_blob = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    aid = md5_hex(new_blob)
    new_md5ext = f"{aid}.svg"
    assets[new_md5ext] = new_blob
    old_md5ext = costume.get("md5ext")
    costume.update({"assetId": aid, "md5ext": new_md5ext, "dataFormat": "svg"})
    if old_md5ext and old_md5ext != new_md5ext and not any(old_md5ext == c.get("md5ext") for target_row in data.get("targets", []) for c in ((target_row.get("costumes") or []) + (target_row.get("sounds") or []))):
        assets.pop(old_md5ext, None)
    saved = ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)
    return {"target": target, "costume": costume_name, "operations": results, "changed_count": changed, "unsafe_nodes_or_attributes_removed": removed_unsafe, "svg_bytes": len(new_blob), "save_info": saved}


def _wav_decode_samples(raw: bytes, width: int) -> list[int]:
    if width == 1:
        return [b - 128 for b in raw]
    if width == 2:
        n = len(raw) // 2
        return list(struct.unpack("<" + "h" * n, raw))
    if width == 3:
        out = []
        for i in range(0, len(raw) - 2, 3):
            value = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
            out.append(value - (1 << 24) if value & (1 << 23) else value)
        return out
    if width == 4:
        n = len(raw) // 4
        return list(struct.unpack("<" + "i" * n, raw))
    raise ValueError(f"Unsupported PCM sample width: {width} bytes (supported: 1,2,3,4).")


def _wav_encode_samples(samples: list[int], width: int) -> bytes:
    if width == 1:
        return bytes(max(0, min(255, int(x) + 128)) for x in samples)
    if width == 2:
        return struct.pack("<" + "h" * len(samples), *(max(-32768, min(32767, int(x))) for x in samples))
    if width == 3:
        out = bytearray()
        for x in samples:
            value = max(-8388608, min(8388607, int(x))) & 0xFFFFFF
            out.extend((value & 255, (value >> 8) & 255, (value >> 16) & 255))
        return bytes(out)
    if width == 4:
        return struct.pack("<" + "i" * len(samples), *(max(-2147483648, min(2147483647, int(x))) for x in samples))
    raise ValueError(f"Unsupported PCM sample width: {width} bytes.")


def _impl_sound_wav_process(path: str, target: str, sound_name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply PCM WAV operations using only Python's standard library."""
    data, assets = ProjectStore.load(path)
    t = ProjectStore.find_target(data, target)
    sound = next((x for x in (t.get("sounds") or []) if x.get("name") == sound_name), None)
    if sound is None:
        raise ValueError(f"Sound '{sound_name}' not found on '{target}'.")
    if sound.get("dataFormat") != "wav":
        raise ValueError("sound_wav_process only edits uncompressed WAV sounds; MP3 files can still be imported/exported.")
    raw = assets.get(sound.get("md5ext", ""))
    if not raw:
        raise ValueError("WAV asset is missing from the project archive.")
    if len(raw) > 30 * 1024 * 1024:
        raise ValueError("WAV asset exceeds the 30 MB processing safety limit.")
    with wave.open(io.BytesIO(raw), "rb") as wf:
        if wf.getcomptype() != "NONE":
            raise ValueError("Only uncompressed PCM WAV is supported.")
        channels, width, rate, frames = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        pcm = wf.readframes(frames)
    samples = _wav_decode_samples(pcm, width)
    if channels < 1 or len(samples) % channels:
        raise ValueError("Invalid WAV channel/sample alignment.")
    if len(samples) > 8_000_000:
        raise ValueError("WAV has too many samples for bounded in-memory processing.")
    history = []
    for item in operations:
        op = str(item.get("op", ""))
        nframes = len(samples) // channels
        if op == "trim":
            start = max(0, min(nframes, int(float(item.get("start", 0)) * rate)))
            end_seconds = item.get("end")
            end = nframes if end_seconds is None else max(start, min(nframes, int(float(end_seconds) * rate)))
            samples = samples[start * channels:end * channels]
            history.append({"op": op, "start_frame": start, "end_frame": end})
        elif op == "reverse":
            samples = [samples[i * channels + c] for i in range(nframes - 1, -1, -1) for c in range(channels)]
            history.append({"op": op, "frames": nframes})
        elif op == "volume":
            factor = float(item.get("factor", 1.0))
            if not math.isfinite(factor) or factor < 0 or factor > 16:
                raise ValueError("volume.factor must be between 0 and 16.")
            samples = [int(round(x * factor)) for x in samples]
            history.append({"op": op, "factor": factor})
        elif op == "normalize":
            peak = max((abs(x) for x in samples), default=0)
            target_peak = float(item.get("target_peak", 0.95))
            if not 0.01 <= target_peak <= 1.0:
                raise ValueError("normalize.target_peak must be between 0.01 and 1.0.")
            max_peak = (1 << (width * 8 - 1)) - 1
            factor = (target_peak * max_peak / peak) if peak else 1.0
            samples = [int(round(x * factor)) for x in samples]
            history.append({"op": op, "applied_gain": round(factor, 5)})
        elif op in ("fade_in", "fade_out"):
            fade_seconds = float(item.get("seconds", 0.25))
            if not math.isfinite(fade_seconds) or fade_seconds < 0 or fade_seconds > 3600:
                raise ValueError(f"{op}.seconds must be finite and between 0 and 3600.")
            duration_frames = max(1, min(nframes, int(fade_seconds * rate))) if nframes and fade_seconds > 0 else 0
            for frame in range(nframes):
                if op == "fade_in" and frame < duration_frames:
                    gain = frame / max(1, duration_frames - 1)
                elif op == "fade_out" and frame >= nframes - duration_frames:
                    gain = (nframes - 1 - frame) / max(1, duration_frames - 1)
                else:
                    continue
                base = frame * channels
                for c in range(channels):
                    samples[base + c] = int(round(samples[base + c] * max(0.0, gain)))
            history.append({"op": op, "frames": duration_frames})
        elif op == "append_silence":
            seconds = float(item.get("seconds", 0))
            if not 0 <= seconds <= 60:
                raise ValueError("append_silence.seconds must be between 0 and 60.")
            samples.extend([0] * int(seconds * rate) * channels)
            history.append({"op": op, "seconds": seconds})
        else:
            raise ValueError(f"Unknown WAV operation '{op}'.")
        if len(samples) > 8_000_000:
            raise ValueError("Processed WAV exceeds the in-memory sample limit.")
    new_pcm = _wav_encode_samples(samples, width)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(channels); wf.setsampwidth(width); wf.setframerate(rate); wf.writeframes(new_pcm)
    new_blob = out.getvalue()
    aid = md5_hex(new_blob)
    new_md5ext = f"{aid}.wav"
    assets[new_md5ext] = new_blob
    old_md5ext = sound.get("md5ext")
    sound.update({"assetId": aid, "md5ext": new_md5ext, "dataFormat": "wav", "rate": rate, "sampleCount": len(samples) // channels})
    if old_md5ext and old_md5ext != new_md5ext and not any(old_md5ext == x.get("md5ext") for target_row in data.get("targets", []) for x in ((target_row.get("costumes") or []) + (target_row.get("sounds") or []))):
        assets.pop(old_md5ext, None)
    saved = ProjectStore.save_atomic(path, data, assets, prune_unused_assets=True)
    return {"target": target, "sound": sound_name, "operations": history, "channels": channels, "sample_width": width, "sample_rate": rate, "frames": len(samples) // channels, "duration_seconds": round((len(samples) // channels) / rate, 4), "bytes": len(new_blob), "save_info": saved}



# ---------------------------------------------------------------------------
# MCP Server Registration (supports official `mcp` v2 MCPServer & v1 FastMCP)
# ---------------------------------------------------------------------------

def _create_mcp_server() -> tuple[Any, str]:
    try:
        from mcp.server import MCPServer  # Official MCP Python SDK v2+
        return MCPServer(SERVER_NAME), "mcp-v2"
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP  # Fallback for mcp v1.x
            return FastMCP(SERVER_NAME), "mcp-v1"
        except ImportError as exc:
            raise RuntimeError(
                "MCP Python SDK is not installed. Run: pip install 'mcp[cli]'\n"
                "(Tip: you can still run `python scratch_mcp_server.py --self-test` without it!)"
            ) from exc


def build_server(transport: str = "stdio") -> Any:
    mcp, sdk_mode = _create_mcp_server()
    LOG.info("Initialized %s v%s using %s", SERVER_NAME, SERVER_VERSION, sdk_mode)

    @mcp.tool()
    def server_status(*, ctx: MCPContext) -> dict[str, Any]:
        """Return server version, standalone mode, VM engine state, and installed CLIs."""
        owner = _request_owner_scope(ctx, transport=transport)
        return _impl_server_status(_get_optional_active_runtime_session(owner))

    @mcp.tool()
    def project_create(
        path: str,
        stage_name: str = "Stage",
        with_starter_sprite: bool = True,
        sprite_name: str = "Sprite1",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Create a brand-new, valid Scratch 3 (.sb3) or PenguinMod (.pmp) project file."""
        return _impl_project_create(path, stage_name, with_starter_sprite, sprite_name, overwrite)

    @mcp.tool()
    def project_validate(path: str, target_editor: str = "scratch") -> dict[str, Any]:
        """Validate ZIP integrity, block pointers, assets, and compatibility ('scratch'|'turbowarp'|'penguinmod')."""
        return validate_project(path, target_editor=target_editor)

    @mcp.tool()
    def project_inspect(path: str, include_code: bool = False) -> str:
        """Return quick JSON stats or a full Markdown report with Table of Contents."""
        return _impl_project_inspect(path, include_code=include_code)

    @mcp.tool()
    def project_report_export(
        path: str,
        output_path: Optional[str] = None,
        export_format: str = "md",
        include_code: bool = True,
        embed_thumbnails: bool = True,
    ) -> dict[str, Any]:
        """Export a rich Markdown, plain-text, or dark-mode HTML report (with optional embedded costume thumbnails)."""
        return _impl_project_report_export(path, output_path, export_format, include_code, embed_thumbnails)

    @mcp.tool()
    def project_read_code(path: str, target_name: Optional[str] = None) -> str:
        """Read all targets (or one named sprite/Stage) as clean, collision-safe Scratch pseudocode."""
        return _impl_project_read_code(path, target_name=target_name)

    @mcp.tool()
    def project_search(
        path: str,
        query: str,
        target: Optional[str] = None,
        regex: bool = False,
        case_sensitive: bool = False,
        max_results: int = 100,
    ) -> dict[str, Any]:
        """Search scripts, opcodes, comments, variables, lists, broadcasts, costumes, and sounds across the project."""
        return _impl_project_search(path, query, target, regex, case_sensitive, max_results)

    @mcp.tool()
    def project_audit(path: str, target_editor: str = "scratch") -> dict[str, Any]:
        """Deep static audit: 0-100 health score, dead/orphan blocks, missing assets, broken custom calls, and unused state."""
        return _impl_project_audit(path, target_editor=target_editor)

    @mcp.tool()
    def project_graph(path: str) -> dict[str, Any]:
        """Return the sprite interaction graph (broadcasts, clones, touching) plus a ready-to-render Mermaid diagram."""
        return _impl_project_graph(path)

    @mcp.tool()
    def project_refactor(
        path: str,
        kind: str,
        old_name: str,
        new_name: str,
        target: Optional[str] = None,
    ) -> dict[str, Any]:
        """Atomically rename sprite|variable|list|broadcast|costume|sound across fields, inline primitives, menus, and monitors."""
        return _impl_project_refactor(path, kind, old_name, new_name, target=target)

    @mcp.tool()
    def project_diff(path_a: str, path_b: str, output_format: str = "json") -> str:
        """Semantic diff with rename detection, monitors, comments, and collapsed hunks. format: json|text|md|html."""
        return _impl_project_diff(path_a, path_b, output_format=output_format)

    @mcp.tool()
    def project_diff_batch(folder_a: str, folder_b: str, pattern: str = "*.sb3", recursive: bool = False) -> dict[str, Any]:
        """Compare all matching .sb3 files across two folders."""
        return _impl_project_diff_batch(folder_a, folder_b, pattern, recursive)

    @mcp.tool()
    def project_similarity(
        folder: str,
        threshold: float = SIMILARITY_DEFAULT_THRESHOLD,
        exclude_template: Optional[str] = None,
        pattern: str = "*.sb3",
        recursive: bool = False,
        output_format: str = "json",
    ) -> str:
        """Pairwise code & asset similarity check across a folder with optional starter template exclusion. format: json|text|csv|html."""
        return _impl_project_similarity(folder, threshold, exclude_template, pattern, recursive, output_format)

    @mcp.tool()
    def project_clean(
        path: str,
        var_threshold: int = DEFAULT_VAR_THRESHOLD,
        list_threshold: int = DEFAULT_LIST_THRESHOLD,
        apply: bool = False,
        output_path: Optional[str] = None,
        prune_orphaned_assets: bool = False,
        prune_orphan_blocks: bool = False,
        prune_unused_state: bool = False,
        strip_comments: bool = False,
    ) -> dict[str, Any]:
        """Preview (apply=False) or clean (apply=True) oversized vars/lists, orphan assets, dead blocks, unused state, and non-config comments."""
        return _impl_project_clean(path, var_threshold, list_threshold, apply, output_path, prune_orphaned_assets, prune_orphan_blocks, prune_unused_state, strip_comments)

    @mcp.tool()
    def project_autofix(
        path: str,
        target_editor: str = "scratch",
        apply: bool = False,
        output_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Diagnose (apply=False) or safely repair (apply=True) structural .sb3/.pmp corruption: Stage order, layerOrder, duplicate names, dangling block refs, parent pointers, and orphaned ZIP assets."""
        return _impl_project_autofix(path, target_editor, apply, output_path)

    @mcp.tool()
    def sprite_export(path: str, target: str, output_sprite3: str) -> dict[str, Any]:
        """Export a single sprite (JSON + referenced assets + used broadcasts) into a portable .sprite3 archive."""
        return ProjectStore.export_sprite3(path, target, output_sprite3)

    @mcp.tool()
    def sprite_import(path: str, sprite3_path: str, sprite_name: Optional[str] = None) -> dict[str, Any]:
        """Import a portable .sprite3 archive into an existing .sb3/.pmp project with collision-safe naming."""
        return ProjectStore.import_sprite3(path, sprite3_path, sprite_name)

    @mcp.tool()
    def stage_render_svg(
        path: Optional[str] = None,
        use_live_vm: bool = False,
        output_svg: Optional[str] = None,
        *,
        ctx: MCPContext,
    ) -> dict[str, Any]:
        """Pure-Python 480x360 Stage snapshot renderer (no Node/Playwright required). Renders backdrop, pen strokes, sprites, ghost opacity, speech bubbles, and monitors as SVG."""
        if not use_live_vm:
            return _impl_stage_render_svg(path, False, output_svg)
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            return _impl_stage_render_svg(path, True, output_svg)

    @mcp.tool()
    def asset_extract(
        path: str,
        target: str,
        asset_kind: str,
        name: str,
        output_file: Optional[str] = None,
    ) -> dict[str, Any]:
        """Extract a costume, backdrop, or sound from an .sb3/.pmp to disk or inline SVG/base64."""
        return _impl_asset_extract(path, target, asset_kind, name, output_file)

    @mcp.tool()
    def scripts_list(
        path: str,
        target: Optional[str] = None,
        include_code: bool = False,
    ) -> dict[str, Any]:
        """List top-level scripts on all targets (or one target) with positions, block counts, comments, and optional pseudocode."""
        return _impl_scripts_list(path, target, include_code)

    @mcp.tool()
    def blocks_layout(
        path: str,
        target: Optional[str] = None,
        columns: int = 3,
        col_gap: int = 60,
        row_gap: int = 60,
    ) -> dict[str, Any]:
        """Auto-arrange top-level scripts into a clean non-overlapping grid layout."""
        return _impl_blocks_layout(path, target, columns, col_gap, row_gap)

    @mcp.tool()
    def checkpoint_manage(
        path: str,
        action: str,
        label: Optional[str] = None,
        checkpoint_name: Optional[str] = None,
        keep_latest: int = 10,
    ) -> dict[str, Any]:
        """List, create, diff, restore, or prune snapshots inside .scratch_mcp_backups/."""
        return _impl_checkpoint_manage(path, action, label, checkpoint_name, keep_latest)

    # Restore target_manage MCP tool registration (was truncated before state_manage)
    @mcp.tool()
    def target_manage(
        path: str,
        action: str,
        name: Optional[str] = None,
        new_name: Optional[str] = None,
        props: Optional[dict[str, Any]] = None,
        index: Optional[int] = None,
    ) -> dict[str, Any]:
        """Create, inspect, duplicate, rename, delete, update, or reorder Stage/sprite targets.
        action: 'list'|'get'|'create'|'duplicate'|'rename'|'delete'|'update'|'reorder'."""
        return _impl_target_manage(path, action, name, new_name, props, index)

    # Restore complete state_manage signature (fixes unmatched ')' SyntaxError)
    @mcp.tool()
    def state_manage(
        path: str,
        kind: str,
        action: str,
        target: Optional[str] = None,
        name: Optional[str] = None,
        new_name: Optional[str] = None,
        value: Any = 0,
        is_cloud: bool = False,
        items: Optional[list[Any]] = None,
        monitor_opts: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Manage variables, lists, broadcasts, and stage monitors.
        kind: 'variable'|'list'|'broadcast'|'monitor'. action: 'list'|'create'|'update'|'rename'|'delete'."""
        return _impl_state_manage(path, kind, action, target, name, new_name, value, is_cloud, items, monitor_opts)

    @mcp.tool()
    def comment_manage(
        path: str,
        target: str,
        action: str,
        comment_id: Optional[str] = None,
        block_id: Optional[str] = None,
        text: str = "",
        x: float = 100,
        y: float = 100,
        width: float = 200,
        height: float = 120,
        minimized: bool = False,
        force_delete_twconfig: bool = False,
    ) -> dict[str, Any]:
        """Create, update, list, or delete attached/floating comments (guards TurboWarp // _twconfig_)."""
        return _impl_comment_manage(path, target, action, comment_id, block_id, text, x, y, width, height, minimized, force_delete_twconfig)

    @mcp.tool()
    def block_read_raw(path: str, target: str, top_level_only: bool = False, block_id: Optional[str] = None) -> dict[str, Any]:
        """Inspect raw Scratch block AST JSON for a target, top-level hats only, or one block ID."""
        data, _ = ProjectStore.load(path)
        t = ProjectStore.find_target(data, target)
        blocks = t.get("blocks") or {}
        if block_id:
            if block_id not in blocks:
                raise ValueError(f"Block '{block_id}' not found on '{target}'.")
            return {block_id: blocks[block_id]}
        if top_level_only:
            return {bid: b for bid, b in blocks.items() if isinstance(b, dict) and b.get("topLevel")}
        return {"target": target, "block_count": len(blocks), "blocks": blocks}

    @mcp.tool()
    def block_patch_ast(path: str, target: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        """Surgically patch a target's blocks via ops:
        add_chain, insert_after, insert_before, duplicate_script, set_comment, update_block,
        upsert_block, delete_block, delete_script, replace_script, connect_next, set_input, set_field, move_top_level."""
        return _impl_block_patch_ast(path, target, ops)

    @mcp.tool()
    def custom_block_add(
        path: str,
        target: str,
        proccode: str,
        arg_names: Optional[list[str]] = None,
        arg_defaults: Optional[list[Any]] = None,
        warp: bool = False,
        body_chain: Optional[list[dict[str, Any]]] = None,
        x: int = 0,
        y: int = 0,
    ) -> dict[str, Any]:
        """Create a complete 'My Blocks' custom procedure definition, prototype, argument reporters, and optional body chain."""
        return _impl_custom_block_add(path, target, proccode, arg_names, arg_defaults, warp, body_chain, x, y)

    @mcp.tool()
    def costume_manage(
        path: str,
        target: str,
        action: str,
        name: Optional[str] = None,
        new_name: Optional[str] = None,
        source_svg: Optional[str] = None,
        source_file: Optional[str] = None,
        source_base64: Optional[str] = None,
        data_format: Optional[str] = None,
        rotation_center_x: Optional[float] = None,
        rotation_center_y: Optional[float] = None,
        bitmap_resolution: Optional[int] = None,
        index: Optional[int] = None,
    ) -> dict[str, Any]:
        """Manage costumes/backdrops (SVG string, local file, or base64). action: list, get_svg, upsert, rename, delete, reorder, set_current."""
        return _impl_costume_manage(
            path, target, action, name, new_name, source_svg, source_file, source_base64,
            data_format, rotation_center_x, rotation_center_y, bitmap_resolution, index,
        )

    @mcp.tool()
    def sound_manage(
        path: str,
        target: str,
        action: str,
        name: Optional[str] = None,
        new_name: Optional[str] = None,
        source_file: Optional[str] = None,
        source_base64: Optional[str] = None,
        data_format: Optional[str] = None,
        index: Optional[int] = None,
    ) -> dict[str, Any]:
        """Manage WAV/MP3 sound assets with automatic WAV sample rate/count parsing. action: list, upsert, rename, delete, reorder."""
        return _impl_sound_manage(path, target, action, name, new_name, source_file, source_base64, data_format, index)

    # Register pure-stdlib procedural WAV synthesizer tool alongside sound_manage
    @mcp.tool()
    def sound_generate_tone(
        preset: Optional[str] = None,
        waveform: str = "square",
        freq_start: float = 440.0,
        freq_end: float = 880.0,
        duration: float = 0.2,
        volume: float = 0.5,
        sample_rate: int = 22050,
        output_wav: Optional[str] = None,
        add_to_project: Optional[str] = None,
        target: Optional[str] = None,
        sound_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Synthesize a pure-stdlib 16-bit mono WAV sound effect (preset: beep|coin|jump|laser|hit|powerup|click) and optionally save or embed it into a sprite."""
        return _impl_sound_generate_tone(
            preset, waveform, freq_start, freq_end, duration, volume,
            sample_rate, output_wav, add_to_project, target, sound_name,
        )

    @mcp.tool()
    def font_manage(
        path: str,
        action: str,
        name: Optional[str] = None,
        source_file: Optional[str] = None,
        source_base64: Optional[str] = None,
        data_format: Optional[str] = None,
    ) -> dict[str, Any]:
        """Embed, list, or delete custom TTF/OTF/WOFF fonts inside the project archive."""
        return _impl_font_manage(path, action, name, source_file, source_base64, data_format)

    @mcp.tool()
    def extension_manage(
        path: str,
        action: str,
        extension_id: Optional[str] = None,
        extension_url: Optional[str] = None,
        allow_unsandboxed: bool = False,
    ) -> dict[str, Any]:
        """Manage official Scratch extensions and TurboWarp/PenguinMod custom URL extensions (guarded by allow_unsandboxed)."""
        return _impl_extension_manage(path, action, extension_id, extension_url, allow_unsandboxed)

    @mcp.tool()
    def runtime_config(
        path: str,
        action: str = "get",
        stage_width: Optional[int] = None,
        stage_height: Optional[int] = None,
        framerate: Optional[int] = None,
        max_clones: Optional[str] = None,
        fencing: Optional[bool] = None,
        misc_limits: Optional[bool] = None,
        turbo_mode: Optional[bool] = None,
        high_quality_pen: Optional[bool] = None,
        interpolation: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Read/write TurboWarp & PenguinMod _twconfig_ stage comment (dimensions, FPS, maxClones, fencing, turbo, HQ pen)."""
        return _impl_runtime_config(path, action, stage_width, stage_height, framerate, max_clones, fencing, misc_limits, turbo_mode, high_quality_pen, interpolation)

    @mcp.tool()
    def format_convert_and_lint(path: str, output_path: str, target_editor: str = "scratch") -> dict[str, Any]:
        """Convert between .sb3 and .pmp while linting compatibility for 'scratch', 'turbowarp', or 'penguinmod'."""
        return _impl_format_convert(path, output_path, target_editor)

    @mcp.tool()
    def goboscript_bridge(action: str, path: Optional[str] = None, out_dir: Optional[str] = None) -> dict[str, Any]:
        """Optional bridge to goboscript/sb2gs CLIs for text-based Scratch compilation. action: status, build, decompile."""
        return _impl_goboscript_bridge(action, path, out_dir)

    @mcp.tool()
    def vm_setup_sidecar(
        runtime_dir: Optional[str] = None,
        install: bool = False,
        include_penguinmod: bool = False,
        include_packager: bool = True,
        include_scaffolding: bool = False,
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Generate the Node.js TurboWarp/PenguinMod VM sidecar & package.json, and optionally run `npm install`."""
        with _runtime_session_context(ctx, transport=transport, setup_session=True) as _runtime_session:
            if runtime_dir:
                configured_runtime = ensure_file_path(runtime_dir)
                with _RUNTIME_SESSIONS_LOCK:
                    active_project_sessions = [
                        session for (owner, project), session in _RUNTIME_SESSIONS.items()
                        if owner == _runtime_session.owner_scope and project is not None
                    ]
                    if active_project_sessions:
                        raise RuntimeError(
                            "Cannot change runtime_dir while project VM sessions are active for this client."
                        )
                    _RUNTIME_DIRS_BY_OWNER[_runtime_session.owner_scope] = str(configured_runtime)
                NODE_SIDECAR.runtime_dir = configured_runtime
                NODE_SIDECAR._runtime_dir_is_host_default = False
            return NODE_SIDECAR.setup(
                install=install,
                include_penguinmod=include_penguinmod,
                include_packager=include_packager,
                include_scaffolding=include_scaffolding,
            )

    @mcp.tool()
    def vm_load(
        path: str,
        engine: str = "auto",
        allow_remote_extensions: bool = False,
        allowed_extension_urls: Optional[list[str]] = None,
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Load an .sb3/.pmp into the VM. engine: 'auto' (Node if ready, else built-in), 'builtin', 'turbowarp', or 'penguinmod'."""
        with _runtime_session_context(ctx, transport=transport, project_path=path, activate=True) as _runtime_session:
            use_engine = engine
            if engine == "auto":
                use_engine = "turbowarp" if NODE_SIDECAR.is_ready() else "builtin"
            if use_engine == "builtin":
                _set_active_vm_engine("builtin")
                return BUILTIN_VM.load(path)
            _set_active_vm_engine(use_engine)
            project_path = ensure_file_path(path)
            project_data, _, _ = _load_project_json_cached(str(project_path))
            trusted_urls = _node_vm_extension_load_plan(
                project_data,
                requested_urls=allowed_extension_urls,
                enable_remote=allow_remote_extensions,
            )
            if trusted_urls and os.environ.get(
                "SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER", ""
            ).strip() != "1":
                raise PermissionError(
                    "Persistent Node VM remote Scratch extensions remain disabled until "
                    "the pinned worker integration tests pass on the current head. "
                    "After validation, a host administrator may explicitly set "
                    "SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER=1."
                )
            if trusted_urls and use_engine == "penguinmod":
                raise PermissionError(
                    "PenguinMod Node VM remote custom extensions remain disabled: "
                    "its URL rewriting, hash verification, and worker/iframe dispatch "
                    "pipeline requires a separate engine-specific bridge."
                )
            if trusted_urls and use_engine != "turbowarp":
                raise PermissionError(
                    "Connection-pinned remote custom extensions are currently supported "
                    "only by the Scratch VM-backed TurboWarp Node engine."
                )
            if trusted_urls and _resolve_extension_host_addresses is None:
                raise RuntimeError(
                    "Connection-time DNS pinning is unavailable; refusing to load remote "
                    "custom extensions in the persistent Node VM."
                )
            pinned_extension_hosts = (
                _resolve_extension_host_addresses(trusted_urls) if trusted_urls else {}
            )
            return NODE_SIDECAR.call("load", {
                "path": str(project_path),
                "engine": use_engine,
                "allowedExtensionUrls": trusted_urls,
                "allowedExtensionHosts": pinned_extension_hosts,
            })

    @mcp.tool()
    def vm_control(action: str, frames: int = 1, *, ctx: MCPContext) -> dict[str, Any]:
        """Control VM execution. action: 'green_flag', 'stop_all', 'reset', or 'step'."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE == "builtin":
                if action == "green_flag":
                    started = BUILTIN_VM.green_flag()
                    return {"started_threads": started, **BUILTIN_VM.inspect("summary")}
                if action == "stop_all":
                    BUILTIN_VM.stop_all()
                    return BUILTIN_VM.inspect("summary")
                if action == "reset":
                    BUILTIN_VM.reset()
                    return BUILTIN_VM.inspect("summary")
                if action == "step":
                    return BUILTIN_VM.step(frames=frames)
                raise ValueError(f"Unknown vm_control action: {action}")
            if action == "green_flag":
                return NODE_SIDECAR.call("greenFlag")
            if action == "stop_all":
                return NODE_SIDECAR.call("stopAll")
            if action == "step":
                return NODE_SIDECAR.call("step", {"frames": frames})
            if action == "reset":
                return NODE_SIDECAR.call("stopAll")
            raise ValueError(f"Unknown vm_control action: {action}")

    @mcp.tool()
    def vm_input(
        action: str,
        key: Optional[str] = None,
        x: float = 0,
        y: float = 0,
        target_name: Optional[str] = None,
        message: Optional[str] = None,
        text: Optional[str] = None,
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Inject user input: key_down, key_up, mouse_move, mouse_down, mouse_up, click_target, broadcast, or answer."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE == "builtin":
                if action == "key_down" and key:
                    BUILTIN_VM.key_down(key)
                elif action == "key_up" and key:
                    BUILTIN_VM.keys_down.discard(key.lower())
                elif action == "mouse_move":
                    BUILTIN_VM.mouse_x, BUILTIN_VM.mouse_y = x, y
                elif action == "mouse_down":
                    BUILTIN_VM.mouse_x, BUILTIN_VM.mouse_y, BUILTIN_VM.mouse_down = x, y, True
                elif action == "mouse_up":
                    BUILTIN_VM.mouse_x, BUILTIN_VM.mouse_y, BUILTIN_VM.mouse_down = x, y, False
                elif action == "click_target" and target_name:
                    BUILTIN_VM.click_target(target_name)
                elif action == "broadcast" and message is not None:
                    BUILTIN_VM.broadcast(message)
                elif action == "answer" and text is not None:
                    BUILTIN_VM.answer_ask(text)
                else:
                    raise ValueError(f"Invalid input action/params: {action}")
                return BUILTIN_VM.inspect("summary")
            node_map = {
                "key_down": ("keyDown", {"key": key}),
                "key_up": ("keyUp", {"key": key}),
                "mouse_move": ("mouseMove", {"x": x, "y": y}),
                "mouse_down": ("mouseDown", {"x": x, "y": y}),
                "mouse_up": ("mouseUp", {"x": x, "y": y}),
                "broadcast": ("broadcast", {"message": message}),
                "answer": ("answer", {"text": text}),
            }
            if action not in node_map:
                raise ValueError(f"Unknown vm_input action: {action}")
            na, extra = node_map[action]
            return NODE_SIDECAR.call("input", {"action": na, **extra})

    @mcp.tool()
    def vm_run_until(
        condition_type: str,
        target_name: str = "Stage",
        var_name: Optional[str] = None,
        expected_value: Any = None,
        max_frames: int = 300,
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Step frames until a condition triggers: 'threads_idle', 'var_equals', or 'broadcast_seen'."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE == "builtin":
                if condition_type == "threads_idle":
                    return BUILTIN_VM.run_until(lambda s: s["activeThreads"] == 0, max_frames=max_frames)
                if condition_type == "var_equals":
                    return BUILTIN_VM.run_until(
                        lambda s: str((s["variables"].get(target_name) or {}).get(var_name or "")) == str(expected_value),
                        max_frames=max_frames,
                    )
                if condition_type == "broadcast_seen":
                    return BUILTIN_VM.run_until(lambda s: str(expected_value) in s["recentBroadcasts"], max_frames=max_frames)
                raise ValueError(f"Unknown condition_type: {condition_type}")

            # Node sidecar loop
            for i in range(1, max_frames + 1):
                snap = NODE_SIDECAR.call("step", {"frames": 1, "what": "all"})
                if condition_type == "threads_idle" and snap.get("activeThreads") == 0:
                    return {"hit": True, "frames": i, "state": snap}
                if condition_type == "var_equals":
                    t = next((x for x in snap.get("targets", []) if x.get("isOriginal") and x.get("name") == target_name), None)
                    if t and str((t.get("variables") or {}).get(var_name or "")) == str(expected_value):
                        return {"hit": True, "frames": i, "state": snap}
            return {"hit": False, "frames": max_frames, "state": NODE_SIDECAR.call("inspect", {"what": "all"})}

    @mcp.tool()
    def vm_profile(top_n: int = 30, reset: bool = False, *, ctx: MCPContext) -> dict[str, Any]:
        """Report bounded opcode/block execution counts and static block coverage for the built-in VM; optional reset clears counters after the report."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE != "builtin":
                raise RuntimeError("vm_profile instrumentation currently applies to the built-in VM. Use the real VM's own profiling tools for engine-specific timing.")
            return _impl_vm_profile(top_n, reset)

    @mcp.tool()
    def vm_watch(
        kind: str,
        target_name: str,
        name: str,
        condition: str = "changed",
        expected_value: Any = None,
        max_frames: int = 300,
        engine: str = "active",
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Watch one variable, list, or sprite property until it changes or matches a condition; returns only before/after values and a compact VM summary."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            return _impl_vm_watch(kind, target_name, name, condition, expected_value, max_frames, engine)

    @mcp.tool()
    def vm_debug(action: str, block_ids: Optional[list[str]] = None, max_frames: int = 300, *, ctx: MCPContext) -> dict[str, Any]:
        """Built-in VM debugger: set_breakpoints, clear_breakpoints, continue, frame_step, or inspect. Breakpoints pause before a block executes."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE != "builtin":
                raise RuntimeError("vm_debug breakpoints are currently supported by the built-in VM only. Use vm_inspect/vm_control with the real Node VM.")
            if BUILTIN_VM.project_data is None:
                raise RuntimeError("Load a project with vm_load before debugging.")
            if action == "set_breakpoints":
                wanted = {str(x) for x in (block_ids or [])}
                known = {str(bid) for target in BUILTIN_VM.targets for bid in (target.template.get("blocks") or {})}
                missing = sorted(wanted - known)
                if missing:
                    raise ValueError(f"Unknown block id(s): {missing[:20]}")
                BUILTIN_VM.breakpoints = wanted
                return {"action": action, "breakpoints": sorted(wanted), **BUILTIN_VM.inspect("threads")}
            if action == "clear_breakpoints":
                BUILTIN_VM.breakpoints.clear()
                BUILTIN_VM._breakpoint_skip_once.clear()
                return {"action": action, **BUILTIN_VM.inspect("threads")}
            if action == "frame_step":
                return {"action": action, **BUILTIN_VM.step(1), "debug": BUILTIN_VM.inspect("threads")}
            if action == "continue":
                resumed = []
                for thread in BUILTIN_VM.threads:
                    if thread.status == "paused":
                        current = thread.frames[-1][0] if thread.frames else None
                        if current:
                            BUILTIN_VM._breakpoint_skip_once.add((thread.id, str(current)))
                        thread.status = "running"
                        resumed.append(thread.id)
                limit = max(1, min(int(max_frames), 10000))
                for frame in range(1, limit + 1):
                    BUILTIN_VM.step(1)
                    paused = [t for t in BUILTIN_VM.threads if t.status == "paused"]
                    if paused or not BUILTIN_VM.threads:
                        return {"action": action, "resumed_threads": resumed, "frames_advanced": frame, "stop_reason": "breakpoint" if paused else "idle", **BUILTIN_VM.inspect("threads")}
                return {"action": action, "resumed_threads": resumed, "frames_advanced": limit, "stop_reason": "frame_limit", **BUILTIN_VM.inspect("threads")}
            if action == "inspect":
                return {"action": action, **BUILTIN_VM.inspect("threads")}
            raise ValueError("action must be set_breakpoints, clear_breakpoints, continue, frame_step, or inspect.")

    @mcp.tool()
    def vm_inspect(what: str = "all", *, ctx: MCPContext) -> dict[str, Any]:
        """Inspect live VM state: 'summary', 'targets', 'variables', 'lists', 'threads', or 'all'."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE == "builtin":
                return BUILTIN_VM.inspect(what)
            return NODE_SIDECAR.call("inspect", {"what": what})

    @mcp.tool()
    def vm_run_test(path: str, steps: list[dict[str, Any]], engine: str = "builtin", *, ctx: MCPContext) -> dict[str, Any]:
        """Run a declarative sequence of actions & assertions in one call (var, list_length, list_contains, prop, clone_count, threads_idle, broadcast_seen, log_contains)."""
        with _runtime_session_context(ctx, transport=transport, project_path=path, activate=True) as _runtime_session:
            return _impl_vm_run_test(path, steps, engine=engine)

    @mcp.tool()
    def vm_screenshot(path: str, output_png: str, frames: int = 5, allow_remote_extensions: bool = False, *, ctx: MCPContext) -> dict[str, Any]:
        """Render the project stage via @turbowarp/scaffolding in headless Playwright Chromium and save a PNG screenshot."""
        with _runtime_session_context(ctx, transport=transport, project_path=path) as _runtime_session:
            project_path = ensure_file_path(path)
            project_data, _, _ = _load_project_json_cached(str(project_path))
            allowed_urls = _trusted_extension_urls_for_project(
                project_data, enable_remote=allow_remote_extensions
            )
            if allowed_urls and _resolve_extension_host_addresses is None:
                raise RuntimeError(
                    "Connection-time extension DNS protection is unavailable; "
                    "refusing to load trusted remote extensions in the screenshot browser."
                )
            allowed_hosts = _resolve_extension_host_addresses(allowed_urls) if allowed_urls else {}
            return NODE_SIDECAR.call("screenshot", {
                "path": str(project_path),
                "outputPath": str(ensure_file_path(output_png)),
                "frames": frames,
                "allowRemoteExtensions": False,
                "allowedExtensionUrls": allowed_urls,
                "allowedExtensionHosts": allowed_hosts,
            })

    @mcp.tool()
    def vm_capture_svg(output_svg: Optional[str] = None, *, ctx: MCPContext) -> dict[str, Any]:
        """Capture the current live built-in VM stage frame (including pen strokes, bubbles, and monitors) as SVG."""
        with _runtime_session_context(ctx, transport=transport) as _runtime_session:
            if ACTIVE_VM_ENGINE != "builtin":
                raise RuntimeError("vm_capture_svg requires engine='builtin'. For the Node sidecar, use vm_screenshot.")
            return _impl_stage_render_svg(use_live_vm=True, output_svg=output_svg)

    @mcp.tool()
    def vm_package(
        path: str,
        output_path: str,
        target: str = "html",
        turbo: bool = False,
        framerate: Optional[int] = None,
        title: Optional[str] = None,
        *, ctx: MCPContext,
    ) -> dict[str, Any]:
        """Package an .sb3/.pmp into standalone HTML or ZIP via @turbowarp/packager in the Node.js sidecar."""
        with _runtime_session_context(ctx, transport=transport, project_path=path) as _runtime_session:
            opts: dict[str, Any] = {"target": target, "turbo": turbo}
            if framerate is not None:
                opts["framerate"] = framerate
            if title:
                opts["title"] = title
            return NODE_SIDECAR.call("package", {
                "path": str(ensure_file_path(path)),
                "outputPath": str(ensure_file_path(output_path)),
                "options": opts,
            })

    @mcp.tool()
    def costume_svg_edit(path: str, target: str, costume_name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """Edit SVG costumes with batched recolor, size/viewBox, shape insertion, text, element removal, and transforms."""
        return _impl_costume_svg_edit(path, target, costume_name, operations)

    @mcp.tool()
    def sound_wav_process(path: str, target: str, sound_name: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """Edit embedded PCM WAV sounds: trim, reverse, volume, normalize, fade_in/out, append_silence."""
        return _impl_sound_wav_process(path, target, sound_name, operations)

    @mcp.tool()
    def project_notes(
        path: str,
        action: str,
        key: Optional[str] = None,
        value: Any = None,
        category: str = "note",
        max_items: int = 100,
    ) -> dict[str, Any]:
        """Store/retrieve durable project decisions, architecture, invariants, TODOs, and known bugs in an adjacent JSON file (never inside the .sb3)."""
        return _impl_project_notes(path, action, key, value, category, max_items)

    @mcp.tool()
    def project_context(
        path: str,
        focus: str = "overview",
        target: Optional[str] = None,
        query: Optional[str] = None,
        include_code: bool = False,
        max_items: int = 30,
        max_chars: int = 12000,
    ) -> dict[str, Any]:
        """Get bounded compact project context (overview/scripts/state/dependencies/assets/diagnostics/all); metadata-only ZIP read and cached index."""
        return _impl_project_context(path, focus, target, query, include_code, max_items, max_chars)

    @mcp.tool()
    def project_trace(path: str, kind: str, name: str, target: Optional[str] = None, max_results: int = 100, symbol_id: Optional[str] = None) -> dict[str, Any]:
        """Trace references to a variable, list, broadcast, custom procedure, or asset; symbol_id disambiguates same-named local/global variables/lists."""
        return _impl_project_trace(path, kind, name, target, max_results, symbol_id)

    @mcp.tool()
    def script_explain(path: str, target: str, script_id: str, max_chars: int = 10000) -> dict[str, Any]:
        """Explain one script using pseudocode, block IDs, state reads/writes, broadcasts, procedures, and control-flow notes."""
        return _impl_script_explain(path, target, script_id, max_chars)

    @mcp.tool()
    def project_impact_analysis(path: str, changes: list[dict[str, Any]], max_results: int = 100) -> dict[str, Any]:
        """Estimate scripts affected by proposed symbol changes; each change is {kind: variable|list|broadcast|procedure, name: ...}."""
        return _impl_project_impact(path, changes, max_results)

    @mcp.tool()
    def project_optimize(path: str, target_editor: str = "scratch", max_items: int = 50) -> dict[str, Any]:
        """Find measured cleanup/performance opportunities without changing the project."""
        return _impl_project_optimize(path, target_editor, max_items)

    @mcp.tool()
    def project_generate_test_plan(path: str, max_scripts: int = 100) -> dict[str, Any]:
        """Build a trigger-based test inventory from actual event hats without inventing expected results."""
        return _impl_project_test_plan(path, max_scripts)

    @mcp.tool()
    def project_edit(
        action: str,
        path: Optional[str] = None,
        transaction_id: Optional[str] = None,
        actions: Optional[list[dict[str, Any]]] = None,
        allow_invalid: bool = False,
        tests: Optional[list[dict[str, Any]]] = None,
        engine: str = "builtin",
        detail: str = "compact",
        commit: bool = False,
        *,
        ctx: MCPContext,
    ) -> dict[str, Any]:
        """Transactional multi-edit: plan performs begin+atomic apply+preview in one call; then commit or rollback. commit=true on plan saves after validation/tests."""
        owner_scope = _request_owner_scope(ctx, transport=transport)
        with _project_edit_runtime_context(
            ctx, path=path, transaction_id=transaction_id, transport=transport
        ):
            return _impl_project_edit(
                action, path, transaction_id, actions, allow_invalid,
                tests, engine, detail, commit, owner_scope,
            )

    @mcp.resource("scratch://guide/ai-workflow")
    def ai_workflow_guide() -> str:
        """Token-efficient tool sequence and safety contract for AI project work."""
        return (
            "AI WORKFLOW (token-efficient):\n"
            "1) Call project_context(path, focus='overview') first; it is bounded and cached.\n"
            "2) Request only the needed focus: scripts + query for code; state for data; dependencies for flows; assets for media; diagnostics for issues.\n"
            "3) Use project_trace(kind,name) or script_explain(target,script_id) for targeted questions; avoid exporting the entire project unless necessary.\n"
            "4) Check project_notes at the start of a returning project; store durable constraints/decisions there (adjacent JSON, separate from the project archive). Before broad edits, call project_impact_analysis.\n"
            "5) Use project_edit(action='plan', path, actions) to batch edits and get a preview in one call; batches are all-or-nothing and results are compact by default. Then commit or rollback. For an explicit fully approved edit, plan with commit=true and optional tests.\n"
            "6) Preview; inspect validation and compact diff; commit with regression tests when practical. Roll back when unsure.\n"
            "7) Use vm_watch for variable/list/property changes, vm_debug for built-in block breakpoints, and vm_profile for execution counts/visited-block coverage; verify timing, extensions, and rendering in the real runtime when available.\n"
            "Output controls: project_context.max_chars (default 12000, max 40000), max_items (max 200), include_code=false by default. Tokens are a length/4 estimate, not a tokenizer count.\n"
            "Safety: never enable unsandboxed extensions without explicit user approval; keep edits transactional; retain backups; do not treat static impact analysis as a proof of runtime behavior.\n"
            "Node installs: npm ci lifecycle scripts are disabled by default. A server host can explicitly allow them by setting SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1 before launching the server; this is not an MCP argument. Disabled scripts may leave dependencies that require install-time build/download hooks incomplete. When enabled, package scripts execute with the server OS identity and are not sandboxed. Check vm_setup_sidecar result fields npm_lifecycle_scripts_enabled and npm_lifecycle_scripts_policy.\n"
        )

    @mcp.resource("scratch://guide/debugging")
    def debugging_guide() -> str:
        """Explain supported built-in VM breakpoints, watches, profiler, and their limits."""
        return (
            "BUILT-IN VM DEBUGGING:\n"
            "1) vm_load(path, engine='builtin').\n"
            "2) Obtain block IDs from project_context(focus='scripts', include_code=false) or block_read_raw.\n"
            "3) vm_debug(action='set_breakpoints', block_ids=[...]); vm_control(action='green_flag'); vm_debug(action='continue').\n"
            "4) Breakpoints pause before the selected block executes. vm_debug(action='inspect') shows paused threads/current block. vm_debug(action='continue') resumes past that same breakpoint once.\n"
            "5) vm_watch(kind='variable'|'list'|'property', target_name=..., name=..., condition='changed'|'equals'|'not_equals'|'contains') polls once per virtual frame and returns bounded before/after values.\n"
            "6) vm_profile() returns block/opcode execution counts and the fraction of static blocks visited. It is not wall-clock profiling, branch coverage, or proof of completeness.\n"
            "7) vm_debug(frame_step) advances one virtual frame, not one individual block. Real TurboWarp/PenguinMod breakpoints and runtime internals are not controlled by this built-in debugger.\n"
        )

    @mcp.resource("scratch://guide/block-dsl")
    def block_dsl_guide() -> str:
        """Reference cheatsheet for block_patch_ast add_chain declarative JSON syntax & vm_run_test."""
        return (
            "Use block_patch_ast(path, target, ops=[{'op': 'add_chain', 'x': 0, 'y': 0, 'chain': [...]}]).\n"
            "Input shortcuts:\n"
            "  int/float -> number primitive [1, [4, n]]\n"
            "  str -> string primitive [1, [10, s]]\n"
            "  {'$var': 'score'} -> variable reporter\n"
            "  {'$list': 'items'} -> list reporter\n"
            "  {'$arg': 'pts'} -> custom block string/number arg reporter\n"
            "  {'$bool_arg': 'flag'} -> custom block boolean arg reporter\n"
            "  {'$color': '#ff0000'} -> color picker\n"
            "  {'$angle': 90} -> angle dial\n"
            "  {'$broadcast': 'go'} -> broadcast input\n"
            "  {'opcode': 'operator_add', 'inputs': {...}} -> nested reporter/boolean\n"
            "AST ops: add_chain, insert_after, insert_before, duplicate_script, set_comment,\n"
            "  update_block, upsert_block, delete_block, delete_script, replace_script,\n"
            "  connect_next, set_input, set_field, move_top_level.\n"
            "C-block bodies: 'substack': [...], 'substack2': [...].\n"
            "Custom calls: {'opcode': 'procedures_call', 'proccode': 'fn %s', 'args': [10], 'warp': true}.\n"
        )

    @mcp.resource("scratch://guide/opcodes")
    def opcodes_guide() -> str:
        """Live catalog of supported Scratch opcodes and dropdown menu shortcuts."""
        return json.dumps({
            "opcodes": OPCODE_TEMPLATES,
            "dropdown_menus": {f"{k[0]}.{k[1]}": {"menu_opcode": v[0], "field": v[1]} for k, v in DROPDOWN_MENUS.items()},
        }, indent=2)

    @mcp.resource("scratch://guide/extensions")
    def extensions_guide() -> str:
        """Catalog of official Scratch 3 extensions."""
        return json.dumps(OFFICIAL_EXTENSIONS, indent=2)

    @mcp.resource("scratch://guide/sprite3")
    def sprite3_guide() -> str:
        """Guide for reusing sprites across projects with sprite_export and sprite_import."""
        return (
            "Use sprite_export(path, target, output_sprite3) to save a sprite, its costumes, sounds, "
            "and referenced broadcasts into a standalone .sprite3 archive.\n"
            "Use sprite_import(path, sprite3_path, sprite_name=None) to drop that sprite into another "
            ".sb3/.pmp project with collision-safe renaming and atomic backups."
        )

    @mcp.resource("scratch://guide/testing")
    def testing_guide() -> str:
        """Reference schema for declarative vm_run_test steps and assertions."""
        return json.dumps({
            "actions": [
                {"do": "green_flag"},
                {"do": "step", "frames": 10},
                {"do": "key_down", "key": "space"},
                {"do": "key_up", "key": "space"},
                {"do": "mouse_move", "x": 0, "y": 0},
                {"do": "mouse_down", "x": 0, "y": 0},
                {"do": "mouse_up"},
                {"do": "click_target", "target": "Hero"},
                {"do": "broadcast", "message": "start"},
                {"do": "answer", "text": "42"},
            ],
            "assertions": [
                {"assert": "threads_idle"},
                {"assert": "var", "target": "Stage", "name": "score", "equals": 20},
                {"assert": "list_length", "target": "Stage", "name": "history", "equals": 4},
                {"assert": "list_contains", "target": "Stage", "name": "history", "equals": 10},
                {"assert": "prop", "target": "Hero", "prop": "x", "equals": 30, "tol": 0.5},
                {"assert": "clone_count", "equals": 0},
                {"assert": "broadcast_seen", "equals": "level_up"},
                {"assert": "log_contains", "equals": "hello"},
            ],
        }, indent=2)

    return mcp


def _registered_server_names(kind: str = "tool") -> list[str]:
    """Read the literal MCP registration block so discovery works without the MCP SDK installed."""
    source_path = pathlib.Path(__file__).resolve()
    source = source_path.read_text(encoding="utf-8")
    match = re.search(r"(?m)^def build_server\s*\(", source)
    if match is None:
        return []
    start = match.start()
    end = source.find("\n    return mcp", start)
    if end < 0:
        end = len(source)
    region = source[start:end]
    if kind == "tool":
        pattern = r"(?m)^    @mcp\.tool\(\)\s*^    def ([A-Za-z_]\w*)\s*\("
    elif kind == "resource":
        pattern = r'(?m)^    @mcp\.resource\("([^"]+)"\)'
    else:
        raise ValueError("kind must be tool or resource.")
    return sorted(set(re.findall(pattern, region)))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=f"Scratch Studio MCP Server (Standalone Single-File v{SERVER_VERSION})")
    parser.add_argument("--version", action="store_true", help="Print server version and exit.")
    parser.add_argument("--http", action="store_true", help="Serve over Streamable HTTP instead of stdio.")
    parser.add_argument("--self-test", action="store_true", help="Run full end-to-end self-test and exit.")
    parser.add_argument("--list-tools", action="store_true", help="Print all registered tool names and exit (does not require the MCP SDK).")
    parser.add_argument("--list-resources", action="store_true", help="Print all registered resource URIs and exit (does not require the MCP SDK).")
    parser.add_argument("--audit", metavar="PROJECT", help="Run project_audit on a .sb3/.pmp file and print JSON.")
    parser.add_argument("--diff", nargs=2, metavar=("FILE_A", "FILE_B"), help="Diff two .sb3/.pmp files.")
    parser.add_argument("--report", metavar="PROJECT", help="Export project report to stdout (Markdown).")
    parser.add_argument("--render-svg", nargs=2, metavar=("PROJECT", "OUT_SVG"), help="Render initial stage snapshot to SVG.")
    args = parser.parse_args(argv)

    if args.version:
        print(f"{SERVER_NAME} {SERVER_VERSION}")
        return 0
    if args.self_test:
        return run_self_test()
    if args.audit:
        print(json.dumps(_impl_project_audit(args.audit), indent=2))
        return 0
    if args.diff:
        print(_impl_project_diff(args.diff[0], args.diff[1], output_format="text"))
        return 0
    if args.report:
        print(_impl_project_report_export(args.report, export_format="md")["content"])
        return 0
    if args.render_svg:
        print(json.dumps(_impl_stage_render_svg(args.render_svg[0], output_svg=args.render_svg[1]), indent=2))
        return 0

    if args.list_tools:
        for name in _registered_server_names("tool"):
            print(name)
        return 0
    if args.list_resources:
        for uri in _registered_server_names("resource"):
            print(uri)
        return 0

    mcp = build_server(transport="streamable-http" if args.http else "stdio")
    try:
        if args.http:
            mcp.run(transport="streamable-http")
        else:
            mcp.run()
    finally:
        _close_all_runtime_sessions()
        _DEFAULT_NODE_SIDECAR.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())