from __future__ import annotations

import asyncio
import importlib.util
import json
import inspect
import os
import threading
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

try:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.server import MCPServer
    from mcp.server.auth.provider import AccessToken
    from mcp.server.auth.settings import AuthSettings
except ImportError:
    MCP_SDK_AVAILABLE = False
else:
    MCP_SDK_AVAILABLE = True

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_http_runtime_integration", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class StaticTokenVerifier:
    """Deterministic OAuth verifier that still exercises the SDK auth middleware."""

    def __init__(self, tokens: dict[str, Any]) -> None:
        self._tokens = tokens

    async def verify_token(self, token: str) -> Any:
        return self._tokens.get(token)


@unittest.skipUnless(MCP_SDK_AVAILABLE, "Install mcp==2.4.1 to run authenticated MCP integration tests.")
class MCPRuntimeHTTPIntegrationTests(unittest.IsolatedAsyncioTestCase):
    RESOURCE = "https://scratch-mcp.integration.test"
    ISSUER = "https://issuer.scratch-mcp.integration.test"

    def _make_token(self, token_value: str, subject: str) -> Any:
        return AccessToken(
            token=token_value,
            client_id="scratch-mcp-integration-tests",
            scopes=["projects:read", "projects:write"],
            resource=self.RESOURCE,
            subject=subject,
            claims={"iss": self.ISSUER, "sub": subject},
        )

    @staticmethod
    def _payload(result: Any) -> dict[str, Any]:
        if result.is_error:
            details = [getattr(item, "text", repr(item)) for item in (result.content or [])]
            raise AssertionError(f"MCP tool call failed: {details!r}")
        value = result.structured_content
        if value is None:
            text_items = [getattr(item, "text", None) for item in (result.content or [])]
            text_value = next((item for item in text_items if item), None)
            if text_value is None:
                raise AssertionError("MCP tool returned neither structured content nor text.")
            value = json.loads(text_value)
        if isinstance(value, dict) and set(value) == {"result"} and isinstance(value["result"], dict):
            value = value["result"]
        if not isinstance(value, dict):
            raise AssertionError(f"Expected object result, received {type(value).__name__}.")
        return value

    async def _call(self, client: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._payload(await client.call_tool(name, arguments))

    async def _inspect(self, client: Any, what: str) -> dict[str, Any]:
        return await self._call(client, "vm_inspect", {"what": what})

    async def _load(self, client: Any, path: Path) -> None:
        await self._call(client, "vm_load", {"path": str(path), "engine": "builtin"})

    async def test_two_verified_http_clients_keep_vm_state_isolated_through_switch_reconnect_and_disposal(
        self,
    ) -> None:
        run_id = uuid4().hex
        token_a_value = f"integration-token-a-{run_id}"
        token_b_value = f"integration-token-b-{run_id}"
        tokens = {
            token_a_value: self._make_token(token_a_value, f"user-a-{run_id}"),
            token_b_value: self._make_token(token_b_value, f"user-b-{run_id}"),
        }
        verifier = StaticTokenVerifier(tokens)
        auth = AuthSettings(
            issuer_url=self.ISSUER,
            resource_server_url=self.RESOURCE,
            required_scopes=["projects:read", "projects:write"],
            validate_token_resource=False,
        )
        authenticated_server = MCPServer(
            name=LEGACY.SERVER_NAME,
            token_verifier=verifier,
            auth=auth,
        )
        # Keep production registration unchanged; only inject the SDK-authenticated server
        # instance so the real Streamable HTTP auth middleware is exercised.
        with patch.object(
            LEGACY,
            "_create_mcp_server",
            return_value=(authenticated_server, "mcp-v2"),
        ):
            server = LEGACY.build_server(transport="streamable-http")
        app = server.streamable_http_app(host="localhost")

        owners_by_token: dict[str, str] = {}
        original_owner_resolver = LEGACY._request_owner_scope

        def capture_verified_owner(ctx: Any, transport: str | None = None) -> str:
            owner = original_owner_resolver(ctx, transport=transport)
            verified_token = LEGACY._get_authenticated_mcp_access_token()
            if verified_token is not None:
                owners_by_token[verified_token.token] = owner
            return owner

        with tempfile.TemporaryDirectory() as directory:
            shared_project = Path(directory) / "shared.sb3"
            switched_project = Path(directory) / "owner-a-second.sb3"
            invalid_project = Path(directory) / "invalid-project.sb3"
            invalid_project.write_bytes(b"not a valid Scratch project archive")
            LEGACY._impl_project_create(
                str(shared_project),
                stage_name="Stage",
                with_starter_sprite=True,
                sprite_name="SharedSprite",
            )
            LEGACY._impl_project_create(
                str(switched_project),
                stage_name="Stage",
                with_starter_sprite=True,
                sprite_name="OwnerASecondSprite",
            )

            shared_key_a: tuple[str, str] | None = None
            shared_key_b: tuple[str, str] | None = None
            switched_key_a: tuple[str, str] | None = None
            failed_key_a: tuple[str, str] | None = None
            try:
                with patch.object(
                    LEGACY,
                    "_request_owner_scope",
                    side_effect=capture_verified_owner,
                ):
                    async with app.router.lifespan_context(app):
                        async with (
                            httpx2.AsyncClient(
                                transport=httpx2.ASGITransport(app=app),
                                base_url="http://localhost:8000",
                                headers={"Authorization": f"Bearer {token_a_value}"},
                            ) as http_a,
                            httpx2.AsyncClient(
                                transport=httpx2.ASGITransport(app=app),
                                base_url="http://localhost:8000",
                                headers={"Authorization": f"Bearer {token_b_value}"},
                            ) as http_b,
                        ):
                            async with Client(
                                streamable_http_client("http://localhost:8000/mcp", http_client=http_b)
                            ) as client_b:
                                async with Client(
                                    streamable_http_client("http://localhost:8000/mcp", http_client=http_a)
                                ) as client_a:
                                    # Verify the actual SDK-exposed protocol surface, not only the
                                    # statically parsed Python decorators and legacy CLI output.
                                    frozen = json.loads(
                                        (ROOT / "baseline" / "v4-tool-contracts.json").read_text(
                                            encoding="utf-8"
                                        )
                                    )
                                    live_tool_result = await client_a.list_tools()
                                    live_tools = {tool.name: tool for tool in live_tool_result.tools}
                                    self.assertEqual(
                                        sorted(live_tools),
                                        frozen["tool_names"],
                                        "The live MCP tools/list surface must preserve the frozen v4 names.",
                                    )
                                    self.assertEqual(len(live_tools), frozen["tool_count"])

                                    expected_tools = {tool["name"]: tool for tool in frozen["tools"]}
                                    for name, tool in live_tools.items():
                                        expected = expected_tools[name]
                                        self.assertEqual(
                                            inspect.cleandoc(tool.description or ""),
                                            inspect.cleandoc(expected["description"]),
                                            f"Live description drifted for {name}.",
                                        )
                                        live_schema = tool.input_schema
                                        expected_schema = expected["input_schema"]
                                        self.assertEqual(
                                            set(live_schema.get("properties", {})),
                                            set(expected_schema.get("properties", {})),
                                            f"Live parameter names drifted for {name}.",
                                        )
                                        self.assertEqual(
                                            set(live_schema.get("required", [])),
                                            set(expected_schema.get("required", [])),
                                            f"Live required parameters drifted for {name}.",
                                        )

                                    live_resource_result = await client_a.list_resources()
                                    live_resources = {
                                        str(resource.uri): resource
                                        for resource in live_resource_result.resources
                                    }
                                    expected_resources = {
                                        resource["uri"]: resource for resource in frozen["resources"]
                                    }
                                    self.assertEqual(
                                        set(live_resources),
                                        set(expected_resources),
                                        "The live MCP resources/list surface must preserve the frozen v4 URIs.",
                                    )
                                    self.assertEqual(
                                        len(live_resources),
                                        frozen["resource_count"],
                                    )
                                    for uri, resource in live_resources.items():
                                        expected = expected_resources[uri]
                                        self.assertEqual(resource.name, expected["name"])
                                        self.assertEqual(
                                            inspect.cleandoc(resource.description or ""),
                                            inspect.cleandoc(expected["description"]),
                                            f"Live resource description drifted for {uri}.",
                                        )

                                    # Both principals load the same file but get independent VMs.
                                    await self._load(client_a, shared_project)
                                    await self._load(client_b, shared_project)

                                    self.assertIn(token_a_value, owners_by_token)
                                    self.assertIn(token_b_value, owners_by_token)
                                    owner_a = owners_by_token[token_a_value]
                                    owner_b = owners_by_token[token_b_value]
                                    self.assertNotEqual(owner_a, owner_b)

                                    canonical_shared = os.path.normcase(str(shared_project.resolve()))
                                    shared_key_a = (owner_a, canonical_shared)
                                    shared_key_b = (owner_b, canonical_shared)

                                    # A failed load must not publish a half-initialized session
                                    # as this client's active project or affect another principal.
                                    failed_key_a = (
                                        owner_a,
                                        os.path.normcase(str(invalid_project.resolve())),
                                    )
                                    failed_load = await client_a.call_tool(
                                        "vm_load",
                                        {"path": str(invalid_project), "engine": "builtin"},
                                    )
                                    self.assertTrue(
                                        failed_load.is_error,
                                        "The invalid project must be rejected by the real MCP tool.",
                                    )
                                    self.assertEqual(
                                        (await self._inspect(client_a, "summary"))["projectPath"],
                                        str(shared_project.resolve()),
                                        "Failed loads must preserve the previous active project.",
                                    )
                                    self.assertEqual(
                                        (await self._inspect(client_b, "summary"))["projectPath"],
                                        str(shared_project.resolve()),
                                        "A failed load by one client must not affect another client's project.",
                                    )
                                    self.assertIn(shared_key_a, LEGACY._RUNTIME_SESSIONS)
                                    self.assertIn(shared_key_b, LEGACY._RUNTIME_SESSIONS)
                                    self.assertIsNot(
                                        LEGACY._RUNTIME_SESSIONS[shared_key_a],
                                        LEGACY._RUNTIME_SESSIONS[shared_key_b],
                                    )
                                    self.assertIsNot(
                                        LEGACY._RUNTIME_SESSIONS[shared_key_a].builtin_vm,
                                        LEGACY._RUNTIME_SESSIONS[shared_key_b].builtin_vm,
                                    )

                                    await self._call(
                                        client_a, "vm_control", {"action": "step", "frames": 3}
                                    )
                                    self.assertEqual((await self._inspect(client_a, "summary"))["frames"], 3)
                                    self.assertEqual((await self._inspect(client_b, "summary"))["frames"], 0)

                                    await self._call(
                                        client_b, "vm_control", {"action": "step", "frames": 5}
                                    )
                                    self.assertEqual((await self._inspect(client_b, "summary"))["frames"], 5)
                                    self.assertEqual((await self._inspect(client_a, "summary"))["frames"], 3)

                                    # Force both authenticated requests to overlap inside BuiltinScratchVM.step.
                                    # The ContextVar binding must resolve the VM that belongs to the current
                                    # request even while another owner's VM call is executing concurrently.
                                    rendezvous = threading.Barrier(2, timeout=5)
                                    observed_sessions: list[tuple[str, str, int]] = []
                                    original_step = LEGACY.BuiltinScratchVM.step

                                    def synchronized_step(vm: Any, frames: int = 1) -> dict[str, Any]:
                                        runtime_session = LEGACY._current_runtime_session()
                                        if runtime_session is None or runtime_session.builtin_vm is not vm:
                                            raise AssertionError("VM component proxy resolved outside its owning request context.")
                                        observed_sessions.append((
                                            runtime_session.owner_scope,
                                            runtime_session.project_path,
                                            id(vm),
                                        ))
                                        rendezvous.wait()
                                        return original_step(vm, frames=frames)

                                    with patch.object(
                                        LEGACY.BuiltinScratchVM,
                                        "step",
                                        new=synchronized_step,
                                    ):
                                        await asyncio.gather(
                                            self._call(
                                                client_a, "vm_control", {"action": "step", "frames": 2}
                                            ),
                                            self._call(
                                                client_b, "vm_control", {"action": "step", "frames": 4}
                                            ),
                                        )

                                    self.assertCountEqual(
                                        [item[0] for item in observed_sessions],
                                        [owner_a, owner_b],
                                    )
                                    self.assertTrue(all(item[1] == canonical_shared for item in observed_sessions))
                                    self.assertEqual(len({item[2] for item in observed_sessions}), 2)
                                    self.assertEqual((await self._inspect(client_a, "summary"))["frames"], 5)
                                    self.assertEqual((await self._inspect(client_b, "summary"))["frames"], 9)

                                    # Switching A to a second project must not affect B's active project.
                                    await self._load(client_a, switched_project)
                                    switched_key_a = (
                                        owner_a,
                                        os.path.normcase(str(switched_project.resolve())),
                                    )
                                    names_a = {
                                        target["name"]
                                        for target in (await self._inspect(client_a, "targets"))["targets"]
                                    }
                                    names_b = {
                                        target["name"]
                                        for target in (await self._inspect(client_b, "targets"))["targets"]
                                    }
                                    self.assertIn("OwnerASecondSprite", names_a)
                                    self.assertNotIn("SharedSprite", names_a)
                                    self.assertIn("SharedSprite", names_b)
                                    self.assertNotIn("OwnerASecondSprite", names_b)

                                    await self._call(
                                        client_b, "vm_control", {"action": "step", "frames": 2}
                                    )
                                    self.assertEqual((await self._inspect(client_b, "summary"))["frames"], 11)
                                    self.assertEqual((await self._inspect(client_a, "summary"))["frames"], 0)

                                # Reconnect A using the same verified principal. Owner-scoped
                                # project state survives the short-lived MCP transport session.
                                async with Client(
                                    streamable_http_client("http://localhost:8000/mcp", http_client=http_a)
                                ) as reconnected_a:
                                    self.assertEqual(
                                        (await self._inspect(reconnected_a, "summary"))["projectPath"],
                                        str(switched_project.resolve()),
                                    )
                                    await self._call(
                                        reconnected_a, "vm_control", {"action": "step", "frames": 1}
                                    )
                                    self.assertEqual(
                                        (await self._inspect(reconnected_a, "summary"))["frames"], 1
                                    )
                                    self.assertEqual((await self._inspect(client_b, "summary"))["frames"], 11)

                                    # Removing B's owner/project session must not affect A.
                                    LEGACY._discard_runtime_session(owner_b, str(shared_project))
                                    self.assertNotIn(shared_key_b, LEGACY._RUNTIME_SESSIONS)
                                    self.assertNotIn(owner_b, LEGACY._ACTIVE_RUNTIME_PROJECTS)
                                    self.assertEqual(
                                        (await self._inspect(reconnected_a, "summary"))["projectPath"],
                                        str(switched_project.resolve()),
                                    )
                                    failed_b = await client_b.call_tool("vm_inspect", {"what": "summary"})
                                    self.assertTrue(failed_b.is_error)

                self.assertIsNotNone(shared_key_a)
                self.assertIsNotNone(shared_key_b)
                self.assertIsNotNone(switched_key_a)
                self.assertIn(shared_key_a, LEGACY._RUNTIME_SESSIONS)
                self.assertIn(switched_key_a, LEGACY._RUNTIME_SESSIONS)
            finally:
                if shared_key_a is not None:
                    LEGACY._discard_runtime_session(*shared_key_a)
                if shared_key_b is not None:
                    LEGACY._discard_runtime_session(*shared_key_b)
                if switched_key_a is not None:
                    LEGACY._discard_runtime_session(*switched_key_a)
                if failed_key_a is not None:
                    LEGACY._discard_runtime_session(*failed_key_a)
