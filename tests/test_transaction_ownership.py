from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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

            with self.assertRaises(PermissionError):
                LEGACY._impl_project_edit("preview", transaction_id=txid, owner_scope="client-b")
            with self.assertRaises(PermissionError):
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
            with self.assertRaises(PermissionError):
                LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-b")
            LEGACY._impl_project_edit("rollback", transaction_id=txid, owner_scope="client-a")

    def test_stdio_scope_is_process_local(self) -> None:
        self.assertEqual(LEGACY._resolve_mcp_client_scope(None, "stdio"), "stdio")

    def test_http_scope_uses_stable_session_header(self) -> None:
        first = SimpleNamespace(headers={"Mcp-Session-Id": "session-one"})
        second = SimpleNamespace(headers={"mcp-session-id": "session-one"})
        other = SimpleNamespace(headers={"mcp-session-id": "session-two"})
        scope_a = LEGACY._resolve_mcp_client_scope(first, "streamable-http")
        scope_b = LEGACY._resolve_mcp_client_scope(second, "streamable-http")
        scope_other = LEGACY._resolve_mcp_client_scope(other, "streamable-http")
        self.assertEqual(scope_a, scope_b)
        self.assertNotEqual(scope_a, scope_other)
        self.assertNotIn("session-one", scope_a)

    def test_http_without_stable_session_identity_fails_closed(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "stable MCP session identity"):
            LEGACY._resolve_mcp_client_scope(SimpleNamespace(headers={}), "streamable-http")


if __name__ == "__main__":
    unittest.main()
