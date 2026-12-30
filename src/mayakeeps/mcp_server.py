"""Stdio MCP server entrypoint for MayaKeeps (`python -m mayakeeps.mcp_server` or `mayakeeps-mcp`)."""
from __future__ import annotations

import json
import os
import sys

from . import mcp_bridge


def main() -> None:
    for line in sys.stdin:
        if len(line.encode("utf-8", errors="ignore")) > mcp_bridge.MAX_MCP_REQUEST_BYTES:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request exceeded 512 KB limit"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        reply = mcp_bridge.handle_jsonrpc(msg, token=os.getenv("MAYAKEEPS_CLIENT_TOKEN", ""))
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
