from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_transaction_ownership_under_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class TransactionOwnershipTests(unittest.TestCase):
    def make_project(self, directory: str) -> str:
        path = str(Path(directory) / "ownership.sb3")
        LEGACY._impl_project_create(path, with_starter_sprite=False)
        return path

    def test_transaction_records_its_client_owner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = self.make_project(td)
            begun = LEGACY._impl_project_edit("begin", path=path, owner_scope="client-a")
            session = LEGACY._EDIT_SESSIONS[begun["transaction_id"]]
            self.assertEqual(session["owner_scope"], "client-a")
            LEGACY._impl_project_edit("rollback", transaction_id=begun["transaction_id"], owner_scope="client-a")

    def test_other_client_cannot_read_or_change_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = self.make_project(td)
            begun = LEGACY._impl_project_edit("begin", path=path, owner_scope="client-a")
            txid = begun["transaction_id"]

            with self.assertRaisesRegex(ValueError, "Unknown or expired transaction_id"):
                LEGACY._impl_project_edit("preview", transaction_id=txid, owner_scope="client-b")
            with self.assertRaisesRegex(ValueError, "Unknown or expired transaction_id"):
                LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-b")

            preview = LEGACY._impl_project_edit("preview", transaction_id=txid, owner_scope="client-a")
            self.assertEqual(preview["status"], "preview")
            LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-a")

    def test_plan_keeps_owner_across_internal_steps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = self.make_project(td)
            planned = LEGACY._impl_project_edit(
                "plan",
                path=path,
                actions=[{"op": "target_manage", "params": {"action": "create", "name": "OwnedSprite"}}],
                owner_scope="client-a",
            )
            self.assertEqual(planned["status"], "ready_to_commit")
            txid = planned["transaction_id"]
            self.assertEqual(LEGACY._EDIT_SESSIONS[txid]["owner_scope"], "client-a")
            with self.assertRaisesRegex(ValueError, "Unknown or expired transaction_id"):
                LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-b")
            LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-a")

    def test_stdio_scope_is_process_local(self) -> None:
        first = LEGACY._request_owner_scope(SimpleNamespace(headers=None), transport="stdio")
        second = LEGACY._request_owner_scope(SimpleNamespace(headers=None), transport="stdio")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("stdio:"))


    def test_runtime_sessions_are_isolated_by_owner_and_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project_a = Path(td) / "a.sb3"
            project_b = Path(td) / "b.sb3"
            project_a.write_bytes(b"a")
            project_b.write_bytes(b"b")

            first = LEGACY._get_runtime_session("owner-a", str(project_a))
            same = LEGACY._get_runtime_session("owner-a", str(project_a))
            other_owner = LEGACY._get_runtime_session("owner-b", str(project_a))
            other_project = LEGACY._get_runtime_session("owner-a", str(project_b))
            try:
                self.assertIs(first, same)
                self.assertIsNot(first, other_owner)
                self.assertIsNot(first, other_project)
                self.assertIsNot(other_owner, other_project)
                self.assertIsNot(first.builtin_vm, other_owner.builtin_vm)
                self.assertIsNot(first.builtin_vm, other_project.builtin_vm)
                self.assertIsNot(first.node_sidecar, other_owner.node_sidecar)
                self.assertIsNot(first.node_sidecar, other_project.node_sidecar)
            finally:
                LEGACY._discard_runtime_session("owner-a", str(project_a))
                LEGACY._discard_runtime_session("owner-b", str(project_a))
                LEGACY._discard_runtime_session("owner-a", str(project_b))


    def test_retired_runtime_session_cannot_be_bound(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "retired.sb3"
            project.write_bytes(b"project")
            session = LEGACY._get_runtime_session("owner-retired", str(project))
            LEGACY._discard_runtime_session("owner-retired", str(project))

            with self.assertRaisesRegex(RuntimeError, "retired or replaced"):
                with LEGACY._bind_runtime_session(session):
                    self.fail("A retired runtime session must never be rebound.")

    def test_active_runtime_session_cannot_be_retired_mid_request(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "active.sb3"
            project.write_bytes(b"project")
            session = LEGACY._get_runtime_session("owner-active", str(project))
            key = ("owner-active", str(project.resolve()))
            try:
                with LEGACY._bind_runtime_session(session):
                    import threading

                    discard_finished = threading.Event()

                    def try_discard_active_session() -> None:
                        LEGACY._discard_runtime_session("owner-active", str(project))
                        discard_finished.set()

                    discard_thread = threading.Thread(
                        target=try_discard_active_session,
                        daemon=True,
                    )
                    discard_thread.start()
                    discard_thread.join(timeout=2)
                    self.assertTrue(
                        discard_finished.is_set(),
                        "A concurrent retirement attempt should return without blocking.",
                    )
                    self.assertIs(
                        LEGACY._RUNTIME_SESSIONS.get(key),
                        session,
                        "An active request must retain ownership until it releases the session lock.",
                    )
                LEGACY._discard_runtime_session("owner-active", str(project))
                self.assertNotIn(key, LEGACY._RUNTIME_SESSIONS)
            finally:
                LEGACY._discard_runtime_session("owner-active", str(project))

    def test_live_vm_component_proxies_are_context_local(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "project.sb3"
            project.write_bytes(b"project")
            first = LEGACY._get_runtime_session("owner-a", str(project))
            second = LEGACY._get_runtime_session("owner-b", str(project))
            first.builtin_vm.test_owner_marker = "owner-a"
            second.builtin_vm.test_owner_marker = "owner-b"
            first.node_sidecar.test_owner_marker = "sidecar-a"
            second.node_sidecar.test_owner_marker = "sidecar-b"
            try:
                with LEGACY._bind_runtime_session(first):
                    self.assertEqual(LEGACY.BUILTIN_VM.test_owner_marker, "owner-a")
                    self.assertEqual(LEGACY.NODE_SIDECAR.test_owner_marker, "sidecar-a")
                    LEGACY._set_active_vm_engine("turbowarp")
                    self.assertEqual(LEGACY.ACTIVE_VM_ENGINE, "turbowarp")

                with LEGACY._bind_runtime_session(second):
                    self.assertEqual(LEGACY.BUILTIN_VM.test_owner_marker, "owner-b")
                    self.assertEqual(LEGACY.NODE_SIDECAR.test_owner_marker, "sidecar-b")
                    self.assertEqual(LEGACY.ACTIVE_VM_ENGINE, "builtin")
            finally:
                LEGACY._discard_runtime_session("owner-a", str(project))
                LEGACY._discard_runtime_session("owner-b", str(project))

    def test_runtime_engine_selection_is_session_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project_a = Path(td) / "a.sb3"
            project_b = Path(td) / "b.sb3"
            project_a.write_bytes(b"a")
            project_b.write_bytes(b"b")
            first = LEGACY._get_runtime_session("owner-a", str(project_a))
            second = LEGACY._get_runtime_session("owner-b", str(project_b))
            try:
                first.active_vm_engine = "turbowarp"
                self.assertEqual(first.active_vm_engine, "turbowarp")
                self.assertEqual(second.active_vm_engine, "builtin")
            finally:
                LEGACY._discard_runtime_session("owner-a", str(project_a))
                LEGACY._discard_runtime_session("owner-b", str(project_b))



    def test_runtime_activation_occurs_only_after_successful_load(self) -> None:
        from contextlib import contextmanager

        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "activation.sb3"
            project.write_bytes(b"project")
            context = SimpleNamespace(owner="owner-activation")
            with patch.object(
                LEGACY, "_request_owner_scope", side_effect=lambda ctx, transport=None: ctx.owner
            ):
                with self.assertRaisesRegex(RuntimeError, "simulated VM load failure"):
                    with LEGACY._runtime_session_context(
                        context,
                        project_path=str(project),
                        activate=True,
                        transport="streamable-http",
                    ) as session:
                        self.assertIsNone(
                            LEGACY._ACTIVE_RUNTIME_PROJECTS.get("owner-activation"),
                            "A failed load must not become the client's active VM project.",
                        )
                        raise RuntimeError("simulated VM load failure")

                self.assertIsNone(LEGACY._ACTIVE_RUNTIME_PROJECTS.get("owner-activation"))
                with LEGACY._runtime_session_context(
                    context,
                    project_path=str(project),
                    activate=True,
                    transport="streamable-http",
                ) as session:
                    self.assertEqual(session.project_path, str(project.resolve()))
                    self.assertIsNone(LEGACY._ACTIVE_RUNTIME_PROJECTS.get("owner-activation"))

                self.assertEqual(
                    LEGACY._get_active_runtime_session("owner-activation"),
                    session,
                )
            LEGACY._discard_runtime_session("owner-activation", str(project))

    def test_pathless_runtime_context_resolves_each_owners_active_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project_a = Path(td) / "a.sb3"
            project_b = Path(td) / "b.sb3"
            project_a.write_bytes(b"a")
            project_b.write_bytes(b"b")
            context_a = SimpleNamespace(owner="owner-a")
            context_b = SimpleNamespace(owner="owner-b")
            owner_for_context = lambda ctx, transport=None: ctx.owner
            with patch.object(LEGACY, "_request_owner_scope", side_effect=owner_for_context):
                with LEGACY._runtime_session_context(
                    context_a, project_path=str(project_a), activate=True,
                    transport="streamable-http",
                ) as session_a:
                    session_a.builtin_vm.test_project_marker = "a"
                with LEGACY._runtime_session_context(
                    context_b, project_path=str(project_b), activate=True,
                    transport="streamable-http",
                ) as session_b:
                    session_b.builtin_vm.test_project_marker = "b"

                with LEGACY._runtime_session_context(
                    context_a, transport="streamable-http"
                ) as active_a:
                    self.assertIs(active_a, session_a)
                    self.assertEqual(LEGACY.BUILTIN_VM.test_project_marker, "a")
                with LEGACY._runtime_session_context(
                    context_b, transport="streamable-http"
                ) as active_b:
                    self.assertIs(active_b, session_b)
                    self.assertEqual(LEGACY.BUILTIN_VM.test_project_marker, "b")
            LEGACY._discard_runtime_session("owner-a", str(project_a))
            LEGACY._discard_runtime_session("owner-b", str(project_b))


    def test_http_scope_uses_verified_oauth_identity_not_headers(self) -> None:
        token = SimpleNamespace(
            client_id="scratch-editor",
            subject="user-17",
            resource="https://scratch-mcp.example",
            claims={"iss": "https://identity.example", "sub": "user-17"},
        )
        context = SimpleNamespace(headers={"x-client-id": "spoofed"})
        with patch.object(LEGACY, "_get_authenticated_mcp_access_token", return_value=token):
            first = LEGACY._request_owner_scope(context, transport="streamable-http")
            second = LEGACY._request_owner_scope(context, transport="streamable-http")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("oauth:"))
        self.assertNotIn("user-17", first)
        self.assertNotIn("spoofed", first)

    def test_http_without_verified_oauth_identity_fails_closed(self) -> None:
        context = SimpleNamespace(headers={"x-client-id": "spoofed"})
        with patch.object(LEGACY, "_get_authenticated_mcp_access_token", return_value=None):
            with self.assertRaises(PermissionError):
                LEGACY._request_owner_scope(context, transport="streamable-http")


if __name__ == "__main__":
    unittest.main()
