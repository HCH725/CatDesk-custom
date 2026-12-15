import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import narrow_bridge

SYNTHETIC = "local-" + "b" * 64


class NativeContractPeer:
    """Network peer for the registry test only; the native wire is tested in the composite lane."""
    async def rpc(self, method, params):
        if method == "session.create":
            return {"session_id": SYNTHETIC, "stored_session_id": SYNTHETIC}
        if method == "session.transcript" and params["session_id"] == SYNTHETIC:
            return {"session_id": SYNTHETIC, "rows":[
                {"role":"assistant","row_kind":"message","text":"Synthetic registry response"}
            ],"next_cursor":None,"reset":False}
        raise AssertionError("unexpected Gateway operation")


class PrivateLedger(unittest.TestCase):
    def example(self, scope):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return Path(t.name).resolve() / "registry.json", scope

    def test_exact_owned_session_remains_continuable_after_bridge_restart(self):
        path, scope = self.example("approved fixture scope A")
        async def check():
            client = NativeContractPeer()
            a = narrow_bridge.SessionBridge(client, "/synthetic-project", ledger=(path, scope))
            created = await a.dispatch({"op":"create","request_id":"q1","title":"Durable fixture name"})
            self.assertEqual(created["session_id"], SYNTHETIC)
            b = narrow_bridge.SessionBridge(client, "/synthetic-project", ledger=(path, scope))
            read = await b.dispatch({"op":"history","session_id":SYNTHETIC})
            self.assertEqual(read["title"], "Durable fixture name")
            self.assertEqual(read["messages"][0]["content"], "Synthetic registry response")
        asyncio.run(check())

    def test_wrong_scope_cannot_take_over_an_existing_registry(self):
        path, scope = self.example("approved fixture scope A")
        async def check():
            client = NativeContractPeer()
            a = narrow_bridge.SessionBridge(client, "/synthetic-project", ledger=(path,scope))
            await a.dispatch({"op":"create","request_id":"q1","title":"Registry A"})
            with self.assertRaises(PermissionError):
                narrow_bridge.SessionBridge(client, "/another-project", ledger=(path,"other profile"))
        asyncio.run(check())
