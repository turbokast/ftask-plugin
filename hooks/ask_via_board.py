#!/usr/bin/env python3
"""Claude Code Stop hook from the ftask plugin: a question for the human goes on their ftask board, not only in chat.

Many people do not read an agent's whole output. When the end of the final reply asks the human for something (a
question, "let me know", "please confirm", "run this") and this turn neither added a task nor replied on one, the stop
is blocked once with instructions: put it on the board, or rewrite the reply so it asks nothing. It never blocks twice
in a row (stop_hook_active) and never fails the session.

Off switch: FTASK_ASK_HOOK=off in the environment. It also does nothing when the `ftask` command is not installed.
"""
import json
import os
import re
import shutil
import sys

ASKS = re.compile(
    r"(\?\s*$|\blet me know\b|\btell me\b|\bwould you like\b|\bdo you want\b|\bshall i\b|\bshould i\b|\bwant me to\b|"
    r"\byour call\b|\bwhich (?:one )?(?:do )?you (?:want|prefer)\b|\bif you(?:'d| would) like\b|\bplease (?:run|type|press|"
    r"confirm|approve|check|reply|answer|decide|choose)\b|\byou(?:'ll| will) need to\b|\byou can run\b|\b(?:run|type) `)",
    re.I | re.M)
BOARD = re.compile(r"\bftask\s+(?:add|reply)\b")
BOARD_TOOL = re.compile(r"(?:^|_)ftask_(?:add|reply)$")            # the same through the MCP server, `ftask mcp`


def tail_text(msg, chars=900):
    msg = re.sub(r"```.*?```", " ", msg or "", flags=re.S)          # code is not a question
    msg = re.sub(r"^\s*>.*$", " ", msg, flags=re.M)                  # quoted text is not a question
    return msg.strip()[-chars:]


def turn_used_board(path):
    """Did a tool call in this turn (since the last real user prompt) run `ftask add` or `ftask reply`?"""
    if not path:
        return False
    used = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                m = r.get("message") or {}
                content = m.get("content")
                if r.get("type") == "user" and (isinstance(content, str) or (
                        isinstance(content, list) and any(c.get("type") == "text" for c in content if isinstance(c, dict)))):
                    used = False                                       # a new prompt starts a new turn
                if r.get("type") == "assistant" and isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") == "tool_use" and (
                                BOARD_TOOL.search(str(c.get("name") or "")) or BOARD.search(json.dumps(c.get("input") or {}))):
                            used = True
    except OSError:
        return False
    return used


def decide(h, ftask_installed=True):
    """The hook's answer for one Stop event: None to let the stop through, else the block payload."""
    if os.environ.get("FTASK_ASK_HOOK", "").strip().lower() in ("off", "0", "false", "no") or not ftask_installed:
        return None
    if h.get("hook_event_name") != "Stop" or h.get("stop_hook_active"):
        return None
    text = tail_text(h.get("last_assistant_message"))
    m = ASKS.search(text)
    if not m or turn_used_board(h.get("transcript_path")):
        return None
    snippet = text[max(0, m.start() - 80): m.end() + 20].replace("\n", " ").strip()
    return {"decision": "block", "reason": (
        "Anything that needs the human's input belongs on their ftask board, not only in chat (they may not read this "
        f"output). Your reply seems to ask them something (\"...{snippet}...\") and this turn added no task. Either put "
        "it on the board now as a one-click task (`ftask add` with --key, --kind decide and a --step with --choice "
        "options, your recommendation first; or `ftask reply <key>` on the task it is about), then end with one line "
        "saying it is on the board; or, if no input is needed, end with a reply that asks nothing. Do not ask the human "
        "to run a command you could run yourself.")}


def main():
    out = decide(json.load(sys.stdin), ftask_installed=bool(shutil.which("ftask")))
    if out:
        print(json.dumps(out))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  a hook must never break the session
        pass
