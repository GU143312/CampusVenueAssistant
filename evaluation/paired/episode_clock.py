"""Supply the hybrid service's existing clock dependency in both process boundaries."""
from datetime import datetime
from functools import partialmethod
from pathlib import Path
import os
import runpy
import sys

from protocol import NOW, ROOT


def freeze_action_clock():
    from hybrid_service import HybridService
    instant = datetime.fromisoformat(NOW).timestamp()
    HybridService.__init__ = partialmethod(HybridService.__init__, clock=lambda: instant)


def configure_stdio_clock():
    from app import mcp_client
    server_connection = mcp_client.server_connection

    def with_clock(**kwargs):
        server = server_connection(**kwargs)
        if server.params.args != ["-m", "mcp_server.server"]:
            raise ValueError("unexpected MCP entry point")
        server.params.args.insert(0, str(Path(__file__).resolve()))
        return server

    mcp_client.server_connection = with_clock


if __name__ == "__main__":
    sys.path.insert(0, os.getcwd())
    sys.path.append(str(ROOT/"database"))
    from transport import restrict_network
    restrict_network(False)
    freeze_action_clock()
    runpy.run_module(sys.argv[2], run_name="__main__", alter_sys=True)
