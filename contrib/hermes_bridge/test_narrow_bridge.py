"""Contract tests: a rejected request cannot make any Gateway call."""
import asyncio
import json
from pathlib import Path
import unittest

import narrow_bridge


class DoNotReachGateway:
    async def rpc(self, *args, **kwargs):
        raise AssertionError("a rejected request reached the Gateway")


class BridgeBoundary(unittest.TestCase):
    def test_allows_ordinary_synthetic_title(self):
        parsed = narrow_bridge.parse_request(b'{"op":"create","request_id":"demo-one","title":"Scoped test"}\n')
        self.assertEqual(parsed["request_id"], "demo-one")
        self.assertEqual(parsed["title"], "Scoped test")

    def test_ignores_no_extra_scope_or_command_fields(self):
        payloads = [
            {"op": "create", "request_id": "staged", "title": "Fixture", "cwd": "/outside"},
            {"op": "create", "request_id": "staged", "title": "Fixture", "toolsets": ["terminal"]},
            {"op": "create", "request_id": "staged", "title": "Fixture", "url": "https://invalid.test"},
            {"op": "exec", "command": "printf only-synthetic"},
        ]
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(narrow_bridge.RequestDenied):
                narrow_bridge.parse_request((json.dumps(payload) + "\n").encode())

    def test_duplicate_fields_and_large_input_are_denied(self):
        lines = [
            b'{"op":"exec","op":"history","session_id":"local-' + b"a"*64 + b'"}\n',
            b'{"op":"submit","session_id":"local-' + b"a"*64 + b'","input_id":"i","text":"' + b"z"*8193 + b'"}\n',
            b'{"op":"history","session_id":false}\n',
        ]
        for line in lines:
            with self.subTest(size=len(line)), self.assertRaises(narrow_bridge.RequestDenied):
                narrow_bridge.parse_request(line)

    def test_refuses_resume_to_session_not_created_through_bridge(self):
        live = narrow_bridge.SessionBridge(DoNotReachGateway(), Path("/synthetic/registered/project"))
        request = {"op":"history", "session_id":"local-"+"a"*64}
        with self.assertRaises(narrow_bridge.RequestDenied):
            asyncio.run(live.dispatch(request))

    def test_fixed_loopback_websocket_address_rejects_peer_rebinding(self):
        private = Path("/synthetic/registered/profile")
        for url in ("ws://127.0.0.2:31415/api/ws", "ws://127.0.0.1:31416/api/ws", "ws://127.0.0.1:31415/other"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                narrow_bridge.NativeGateway(url, private, 31415)

if __name__ == "__main__":
    unittest.main()
