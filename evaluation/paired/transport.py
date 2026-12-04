"""Observe the actual HTTPX async transport used by each framework in its isolated process."""
import asyncio
import json
import socket
import sys
import time
from unittest.mock import patch

import httpx2 as httpx

from protocol import MODEL, ORIGIN


def restrict_network(live):
    """Process-lifetime backstop, independent of which HTTP package a framework uses."""
    permit = {"in_transport": False}

    def audit(event, args):
        if event == "socket.getaddrinfo":
            if not (live and permit["in_transport"] and args[0] in ("api.deepseek.com", b"api.deepseek.com")):
                raise PermissionError("network disabled outside the metered provider request")
        if event == "socket.connect" and args[0].family in (socket.AF_INET, socket.AF_INET6):
            if not (live and permit["in_transport"] and args[1][1] == 443):
                raise PermissionError("network disabled outside the metered provider request")

    sys.addaudithook(audit)
    return permit


def fixture_response(body):
    proposal = '{"changes":[],"unresolved":[]}'
    message = {"role": "assistant", "content": proposal}
    finish = "stop"
    if body.get("tools"):
        function = {"name": body["tools"][0]["function"]["name"], "arguments": proposal}
        message.update(content=None, tool_calls=[{"id": "offline", "type": "function", "function": function}])
        finish = "tool_calls"
    return httpx.Response(200, json={
        "id": "fixture", "created": 0, "object": "chat.completion", "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
    })


class Meter:
    def __init__(self, live, save, permit):
        self.live = live
        self.save = save
        self.permit = permit
        self.turn = None
        self.expected = None

    def observe(self):
        original = httpx.AsyncHTTPTransport.handle_async_request

        async def measured(transport, request):
            turn = self.turn
            body = json.loads(request.content)
            valid = (turn is not None and turn["eligible"] and not turn["attempts"]
                     and request.method == "POST" and str(request.url) == ORIGIN + "/chat/completions"
                     and body.get("model") == MODEL and body.get("temperature") == 0
                     and body.get("max_tokens") == 2048 and "max_completion_tokens" not in body
                     and not body.get("stream") and body["messages"] == self.expected)
            if not valid:
                if turn is not None:
                    turn["errors"].append("wire_policy")
                    self.save()
                raise RuntimeError("wire policy")
            turn["attempts"] = 1
            turn["calls"] = int(self.live)
            started = time.monotonic()
            self.save()
            try:
                self.permit["in_transport"] = self.live
                response = await original(transport, request) if self.live else fixture_response(body)
                turn["upstream_status"] = response.status_code if self.live else None
                if response.is_success:
                    usage = json.loads(await response.aread()).get("usage") or {}
                    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        value = usage.get(name)
                        if self.live and type(value) is int and value >= 0:
                            turn[name] = value
                else:
                    turn["errors"].append("upstream_http")
                return response
            except (Exception, asyncio.CancelledError):
                turn["errors"].append("upstream_transport")
                raise
            finally:
                self.permit["in_transport"] = False
                turn["transport_ms"] = round(1000 * (time.monotonic() - started))
                self.save()

        return patch.object(httpx.AsyncHTTPTransport, "handle_async_request", measured)
