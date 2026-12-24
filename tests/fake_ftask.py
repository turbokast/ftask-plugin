#!/usr/bin/env python3
"""A stand-in for the `ftask` command: just what hooks/wake.py uses, on a JSON file (FAKE_BOARD)."""
import json
import os
import queue
import sys
import threading
import time

FILE = os.environ.get("FAKE_BOARD", "")


def board():
    for _ in range(100):
        try:
            with open(FILE) as f:
                return json.load(f)
        except PermissionError:                 # Windows, while a test replaces it
            time.sleep(0.02)


def look(ref, since):
    b = board()
    t = next((t for t in b["tasks"] if ref in (t["id"], t["key"])), None)
    if not t:
        return None
    evs = [e for e in b["events"] if e["task"] == t["id"]]
    if b.get("close_only"):                     # the human's setting: wake agents only when a task is closed, or by a message
        evs = [e for e in evs if e["kind"] in ("done", "cancelled", "message")]
    if since is None:
        evs = []
    return {"timeout": not evs, "cursor": len(b["events"]), "events": [e for e in evs if e["seq"] > (since or 0)], "task": t}


def mcp():
    held = {}
    came = queue.Queue()

    def reader():
        data = b"-"
        while data:
            data = os.read(0, 65536)
            came.put(data)

    threading.Thread(target=reader, daemon=True).start()
    buf = b""
    while True:
        try:
            data = came.get(timeout=0.05)
            if not data:
                return
            buf += data
        except queue.Empty:
            pass
        *lines, buf = buf.split(b"\n")
        for m in map(json.loads, lines):
            if m["method"] == "tools/call":
                held[m["id"]] = m["params"]["arguments"]
        for rid, a in list(held.items()):
            got = look(a["task"], a["since"])
            if got["events"]:
                del held[rid]
                text = json.dumps({"timed_out": False, "cursor": got["cursor"], "events": []})
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": False}}), flush=True)


def main():
    args = sys.argv[1:]
    if os.path.exists(FILE + ".down"):
        sys.exit(1)
    if args[0] == "mcp":
        sys.exit(1) if board().get("no_mcp") else mcp()
    elif args[0] == "unhandled":
        print(json.dumps([{"id": i} for i in board().get("unhandled", [])], indent=2))
    elif args[0] == "wait":
        got = look(args[1], int(args[args.index("--since") + 1]) if "--since" in args else None)
        if got is None:
            sys.exit(3)
        print(json.dumps(got, indent=2))
        sys.exit(124 if got["timeout"] else 0)


if __name__ == "__main__":
    main()
