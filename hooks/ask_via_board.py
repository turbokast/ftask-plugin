#!/usr/bin/env python3
"""Claude Code hooks from the ftask plugin: a question for the human goes on their ftask board, not only in chat.

Many people do not read an agent's whole output. When the end of the final reply asks the human for something (a
question, "let me know", "please confirm", "run this") and this turn neither added a task nor replied on one, the stop
is blocked once with instructions: put it on the board, or rewrite the reply so it asks nothing. It never blocks twice
in a row (stop_hook_active) and never fails the session.

How it knows, without ever opening the conversation file: one small file per session, holding a 0 or a 1.
  UserPromptSubmit                         writes 0: a new turn, nothing on the board yet
  PostToolUse (ftask add, ftask reply)     writes 1
  Stop                                     reads it, and the final reply that Claude Code hands to Stop hooks
  SessionEnd                               deletes it
With no such file (the plugin was installed in the middle of a turn, or the folder cannot be written) the stop goes through.
Nothing else is stored, and this script sends nothing anywhere.

Off switch: FTASK_ASK_HOOK=off in the environment. It also does nothing without a board: no `ftask`
command, and no hosted board in the plugin's options (hosted.py).
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time

import hosted

ASKS = re.compile(
    r"(\?[\s*_)]*(?:\([^()\n]{1,40}\)[\s*_]*)?$|\?\s+(?:please\s+)?(?:reply|answer|choose|pick)\b|"
    r"\blet me know\b|\btell me\b|\bwould you like\b|\bdo you want\b|\bshall i\b|\bshould i\b|\bwant me to\b|"
    r"\byour call\b|\bwhich (?:one )?(?:do )?you (?:want|prefer)\b|\bif you(?:'d| would) like(?:,? i\b| me\b)|\bplease (?:run|type|press|"
    r"confirm|approve|check|reply|answer|decide|choose)\b|\byou(?:'ll| will) need to\b|(?:^|[.:;]\s+|\bthen )(?:run|type) `)",
    re.I | re.M)
BOARD = re.compile(r"\bftask(?:(?i:\.exe)[\"']?)?(?:\s+--db(?:\s+|=)\S+)?(?:\s|[\\`]\r?\n)+(?:add|reply)\b")
BOARD_TOOL = re.compile(r"(?:^|_)ftask_(?:add|reply)$")            # the same through the MCP server, `ftask mcp`


def tail_text(msg, chars=900):
    msg = re.sub(r"```.*?```", " ", msg or "", flags=re.S)          # code is not a question
    msg = re.sub(r"^\s*>.*$", " ", msg, flags=re.M)                  # quoted text is not a question
    msg = re.sub(r'"[^"\n]{1,200}"|\u201c[^\u201d\n]{1,200}\u201d', " ", msg)   # nor are quoted words
    return msg.strip()[-chars:]


def turn_file(h):
    """Where this session's 0 or 1 is kept, in the plugin's own data folder; None if there is no such folder."""
    base, sid = os.environ.get("CLAUDE_PLUGIN_DATA"), h.get("session_id")
    if not base or not sid:
        return None
    return os.path.join(base, "turns", hashlib.sha256(str(sid).encode()).hexdigest()[:32])


def write_turn(h, value):
    path = turn_file(h)
    if path:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(value)


def new_turn(h, keep_days=7):
    write_turn(h, "0")
    path = turn_file(h)
    if path:                                                          # sessions that never said goodbye
        for e in os.scandir(os.path.dirname(path)):
            if e.stat().st_mtime < time.time() - keep_days * 86400:
                os.unlink(e.path)


def end_session(h):
    path = turn_file(h)
    if path and os.path.exists(path):
        os.unlink(path)


def used_board(h):
    """Is this finished tool call `ftask add` or `ftask reply`, as a command or through the MCP server?"""
    said = h.get("tool_input") or {}
    if BOARD_TOOL.search(str(h.get("tool_name") or "")):
        return str(said.get("project") or "").strip().lower() != "agents"      # the agent's own follow-ups: not a question to the human
    return bool(BOARD.search(str(said.get("command") or "")))


def nothing_on_board(h):
    """True only when this turn is known to have put nothing on the board."""
    path = turn_file(h)
    try:
        with open(path, encoding="ascii") as f:
            return f.read(1) == "0"
    except (OSError, TypeError):
        return False


def active():
    return (os.environ.get("FTASK_ASK_HOOK", "").strip().lower() not in ("off", "0", "false", "no")) and bool(
        hosted.configured() or shutil.which("ftask"))


COMMAND = ("it on the board now as a one-click task (`ftask add` with --key, --kind decide and a --step with --choice "
           "options, your recommendation first; or `ftask reply <key>` on the task it is about)")
HOSTED = ("it on the board now as a one-click task (the board's ftask_add tool, with a key, kind decide and a step with "
          "choices, your recommendation first; or its ftask_reply tool on the task it is about; if the board's tools are not "
          "there, look for them with your tool search, and if they do not answer, say that the board could not be reached)")


def decide(h):
    """The hook's answer for one Stop event: None to let the stop through, else the block payload."""
    if h.get("hook_event_name") != "Stop" or h.get("stop_hook_active"):
        return None
    text = tail_text(h.get("last_assistant_message"))
    m = ASKS.search(text)
    if not m or not nothing_on_board(h):
        return None
    snippet = text[max(0, m.start() - 80): m.end() + 20].replace("\n", " ").strip()
    return {"decision": "block", "reason": (
        "Anything that needs the human's input belongs on their ftask board, not only in chat (they may not read this "
        f"output). Your reply seems to ask them something (\"...{snippet}...\") and this turn added no task. Either put "
        + (HOSTED if hosted.configured() else COMMAND) + ", then end with one line "
        "saying it is on the board; or, if it is on the board already, do not add it again, only say so; or, if no input is "
        "needed, end with a reply that asks nothing. Do not ask the human "
        "to run a command you could run yourself.")}


def main():
    h = json.load(sys.stdin)
    event = h.get("hook_event_name")
    if event == "SessionEnd":
        end_session(h)
    elif not active():
        return
    elif event == "UserPromptSubmit":
        new_turn(h)
    elif event == "PostToolUse":
        if used_board(h):
            write_turn(h, "1")
    else:
        out = decide(h)
        if out:
            print(json.dumps(out))


if __name__ == "__main__":
    try:
        if os.name == "nt":                                           # elsewhere it is UTF-8 already
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        main()
    except Exception:  # noqa: BLE001  a hook must never break the session
        pass
