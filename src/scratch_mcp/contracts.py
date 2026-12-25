"""Static MCP interface contract extraction.

This module parses the legacy server's registration functions without
importing or executing the server. It records parameter annotations,
defaults, descriptions, and a JSON-Schema-shaped input contract. The result
is a source-signature baseline; a live MCP tools/list snapshot should be
added when an SDK-backed transport test is enabled.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from typing import Any


def _name(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return type(node).__name__


def _literal(node: ast.AST) -> tuple[bool, Any]:
    try:
        return True, ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        return False, None


def annotation_to_schema(node: ast.AST | None) -> dict[str, Any]:
    """Convert common Python typing annotations to JSON Schema fragments."""
    if node is None:
        return {}

    if isinstance(node, ast.Constant):
        if node.value is None:
            return {"type": "null"}
        return {}

    if isinstance(node, ast.Name):
        return {
            "str": {"type": "string"},
            "int": {"type": "integer"},
            "float": {"type": "number"},
            "bool": {"type": "boolean"},
            "None": {"type": "null"},
            "Any": {},
        }.get(node.id, {})

    if isinstance(node, ast.Attribute):
        if node.attr in {"Any", "object"}:
            return {}
        return {
            "Path": {"type": "string"},
            "str": {"type": "string"},
            "int": {"type": "integer"},
            "float": {"type": "number"},
            "bool": {"type": "boolean"},
        }.get(node.attr, {})

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return {"anyOf": [annotation_to_schema(node.left), annotation_to_schema(node.right)]}

    if isinstance(node, ast.Subscript):
        base = _name(node.value).split(".")[-1]
        item_node = node.slice
        if base == "Optional":
            inner = annotation_to_schema(item_node)
            return {"anyOf": [inner, {"type": "null"}]}
        if base in {"Union", "UnionType"}:
            elements = list(item_node.elts) if isinstance(item_node, ast.Tuple) else [item_node]
            return {"anyOf": [annotation_to_schema(x) for x in elements]}
        if base == "Literal":
            elements = list(item_node.elts) if isinstance(item_node, ast.Tuple) else [item_node]
            values = []
            for element in elements:
                ok, value = _literal(element)
                if ok:
                    values.append(value)
            return {"enum": values} if values else {}
        if base in {"list", "List", "set", "Set", "tuple", "Tuple", "Sequence", "Iterable"}:
            if isinstance(item_node, ast.Tuple):
                # Variadic tuples are represented as arrays using the last type.
                item_node = item_node[-1] if item_node.elts else None
            return {"type": "array", "items": annotation_to_schema(item_node)}
        if base in {"dict", "Dict", "Mapping"}:
            value_node = item_node.elts[1] if isinstance(item_node, ast.Tuple) and len(item_node.elts) == 2 else None
            return {"type": "object", "additionalProperties": annotation_to_schema(value_node)}
        return {}

    return {}


def _parameter_contract(arg: ast.arg, default: ast.AST | None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": arg.arg,
        "annotation": _name(arg.annotation) or "Any",
        "schema": annotation_to_schema(arg.annotation),
        "required": default is None,
    }
    if default is not None:
        ok, value = _literal(default)
        if ok:
            row["default"] = value
        else:
            row["default_expression"] = _name(default)
    return row


def _function_contract(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any]:
    args = node.args
    positional = list(args.posonlyargs) + list(args.args)
    offset = len(positional) - len(args.defaults)
    defaults: dict[str, ast.AST] = {
        arg.arg: default for arg, default in zip(positional[offset:], args.defaults)
    }
    defaults.update({
        arg.arg: default
        for arg, default in zip(args.kwonlyargs, args.kw_defaults)
        if default is not None
    })

    parameters = [
        _parameter_contract(arg, defaults.get(arg.arg))
        for arg in positional + list(args.kwonlyargs)
        if not (
            arg.arg in {"ctx", "context"}
            and _name(arg.annotation).rsplit(".", 1)[-1] in {"Context", "MCPContext"}
        )
    ]
    properties: dict[str, Any] = {}
    required: list[str] = []
    for parameter in parameters:
        schema = dict(parameter["schema"])
        if "default" in parameter:
            schema["default"] = parameter["default"]
        properties[parameter["name"]] = schema
        if parameter["required"]:
            required.append(parameter["name"])

    input_schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        input_schema["required"] = required
    if args.vararg or args.kwarg:
        input_schema["x-python-variadic"] = {
            "args": args.vararg.arg if args.vararg else None,
            "kwargs": args.kwarg.arg if args.kwarg else None,
        }

    return {
        "name": node.name,
        "description": ast.get_docstring(node, clean=True) or "",
        "parameters": parameters,
        "input_schema": input_schema,
        "return_annotation": _name(node.returns) or "Any",
    }


def _decorator_registration(node: ast.expr) -> tuple[str | None, str | None]:
    """Return (kind, identifier) for mcp.tool/resource decorators."""
    target = node.func if isinstance(node, ast.Call) else node
    if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name):
        return None, None
    if target.value.id != "mcp":
        return None, None
    if target.attr == "tool":
        return "tool", None
    if target.attr == "resource" and isinstance(node, ast.Call) and node.args:
        ok, value = _literal(node.args[0])
        return ("resource", value) if ok and isinstance(value, str) else ("resource", None)
    return None, None


def extract_contracts(source: str, source_name: str = "Scratch MCP.py") -> dict[str, Any]:
    """Extract tools/resources from build_server without executing the module."""
    tree = ast.parse(source, filename=source_name)
    build_server = next(
        (node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "build_server"),
        None,
    )
    if build_server is None:
        raise ValueError("Could not find build_server() in the source file.")

    tools: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []
    for node in build_server.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            kind, identifier = _decorator_registration(decorator)
            if kind == "tool":
                tools.append(_function_contract(node))
                break
            if kind == "resource":
                resources.append({
                    "uri": identifier,
                    "name": node.name,
                    "description": ast.get_docstring(node, clean=True) or "",
                    "return_annotation": _name(node.returns) or "Any",
                })
                break

    version = None
    server_name = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"SERVER_VERSION", "SERVER_NAME"}:
                    ok, value = _literal(node.value)
                    if ok:
                        if target.id == "SERVER_VERSION":
                            version = value
                        else:
                            server_name = value

    return {
        "format": "scratch-mcp-source-contracts-v1",
        "source": source_name,
        "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        "server_name": server_name,
        "server_version": version,
        "tool_count": len(tools),
        "resource_count": len(resources),
        "tool_names": sorted(tool["name"] for tool in tools),
        "tools": tools,
        "resources": resources,
        "limitations": [
            "This manifest is statically derived from Python annotations and defaults.",
            "It does not replace a live MCP tools/list handshake or SDK-generated schema snapshot.",
            "Runtime behavior and editor compatibility require separate tests.",
        ],
    }


def write_contracts(source_path: str | Path, output_path: str | Path) -> dict[str, Any]:
    source_path = Path(source_path)
    output_path = Path(output_path)
    manifest = extract_contracts(source_path.read_text(encoding="utf-8"), source_path.name)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest
