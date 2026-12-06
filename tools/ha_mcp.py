"""Minimal client for the ha-mcp server over streamable HTTP, for when its tools aren't loaded into Claude Code.

The server URL contains a secret path, so it is never stored here: it is read from the HA_MCP_URL environment
variable, which the caller sets for one process only.

Usage: python tools/ha_mcp.py <tool_name> '<json arguments>'
"""
import json
import os
import sys
import urllib.request


def _post(url, payload, session=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if session:
        req.add_header("Mcp-Session-Id", session)
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read().decode("utf-8", "replace")
        sid = r.headers.get("Mcp-Session-Id")
    if body.lstrip().startswith(("event:", "data:")):
        body = "".join(line[5:].strip() for line in body.splitlines() if line.startswith("data:"))
    return (json.loads(body) if body.strip() else None), sid


def call(tool, arguments):
    url = os.environ.get("HA_MCP_URL")
    if not url:
        raise SystemExit("HA_MCP_URL is not set")
    init, sid = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ap700-dev", "version": "0.1"}}})
    _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    res, _ = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": tool, "arguments": arguments}}, sid)
    return res


def schema(tool):
    url = os.environ.get("HA_MCP_URL")
    if not url:
        raise SystemExit("HA_MCP_URL is not set")
    _, sid = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ap700-dev", "version": "0.1"}}})
    _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    res, _ = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, sid)
    for t in res["result"]["tools"]:
        if t["name"] == tool:
            for k, v in t["inputSchema"].get("properties", {}).items():
                print(f"{k}: {v.get('description', '')[:160]}")
            print("required:", t["inputSchema"].get("required"))
            return
    print("no such tool")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "--schema":
        schema(sys.argv[2])
        sys.exit()
    raw_args = sys.argv[2] if len(sys.argv) > 2 else "{}"
    if raw_args == "-":  # read the JSON arguments from stdin (avoids shell quoting problems)
        raw_args = sys.stdin.read()
    elif raw_args.startswith("@"):  # or from a file: @path/to/args.json
        with open(raw_args[1:], encoding="utf-8-sig") as fh:
            raw_args = fh.read()
    out = call(sys.argv[1], json.loads(raw_args))
    result = (out or {}).get("result", out)
    for item in (result or {}).get("content", []):
        if item.get("type") == "text":
            print(item["text"])
    if result and "content" not in result:
        print(json.dumps(result, indent=1))
