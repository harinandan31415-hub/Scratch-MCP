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
