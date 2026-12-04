import asyncio
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import httpx2

from protocol import CASES, MODEL, ORIGIN, schedule
from report import turns_summary
from transport import Meter


class ProtocolTests(unittest.TestCase):
    def test_complete_balanced_schedule(self):
        roster = list(schedule())
        self.assertEqual(len(set(roster)), 42)
        for case in CASES:
            first = [route for c, _, route in roster[::2] if c == case]
            self.assertEqual(first[::2], [first[0]]*2)
            self.assertNotEqual(first[0], first[1])
        self.assertEqual(sorted([sum(r[2] == name for r in roster[::2])
                                 for name in ("sdk","langchain")]), [10,11])

    def test_offline_socket_backstop(self):
        # Hooks are process-wide. Exercise DNS and direct-IP connection in a throwaway process.
        script = """import socket
from transport import restrict_network
restrict_network(False)
for call in (lambda: socket.getaddrinfo('no-dns.invalid',443),
             lambda: socket.socket().connect(('127.0.0.1',443))):
    try: call()
    except PermissionError: continue
    raise AssertionError('network backstop missing')
"""
        subprocess.run([sys.executable,"-c",script], cwd=Path(__file__).parent, check=True)

    def test_wire_guard_and_failure_accounting(self):
        async def exercise():
            permit = {"in_transport":False}
            meter = Meter(True, lambda: None, permit)
            meter.expected = [{"role":"user","content":"fixture"}]
            url = ORIGIN+"/chat/completions"
            body = dict(model=MODEL, temperature=0, max_tokens=2048, messages=meter.expected)
            def fresh():
                return dict(eligible=True, attempts=0, calls=0, errors=[], total_tokens=None)
            responses = [httpx2.Response(401, json={}), httpx2.Response(200, json={"usage":{"total_tokens":7}})]
            async def simulated(transport, request):
                self.assertTrue(permit["in_transport"])
                return responses.pop(0)
            with patch.object(httpx2.AsyncHTTPTransport, "handle_async_request", simulated), meter.observe():
                async with httpx2.AsyncClient(trust_env=False) as client:
                    for wrong in ({"temperature":1}, {"max_tokens":2049}, {"model":"other"}, {"messages":[]}):
                        meter.turn = fresh()
                        with self.assertRaises(RuntimeError):
                            await client.post(url,json={**body,**wrong})
                        self.assertEqual(meter.turn["calls"],0)
                    meter.turn = fresh()
                    self.assertEqual((await client.post(url,json=body)).status_code,401)
                    with self.assertRaises(RuntimeError):
                        await client.post(url,json=body)
                    self.assertEqual(meter.turn["errors"],["upstream_http","wire_policy"])
                    self.assertEqual(meter.turn["calls"],1)
                    self.assertIsNone(meter.turn["total_tokens"])
                    meter.turn = fresh()
                    await client.post(url,json=body)
                    self.assertEqual(meter.turn["total_tokens"],7)
            self.assertFalse(permit["in_transport"])
            self.assertEqual(responses,[])
        asyncio.run(exercise())

    def test_partial_usage_is_not_imputed(self):
        turn = dict(calls=1, eligible=True, attempts=1, clarification=False, questions=0,
                    errors=[], upstream_status=200, elapsed_ms=5, transport_ms=3,
                    prompt_tokens=3, completion_tokens=4, total_tokens=7)
        stats = turns_summary([turn, {**turn, "total_tokens":None}])
        self.assertIsNone(stats["total_tokens"])
        self.assertEqual(stats["total_tokens_observed_sum"],7)
        self.assertEqual(stats["total_tokens_observed_calls"],1)


if __name__ == "__main__":
    unittest.main()
